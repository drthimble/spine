# spine/backup_run.py
"""`spine backup <out> [--only db,wiki,config]`: one zip (spine.backup_zip) of the parts chosen,
the database (spine.backup.backup_database), the home wiki's files (spine.backup_wiki) and the
config with the files it names (spine.backup_config). Every part's files are collected and
checked before the database is copied and before a byte of the zip is written: a part that
refuses (a key in it, a link in the home wiki) leaves no zip and an earlier one as it was.

`spine restore <zip> [--only db,wiki,config]`: every part chosen is checked and previewed
(restore_preview_all) before any is restored, then they are restored in the order config → db →
wiki (restore_all). A restored config names where the database and the home wiki are, so the
preview reckons with it already."""
from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from spine.backup import (SIDE_FILES, RestorePreview, SsotCounts, backup_database,
                          check_backup, deleted_ids, restore_database, restore_preview)
from spine.backup_config import (ConfigPreview, config_files, config_restore_preview,
                                 forbidden_paths, restore_config)
from spine.backup_wiki import (WikiPreview, backup_home, restore_home_wiki, wiki_files,
                               wiki_restore_preview)
from spine.backup_zip import BackupError, BackupZip, Stamp, open_backup, write_backup_zip
from spine.config import DEFAULT_DB, Config, home_wiki
from spine.errtext import os_reason
from spine.fsio import missing_folders, nothing_at
from spine.messages import Message, coded, coded_text
from spine.runlog import RunLog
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
    side = next((db + suffix for suffix in SIDE_FILES if _same(out, db + suffix)), None)
    if side is not None:
        raise BackupError("backup.out_is_source", out=out, name=side, part="db")
    db_paths = frozenset(Path(db + suffix).resolve() for suffix in ("", *SIDE_FILES))
    skipped: list[tuple[str, str]] = []
    take_db = False
    if "db" in parts:
        if not nothing_at(db):     # one that cannot be looked at: copying it tells why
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


# --- spine restore -----------------------------------------------------------------------------

@dataclass(frozen=True)
class RestorePlan:
    """A restore checked and previewed (restore_preview_all): the zip's stamp; the parts chosen
    and those the zip has but that were not chosen (both in the order of PARTS); each chosen
    part's preview (None for a part not chosen); the database `db_path` and the config path
    `config_path` it restores to; and the config that holds once it is done (`cfg_after`: the
    zip's with the part config, else the current one, None without one)."""
    stamp: Stamp
    parts: tuple[str, ...]
    not_chosen: tuple[str, ...]
    config: ConfigPreview | None
    db: RestorePreview | None
    wiki: WikiPreview | None
    db_path: str
    config_path: Path
    cfg_after: Config | None


def restore_preview_all(src: Path, *, parts: tuple[str, ...] | None, config_path: Path,
                        db_override: str | None, cfg: Config | None) -> RestorePlan:
    """Check and preview the restore of the backup `src`, changing nothing (spec Teil 3,
    "Prüfungen"): the `parts` chosen (None: every part the stamp names), the config restored to
    `config_path` (whether a file is there or not), the database to `db_override` (--db) or the
    `db` of the config that holds afterwards (`cfg_after`: the zip's when the part config is
    chosen, else `cfg`, the current one), DEFAULT_DB without either. That config also names the
    home wiki and the sinks the database preview compares with.

    Raises BackupError (a coded `restore.*`): what open_backup refuses, `restore.no_backup`
    when there is no file `src`, `restore.unreadable` when it cannot be opened, and
    `restore.part_not_in_backup` for a part chosen the stamp lacks, `restore.no_delete_list`
    for the part wiki without the part db over a database that cannot be read; a part's refusal
    (config_restore_preview, check_backup as RestoreRefused naming the zip,
    wiki_restore_preview; `restore.wiki_target` without a config). The database of the zip is
    unpacked for its preview only (_unpacked_db), and removed afterwards."""
    with _open(src) as z:
        stamp = z.stamp
        if parts is None:
            parts = stamp.parts
        missing = next((part for part in parts if part not in stamp.parts), None)
        if missing is not None:
            raise BackupError("restore.part_not_in_backup", part=missing)
        config = config_restore_preview(z, config_path) if "config" in parts else None
        cfg_after = config.config if config is not None else cfg
        db_path = _db_path(db_override, cfg_after)
        # The delete list the home wiki is restored against: read only for the part wiki (a
        # database that cannot be read for it refuses nothing else). Without the part db it is
        # the current one's alone, so one there that cannot be read refuses the restore.
        deleted = (deleted_ids(db_path, refuse_unreadable="db" not in parts)
                   if "wiki" in parts else frozenset())
        db = None
        if "db" in parts:
            with _unpacked_db(z, db_path, keep_folders=False) as unpacked:
                check_backup(unpacked, db_path, shown_as=str(src))
                db = restore_preview(unpacked, db_path, cfg_after)
                # Afterwards the delete list holds the backup's and the current one's chats.
                if "wiki" in parts:
                    deleted |= deleted_ids(unpacked)
        wiki = None
        if "wiki" in parts:
            wiki = wiki_restore_preview(z, _wiki_config(cfg_after), deleted)
    return RestorePlan(stamp=stamp, parts=parts,
                       not_chosen=tuple(part for part in stamp.parts if part not in parts),
                       config=config, db=db, wiki=wiki, db_path=db_path,
                       config_path=Path(config_path), cfg_after=cfg_after)


def restore_all(src: Path, plan: RestorePlan, *, done: list[str],
                on_wiki_start: Callable[[], None]) -> RestorePlan:
    """Restore the parts of `plan` (restore_preview_all) from the backup `src`, in the order
    config → db → wiki, appending each part to `done` once it is restored: whatever stops the
    restore (an error, KeyboardInterrupt) leaves the parts in `done` restored and the others as
    they were, so the caller can name them. Each part checks itself again before it changes
    anything (restore_config, restore_database, restore_home_wiki) and raises as they do.

    The database of the zip is unpacked beside `plan.db_path` (_unpacked_db) and removed
    afterwards, whatever happens. The chats left out of the home wiki are those on the delete
    list of the database as it is after the part db (the current one without it, which must
    be readable when it is there: BackupError `restore.no_delete_list`).
    `on_wiki_start()` is called right before the home wiki is changed (the CLI ignores SIGTERM
    from then on). Returns `plan` with the previews the parts db and wiki acted on."""
    db, wiki = plan.db, plan.wiki
    # Without the part db the current delete list is read before any part is restored: one that
    # cannot be read now refuses before the config is touched.
    deleted = (deleted_ids(plan.db_path, refuse_unreadable=True)
               if "wiki" in plan.parts and "db" not in plan.parts else None)
    with _open(src) as z:
        if "config" in plan.parts:
            restore_config(z, plan.config_path)
            done.append("config")
        if "db" in plan.parts:
            with _unpacked_db(z, plan.db_path, keep_folders=True) as unpacked:
                db = restore_database(unpacked, plan.db_path, plan.cfg_after, shown_as=str(src))
            done.append("db")
        if "wiki" in plan.parts:
            if deleted is None:                         # the restored database's
                deleted = deleted_ids(plan.db_path)
            wiki = restore_home_wiki(z, _wiki_config(plan.cfg_after), deleted,
                                     plan.stamp.created, on_start=on_wiki_start)
            done.append("wiki")
    return replace(plan, db=db, wiki=wiki)


def record_restore(db: str | Path, src: str | Path, plan: RestorePlan, *, started_at: str,
                   done: Sequence[str] | None = None, rc: int = 0,
                   error: str | None = None) -> None:
    """Record the restore of `src` (restore_all, which returned `plan`) in the run log of the
    SSOT file `db`: command "restore", started at `started_at`, with the parts and per part
    what it brought (the database's chats, events and chats deleted again; the files of the
    parts wiki and config). A restore that stopped or was cancelled after some parts records
    only the parts `done` (in the order of PARTS), its `rc` and why it stopped (`error`, the
    run's "error"). Only into a database that is there (the one restored, or without the part
    db the one at `db`): without one there is no record, no database is made for it. Raises
    sqlite3.Error; what is restored stays restored all the same."""
    if not os.path.isfile(db):
        return
    parts = plan.parts if done is None else tuple(part for part in plan.parts if part in done)
    details: dict = {"from": str(src), "parts": list(parts)}
    if plan.db is not None and "db" in parts:
        details.update(chats=plan.db.backup.chats, events=plan.db.backup.events,
                       deleted_again=len(plan.db.redelete))
    if plan.wiki is not None and "wiki" in parts:
        details["wiki_files"] = plan.stamp.files["wiki"] - len(plan.wiki.skipped_deleted)
    if plan.config is not None and "config" in parts:
        details["config_files"] = plan.stamp.files["config"]
    record = {"restore": details} if error is None else {"restore": details, "error": error}
    with closing(RunLog(db)) as runlog:
        runlog.finish(runlog.start("restore", started_at),
                      datetime.now(timezone.utc).isoformat(), rc, record)


def _open(src: Path) -> BackupZip:
    """open_backup, with what keeps `src` from being opened as a coded refusal: no file
    (`restore.no_backup`), one that cannot be read (`restore.unreadable`)."""
    if not os.path.isfile(src):                         # never raises
        raise BackupError("restore.no_backup", path=src)
    try:
        return open_backup(Path(src))
    except OSError as exc:
        raise BackupError("restore.unreadable", path=src, why=os_reason(exc)) from exc


def _db_path(db_override: str | None, cfg: Config | None) -> str:
    """The database a restore writes, as spine.cli._resolve_db finds it, but with the config
    that holds afterwards."""
    if db_override is not None:
        return db_override
    return cfg.db if cfg is not None else DEFAULT_DB


def _wiki_config(cfg: Config | None) -> Config:
    """`cfg`, the config whose home wiki the part wiki restores; without one the part is
    refused (`restore.wiki_target`)."""
    if cfg is None:
        raise BackupError("restore.wiki_target", why=Message("backup.no_home_wiki", {}).text)
    return cfg


@contextmanager
def _unpacked_db(z: BackupZip, db_path: str, *, keep_folders: bool) -> Iterator[Path]:
    """The database of `z` unpacked into a private temp file `.<db-name>.restore-zip.<random>.tmp`
    beside the database `db_path` (on its file system, where the app's start removes one a
    killed restore left: spine_app.instance.remove_ssot_copies), removed when the block ends,
    whatever happens. Missing folders of `db_path` are made; without `keep_folders` (a
    preview) those left empty are removed again. remove_restore_leftovers, which
    restore_database calls, never takes this file."""
    target = Path(db_path)
    made = missing_folders(target.parent)
    temp = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{target.name}.restore-zip.", suffix=".tmp",
                                    dir=target.parent)
        os.close(fd)
        temp = Path(name)
        z.extract_db(temp)
        yield temp
    finally:
        if temp is not None:
            with suppress(OSError):
                temp.unlink()
        if not keep_folders:
            for folder in made:                          # deepest first
                with suppress(OSError):
                    folder.rmdir()
