# spine/backup_run.py
"""`spine backup <out> [--only db,wiki,config]`: one zip (spine.backup_zip) of the parts chosen,
the database (spine.backup.backup_database), the home wiki's files (spine.backup_wiki) and the
config with the files it names (spine.backup_config). Every part's files are collected and
checked before the database is copied and before a byte of the zip is written: a part that
refuses (a key in it, a link in the home wiki) leaves no zip and an earlier one as it was."""
from __future__ import annotations

import os
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from spine.backup import _SIDE_FILES, SsotCounts, backup_database
from spine.backup_config import config_files, forbidden_paths
from spine.backup_wiki import backup_home, wiki_files
from spine.backup_zip import BackupError, Stamp, write_backup_zip
from spine.config import Config, home_wiki
from spine.messages import Message, coded, coded_text
from spine.wiki.repo import LinkedFileError

# How the output names each part (the lines of `spine backup`, the reason of backup.nothing).
PART_LABELS = {"db": "database", "wiki": "home wiki", "config": "config"}


@dataclass(frozen=True)
class BackupResult:
    """A backup made (make_backup): its stamp; what the database copy holds (None without the
    part db); the parts chosen but left out, as (part, reason), the reason a CodedText; the
    names in the part config (spine.toml first); and the files spine.toml names that the part
    did not take: `outside` its folder (as spine.toml names them), and `in_wiki`, a wiki's
    content, as (wiki sink, file)."""
    stamp: Stamp
    counts: SsotCounts | None
    skipped: tuple[tuple[str, str], ...]
    config_names: tuple[str, ...]
    outside: tuple[str, ...]
    in_wiki: tuple[tuple[str, str], ...]


def make_backup(out: Path, *, db: str, cfg: Config | None, config_path: Path | None,
                parts: tuple[str, ...], explicit: bool) -> BackupResult:
    """Write the backup `out` of the `parts` (spine.backup_zip.PARTS) of the instance with the
    database `db`, the config `cfg` at `config_path` (None: there is none). `explicit`: the parts
    were chosen (`--only`).

    A part that is not there is left out with its reason in `skipped`: no database at `db`
    (without `explicit`; with it BackupError `database.missing`), no config (without `explicit`;
    with it BackupError `backup.no_config`), no home wiki (backup_home), or one without a file
    git sees (`backup.home_wiki_empty`): these two also with `explicit`.
    When no part is left, BackupError `backup.nothing` and nothing is written.

    Raises before anything is written, naming the file: BackupError `backup.secret_in_part` (a
    key, the database or the archive in a part), `backup.wiki_entry`, `backup.wiki_link` (a link
    in the home wiki, Entscheidung 5); WikiRepoError for a home wiki that is no repo top or a
    git that fails. The database is copied with backup_database into a temp file
    `.<out-name>.<random>.db.tmp` beside `out` (private, removed whatever happens); its OSError
    and a write of the zip that fails raise OSError `cannot write <out>: …`, its SQLite error
    goes on as it is. A database that is a folder is the caller's check
    (spine.cli._refuse_database).

    `out` is never a file the backup reads, whatever the parts: BackupError `database.is_output`
    when it is the database `db` (also through a link), `backup.out_is_source` when it is one of
    its side files (`-wal`, `-shm`, `-journal`) or a file a part takes. The database `db` and its
    side files are forbidden in every part, besides forbidden_paths(cfg) (--db may name another
    than the config's)."""
    out = Path(out)
    created = datetime.now(timezone.utc).isoformat()
    if _same(out, db):
        raise BackupError("database.is_output", out=out, db=db)
    side = next((db + suffix for suffix in _SIDE_FILES if _same(out, db + suffix)), None)
    if side is not None:
        raise BackupError("backup.out_is_source", out=out, name=side, part="db")
    db_paths = frozenset(Path(db + suffix).resolve() for suffix in ("", *_SIDE_FILES))
    skipped: list[tuple[str, str]] = []
    take_db = False
    if "db" in parts:
        if _exists(db):
            take_db = True
        elif explicit:
            raise BackupError("database.missing", db=db)
        else:
            skipped.append(("db", coded_text(Message("database.missing", {"db": db}))))
    wiki: Sequence[tuple[str, Path]] = ()
    if "wiki" in parts:
        repo, why = backup_home(cfg)
        if repo is None:
            skipped.append(("wiki", coded_text(why)))
        else:
            try:
                wiki = wiki_files(repo, forbidden=forbidden_paths(cfg) | db_paths)
            except LinkedFileError as exc:
                raise BackupError("backup.wiki_link", name=exc.filename) from exc
            if not wiki:                  # a working copy git sees no file in: no part
                skipped.append(("wiki", coded_text(Message("backup.home_wiki_empty",
                                                           {"name": home_wiki(cfg).name}))))
    found = None
    if "config" in parts:
        if cfg is None:
            if explicit:
                raise BackupError("backup.no_config")
            skipped.append(("config", coded_text(Message("backup.no_config", {}))))
        else:
            found = config_files(cfg, Path(config_path), also_forbidden=db_paths)
    for part, files in (("wiki", wiki), ("config", found.files if found is not None else ())):
        name = next((name for name, src in files if _same(out, src)), None)
        if name is not None:
            raise BackupError("backup.out_is_source", out=out, name=name, part=part)
    if not (take_db or wiki or found is not None):
        raise BackupError("backup.nothing", why="; ".join(
            f"{PART_LABELS[part]}: {reason}" for part, reason in skipped))
    counts, db_file = None, None
    try:
        if take_db:
            db_file = _temp_beside(out)
            try:
                counts = backup_database(db, db_file)
            except OSError as exc:
                raise OSError(f"cannot write {out}: {exc.__cause__ or exc}") from exc
        stamp = write_backup_zip(out, created=created, db_file=db_file, wiki=wiki,
                                 config=found.files if found is not None else ())
    finally:
        if db_file is not None:
            with suppress(OSError):
                db_file.unlink()
    return BackupResult(
        stamp=stamp, counts=counts, skipped=tuple(skipped),
        config_names=tuple(name for name, _ in found.files) if found is not None else (),
        outside=found.outside if found is not None else (),
        in_wiki=found.in_wiki if found is not None else ())


def _temp_beside(out: Path) -> Path:
    """A new private file `.<out-name>.<random>.db.tmp` beside `out` for the database copy
    (backup_database keeps its mode); OSError `cannot write <out>: …` when there is no place."""
    try:
        fd, name = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".db.tmp",
                                    dir=out.parent)
    except OSError as exc:
        raise OSError(f"cannot write {out}: {exc}") from exc
    os.close(fd)
    return Path(name)


def skipped_line(part: str, reason: str) -> str:
    """The line of a part left out: `<label>: not saved (<reason>)`, holding the reason's
    coded message (spine.messages.say prints its JSON line)."""
    return coded(f"{PART_LABELS[part]}: not saved ({reason})", reason)


def _same(out: Path, path: str | Path) -> bool:
    """Whether `out` is the file `path` (also through a link); False when either is missing."""
    try:
        return os.path.samefile(out, path)
    except OSError:
        return False


def _exists(db: str) -> bool:
    """Whether something is at `db`, as spine.cli._no_database sees it: a place that cannot be
    looked at counts as there (copying it tells why it cannot be used)."""
    try:
        os.lstat(db)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True
