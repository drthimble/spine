# spine/cli.py
from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, closing, contextmanager, suppress
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from pathlib import Path

from spine import approval_view, wiring
from spine.approval_view import ApprovalError, SinkError
from spine.approvals import ApprovalStore
from spine.archive import Archive
from spine.backup import (REPLACED_SUFFIX, RESTORE_ASK, RestorePreview, RestoreRefused,
                          SsotCounts)
from spine.backup_config import ConfigPreview
from spine.backup_run import (RestorePlan, make_backup, record_restore, restore_all,
                              restore_preview_all, skipped_line)
from spine.backup_zip import BackupError, open_backup, parse_parts
from spine.check import iter_checks
from spine.config import (DEFAULT_DB, SOURCE_NAME, Config, ConfigError, SinkConfig, bank_of,
                          home_wiki, load_config)
from spine.delete import (DELETE_ASK, DeleteReport, branch_ids_to_delete, delete_document,
                          deleted_status, refuse_v1_database)
from spine.enrich import EnrichRunner, EnrichStore, Enricher, Vocabulary, merge_vocabularies
from spine.enrich.tags import EffectiveTags, stale_tags, stale_tags_warning, tag_list
from spine.enrich.thinking import THINKING_LINE
from spine.errtext import exc_text, os_reason
from spine.export import export_jsonl, load_dump, read_dump
from spine.facts import decide
from spine.facts.store import FactStore
from spine.fsio import nothing_at
from spine.ingest import FetchSettings, IngestEntry, IngestRun, IngestSummary, StrictAbort
from spine.log import EventLog, document_title
from spine.messages import Message, coded, coded_text, emit, record_messages, say
from spine.normalizer import NORMALIZERS
from spine.runlog import RunLog
from spine.schema import NormalizationError
from spine.sink import CursorStore, SinkRunner
from spine.sink.runner import SyncSummary
from spine.sink.preconditions import HomeWikiCurrent
from spine.sink.wiki import NO_PAGES, PublishError
from spine.wiki import chatfile
from spine.wiki.git import WikiRepoError, author_of
from spine.wiki.init import init_local_wiki, init_wiki, old_format_file
from spine.wiki.language import PackError, find_pack
from spine.wiki.repo import check_case, check_repo, commit_file, write_file
from spine.wiki.settings import (SETTINGS_FILE, SETTINGS_SUBJECT, WikiSettings,
                                 WikiSettingsError, decides_facts_in, dump_settings,
                                 write_settings)
from spine.wiki.state import load_vocabulary
from spine.wiki.topics import Rules, TopicsFileError
from spine.wiki.versions import EDIT_SUBJECT

DEFAULT_CONFIG = "spine.toml"

# Commands that write one run record each. `main` records it (_run_recorded), so `run` (which
# calls sync internally) still yields exactly one entry; the commands put what each stage did into
# args._run_details, one key per stage that ran ("ingest", "enrich", "sinks", "delete", "wiki",
# "approve", "reject", "facts"), and _error and _warn the run's "error" and "warnings". `import`
# is recorded too, by _cmd_import itself once its dump is checked ("import"), so a bad dump
# creates no file. `spine facts list|show` only read and write no run (_only_reads).
_RECORDED_COMMANDS = ("ingest", "sync", "run", "enrich", "delete", "wiki", "approve", "reject",
                      "facts")


def _error(args, message: str) -> int:
    """Print a command's error (say: with the JSON line of a coded message it holds) and keep it
    as the run's `error` for the run log; returns rc 2."""
    say(message)
    args._run_details["error"] = message
    return 2


def _warn(args, warnings: list[str]) -> int:
    """Print each warning of a command that goes on (`WARNING: <warning>`) and keep them as the
    run's `warnings` for the run log; returns the rc the command ends with at least: 2 if there
    is a warning, else 0. A coded message a warning holds gets its JSON line (say)."""
    for warning in warnings:
        say(coded(f"WARNING: {warning}", warning))
    if warnings:
        args._run_details.setdefault("warnings", []).extend(warnings)
    return 2 if warnings else 0


def _resolve_config(args) -> Config | None:
    """--config X → load X (hard error if missing). No --config → load ./spine.toml if it
    exists, else None (config is optional)."""
    explicit = getattr(args, "config", None)
    if explicit is not None:
        return load_config(explicit)                      # ConfigError → caught in main()
    default = Path(DEFAULT_CONFIG)
    return load_config(default) if default.is_file() else None


def _resolve_db(args) -> str:
    """--db as given (relative to the current folder), else the config's `db` (anchored to its
    folder by load_config, DEFAULT_DB below it when absent), else DEFAULT_DB below the current
    folder (no spine.toml)."""
    if args.db is not None:
        return args.db
    cfg = getattr(args, "_config", None)
    if cfg is not None:
        return cfg.db
    return DEFAULT_DB


def _refuse_database(cmd: str, db: str, out: str | None = None) -> int | None:
    """The pre-check of a command that never creates its database (stats, docs, export, backup),
    before anything is opened: rc 2 after one line when nothing is at `db` (nothing_at: `<cmd>
    failed: no database at <db>`, instead of creating an empty database for a mistyped --db),
    when `db` is a folder (`cannot use the database <db>: is a folder`, as every command says
    it) or when its output file `out` is the database itself, also through a symlink (`<cmd>
    failed: <out> is the database <db>`: the output would replace it); else None."""
    if nothing_at(db):
        missing = Message("database.missing", {"db": db})
        say(coded(f"{cmd} failed: {missing.text}", missing))
        return 2
    if os.path.isdir(db):                       # never raises
        say(_database_message(db, None))
        return 2
    if out is not None:
        try:
            same = os.path.samefile(out, db)    # through a symlink too
        except OSError:       # no such file yet, or one the command cannot write either
            same = False
        if same:
            is_output = Message("database.is_output", {"out": out, "db": db})
            say(coded(f"{cmd} failed: {is_output.text}", is_output))
            return 2
    return None


def _database_unusable(exc: BaseException) -> bool:
    """Whether `exc` says the command cannot use its database: exactly a DatabaseError (not
    SQLite) or an OperationalError (a folder, read-only, locked, cannot be opened, disk I/O; also
    a folder for it that cannot be made). Their subclasses (IntegrityError, ProgrammingError, …)
    and InterfaceError are bugs: rc 1 and a traceback, like any other exception."""
    return type(exc) in (sqlite3.DatabaseError, sqlite3.OperationalError)


def _database_message(db: str, exc: BaseException | None) -> str:
    """The one line for a database the command cannot use: `cannot use the database <db>:
    <why>`, <why> being "is a folder" when `db` is a folder (database.folder), else the error's
    text (database.unusable: `file is not a database`, `attempt to write a readonly database`,
    `database is locked`, …); a CodedText (say prints its JSON line)."""
    if os.path.isdir(db):                                    # never raises
        return coded_text(Message("database.folder", {"db": db}))
    return coded_text(Message("database.unusable", {"db": db, "why": exc}))


def _parse_ingested_at(value: str) -> str:
    """Normalize a --ingested-at value (YYYY-MM-DD or full ISO-8601) to a tz-aware UTC ISO
    string, matching ingest._now_iso(). Naive input is assumed UTC. Raises ValueError on bad
    input (caught by the caller)."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    else:
        dt = dt.astimezone(UTC)
    return dt.isoformat()


def _ingest_targets(args) -> tuple[list[IngestEntry] | None, int | None]:
    """The entries `spine ingest` takes: the explicit path with its --source (the format) and
    --name (the source name; default: the format, refused unless it is a SOURCE_NAME), else
    every [[sources]] entry (_source_entries); or (None, rc 2) once the error of a misused flag
    is printed and recorded."""
    if args.path is not None:
        if args.source is None:
            return None, _error(args, "ingest: --source is required when a path is given")
        name = args.source if args.name is None else args.name
        if not SOURCE_NAME.fullmatch(name):
            return None, _error(args, f"ingest: --name {name!r}: a lowercase letter, then up to "
                                      f"39 lowercase letters, digits, _ or -")
        return [IngestEntry(args.path, args.source, name)], None
    misused = []
    if args.source is not None:
        misused.append("--source")
    if args.name is not None:
        misused.append("--name")
    if args.ingested_at is not None:
        misused.append("--ingested-at")
    if misused:
        return None, _error(args, f"ingest: {' and '.join(misused)} only applies to a single "
                                  f"explicit path — use: spine ingest <path> --source FORMAT "
                                  f"[--name NAME] [--ingested-at WHEN]. Omit it to ingest every "
                                  f"[[sources]] entry from config.")
    return _source_entries(args)


def _source_entries(args) -> tuple[list[IngestEntry] | None, int | None]:
    """Every [[sources]] entry of the config as an IngestEntry (its resolved path, format and
    name, and with a `url` its fetch settings), what `spine run` always ingests; or (None, rc 2)
    once the error is printed and recorded when there is none."""
    cfg = getattr(args, "_config", None)
    if cfg is None or not cfg.sources:
        return None, _error(args, "ingest: no path given and no [[sources]] entries in config "
                                  "(create spine.toml, pass --config, or give a path + "
                                  "--source)")
    return [IngestEntry(e.resolved, e.format, e.name,
                        None if e.url is None
                        else FetchSettings(e.url, e.api_key_env, e.api_key_file, e.timeout))
            for e in cfg.sources], None


def _ingest_entries(args, entries: list[IngestEntry]) -> tuple[int, int | None]:
    """Ingest `entries` (spine.ingest.IngestRun) into the database. Prints a line per entry, a
    `REJECTED <file>: <reason>` line per rejected file, a `NOT REMOVED <file>: <reason>` line per
    file that is in but could not be removed (no rejection: the rc stays), a `NOT ARCHIVED
    <file>: <reason>` line per upload that could not be archived (it is in, but stays where it
    was) and the TOTAL line, and records the counts as the run's "ingest".

    With an [archive] in the config, every upload (a format that `consume`s its files) is packed
    into the archive before it is removed (ingest_path), and after all entries the `--- archive
    ---` section mirrors in place every entry IngestRun.mirrored names: a counter line `[i/n]
    <anchor path> -> archived` per file written (column 0, so the app reads it as progress), a
    line per mirrored entry with its n_files and n_archived, and a `NOT ARCHIVED <file>:
    <reason>` line per file that could not be mirrored. Its n_archived and those files go into
    the TOTAL line and the run's "ingest" too. Without such an entry the section is left out.

    Returns (rejected, rc): `rejected` is 2 when a file was rejected or could not be archived
    (the other files and entries go on), else 0; `rc` is 2 when the command stops (an invalid
    --ingested-at, --strict at the first rejection, an --error-log that cannot be written) once
    the error is printed and recorded, else None (then nothing is mirrored)."""
    now = None
    raw_now = getattr(args, "ingested_at", None)          # `spine run` has no --ingested-at
    if raw_now is not None:
        try:
            now = _parse_ingested_at(raw_now)
        except ValueError:
            return 0, _error(args, f"ingest: invalid --ingested-at {raw_now!r} "
                                   f"(use YYYY-MM-DD or ISO-8601)")
    cfg = getattr(args, "_config", None)
    archive = (Archive(Path(cfg.archive.path), cfg.archive.level, cfg.archive.ignore)
               if cfg is not None and cfg.archive is not None else None)
    with closing(EventLog(_resolve_db(args))) as log:
        run = IngestRun(entries, log=log, strict=args.strict, now=now, archive=archive)
        rc = _print_ingest(args, run)
        if rc is not None:
            return 0, rc
        _print_mirror(run)
    print(f"TOTAL {run.total.counts_line()}")
    _record_ingest(args, run.total)
    return (2 if run.total.n_rejected or run.total.unarchived else 0), None


def _print_ingest(args, run: IngestRun) -> int | None:
    """The entry lines of _ingest_entries, each entry's rejections appended to --error-log;
    rc 2 when --strict stops at a rejection or the error log cannot be written, once the error
    is printed and the entries ingested so far are recorded; else None."""
    try:
        for entry, s in run.ingest():
            print(f"  [{entry.name}] {entry.path}: {s.counts_line()}")
            for fpath, reason in s.rejected:
                print(f"    REJECTED {fpath}: {reason}")
            for fpath, reason in s.unremoved:
                print(f"    NOT REMOVED {fpath}: {reason}")
            for fpath, reason in s.unarchived:
                print(f"    NOT ARCHIVED {fpath}: {reason}")
            if args.error_log and s.rejected:
                try:
                    with open(args.error_log, "a", encoding="utf-8") as fh:
                        for fpath, reason in s.rejected:
                            fh.write(f"{fpath}\t{reason}\n")
                except OSError as exc:
                    _record_ingest(args, run.total)   # the entries so far, this one too
                    return _error(args, f"ingest: cannot write the error log: {exc}")
    except StrictAbort as exc:
        _record_ingest(args, run.total)               # the entries ingested before the abort
        return _error(args, str(exc))
    return None


def _print_mirror(run: IngestRun) -> None:
    """The `--- archive ---` section of _ingest_entries: IngestRun.mirror's counter lines, then
    per entry its counts line and its NOT ARCHIVED lines. Nothing when no entry is mirrored."""
    if not run.mirrored():
        return
    print("--- archive ---")

    def progress(i: int, n: int, anchor_path: str) -> None:
        print(f"[{i}/{n}] {anchor_path} -> archived")

    for entry, r in run.mirror(progress):
        print(f"  [{entry.name}] {entry.path}: n_files={r.n_files} n_archived={r.n_archived}")
        for fpath, reason in r.failed:
            print(f"    NOT ARCHIVED {fpath}: {reason}")


def _record_ingest(args, total: IngestSummary) -> None:
    args._run_details["ingest"] = asdict(total)


def _cmd_ingest(args) -> int:
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    entries, rc = _ingest_targets(args)
    if rc is not None:
        return rc
    rejected, rc = _ingest_entries(args, entries)
    if rc is not None:
        return rc
    if enricher is not None:
        # A rejected file does not stop the enrichment of the chats that came in.
        return max(warned, rejected, _run_enrichment(args, enricher))
    return rejected


def _cmd_export(args) -> int:
    db = _resolve_db(args)
    refused = _refuse_database("export", db, args.out)
    if refused is not None:
        return refused
    log = EventLog(db, readonly=True)
    try:
        n_events, n_deleted = export_jsonl(log, args.out)
    except OSError as exc:
        print(f"export failed: {exc}")
        return 2
    finally:
        log.close()
    print(f"exported events={n_events} deleted={n_deleted} -> {args.out}")
    return 0


def _cmd_backup(args) -> int:
    """Write the backup zip args.out of the parts args.only names, else of all there are
    (spine.backup_run.make_backup). Not one of _RECORDED_COMMANDS: the run record is written
    only with the part db and once the zip is made, so the copy holds no unfinished run. A run
    record that cannot be written is a line after the part lines, not a failure: the zip is
    made (rc 0)."""
    try:
        parts = parse_parts(args.only)
    except BackupError as exc:
        say(coded(f"backup failed: {exc}", exc))
        return 2
    explicit = args.only is not None
    cfg = args._config
    db = _resolve_db(args)
    if "db" in parts and (explicit or args.db is not None or not nothing_at(db)):
        # A missing database is a failure when it was chosen, by --only or by --db (a mistyped
        # --db is never left out quietly); else it is a part left out (make_backup).
        refused = _refuse_database("backup", db, args.out)
        if refused is not None:
            return refused
    config_path = Path(args.config or DEFAULT_CONFIG) if cfg is not None else None
    started_at = datetime.now(UTC).isoformat()
    try:
        result = make_backup(Path(args.out), db=db, cfg=cfg, config_path=config_path,
                             parts=parts, explicit=explicit)
    except BackupError as exc:
        say(coded(f"backup failed: {exc}", exc))
        return 2
    except WikiRepoError as exc:
        print(f"backup failed: {exc}")
        return 2
    except OSError as exc:
        emit(Message("backup.failed", {"why": exc}))
        return 2
    except sqlite3.Error as exc:
        if not _database_unusable(exc):
            raise
        # SQLite's backup cannot tell a failing SSOT from a failing copy (a full USB stick): the
        # line names both files instead of blaming the SSOT.
        failed = Message("backup.copy_failed", {"db": db, "out": args.out, "why": exc})
        say(coded(f"backup failed: {failed.text}", failed))
        return 2
    size = os.path.getsize(args.out)
    counts = result.counts
    unrecorded = None
    if counts is not None:
        try:
            with closing(RunLog(db)) as runlog:
                runlog.finish(runlog.start("backup", started_at),
                              datetime.now(UTC).isoformat(), 0,
                              {"backup": {"out": args.out, "chats": counts.chats,
                                          "events": counts.events,
                                          "parts": list(result.stamp.parts)}})
        except sqlite3.Error as exc:
            unrecorded = exc
        print(f"backup: {args.out} chats={counts.chats} events={counts.events} "
              f"approvals={counts.approvals} bytes={size}")
    else:
        print(f"backup: {args.out} bytes={size}")
    skipped = dict(result.skipped)
    if "db" in skipped:
        say(skipped_line("db", skipped["db"]))
    if "wiki" in result.stamp.parts:
        print(f"home wiki: {result.stamp.files['wiki']} files")
    elif "wiki" in skipped:
        say(skipped_line("wiki", skipped["wiki"]))
    if "config" in result.stamp.parts:
        print(f"config: {result.stamp.files['config']} files "
              f"({', '.join(result.config_names)})")
        if result.outside:
            print(f"config: not saved (outside the folder): {', '.join(result.outside)}")
        for wiki in dict.fromkeys(name for name, _ in result.in_wiki):
            files = [file for name, file in result.in_wiki if name == wiki]
            print(f"config: not saved (in wiki {wiki}): {', '.join(files)}")
    elif "config" in skipped:
        say(skipped_line("config", skipped["config"]))
    if unrecorded is not None:
        print(f"the run could not be recorded: {unrecorded}")
    return 0


def _cmd_restore(args) -> int:
    """Restore the parts args.only names (else every part the zip has) from the backup zip
    args.file (spine.backup_run): the config to args.config (or ./spine.toml, also when there
    is no file yet), the database to --db or to the db of the config that holds afterwards, the
    home wiki of that config. Every part is checked before any is changed. Without --yes only
    the preview is printed (rc 2), its last line RESTORE_ASK.

    A current config that main could not load (args._config_error) stops the restore with that
    error (rc 2), unless the part config is restored, which replaces it.

    With --yes, SIGINT, SIGTERM and SIGHUP (where the platform has it) are ignored while the
    parts are restored (restore_all, on the main thread): a restore takes seconds, and neither
    Ctrl-C nor closing the terminal ends it halfway. A part that fails after another was
    restored ends it with `restore stopped after <parts done>: <why>`, rc 2: what is done
    stays done (an unexpected error, a bug, prints that line too before its traceback). Not
    one of _RECORDED_COMMANDS: the run is recorded (record_restore) once all parts are
    restored, or with the parts done, the rc and why after a part, in the database restored or
    the one there; a record that cannot be written is a line after the others, not a failure."""
    try:
        chosen = parse_parts(args.only) if args.only is not None else None
    except BackupError as exc:
        say(coded(f"restore failed: {exc}", exc))
        return 2
    src = Path(args.file)
    config_path = Path(args.config) if args.config is not None else Path(DEFAULT_CONFIG)
    started_at = datetime.now(UTC).isoformat()
    done: list[str] = []
    plan = None
    try:
        if args._config_error is not None \
                and "config" not in (chosen or _stamp_parts(src)):
            exc = args._config_error
            say(coded(f"config error: {exc}", exc))
            return 2
        plan = restore_preview_all(src, parts=chosen, config_path=config_path,
                                   db_override=args.db, cfg=args._config)
        if args.yes:
            with _signals_ignored():
                plan = restore_all(src, plan, done=done)
    except (BackupError, RestoreRefused, WikiRepoError, OSError, sqlite3.Error) as exc:
        if isinstance(exc, sqlite3.Error) and not _database_unusable(exc):
            _stopped(src, plan, done, started_at, exc)
            raise
        if done:
            _stopped(src, plan, done, started_at, exc)
        elif isinstance(exc, (OSError, sqlite3.Error)):
            emit(Message("restore.failed", {"why": exc}))
        else:
            say(coded(f"restore failed: {exc}", exc))
        return 2
    except Exception as exc:
        # A bug: its traceback stays, but the parts done are named and recorded first.
        _stopped(src, plan, done, started_at, exc)
        raise
    for line in _restore_lines(plan):
        say(line)
    if not args.yes:
        emit(RESTORE_ASK)
        return 2
    try:
        record_restore(plan.db_path, src, plan, started_at=started_at)
    except sqlite3.Error as exc:
        unrecorded = exc
    else:
        unrecorded = None
    print(f"restored {', '.join(plan.parts)} from {args.file}")
    if plan.db is not None and not plan.db.current_missing:
        print(f"the replaced database is {plan.db_path}{REPLACED_SUFFIX}")
    if plan.config is not None and plan.config.replaced:
        # Where restore_config wrote: spine.toml at the config path, the others below its
        # folder.
        folder = plan.config_path.resolve().parent
        targets = [os.path.abspath(plan.config_path) if name == "spine.toml"
                   else folder / name for name in plan.config.replaced]
        copies = [f"{target}{REPLACED_SUFFIX}" for target in targets]
        print(f"the replaced config files are {', '.join(copies)}")
    if unrecorded is not None:
        print(f"the run could not be recorded: {unrecorded}")
    return 0


def _stopped(src: Path, plan: RestorePlan | None, done: list[str], started_at: str,
             exc: BaseException) -> None:
    """A restore that failed after the parts `done` (none: nothing to say here): `restore
    stopped after <done>: <why>` (with the codes the error holds), recorded with rc 2."""
    if not done:
        return
    line = coded(f"restore stopped after {', '.join(done)}: {exc_text(exc)}", exc)
    say(line)
    _record_partial(src, plan, done, started_at, 2, str(line))


def _record_partial(src: Path, plan: RestorePlan | None, done: list[str], started_at: str,
                    rc: int, error: str) -> None:
    """Record a restore that ended after the parts `done` (record_restore with rc `rc` and
    `error`); a record that cannot be written is a line, what is restored stays restored."""
    if plan is None:
        return
    try:
        record_restore(plan.db_path, src, plan, started_at=started_at, done=done, rc=rc,
                       error=error)
    except sqlite3.Error as exc:
        print(f"the run could not be recorded: {exc}")


def _stamp_parts(src: Path) -> tuple[str, ...]:
    """The parts the stamp of the backup `src` names; () for a file open_backup refuses or
    cannot open (restore_preview_all then says why)."""
    try:
        with open_backup(src) as z:
            return z.stamp.parts
    except (BackupError, OSError):
        return ()


@contextmanager
def _signals_ignored() -> Iterator[None]:
    """Ignore SIGINT, SIGTERM and SIGHUP (where the platform has it) while the block runs; the
    earlier handlers come back afterwards. Outside the main thread, where no handler can be
    set, the block runs as it is."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    signums = (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None))
    previous = {signum: signal.signal(signum, signal.SIG_IGN)
                for signum in signums if signum is not None}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def _restore_lines(plan: RestorePlan) -> list[str]:
    """The preview of `spine restore` (the app shows it as it is): the parts, those of the zip
    not chosen, then a block per part in the order they are restored, each under its head
    (`--- <part> ---`). A list that is empty leaves its line out."""
    lines = [f"parts: {', '.join(plan.parts)}"]
    if plan.not_chosen:
        lines.append(f"not chosen: {', '.join(plan.not_chosen)}")
    if plan.config is not None:
        lines += ["--- config ---", *_config_lines(plan.config)]
    if plan.db is not None:
        lines += ["--- db ---", *_db_lines(plan.db)]
    if plan.wiki is not None:
        wiki = plan.wiki
        lines += ["--- wiki ---", f"home wiki {wiki.repo}: {wiki.added} new, "
                                  f"{wiki.changed} changed, {wiki.removed} removed"]
        if wiki.uncommitted:
            lines.append('uncommitted changes are committed first ("State before restore")')
        if wiki.created_repo:
            lines.append("working copy missing: a new repo is made")
        if wiki.skipped_deleted:
            lines.append(f"deleted chats left out: {len(wiki.skipped_deleted)}")
    return lines


def _config_lines(config: ConfigPreview) -> list[str]:
    """The block of the part config (spine.backup_config.ConfigPreview)."""
    lines = []
    if config.replaced:
        lines.append(f"replaced: {', '.join(config.replaced)}")
    if config.created:
        lines.append(f"created: {', '.join(config.created)}")
    if not (config.replaced or config.created):
        lines.append("unchanged: the config is as in the backup")
    lines += [f"missing key: {key} — create it before the next run"
              for key in config.missing_secrets]
    lines += [f"missing source: {source}" for source in config.missing_sources]
    if config.author is not None:
        lines.append(f"author: {config.author}")
    return lines


def _db_lines(preview: RestorePreview) -> list[str]:
    """The block of the part db, as the restore of the database alone printed it."""
    def counts(c: SsotCounts) -> str:
        return (f"chats={c.chats} events={c.events} approvals={c.approvals} "
                f"newest={c.newest_ts or 'none'}")

    lines = [f"backup: {counts(preview.backup)}"]
    if preview.current is not None:
        lines.append(f"current: {counts(preview.current)}")
    else:
        why = "missing" if preview.current_missing else preview.current_error
        lines.append(f"current: none ({why}) — chats deleted since the backup "
                     f"are not known and come back; delete them again by hand")
    if preview.redelete:
        lines.append(f"deleted again: {len(preview.redelete)} ({', '.join(preview.redelete)})")
    if preview.incomplete:
        lines.append(f"deletion incomplete: {len(preview.incomplete)} chats "
                     f"({', '.join(preview.incomplete)}) — finish it with spine delete before "
                     f"restoring; afterwards it stays on the delete list until spine delete "
                     f"finishes it, without its events if the backup lacks the chat (the app "
                     f"then no longer lists it)")
    if preview.only_current:
        lines.append(f"only in the current database: {len(preview.only_current)} chats "
                     f"({', '.join(preview.only_current)}) — gone from the SSOT afterwards; "
                     f"they come back only if their source files are still there; one that does "
                     f"not may still be in the sinks and can then no longer be deleted (neither "
                     f"from the app nor with spine delete): delete a sensitive one before "
                     f"restoring")
    if preview.unknown_sinks:
        lines.append(f"unknown sinks: {', '.join(preview.unknown_sinks)} — is this a backup of "
                     f"another instance?")
    return lines


def _cmd_import(args) -> int:
    """Load a JSONL dump (spine.export) into the SSOT. --enrich and the whole dump are checked
    before the database is opened (and so created): a bad flag or a bad dump leaves no file and
    no run record. The load (and the enrichment) is a recorded run (_run_recorded) whose
    "import" holds the dump's path and its counts."""
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    try:
        dump = read_dump(args.path)
    except NormalizationError as exc:
        print(f"import failed: {exc}")
        return 2

    def load(args) -> int:
        db = _resolve_db(args)
        with closing(EventLog(db)) as log:
            n_events, n_deleted = load_dump(log, dump)
        args._run_details["import"] = {"path": args.path, "events": n_events,
                                       "deleted": n_deleted}
        print(f"imported events={n_events} deleted={n_deleted} -> {db}")
        if enricher is not None:
            return max(warned, _run_enrichment(args, enricher))
        return 0

    return _run_recorded(args, load)


def _cmd_sync(args, *, tag_warnings_shown: bool = False) -> int:
    """Sync every selected sink. The effective tag list matters to the sync only through a
    tags filter: its warnings (a wiki whose tags are left out) are printed when a sink synced
    here has one, unless the caller printed them already (`tag_warnings_shown`: run, after its
    enrichment). A filter naming tags in no list is a WARNING of that sink, which still runs;
    both make the rc 2."""
    cfg = getattr(args, "_config", None)
    sinks = wiring.select_sinks(cfg, args.sink, "sync")
    # The home wiki runs first (v2-wiki-team-app-design §5.5.5): every other wiki copies its chat
    # files from the home wiki's working copy, so they find this run's. The rest keeps the order of
    # spine.toml.
    home = home_wiki(cfg)
    if home is not None:
        sinks = sorted(sinks, key=lambda sink_cfg: sink_cfg.name != home.name)
    db = _resolve_db(args)
    with ExitStack() as stack:
        stores = (stack.enter_context(closing(EventLog(db))),
                  stack.enter_context(closing(CursorStore(db))),
                  stack.enter_context(closing(EnrichStore(db))),
                  stack.enter_context(closing(ApprovalStore(db))))
        # Read once for every sink. A wiki whose tags are left out (the home wiki without its
        # working copy too) warns once, before the first sink, when a sink here has a filter.
        effective = tag_list(cfg)
        multi = len(sinks) > 1

        def _progress(i, n, document_id, items):
            print(f"[{i}/{n}] {document_id} -> {items} items")

        filtered = any(s.tags for s in sinks)
        overall_rc = 0
        if filtered and not tag_warnings_shown:
            overall_rc = _warn(args, [coded_text(warning) for warning in effective.warnings])
        seen_targets: dict[tuple, dict[str, str]] = {}  # bank_of -> {namespace: first sink}
        for sink_cfg in sinks:
            if multi:                            # attribute output to the sink when fanning out
                print(f"--- sink: {sink_cfg.name} ---")
            rc = _sync_one(args, cfg, sink_cfg, stores, effective, seen_targets, _progress)
            overall_rc = max(overall_rc, rc)
        return overall_rc


def _sync_one(args, cfg: Config, sink_cfg: SinkConfig, stores: tuple,
              effective: EffectiveTags, seen_targets: dict[tuple, dict[str, str]],
              progress) -> int:
    """One sink of _cmd_sync: build and gate it (wiring.runner_for over `stores`, the log, cursor,
    enrichment and approval stores; a facts sink's inbox on the SSOT file), pull it, sync (or
    replay) it and print its lines, then close it (wiring.close_sink); record its summary, or
    its error, under the run's "sinks". `seen_targets` maps a bank (bank_of) to its cursor
    namespaces in this run, each to the first sink of this run on it. Returns 2 when the sink
    failed in any way or warned, else 0."""
    log, cursor, enrich_store, approval_store = stores
    try:
        resolved, runner = wiring.runner_for(
            cfg, sink_cfg, log=log, cursor=cursor, enrich_store=enrich_store,
            approval_store=approval_store, tag_error=effective.error, progress=progress,
            db=_resolve_db(args))
    except wiring.SinkSetupError as exc:
        return _sink_error(args, sink_cfg.name, exc)
    try:
        return _run_sink(args, sink_cfg, resolved, runner, effective, seen_targets)
    finally:
        wiring.close_sink(runner.sink)   # a facts sink: its inbox's store


def _sink_error(args, name: str, exc: wiring.SinkSetupError) -> int:
    """A sink of _cmd_sync that cannot be built, pulled or readied: its error printed and
    recorded under the run's "sinks"; 2 (the other sinks still run)."""
    say(exc.text)
    args._run_details.setdefault("sinks", {})[name] = {"error": exc.text}
    return 2                             # report + keep going so one bad sink can't block others


def _run_sink(args, sink_cfg: SinkConfig, resolved, runner: SinkRunner,
              effective: EffectiveTags, seen_targets: dict[tuple, dict[str, str]]) -> int:
    """The rest of _sync_one, for the built sink of `runner`: pull it, ready it, sync (or
    replay) it and print its lines."""
    try:
        wiring.pull(sink_cfg.name, runner.sink)      # a wiki, the facts wiki: the forge's branch
        wiring.ready(sink_cfg.name, runner.sink)     # a bank the sink may not create: there?
    except wiring.SinkSetupError as exc:
        return _sink_error(args, sink_cfg.name, exc)
    rc = 0
    stale = stale_tags(resolved.config.tags, effective.tags)
    if stale:                            # it runs: the filter works as written
        warning = stale_tags_warning(sink_cfg.name, stale)
        say(coded(f"  WARNING: {warning}", warning))   # under the sink's header, so not _warn
        args._run_details.setdefault("warnings", []).append(warning)
        rc = 2
    # A second sink on one bank (bank_of): on the same cursor (provider and namespace: a Hindsight
    # sink's <connection>/<bank>, a radar's bank, a wiki's repo; not the sink's name) it would
    # process nothing; on a cursor of its own (another connection to the server) a chat both
    # sinks take goes into the bank twice.
    provider, namespace = resolved.config.provider, runner.sink.namespace
    bank = bank_of(resolved.config)
    cursors = seen_targets.setdefault(bank, {})
    if namespace in cursors:
        print(f"  WARNING: sink {sink_cfg.name!r} targets the same {provider}/{namespace} as "
              f"{cursors[namespace]!r}; they share one cursor, so this run likely projects "
              f"nothing for it (give it a distinct bank)")
    elif cursors:
        print(f"  WARNING: sink {sink_cfg.name!r} writes into the same bank as "
              f"{next(iter(cursors.values()))!r} ({' · '.join(bank[1:])}); chats both sinks take "
              f"are delivered there twice (give it a distinct bank)")
    cursors.setdefault(namespace, sink_cfg.name)
    summary = runner.replay() if args.replay else runner.sync()
    details = args._run_details.setdefault("sinks", {})[sink_cfg.name] = asdict(summary)
    if stale:
        details["stale_tags"] = list(stale)
    return max(rc, _print_summary(summary, sink_cfg.name, resolved.config.branch))


def _print_summary(summary: SyncSummary, name: str, branch: str | None) -> int:
    """What one sink's sync did (`name`, its effective `branch` for a wiki's NOTE): the counts
    line (_summary_line), the finish's lines (_print_finish), the approvals waiting, the
    warnings, a `FAILED <id>: <reason>` line per failed chat, a `NOT PASSED ON <id>: <reason>`
    line per chat the sink never takes as it is (`skipped`: no failure) and `FINISH FAILED:
    <error>`.
    Returns 2 when a chat, a page, publishing or the finish failed, else 0."""
    print(_summary_line(summary))
    rc = 0
    if summary.finish and _print_finish(summary.finish, branch):
        rc = 2                           # a page or publishing failed; the next run retries
    if summary.n_unapproved:
        print(f"  {summary.n_unapproved} conversation(s) await approval: "
              f"spine approvals --sink {name}")
    for w in summary.warnings:
        print(f"  WARNING: {w}")
    for document_id, reason in summary.failed:
        say(coded(f"  FAILED {document_id}: {reason}", reason))
    for document_id, reason in summary.skipped:
        say(coded(f"  NOT PASSED ON {document_id}: {reason}", reason))
    if summary.n_failed:
        rc = 2
    if summary.finish_error is not None:
        print(f"  FINISH FAILED: {summary.finish_error}")
        rc = 2
    return rc


def _summary_line(summary: SyncSummary) -> str:
    """The counts line of one sink's sync (the app reads it): `new_events=… … unapproved=…`,
    with ` synced=…` for a summary sink (what its correction pass sent)."""
    line = (f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
            f"items={summary.n_items} deferred={summary.n_deferred} "
            f"excluded={summary.n_excluded} failed={summary.n_failed} "
            f"unapproved={summary.n_unapproved}")
    if summary.n_synced is not None:
        line += f" synced={summary.n_synced}"
    return line


def _print_finish(details: dict, branch: str | None = None) -> bool:
    """Print what a sink's finish returned: a `PAGE FAILED <entry>` line per entry of its
    `page_failures` (the wiki's pages that failed), a `FACTS FILE <path>: <reason>` line per
    [path, reason] of a wiki's `facts_files` (a facts file that cannot be read or written: the
    maintainer's basket stops for the run), a `FACTS FAILED <page>: <reason>` line per [page,
    reason] of its `failed_pages` or a wiki's `facts_failed_pages` (the pages whose edits could
    not be had), a `FACTS DROPPED <page>: <reason>` line per [page, reason] of its
    `dropped_edits` or `facts_dropped_edits` (an invalid edit left out, the page's other edits
    kept: no failure), a `FACTS ERROR <reason>` line for a wiki's `facts_error` (the routing
    call failed) and a `NOT WRITTEN
    <path>: not spine's` line per path of its `foreign` (a wiki's file a human adopted or whose
    front matter cannot be read: no failure) and, for a wiki that accepts no chats and left
    some out (`chats_not_accepted` above 0), one `NOTE: <wiki.chats_not_accepted>` line, then the
    other values
    as `finish: key=value …`. Of what the wiki's publish added,
    `updated` is left out; after a fallback (the push to the protected `branch`, the sink's
    effective one, refused) a NOTE line names the pull request, opened or updated, and a
    `publish_error` is a `PUBLISH FAILED: <error>` line instead. True if a page (of a wiki or
    a facts wiki) failed, a facts file, the facts' routing or publishing did."""
    rest = dict(details)
    failures = rest.pop("page_failures", None) or []
    facts_files = rest.pop("facts_files", None) or []
    facts_failures = [*(rest.pop("failed_pages", None) or []),
                      *(rest.pop("facts_failed_pages", None) or [])]
    facts_dropped = [*(rest.pop("dropped_edits", None) or []),
                     *(rest.pop("facts_dropped_edits", None) or [])]
    facts_error = rest.pop("facts_error", None)
    foreign = rest.pop("foreign", None) or []
    not_accepted = rest.pop("chats_not_accepted", None)
    error = rest.pop("publish_error", None)
    updated = rest.pop("updated", False)
    url = rest.get("pull_request")
    for entry in failures:
        say(coded(f"  PAGE FAILED {entry}", entry))
    for path, reason in facts_files:
        print(f"  FACTS FILE {path}: {reason}")
    for page, reason in facts_failures:
        print(f"  FACTS FAILED {page}: {reason}")
    for page, reason in facts_dropped:
        print(f"  FACTS DROPPED {page}: {reason}")
    if facts_error is not None:
        print(f"  FACTS ERROR {facts_error}")
    for path in foreign:
        print(f"  NOT WRITTEN {path}: not spine's")
    if not_accepted:
        refused = Message("wiki.chats_not_accepted", {"chats": not_accepted})
        say(coded(f"  NOTE: {refused.text}", refused))
    print("  finish: " + " ".join(f"{k}={v}" for k, v in rest.items()))
    if rest.get("fallback") and url:
        print(f"  NOTE: push to {branch} refused (protected branch); "
              f"{'updated' if updated else 'opened'} pull request {url}")
    if error is not None:
        print(f"  PUBLISH FAILED: {error}")
    return (bool(failures) or bool(facts_files) or bool(facts_failures)
            or facts_error is not None or error is not None)


def _cmd_wiki(args) -> int:
    """`spine wiki regen` rebuilds the pages of the topics named (--all: every generated page)
    from all their chats; `spine wiki relabel` gives every chat file the labels of its current
    enrichment; `spine wiki rewrite` writes every chat file of the home wiki anew from its
    current enrichment (WikiSink.rewrite; --since: only chats enriched at or after that time).
    All then finish the wiki run as sync does (the pages, the derived files, one commit; another
    wiki first makes its copies equal to the home wiki's files). regen and relabel take --sink,
    else the wiki whose pages this instance builds (wiring.page_wiki: none or several is rc 2),
    and need a wiki whose pages this instance builds (its _meta/wiki.toml); rewrite is always
    the home wiki (wiring.wiki_sink), pages or not.
    The wiki is resolved and checked like a sync's (another wiki with the home wiki's repo, its
    _meta/wiki.toml: without it the wiki does not run), and
    needs [enrich] (its LLM writes the pages); every check comes before the first LLM call or
    write, a --since without a time zone or unreadable (rc 2) first of all. With a
    forge, the forge's branch is pulled first (a failure is `sink '<name>': <reason>`, rc 2)
    and the run published as sync's is. rewrite prints `--- rewrite ---`, a line per chat file
    (`[i/n] <chat_id> -> rewritten|unchanged|skipped|not spine's|FAILED: <reason>`; a file a
    human adopted is never written and counts as skipped) and then
    `rewrite: rewritten=… unchanged=… skipped=… failed=…`; a chat that failed is rc 2. A broken
    wiki (its repo, an invalid topics.toml, a file that cannot be read) is `FINISH FAILED`,
    rc 2; so is a page that failed and a publish that failed. Recorded as the run's "wiki": the
    action, the sink (rewrite: and the --since given, or None) and finish's dict (or
    `finish_error`)."""
    action = args.wiki_cmd
    if action == "regen" and bool(args.topics) == args.all:
        return _error(args, "wiki regen: name topics or pass --all")
    since = None
    if action == "rewrite" and args.since is not None:
        since, error = _aware_time(args.since)
        if error is not None:
            return _error(args, f"wiki rewrite: --since {error}")
    cfg = args._config
    if action == "rewrite":                       # always the home wiki: rewrite has no --sink
        sink_cfg = wiring.wiki_sink(cfg, None)
    else:
        sink_cfg = wiring.page_wiki(cfg, args.sink)
    if cfg.enrich is None and action == "rewrite":
        return _error(args, "wiki rewrite: needs [enrich] in spine.toml (the chat files are "
                            "written from the enrichment)")
    if cfg.enrich is None:
        return _error(args, "wiki: needs [enrich] in spine.toml (the pages are written by the "
                            "LLM)")
    db = _resolve_db(args)
    with closing(EnrichStore(db)) as enrich_store:
        resolved, sink = wiring.prepared_sink_for(cfg, sink_cfg, enrich_store=enrich_store)
        if action != "rewrite" and sink.pages is None:
            # A wiki named by --sink: WikiSink's own refusal, before anything is pulled or
            # written.
            return _error(args, f"wiki {action}: {NO_PAGES}")
        wiring.pull(sink_cfg.name, sink)
        record = {"action": action, "sink": sink_cfg.name}
        try:
            if action == "regen":
                details = sink.regenerate(None if args.all else list(args.topics))
            elif action == "relabel":
                details = sink.relabel()
            else:
                record["since"] = args.since
                print("--- rewrite ---")
                with closing(EventLog(db)) as log:
                    details = sink.rewrite(
                        # A chat on the delete list is never written, as sync never delivers it.
                        lambda chat_id: ([] if log.is_deleted(chat_id)
                                         else log.events_for_document(chat_id)),
                        since=since, progress=_rewrite_progress)
        except (WikiRepoError, TopicsFileError, OSError, UnicodeDecodeError) as exc:
            # Before ValueError: TopicsFileError and UnicodeDecodeError are ValueErrors.
            record["finish_error"] = os_reason(exc)
            args._run_details["wiki"] = record
            print(f"  FINISH FAILED: {record['finish_error']}")
            return 2
        except ValueError as exc:
            # A topic without a page or with an own one.
            return _error(args, f"wiki {action}: {exc}")
    record["finish"] = dict(details)
    args._run_details["wiki"] = record
    shown = dict(details)
    if action == "relabel":
        print("relabel: " + " ".join(f"{label}={shown.pop(key)}" for label, key in (
            ("relabeled", "relabeled"), ("unchanged", "relabel_unchanged"),
            ("skipped", "relabel_skipped"))))
    failed = False
    if action == "rewrite":
        failures = shown.pop("rewrite_failures")
        print(f"rewrite: rewritten={shown['chats_rewritten']} "
              f"unchanged={shown['chats_unchanged']} skipped={shown.pop('rewrite_skipped')} "
              f"failed={len(failures)}")
        failed = bool(failures)
    return 2 if _print_finish(shown, resolved.config.branch) or failed else 0


def _aware_time(text: str) -> tuple[datetime | None, str | None]:
    """The time `text` (ISO 8601 with a time zone) as (time, None), or (None, why not): a time
    without a time zone is refused, never compared as a naive one."""
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        when = None
    if when is None or when.tzinfo is None:
        return None, f"needs a time with a time zone (e.g. 2026-11-24T10:00:00+00:00): {text!r}"
    return when, None


def _rewrite_progress(i: int, n: int, chat_id: str, status: str) -> None:
    """One line per chat file of `spine wiki rewrite`: `[i/n] <chat_id> -> <status>`, a failure
    as `FAILED: <reason>`."""
    if status.startswith("failed: "):
        status = "FAILED: " + status.removeprefix("failed: ")
    print(f"[{i}/{n}] {chat_id} -> {status}")


def _cmd_wiki_init(args) -> int:
    """`spine wiki init` clones the forge repository of a wiki (--sink, else the home wiki) or of
    a facts sink's facts wiki (--sink, wiring.init_sink) into its repo, on its branch
    (spine.wiki.init.init_wiki); a repo that is a clone of it already is left as it is. A wiki
    without a forge gets a fresh git repository in its repo (init_local_wiki); a git
    repository there already is left as it is. Needs no [enrich], and does not check the repo
    as sync does (that refuses a missing one). Then the wiki, a facts sink's facts wiki too,
    gets its settings (_init_settings). rc 2:
    a token that cannot be read, a clone that fails (one the forge refuses names the token's
    source, wiring.token_source), a repo that is no clone of it (without a forge: no git
    repository), each `sink '<name>': <reason>` (a failing file operation `sink '<name>': wiki
    repo <repo>: <the OS's message>`). Recorded as the run's "wiki": the action, the sink and
    the result ("cloned", "created" or "present") and `settings` ("written" or "present")."""
    sink_cfg = wiring.init_sink(args._config, args.sink)
    name = sink_cfg.name
    try:
        if sink_cfg.forge is None:
            result = init_local_wiki(Path(sink_cfg.repo))
        else:
            try:
                forge, token = wiring.wiki_forge(sink_cfg)
            except ValueError as exc:
                return _error(args, f"sink {name!r}: {exc}")
            result = init_wiki(Path(sink_cfg.repo), sink_cfg.clone_url, forge, sink_cfg.branch,
                               token, token_source=wiring.token_source(sink_cfg))
    except WikiRepoError as exc:
        return _error(args, f"sink {name!r}: {exc}")
    except OSError as exc:
        # Making the folders or renaming the clone: the OS's message, with the repo.
        return _error(args, f"sink {name!r}: wiki repo {sink_cfg.repo}: {os_reason(exc)}")
    record = {"action": "init", "sink": name, "result": result}
    args._run_details["wiki"] = record
    if result == "cloned":
        print(f"wiki init: cloned {sink_cfg.web_url} into {sink_cfg.repo}")
    elif result == "created":
        print(f"wiki init: created a git repository in {sink_cfg.repo}")
    else:
        print(f"wiki init: {sink_cfg.repo} is already set up")
    return _init_settings(args, sink_cfg, pull=result == "present", record=record)


def _init_settings(args, sink_cfg: SinkConfig, *, pull: bool, record: dict) -> int:
    """The settings of the wiki `sink_cfg` (a wiki, or a facts sink's facts wiki) that `spine
    wiki init` has set up, built by wiring.settings_sink_for: a repo that was there already
    (`pull`) first brings the forge's branch in (wiring.pull; a facts wiki fast-forward), so a
    settings file there is found. A _meta/wiki.toml that is there stays as it is and counts (one
    that cannot be read or used is wiring.present_settings' SinkSetupError, rc 2); a wiki's
    working copy with a file of the old format (old_format_file: a wiki from before the page
    model) is refused, rc 2, coded `wiki.old_format`, nothing written (a facts wiki holds
    people's pages, never Spine's old format); else it is written with spine.toml's author as
    the maintainer, accepts = ["chats"] (a facts wiki: ["facts"]), pages as --pages gives it
    (yes unless no) and agents = false. Either way it is committed and published
    (_commit_settings), so a file an earlier call wrote but could not commit gets its commit
    now. `record` gets `settings`: "present" or "written"."""
    name = sink_cfg.name
    facts = sink_cfg.provider == "facts"
    resolved, sink = wiring.settings_sink_for(args._config, sink_cfg)
    if pull:
        wiring.pull(name, sink)
    repo = Path(sink_cfg.repo)
    settings = wiring.present_settings(sink_cfg)
    if settings is not None:
        record["settings"] = "present"
        print(f"wiki init: {SETTINGS_FILE} is there (maintainer {settings.maintainer!r}, "
              f"pages {'yes' if settings.pages else 'no'})")
        return _commit_settings(args, resolved, sink)
    old = None if facts else old_format_file(repo)
    if old is not None:
        refused = Message("wiki.old_format", {"path": repo, "file": old})
        return _error(args, coded(f"sink {name!r}: {refused.text}", refused))
    settings = WikiSettings(args._config.author, ("facts",) if facts else ("chats",),
                            pages=args.pages == "yes")
    try:
        write_settings(repo, settings)
    except OSError as exc:
        return _error(args, f"sink {name!r}: {SETTINGS_FILE}: {os_reason(exc)}")
    record["settings"] = "written"
    print(f"wiki init: wrote {SETTINGS_FILE} (maintainer {settings.maintainer!r}, "
          f"pages {args.pages})")
    return _commit_settings(args, resolved, sink)


def _commit_settings(args, resolved, sink) -> int:
    """Commit the wiki's _meta/wiki.toml alone (`spine: wiki settings`, the author spine.toml's)
    when it differs from HEAD (changed or untracked: also a file an earlier call wrote but could
    not commit; a sync never commits it), and publish as every change of the wiki is (the
    sink's `publisher`: pushed, or a pull request, which is named; nothing without a publisher
    or when there is nothing to publish); rc 2 when the commit fails (`sink '<name>': <why>`)
    or publishing does. A wiki keeps its commit (`sink '<name>': _meta/wiki.toml committed, but
    publish failed: <why>`: the next run publishes it). A facts sink's clone must never be
    ahead of origin (its sync only fast-forwards), so it is put back to origin/<branch>
    (decide.reset_clone: the commit and the file as written are gone) and nothing is published
    (`sink '<name>': _meta/wiki.toml not published: <why>; the clone is back at
    origin/<branch>; run the command again once pushing works`)."""
    name = resolved.config.name
    try:
        commit_file(sink.repo, SETTINGS_FILE, SETTINGS_SUBJECT, author=resolved.commit_author)
    except WikiRepoError as exc:
        return _error(args, f"sink {name!r}: {exc}")
    publisher = sink.publisher             # a WikiSink's or a FactsSink's (settings_sink_for)
    try:
        published = ({} if publisher is None
                     else publisher.publish(SETTINGS_SUBJECT, SETTINGS_SUBJECT))
    except WikiRepoError as exc:
        if resolved.config.provider != "facts":
            return _error(args, f"sink {name!r}: {SETTINGS_FILE} committed, but publish "
                                f"failed: {exc}")
        branch = resolved.config.branch
        failure = f"sink {name!r}: {SETTINGS_FILE} not published: {exc}"
        try:
            decide.reset_clone(Path(sink.repo), branch, failure)
        except decide.FactsError as reset_failed:
            return _error(args, str(reset_failed))
        return _error(args, f"{failure}; the clone is back at origin/{branch}; run the command "
                            f"again once pushing works")
    if published.get("pull_request"):
        print(f"  pull request {published['pull_request']}")
    elif published.get("pushed"):
        print(f"  pushed to {published['pushed']}")
    return 0


def _cmd_wiki_settings(args) -> int:
    """`spine wiki settings` shows or changes the settings of a wiki (--sink, else the home
    wiki; a facts sink's facts wiki by its --sink: wiring.init_sink), its _meta/wiki.toml. The
    wiki is built by wiring.settings_sink_for (a wiki as `spine delete` builds it, its repo and
    forge checked; a facts sink with its repo checked and its publisher). Without an option it
    prints the settings as the working copy holds them, one `key = value` line each. With
    options (--maintainer, --accepts, --pages, --agents) the forge's branch is pulled first, and
    only the maintainer (spine.toml's author) may change them (`wiki.not_maintainer`); the new
    settings are checked as a settings file is (WikiSettings), written, committed and published
    (_commit_settings), and printed after `wiki settings: _meta/wiki.toml written|unchanged`; an
    unchanged file is committed and published all the same where git does not hold it yet. rc 2
    without a settings file (`wiki.settings_missing`), with one that cannot be read or used, for
    a value it refuses, or when the commit or publishing fails. Recorded as the run's "wiki":
    the action, the sink and the result ("shown", "written" or "unchanged")."""
    cfg = args._config
    sink_cfg = wiring.init_sink(cfg, args.sink)
    changes = {key: value for key, value in (
        ("maintainer", args.maintainer),
        ("accepts", None if args.accepts is None
         else tuple(part.strip() for part in args.accepts.split(",") if part.strip())),
        ("pages", None if args.pages is None else args.pages == "yes"),
        ("agents", None if args.agents is None else args.agents == "yes")) if value is not None}
    resolved, sink = wiring.settings_sink_for(cfg, sink_cfg)
    record = {"action": "settings", "sink": sink_cfg.name}
    args._run_details["wiki"] = record
    if changes:
        wiring.pull(sink_cfg.name, sink)
    settings = wiring.wiki_settings(sink_cfg)
    if not changes:
        record["result"] = "shown"
        _print_settings(settings)
        return 0
    if cfg.author != settings.maintainer:
        refused = Message("wiki.not_maintainer", {"maintainer": settings.maintainer,
                                                  "author": cfg.author})
        return _error(args, coded(f"wiki settings: {refused.text}", refused))
    try:
        new = replace(settings, **changes)
    except WikiSettingsError as exc:
        return _error(args, f"wiki settings: {exc}")
    try:
        written = write_settings(Path(sink_cfg.repo), new)
    except OSError as exc:
        return _error(args, f"sink {sink_cfg.name!r}: {SETTINGS_FILE}: {os_reason(exc)}")
    record["result"] = "written" if written else "unchanged"
    print(f"wiki settings: {SETTINGS_FILE} {record['result']}")
    _print_settings(new)
    return _commit_settings(args, resolved, sink)


def _print_settings(settings: WikiSettings) -> None:
    """The settings as the file holds them, `key = value` per line (no comment)."""
    for line in dump_settings(settings).splitlines():
        if not line.startswith("#"):
            print(line)


def _cmd_wiki_edit(args) -> int:
    """`spine wiki edit <document_id> --file PATH|-` replaces the body of the chat's file in the
    home wiki's working copy (chatfile.replace_body: the front matter stays byte for byte),
    written atomically, and commits that file alone (`spine: edit <its path in the repo>`;
    whatever else is staged or changed stays out), so a run that rewrites the file for a grown
    chat never overwrites an edit git does not hold. The commit is made whenever the file is
    saved, also when its body was that already (`unchanged`): a file that differs from HEAD (an
    earlier commit failed) is committed then, a clean one is not, so saving ten times makes at
    most one commit. `-` reads the body from stdin. Only the home wiki, never another (they copy
    it); no pull, no push (the next run publishes the commit), no [enrich]. rc 2, nothing
    written, on: no home wiki, a repo that is not the top of a git work tree of its own
    (check_repo: else the commit would land in the repo around it; a missing one is coded
    `wiki.no_working_copy`) or has a wiki folder or file in another letter case (check_case,
    `wiki.case`: git would commit nothing of it), a chat that is unknown or deleted
    (approval_view.chat_error), no readable file of the chat's current state
    (chatfile.home_chat_file's reason), a --fingerprint other than the file's
    `content_fingerprint` (a run wrote it anew for a grown chat while the old text was being
    edited), a body file that cannot be read or is no UTF-8 (read as bytes, stdin too, whatever
    the locale; a BOM is dropped), an empty body, a write that fails. rc 2 too when the file is
    saved but its commit fails (no committer identity, a hook): `wiki.edit.not_committed`, the
    edit left in the working copy for the next run's commit. The commit's author is spine.toml's
    author and author_email (git.author_of; else git's identity). Prints `wiki edit: <file> written`
    (or `unchanged`, the file then not written) and records the run's "wiki": the action, the
    sink, the chat and the result."""
    home = home_wiki(args._config) if args._config is not None else None
    if home is None:
        no_home = Message("wiki.edit.no_home", {})
        return _error(args, coded(f"wiki: {no_home.text}", no_home))
    repo = Path(home.repo)
    try:
        check_repo(repo)
        check_case(repo)
    except WikiRepoError as exc:          # MissingWorkingCopy and WrongCase hold their codes
        return _error(args, coded(f"wiki edit: {exc}", exc))
    doc = args.document_id
    with closing(EventLog(_resolve_db(args))) as log:
        error = approval_view.chat_error(log, doc)
        if error is not None:
            return _error(args, coded(f"wiki edit: {error}", error))
        events = log.events_for_document(doc)
    text, reason = chatfile.home_chat_file(repo, doc, events)
    if reason is not None:
        return _error(args, coded(f"wiki edit: {doc}: {reason}", reason))
    if (args.fingerprint is not None
            and args.fingerprint != chatfile.read_front_matter(text)["content_fingerprint"]):
        changed = Message("wiki.edit.changed", {})
        return _error(args, coded(f"wiki edit: {doc}: {changed.text}", changed))
    try:     # UTF-8 whatever the locale; a BOM (Windows Notepad writes one) is no part of it
        body = (sys.stdin.buffer.read().decode("utf-8-sig") if args.file == "-"
                else Path(args.file).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        unreadable = Message("wiki.edit.unreadable", {"file": args.file, "why": os_reason(exc)})
        return _error(args, coded(f"wiki edit: {unreadable.text}", unreadable))
    try:
        new = chatfile.replace_body(text, body)
    except ValueError as exc:            # EmptyBody holds its code; a FrontMatterError none
        return _error(args, coded(f"wiki edit: {doc}: {exc}", exc))
    # home_chat_file found the file; find_chat_file names it.
    name, _ = chatfile.find_chat_file(repo, doc, min(event.ts for event in events))
    file = repo / name
    try:
        written = write_file(file, new, repo=repo)
    except OSError as exc:
        not_written = Message("wiki.edit.not_written", {"file": file, "why": os_reason(exc)})
        return _error(args, coded(f"wiki edit: {not_written.text}", not_written))
    result = "written" if written else "unchanged"
    args._run_details["wiki"] = {"action": "edit", "sink": home.name, "document_id": doc,
                                 "result": result}
    try:
        commit_file(repo, name, EDIT_SUBJECT.format(name=name),
                    author=author_of(args._config.author, args._config.author_email))
    except WikiRepoError as exc:
        not_committed = Message("wiki.edit.not_committed", {"file": file, "why": str(exc)})
        return _error(args, coded(f"wiki edit: {not_committed.text}", not_committed))
    print(f"wiki edit: {file} {result}")
    return 0


def _cmd_delete(args) -> int:
    """Delete whole chats from the SSOT and from every targeted sink that can delete. Without --yes
    only a preview is printed (rc 2). Every chat id is checked before anything is touched (an
    unknown one: rc 2). A wiki is checked as far as deleting needs (wiring._prepare_wiki_forge: the
    repo, the token, the forge); with --yes, every sink that can delete (a `delete` hook) and has a
    `pull` hook (a wiki) is pulled once before anything is deleted (a facts sink is not: delete
    writes nothing into the facts wiki, its inbox goes with the chat); either failing stops the
    command before it touches the SSOT or any sink. Then each chat is deleted (delete_document); one
    whose sink fails does not stop the others. A chat leaves the SSOT only once every configured
    sink that can delete has deleted it in this run: after a failed sink or a --sink run it stays on
    the delete list with its events, the run ends with rc 2 and the line `re-run to finish: <ids>`,
    and a re-run finishes it. Without sinks, --ssot-only deletes from the SSOT alone; it is refused
    with sinks. The run's "delete" details hold one entry per chat: its id, `purged`, the status per
    sink and the `pending` deleting sinks (failed or not touched). A pull request that published a
    deletion is named on the wiki's status line."""
    cfg = getattr(args, "_config", None)
    has_sinks = cfg is not None and bool(cfg.sinks)
    if args.ssot_only and has_sinks:
        refused = Message("delete.ssot_only_with_sinks", {})
        return _error(args, coded(f"delete: {refused.text}", refused))
    if not has_sinks and not args.ssot_only:
        refused = Message("delete.no_sinks", {})
        return _error(args, coded(f"delete: {refused.text}", refused))
    sink_cfgs: list[SinkConfig] = []
    if has_sinks or args.sink:
        sink_cfgs = wiring.select_named_sinks(cfg, args.sink, "delete")
    sinks: list[tuple[str, object]] = []
    unreachable: dict[str, str] = {}             # the preview names them, a deletion refuses
    for sink_cfg in sink_cfgs:
        try:
            _, sink = wiring.sink_for(cfg, sink_cfg)
        except wiring.SinkSetupError as exc:
            if args.yes:
                return _error(args, exc.text)    # nothing is touched until every sink resolves
            unreachable[sink_cfg.name] = exc.text.removeprefix(f"sink {sink_cfg.name!r}: ")
        else:
            sinks.append((sink_cfg.name, sink))

    document_ids = tuple(dict.fromkeys(args.document_ids))      # once each
    untouched = (wiring.untouched_deleting_sinks(cfg, {c.name for c in sink_cfgs})
                 if has_sinks else [])
    db = _resolve_db(args)
    with ExitStack() as stack:
        log = stack.enter_context(closing(EventLog(db)))
        enrichments = stack.enter_context(closing(EnrichStore(db)))
        approvals = stack.enter_context(closing(ApprovalStore(db)))
        facts = stack.enter_context(closing(FactStore(db)))
        try:
            # delete_document's own first checks, for every chat before the first is touched
            # and before a pull reaches out to a forge.
            refuse_v1_database(log)
            branch_ids = {d: branch_ids_to_delete(d, log) for d in document_ids}
            if not args.yes:
                args._run_details["delete"] = {"document_ids": list(document_ids),
                                               "preview": True}
                return _preview_delete(log, branch_ids, sink_cfgs, dict(sinks), unreachable,
                                       untouched)
            for name, sink in sinks:
                if getattr(sink, "delete", None) is not None:      # delete writes only there
                    wiring.pull(name, sink)
            deleted_at = datetime.now(UTC).isoformat()
            chats = []
            for document_id in document_ids:
                report = delete_document(document_id, log=log, sinks=sinks, deleted_at=deleted_at,
                                         enrichments=enrichments, approvals=approvals,
                                         facts=facts, every_sink=not untouched)
                chats.append(_deleted_chat(report, sinks, untouched))
        except (LookupError, RuntimeError) as exc:   # UnknownDocument, V1Database: coded
            return _error(args, coded(f"delete: {exc}", exc))
    args._run_details["delete"] = {"chats": chats}
    if untouched:
        print(f"not touched: {', '.join(untouched)} — re-run without --sink to delete there too")
    unfinished = [chat["document_id"] for chat in chats if not chat["purged"]]
    if unfinished:
        print(f"re-run to finish: {' '.join(unfinished)}")
        return 2
    return 0


def _deleted_chat(report: DeleteReport, sinks: list[tuple[str, object]],
                  untouched: list[str]) -> dict:
    """Print what delete_document did with one chat and return its entry of the run's details:
    the sinks that failed and the deleting sinks this run did not touch are `pending`."""
    kept = "" if report.purged else " (kept on the delete list until every sink has deleted)"
    print(f"{report.document_id}: events_purged={report.n_events_purged} "
          f"branches={len(report.branch_ids)}{kept}")
    pull_requests = {name: getattr(sink, "last_publish", {}).get("pull_request")
                     for name, sink in sinks}
    for name, status in report.sinks.items():
        url = pull_requests.get(name) if status.startswith("deleted") else None
        print(f"  {name}: {status}" + (f" (pull request: {url})" if url else ""))
    return {"document_id": report.document_id, "purged": report.purged,
            "sinks": dict(report.sinks), "pending": report.failed + list(untouched)}


def _preview_delete(log: EventLog, branch_ids: dict[str, tuple[str, ...]],
                    sink_cfgs: list[SinkConfig], sinks: dict[str, object],
                    unreachable: dict[str, str], untouched: list[str]) -> int:
    """The preview of `spine delete` without --yes: per chat its id, title, whether it is on the
    delete list already, its events and branches; then once the sinks, each as it would delete
    (`<name>`, `<name> (cannot delete)`, `<name> (cannot be reached: <reason>)`), and the
    deleting sinks a --sink run leaves out (`untouched`). The last line asks for --yes. rc 2."""
    for document_id, ids in branch_ids.items():
        events = log.events_for_document(document_id)
        print(f"document: {document_id}")
        if events:
            print(f"title: {document_title(events[0].meta, events[0].content)}")
        if log.is_deleted(document_id):
            print("already deleted, will retry sink deletions")
        print(f"events: {len(events)}")
        print(f"branches: {len(ids)}")

    def state(name: str) -> str:
        if name in unreachable:
            return f"{name} (cannot be reached: {unreachable[name]})"
        return name if hasattr(sinks[name], "delete") else f"{name} (cannot delete)"

    print("sinks: " + (", ".join(state(c.name) for c in sink_cfgs) or "none (--ssot-only)"))
    if untouched:
        print(f"not touched: {', '.join(untouched)} — the chats stay on the delete list until "
              f"deleted there too")
    emit(DELETE_ASK)
    return 2


def _with_manual_sink(args, cmd: str, action) -> int:
    """The frame of approve/reject: the one --sink NAME, which must have approval = "manual",
    built into a SinkRunner over the stores of the SSOT file. The warnings of the tag list
    (_tag_warnings; only for a sink with a tags filter) are printed as a WARNING first and
    make the rc at least 2. Returns action(args, runner, log, name)'s rc; the stores are closed
    on every path."""
    cfg = getattr(args, "_config", None)
    sinks = wiring.select_sinks(cfg, args.sink, cmd)
    [sink_cfg] = sinks                          # --sink is required: exactly the one named
    try:
        approval_view.manual_sink(cfg, sink_cfg.name)
    except ApprovalError as exc:
        return _error(args, f"{cmd}: {exc}")
    db = _resolve_db(args)
    with ExitStack() as stack:
        log = stack.enter_context(closing(EventLog(db)))
        cursor = stack.enter_context(closing(CursorStore(db)))
        enrich_store = stack.enter_context(closing(EnrichStore(db)))
        approval_store = stack.enter_context(closing(ApprovalStore(db)))
        effective = tag_list(cfg)
        warned = _warn(args, _tag_warnings(sink_cfg, effective))
        _, runner = wiring.runner_for(cfg, sink_cfg, log=log, cursor=cursor,
                                      enrich_store=enrich_store, approval_store=approval_store,
                                      tag_error=effective.error)
        return max(warned, action(args, runner, log, sink_cfg.name))


def _tag_warnings(sink_cfg: SinkConfig, effective: EffectiveTags) -> list[str]:
    """What an approval command warns about the effective tag list (`effective`,
    tag_list) for the sink `sink_cfg`, as a list for _warn: the wikis left out of the
    list, then the tags its tags filter names that stand in no list (stale_tags_warning).
    The list matters to a sink only through its tags filter, as in sync: none without one."""
    if not sink_cfg.tags:
        return []
    warnings = [coded_text(warning) for warning in effective.warnings]
    stale = stale_tags(sink_cfg.tags, effective.tags)
    if stale:
        warnings.append(stale_tags_warning(sink_cfg.name, stale))
    return warnings


def _chat_error(cmd: str, document_id: str, log: EventLog) -> str | None:
    """Why `cmd` cannot take this chat (approval_view.chat_error, after `<cmd>: `), or None."""
    error = approval_view.chat_error(log, document_id)
    return None if error is None else f"{cmd}: {error}"


def _chat_title(log: EventLog, document_id: str) -> str:
    first = log.events_for_document(document_id)[0]
    return document_title(first.meta, first.content)


def _cmd_approvals(args) -> int:
    """The list of approval_view.list_chats, one line per chat and `<n> open for <name>`; with
    --show the texts of approval_view.preview, a blank line between them. Both build the sink
    as sync does, so a sink sync could not run is refused with its error, as by approve and
    reject. The SSOT is opened as the approval commands open it (created when missing). For a
    sink with a tags filter, a wiki left out of the effective tag list and a filter naming
    tags in no list (_tag_warnings) are printed as a WARNING first and make the rc 2. An
    error of the sink is printed as it is, any other after `approvals: `."""
    misused = [flag for flag, given in (("--all", args.all), ("--match", args.match is not None),
                                        ("--source", args.source is not None)) if given]
    if args.show is not None and misused:
        return _error(args, f"approvals: {' and '.join(misused)} cannot be combined with --show")
    cfg = getattr(args, "_config", None)
    sinks = wiring.select_sinks(cfg, args.sink, "approvals")
    [sink_cfg] = sinks                          # --sink is required: exactly the one named
    warned = _warn(args, _tag_warnings(sink_cfg, tag_list(cfg)))
    try:
        if args.show is not None:
            print("\n".join(approval_view.preview(cfg, args.sink, _resolve_db(args), args.show)),
                  end="")
            return warned
        chats = approval_view.list_chats(cfg, args.sink, _resolve_db(args), match=args.match,
                                         source=args.source, include_decided=args.all)
    except SinkError as exc:                     # its one argument: wiring's (Coded)Text
        return _error(args, coded(str(exc), exc.args[0]))
    except ApprovalError as exc:
        return _error(args, f"approvals: {exc}")
    for chat in chats:
        summary = "" if chat.summary_title is None else f"  ({chat.summary_title})"
        print(f"{chat.document_id}  {chat.source}  {chat.last_ts}  {chat.n_events}  "
              f"{chat.status}  {chat.title}{summary}")
    print(f"{sum(chat.is_open for chat in chats)} open for {args.sink}")
    return warned


def _cmd_approve(args) -> int:
    return _with_manual_sink(args, "approve", _approve)


def _approve(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """Validate every id first, so one bad id writes nothing; then approve each chat as it is
    now and put it on the sink's retry list, so the next sync delivers it. A chat that waits
    ("deferred") is marked with what it waits for (the verdict's `waiting`): `(not summarized
    yet)`, delivered by the first sync after the enrichment is current — unless its tags then
    miss the sink's tags filter — or, for a sink with a `home` (another wiki, a
    summary sink), `(not in the home wiki yet)`, delivered by the first sync after the home wiki
    has its file for the chat as it is now. No network. The run's "approve" names the sink and
    the chats."""
    ids = list(dict.fromkeys(args.document_ids))
    errors = []
    verdicts = {}
    for document_id in ids:
        error = _chat_error("approve", document_id, log)
        if error is None:
            verdicts[document_id] = runner.gate.verdict(document_id)
            if verdicts[document_id].kind == "excluded":
                error = (f"approve: {document_id} is excluded by the tags filter of sink "
                         f"{name!r} and would never be delivered")
        if error is not None:
            errors.append(error)
    if errors:
        return _error(args, "\n".join(errors))
    now = datetime.now(UTC).isoformat()
    args._run_details["approve"] = {"sink": name, "document_ids": ids}
    n_next = 0
    for document_id in ids:
        runner.gate.approvals.decide(document_id, "approved", now)
        runner.enqueue(document_id)
        verdict = verdicts[document_id]
        waits = verdict.kind == "deferred"
        n_next += not waits
        note = ""
        if waits:
            note = ("  (not in the home wiki yet)" if HomeWikiCurrent.name in verdict.waiting
                    else "  (not summarized yet)")
        print(f"approved {document_id}  {_chat_title(log, document_id)}{note}")
    print(f"next sync delivers {n_next} chat(s) to {name}")
    return 0


def _cmd_reject(args) -> int:
    return _with_manual_sink(args, "reject", _reject)


def _reject(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """Reject each chat, then remove it from this sink only (the SSOT and the other sinks keep
    it). The removal runs on every reject, also for a chat never delivered (an id the bank does
    not have counts as done), so a re-run retries a failed removal without keeping track of it.
    A sink with a `pull` hook (a wiki) is pulled first, like for `spine delete`; a failed pull
    decides nothing. The run's "reject" names the sink, the chats and the `failed` ones (a
    report only: nothing reads it to retry)."""
    ids = list(dict.fromkeys(args.document_ids))
    errors = [e for e in (_chat_error("reject", d, log) for d in ids) if e is not None]
    if errors:
        return _error(args, "\n".join(errors))
    wiring.pull(name, runner.sink)
    now = datetime.now(UTC).isoformat()
    delete = getattr(runner.sink, "delete", None)
    failed: list[str] = []
    args._run_details["reject"] = {"sink": name, "document_ids": ids, "failed": failed}
    for document_id in ids:
        # The decision comes first, so a removal that fails can never be followed by a delivery.
        runner.gate.approvals.decide(document_id, "rejected", now)
        if delete is None:
            print(f"rejected {document_id}: {name} cannot delete; a delivered copy stays")
            continue
        try:
            delete(list(branch_ids_to_delete(document_id, log)))
        except PublishError as exc:
            failed.append(document_id)         # the file is gone here; the forge still has it
            print(f"rejected {document_id}: removed, but {exc}")
        except Exception as exc:
            failed.append(document_id)
            print(f"rejected {document_id}: removal failed: {exc_text(exc)}")
        else:
            status = deleted_status(runner.sink)
            print(f"rejected {document_id}: removed from {name}"
                  + status.removeprefix("deleted"))
    if failed:
        print("re-run reject to retry the removal (the chat stays rejected)")
        return 2
    return 0


def _facts_sink(args) -> SinkConfig:
    """The wiki sink named by --sink whose facts this instance decides (decides_facts_in: facts
    in its accepts, its maintainer spine.toml's author); SinkSetupError (`facts: …`) when it is
    unknown or no such wiki (a former maintainer's proposals stay in its SSOT, unseen)."""
    cfg = args._config
    [sink_cfg] = wiring.select_sinks(cfg, args.sink, "facts")
    if sink_cfg.provider != "wiki" or not decides_facts_in(Path(sink_cfg.repo), cfg.author):
        raise wiring.SinkSetupError(
            f"facts: {sink_cfg.name} is no wiki whose facts this instance decides (facts in "
            f"accepts, maintainer = {cfg.author})")
    return sink_cfg


def _cmd_facts_list(args) -> int:
    """`spine facts list`: one line per open proposal of the wiki, as FactStore.open
    orders them: `<id>  <page>  <topic key> = <value>[ +N]  <day of the newest chat>`."""
    sink_cfg = _facts_sink(args)
    with closing(FactStore(_resolve_db(args), readonly=True)) as store:
        proposals = store.open(sink_cfg.name)
    for proposal in proposals:
        newest = max((e.fact.chat_date for e in proposal.entries), default="")[:10]
        print(f"{proposal.id}  {proposal.page}  {decide.summary(proposal)}  {newest}")
    return 0


def _cmd_facts_show(args) -> int:
    """`spine facts show ID`: the proposal's page and kind, its facts (`fact <id>: ` and
    decide.fact_line, the id for `reject --fact`), the LLM's reason and the edit as a diff with 5 lines of context against the page in the clone
    as it is (nothing pulled), or `the place changed`. rc 2 for an unknown id or a page that
    cannot be read."""
    sink_cfg = _facts_sink(args)
    with closing(FactStore(_resolve_db(args), readonly=True)) as store:
        try:
            proposal = decide.get(store, sink_cfg, args.id)
            lines = decide.diff(sink_cfg, proposal)
        except decide.FactsError as exc:
            return _error(args, str(exc))
    print(f"proposal {proposal.id}: {proposal.page} ({proposal.kind})")
    for entry in proposal.entries:
        print(f"fact {entry.id}: {decide.fact_line(entry)}")
    print(f"reason: {proposal.reason}")
    if lines is None:
        print("the place changed")
    for sign, line in lines or ():
        print("…" if sign == "@" else sign + line)
    return 0


def _cmd_facts_decide(args) -> int:
    """`spine facts confirm|reject|release ID…`: decide each proposal in turn (decide.confirm,
    decide.reject, decide.release), one line each, `<id>: <outcome>[ (<message>)]` or
    `<id>: <error>`; rc 2 if one failed. `reject ID --fact N [--fact M…]` rejects only those
    facts of the one proposal ID, its other facts go back to be matched again. confirm without
    spine.toml's `author` is refused before anything is pulled. Recorded as the run's "facts":
    the action, the sink, the ids (and `facts`, if given) and those of each outcome and the
    `failed` ones; the errors are the run's `error`."""
    sink_cfg = _facts_sink(args)
    cfg, action = args._config, args.facts_cmd
    facts = getattr(args, "fact", None) or []
    if facts and len(set(args.ids)) != 1:
        return _error(args, "facts: --fact takes one proposal ID")
    if action == "confirm" and cfg.author is None:
        return _error(args, "facts: confirm needs `author` in spine.toml (the author of the "
                            "commit)")
    author = author_of(cfg.author, cfg.author_email)
    ids = list(dict.fromkeys(args.ids))
    record = {"action": action, "sink": sink_cfg.name, "ids": ids, "confirmed": [],
              "rejected": [], "changed": [], "released": [], "failed": []}
    if facts:
        record["facts"] = facts
    args._run_details["facts"] = record
    errors: list[str] = []
    with closing(FactStore(_resolve_db(args))) as store:
        for proposal_id in ids:
            try:
                if action == "confirm":
                    decided = decide.confirm(cfg, sink_cfg, store, proposal_id, author=author)
                elif action == "release":
                    decided = decide.release(cfg, sink_cfg, store, proposal_id)
                else:
                    decided = decide.reject(cfg, sink_cfg, store, proposal_id, facts=facts)
            except (decide.FactsError, wiring.SinkSetupError) as exc:
                # A token that cannot be read (wiring.SinkSetupError) fails this id like any
                # other error; the others still run.
                record["failed"].append(proposal_id)
                text = exc.text if isinstance(exc, wiring.SinkSetupError) else str(exc)
                errors.append(coded(f"{proposal_id}: {text}", text))
                say(errors[-1])
                continue
            record[decided.outcome].append(proposal_id)
            note = f" ({decided.message})" if decided.message else ""
            print(f"{proposal_id}: {decided.outcome}{note}")
    if errors:
        args._run_details["error"] = coded("\n".join(errors), *errors)
        return 2
    return 0


def _cmd_docs(args) -> int:
    """One line per chat, read-only: a missing database is refused."""
    db = _resolve_db(args)
    refused = _refuse_database("docs", db)
    if refused is not None:
        return refused
    with closing(EventLog(db, readonly=True)) as log:
        infos = log.document_overview(match=args.match, source=args.source)
    for i in infos:
        print(f"{i.document_id}  {i.source}  {i.last_ts}  {i.n_events}  {i.title}")
    return 0


def _cmd_run(args) -> int:
    # --limit, --skip and every error of the sink selection before anything is read in or
    # enriched; the sync selects again.
    if args.limit is not None and not args.enrich:
        return _error(args, "run: --limit needs --enrich")
    if args.limit is not None and args.limit <= 0:
        return _error(args, "run: --limit must be a positive integer")
    if args.skip and not args.enrich:
        return _error(args, "run: --skip needs --enrich")
    wiring.select_sinks(getattr(args, "_config", None), args.sink, "run")
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    entries, rc = _source_entries(args)      # run always ingests every [[sources]] entry
    if rc is not None:
        return rc
    rejected, rc = _ingest_entries(args, entries)
    if rc is not None:
        return rc
    # A rejected file stops neither the enrichment nor the sync; the run ends with rc 2.
    enrich_rc = 0
    if enricher is not None:
        print("--- enrich ---")
        # A failed chat does not stop the sync: it waits there, and the run ends with rc 2.
        enrich_rc = _run_enrichment(args, enricher, limit=args.limit, skip=args.skip or ())
    print("--- sync ---")     # visual break between the ingest and sync phases
    # Re-opens the db and selects and resolves its sinks itself; the enrichment printed the
    # tag list's warnings already.
    sync_rc = _cmd_sync(args, tag_warnings_shown=enricher is not None)
    return max(sync_rc, enrich_rc, warned, rejected)


def _enrich_setup(args, cmd: str) -> tuple[Enricher | None, str | None, list[str]]:
    """The Enricher for `[enrich]` and its warnings, or the error message (none of them printed
    yet; `cmd` starts each): no [enrich] (the non-LLM mode), a key that cannot be read, an own
    tag list or a prompt file (configured or shipped) that cannot be read or is invalid, a language
    pack (`[enrich] language`, from Config.languages or shipped) that is none or broken, or a
    home wiki whose tag list or vocabulary cannot be read. The Enricher writes in the pack's
    llm_language. The tags are the effective list (tag_list); the vocabulary comes from the
    working copy of every wiki sink (in the order of spine.toml), each as its last run left
    it, merged; without a wiki there is none. A
    side wiki whose tag list or vocabulary cannot be read is left out of it with a warning
    naming its sink (v2-wiki-team-app-design §5.5.5): a colleague's typo in a shared wiki must not
    stop every instance, and the sync pulls the fix. Sends nothing, so it runs before anything is
    read in or sent to the LLM."""
    cfg = getattr(args, "_config", None)
    enrich = cfg.enrich if cfg is not None else None
    if enrich is None:
        return None, f"{cmd}: no [enrich] in spine.toml (non-LLM mode)", []
    try:
        client = wiring.llm_client(enrich)
    except wiring.SinkSetupError as exc:
        return None, f"{cmd}: {exc.text}", []
    effective = tag_list(cfg)
    if effective.error is not None:
        return None, coded(f"{cmd}: {effective.error.text}", effective.error), []
    try:
        prompt, merge_prompt = wiring.enrich_prompts(enrich)
    except wiring.SinkSetupError as exc:
        return None, f"{cmd}: {exc.text}", []
    try:
        pack = find_pack(enrich.language, cfg.languages)
    except PackError as exc:
        return None, f"{cmd}: {exc}", []
    home = home_wiki(cfg)
    vocabularies = []
    warnings = [coded(f"{cmd}: {warning.text}", warning) for warning in effective.warnings]
    for wiki in (s for s in cfg.sinks.values() if s.provider == "wiki"):
        vocabulary, reason = _wiki_vocabulary(wiki)
        if reason is None:
            vocabularies.append(vocabulary)
        elif wiki is home:
            return None, coded(f"{cmd}: sink {wiki.name!r}: {reason}", reason), []
        else:
            warnings.append(coded(f"{cmd}: sink {wiki.name!r}: {reason}; enriching without its "
                                  f"topics", reason))
    return Enricher(client, effective.tags, language=pack.llm_language,
                    max_input_tokens=enrich.max_input_tokens,
                    chars_per_token=enrich.chars_per_token, prompt=prompt,
                    merge_prompt=merge_prompt,
                    vocabulary=merge_vocabularies(vocabularies)), None, warnings


def _wiki_vocabulary(wiki: SinkConfig) -> tuple[Vocabulary | None, str | None]:
    """The vocabulary of a wiki sink's working copy, or why it cannot be read: a repo that is
    missing or not the top of a work tree, a topics.toml or mapping.toml that is invalid or
    cannot be read. A missing repo says `run spine wiki init` (check_repo; its coded message
    held, spine.messages.coded)."""
    try:
        check_repo(wiki.repo)
        return load_vocabulary(wiki.repo, Rules(**wiki.wiki_rules)), None
    except WikiRepoError as exc:
        return None, coded(str(exc), exc)
    except TopicsFileError as exc:
        return None, f"the wiki's topics are invalid: {exc}"


def _intake_enricher(args) -> tuple[Enricher | None, int, int | None]:
    """--enrich on ingest/import/run, checked before anything is read in: (enricher, warned,
    None), `warned` being _warn's rc once the warnings are printed and recorded (2 when a side
    wiki's vocabulary is left out: the command goes on and ends with rc 2); (None, 0, None)
    without the flag; (None, 0, 2) once the error is printed and recorded."""
    if not args.enrich:
        return None, 0, None
    enricher, error, warnings = _enrich_setup(args, args.cmd)
    if error is not None:
        return None, 0, _error(args, error)
    return enricher, _warn(args, warnings), None


def _enrich_progress(i: int, n: int, document_id: str, status: str, detail: str) -> None:
    if status == "enriched":
        print(f"[{i}/{n}] {document_id} -> enriched {detail}")
    elif status == "failed":
        say(coded(f"[{i}/{n}] {document_id} -> FAILED: {detail}", detail))
    # Called per chat sent to the LLM only: i/n run over those chats, so the app's bar fills.


def _run_enrichment(args, enricher: Enricher, *, force: bool = False,
                    document_ids: tuple[str, ...] = (), since: str | None = None,
                    limit: int | None = None, skip: Sequence[str] = (),
                    fresh: bool = False) -> int:
    """Enrich the chats whose enrichment is missing or stale (`force`: every candidate; the
    candidates as EnrichRunner selects them, without `skip`). Prints a line per chat sent to the
    LLM, the totals and the failed chats, and records the counts as the run's "enrich". rc 2 if
    a chat failed. Each chat sent gets its previous summary (wiring.previous_summary: the home
    wiki's chat file, else the stored summary), unless `fresh`: then none."""
    db = _resolve_db(args)
    home = home_wiki(args._config)
    home_repo = None if home is None else Path(home.repo)
    with closing(EventLog(db)) as log, closing(EnrichStore(db)) as store:
        runner = EnrichRunner(log, store, enricher, force=force, document_ids=document_ids,
                              since=since, limit=limit, skip=skip,
                              progress=_enrich_progress,
                              previous_of=(None if fresh
                                           else wiring.previous_summary(home_repo, store)))
        summary = runner.run(now=datetime.now(UTC).isoformat())
    print(f"total={summary.n_total} enriched={summary.n_enriched} skipped={summary.n_skipped} "
          f"failed={summary.n_failed} left={summary.n_left} split={summary.n_split} "
          f"repaired={summary.n_repaired} input_tokens={summary.input_tokens} "
          f"output_tokens={summary.output_tokens} seconds={summary.seconds:.0f}")
    for document_id, reason in summary.failed:
        say(coded(f"  FAILED {document_id}: {reason}", reason))
    args._run_details["enrich"] = asdict(summary)
    return 2 if summary.n_failed else 0


def _cmd_enrich(args) -> int:
    """Everything is checked before the first LLM call: a problem prints its message(s), rc 2,
    and nothing is enriched; a side wiki whose vocabulary cannot be read only warns, and the
    command ends with rc 2. --all re-enriches every candidate (within the ids and --since);
    --fresh sends no previous summary."""
    enricher, error, warnings = _enrich_setup(args, "enrich")
    if error is not None:
        return _error(args, error)
    warned = _warn(args, warnings)
    since = None
    if args.since is not None:
        try:
            # Normalized, since the runner compares it as text with the ISO timestamps.
            since = date.fromisoformat(args.since).isoformat()
        except ValueError:
            return _error(args, f"enrich: invalid --since {args.since!r} (use YYYY-MM-DD)")
    if args.limit is not None and args.limit <= 0:
        return _error(args, "enrich: --limit must be a positive integer")
    ids = tuple(dict.fromkeys(args.document_ids))   # once each, or --all would send it twice
    with closing(EventLog(_resolve_db(args))) as log:
        errors = [e for e in (_chat_error("enrich", d, log) for d in ids) if e is not None]
    if errors:
        return _error(args, "\n".join(errors))
    print("--- enrich ---")     # as run --enrich prints it: the app's run panel names the section
    return max(warned, _run_enrichment(args, enricher, force=args.all, document_ids=ids,
                                       since=since, limit=args.limit,
                                       skip=args.skip or (), fresh=args.fresh))


def _cmd_stats(args) -> int:
    """The counts of the SSOT and its last run, read-only: a missing database is refused."""
    db = _resolve_db(args)
    refused = _refuse_database("stats", db)
    if refused is not None:
        return refused
    with closing(EventLog(db, readonly=True)) as log:
        st = log.stats()
    with closing(RunLog(db, readonly=True)) as runlog:
        last = runlog.last()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    if last:
        run = last[0]
        # A delete preview ends with rc 2 by design; mark it so it does not read as a failure.
        preview = " (preview)" if run.details.get("delete", {}).get("preview") else ""
        print(f"last_run: {run.command} {run.started_at} rc={run.rc}{preview}")
    else:
        print("last_run: none")
    return 0


def _cmd_check(args) -> int:
    """Check the configuration and what it reaches, read-only (spine.check): one line per check,
    `<status>  <subject>: <detail>`, printed (and flushed) as its check ends (say: after the JSON
    line of a coded message its detail holds), a line with data
    followed by THINKING_LINE and the data as one line of JSON (the app reads it), then `all
    checks passed` or `<n> problem(s)`; rc 2 when a check failed (a warn or a skip is no
    problem). The flags narrow it to their parts; none checks everything. Writes no run
    record."""
    parts = {part for part, given in (("db", args.ssot), ("sources", args.sources),
                                      ("enrich", args.enrich)) if given}
    parts |= {f"sink:{name}" for name in args.sink or ()}
    failed = 0
    for result in iter_checks(args._config or Config(), db=_resolve_db(args),
                              parts=frozenset(parts) or None):
        say(coded(f"{result.status:<4}  {result.subject}: {result.detail}", result.detail))
        if result.data is not None:
            print(THINKING_LINE + json.dumps(result.data, ensure_ascii=False,
                                             separators=(",", ":")), flush=True)
        failed += result.status == "fail"
    print(f"{failed} problem(s)" if failed else "all checks passed")
    return 2 if failed else 0


def _command(args) -> int:
    """Run the command's args.func. A SinkSetupError it raises (a sink, or the LLM client of
    [enrich], cannot be set up) ends the command as _error does: its text printed (say: with the
    JSON line of a coded one) and kept as the run's `error`, rc 2."""
    try:
        return args.func(args)
    except wiring.SinkSetupError as exc:
        return _error(args, exc.text)


def _run_recorded(args, func: Callable[[argparse.Namespace], int]) -> int:
    """Run the command's `func` (_command; import's load) with one run record around it. A
    run that ends with rc 2 is recorded like any other. One that raises is recorded with the rc
    the process ends with and its `error`: a database it cannot use (`_database_unusable`) with
    rc 2 and the line `main` prints for it, any other exception with rc 1 and `<type>:
    <message>`; the exception goes on. A database error while writing the record of a run that
    raised is dropped, so the run's own error is the one that ends it. A run log that cannot be
    opened or started leaves no record (its error goes to `main`)."""
    db = _resolve_db(args)
    with closing(RunLog(db)) as runlog:
        run_id = runlog.start(args.cmd, datetime.now(UTC).isoformat())

        def finish(rc: int) -> None:
            runlog.finish(run_id, datetime.now(UTC).isoformat(), rc,
                          record_messages(args._run_details))

        try:
            rc = func(args)
        except BaseException as exc:
            if _database_unusable(exc):
                rc, args._run_details["error"] = 2, _database_message(db, exc)
            else:
                rc, args._run_details["error"] = 1, f"{type(exc).__name__}: {exc}"
            with suppress(sqlite3.Error):
                finish(rc)
            raise
        finish(rc)
        return rc


def _build_parser() -> argparse.ArgumentParser:
    """The parser of every command; each subparser sets `func`, the command's _cmd_ function.
    allow_abbrev=False on every parser: an unknown flag is an error, never read as an
    abbreviation (a removed or mistyped flag that is a prefix of one the command takes would
    otherwise silently become that flag)."""
    p = argparse.ArgumentParser(prog="spine", allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)

    def command(name, **kwargs):
        return sub.add_parser(name, allow_abbrev=False, **kwargs)

    def add_common(sp):
        sp.add_argument("--db", default=None)
        sp.add_argument("--config", default=None,
                        help="path to spine.toml (default: ./spine.toml if present)")

    def add_enrich_optin(sp, when):
        sp.add_argument("--enrich", action="store_true",
                        help=f"{when}, enrich the chats whose enrichment is missing or stale "
                             f"(needs [enrich] in spine.toml)")

    pi = command("ingest", help="normalize + append source files")
    pi.add_argument("path", nargs="?", default=None)
    pi.add_argument("--source", default=None, choices=sorted(NORMALIZERS),
                    help="the format of the path given")
    pi.add_argument("--name", default=None,
                    help="the source name of the path given, carried by its events as "
                         "source_name (default: the format)")
    pi.add_argument("--strict", action="store_true")
    pi.add_argument("--error-log", default=None)
    pi.add_argument("--ingested-at", default=None, metavar="WHEN",
                    help="override ingested_at for this whole run (YYYY-MM-DD or ISO-8601); "
                         "sources with no original timestamp (e.g. perplexity) also use it as "
                         "ts. Run the fixed-date source on its own so other sources keep now()")
    add_enrich_optin(pi, "then")
    add_common(pi)
    pi.set_defaults(func=_cmd_ingest)

    pe = command("export", help="dump SSOT as JSONL")
    pe.add_argument("out")
    add_common(pe)
    pe.set_defaults(func=_cmd_export)

    pb = command("backup", help="write a backup zip: the whole SSOT file (every table), the "
                                "home wiki's files and the config with the files it names")
    pb.add_argument("out")
    pb.add_argument("--only", default=None, metavar="PARTS",
                    help="comma-separated parts: db,wiki,config (default: all there are)")
    add_common(pb)
    pb.set_defaults(func=_cmd_backup)

    pr = command("restore", help="restore the parts of a backup zip of `spine backup` (config, "
                                 "then db, then wiki); without --yes only a preview")
    pr.add_argument("file")
    pr.add_argument("--only", default=None, metavar="PARTS",
                    help="comma-separated parts: db,wiki,config (default: all in the backup)")
    pr.add_argument("--yes", action="store_true", help="really restore")
    add_common(pr)
    pr.set_defaults(func=_cmd_restore)

    pm = command("import", help="load events from a JSONL dump (repair and moving; "
                                "not a backup)")
    pm.add_argument("path")
    add_enrich_optin(pm, "then")
    add_common(pm)
    pm.set_defaults(func=_cmd_import)

    ps = command("stats", help="show SSOT stats")
    add_common(ps)
    ps.set_defaults(func=_cmd_stats)

    py = command("sync", help="project the SSOT into a memory sink")
    wiring.add_sync_flags(py)
    add_common(py)
    py.set_defaults(func=_cmd_sync)

    pr = command("run", help="ingest every [[sources]] entry, then sync")
    wiring.add_sync_flags(pr)
    pr.add_argument("--strict", action="store_true")
    pr.add_argument("--error-log", default=None)
    add_enrich_optin(pr, "between ingest and sync")
    pr.add_argument("--limit", type=int, default=None, metavar="N",
                    help="with --enrich: send at most N chats to the LLM; the rest waits for "
                         "the next run")
    pr.add_argument("--skip", action="append", default=None, metavar="DOCUMENT_ID",
                    help="leave this chat out of the enrichment of this run (repeatable)")
    add_common(pr)
    pr.set_defaults(func=_cmd_run)

    pn = command("enrich", help="LLM-enrich the chats whose enrichment is missing or stale, "
                                "newest first (needs [enrich] in spine.toml)")
    pn.add_argument("document_ids", nargs="*", metavar="DOCUMENT_ID",
                    help="only these chats (default: every chat)")
    pn.add_argument("--all", action="store_true",
                    help="re-enrich every candidate, current or not")
    pn.add_argument("--fresh", action="store_true",
                    help="write each summary from the chat alone, without its previous summary")
    pn.add_argument("--since", default=None, metavar="YYYY-MM-DD",
                    help="only chats whose last turn is on or after this day")
    pn.add_argument("--limit", type=int, default=None, metavar="N",
                    help="send at most N chats to the LLM; the rest waits for the next run")
    pn.add_argument("--skip", action="append", default=None, metavar="DOCUMENT_ID",
                    help="leave this chat out of the enrichment of this run (repeatable)")
    add_common(pn)
    pn.set_defaults(func=_cmd_enrich)

    pd = command("delete", help="delete whole chats from the SSOT and every sink")
    pd.add_argument("document_ids", nargs="+", metavar="DOCUMENT_ID",
                    help="the chats' document_ids (find them with `spine docs`)")
    pd.add_argument("--yes", action="store_true",
                    help="really delete (without it: only a preview, rc 2)")
    pd.add_argument("--sink", action="append", default=None, metavar="NAME",
                    help="delete from just this sink (repeatable; default: every defined "
                         "sink). The chats stay in the SSOT until every sink that can delete "
                         "has deleted them")
    pd.add_argument("--ssot-only", action="store_true",
                    help="delete from the SSOT alone; only for an instance without sinks")
    add_common(pd)
    pd.set_defaults(func=_cmd_delete)

    def add_manual_sink(sp, func):
        sp.add_argument("--sink", required=True, metavar="NAME",
                        help='the sink with approval = "manual"')
        add_common(sp)
        sp.set_defaults(func=func)

    pa = command("approvals", help='list the chats a sink with approval = "manual" '
                                   'waits to have decided')
    pa.add_argument("--match", default=None, metavar="TEXT",
                    help="only chats whose own title, enrichment title or document_id "
                         "contains TEXT (any case)")
    pa.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    pa.add_argument("--all", action="store_true",
                    help="also list the decided chats (approved, rejected)")
    pa.add_argument("--show", default=None, metavar="DOCUMENT_ID",
                    help="print exactly what the sink would get for this chat")
    add_manual_sink(pa, _cmd_approvals)

    pv = command("approve", help="let chats reach a manual sink (as they are now) with "
                                 "the next sync")
    pv.add_argument("document_ids", nargs="+", metavar="DOCUMENT_ID")
    add_manual_sink(pv, _cmd_approve)

    pj = command("reject", help="keep chats out of a manual sink and remove them from it")
    pj.add_argument("document_ids", nargs="+", metavar="DOCUMENT_ID")
    add_manual_sink(pj, _cmd_reject)

    pw = command("wiki", help="set up a wiki's repo, show or change its settings, rebuild the "
                              "wiki's topic pages, relabel or rewrite its chat files, or edit a "
                              "summary in the home wiki (needs a wiki sink; regen, relabel and "
                              "rewrite need [enrich])")
    wiki_sub = pw.add_subparsers(dest="wiki_cmd", required=True,
                                 metavar="{init,settings,regen,relabel,rewrite,edit}")
    yes_no = ("yes", "no")

    def wiki_command(name, func=_cmd_wiki, sink="the wiki whose pages this instance builds",
                     **kwargs):
        sp = wiki_sub.add_parser(name, allow_abbrev=False, **kwargs)
        if sink:
            sp.add_argument("--sink", default=None, metavar="NAME",
                            help=f"the wiki sink (default: {sink})")
        add_common(sp)
        sp.set_defaults(func=func)
        return sp

    pi = wiki_command("init", func=_cmd_wiki_init,
                      sink="the home wiki; a facts sink: its facts wiki",
                      help="clone the wiki's forge repository (web_url) into its repo, on its "
                           "branch, with the token in git's environment only; without a forge, "
                           "git init its repo; a repo already set up is left as it is; a wiki "
                           "without _meta/wiki.toml gets one (you as its maintainer), committed "
                           "and pushed")
    pi.add_argument("--pages", choices=yes_no, default="yes",
                    help="a new _meta/wiki.toml: whether you build the wiki's topic pages "
                         "(default yes)")
    ps = wiki_command("settings", func=_cmd_wiki_settings,
                      sink="the home wiki; a facts sink: its facts wiki",
                      help="show the wiki's settings (_meta/wiki.toml); with options, change "
                           "them (only their maintainer), commit and push")
    ps.add_argument("--maintainer", default=None, metavar="NAME",
                    help="hand the wiki over: who builds its pages and changes its settings")
    ps.add_argument("--accepts", default=None, metavar="LIST",
                    help="what the wiki takes, comma-separated: chats, facts (empty: nothing)")
    ps.add_argument("--pages", choices=yes_no, default=None,
                    help="whether the maintainer builds topic pages")
    ps.add_argument("--agents", choices=yes_no, default=None,
                    help="whether agents may write pages")

    pg = wiki_command("regen", help="rebuild topic pages from all their chats through the LLM "
                                    "(edited summaries flow in)")
    pg.add_argument("topics", nargs="*", metavar="TOPIC",
                    help="the topics whose pages to rebuild (as in the index, e.g. ai/hermes)")
    pg.add_argument("--all", action="store_true",
                    help="rebuild every generated page: LLM calls for every chat of every page")
    wiki_command("relabel", help="give every chat file the topic labels of its current "
                                 "enrichment (splits kept), then run the wiki")
    pr = wiki_command("rewrite", sink=None,
                      help="rewrite every chat file of the home wiki from its current "
                           "enrichment (the old text committed first, splits kept), "
                           "then run the wiki")
    pr.add_argument("--since", default=None, metavar="WHEN",
                    help="only chats enriched at or after WHEN (ISO 8601 with a time zone)")
    pe = wiki_command("edit", func=_cmd_wiki_edit, sink=None,
                      help="replace the body of a chat's file in the home wiki (a corrected "
                           "summary; the front matter stays) and commit it at once (no push)")
    pe.add_argument("document_id", help="the chat's document_id (find it with `spine docs`)")
    pe.add_argument("--file", required=True, metavar="PATH",
                    help="the new body, UTF-8 (`-`: read it from stdin)")
    pe.add_argument("--fingerprint", default=None, metavar="FP",
                    help="write only if the file's content_fingerprint is FP")

    pf = command("facts", help="decide the facts proposed for a wiki whose facts this instance "
                               "decides (facts in its accepts, you its maintainer): list and "
                               "show them, confirm (write the edit into the wiki and push it), "
                               "reject them or release them to be matched again")
    facts_sub = pf.add_subparsers(dest="facts_cmd", required=True,
                                  metavar="{list,show,confirm,reject,release}")

    def facts_command(name, func, **kwargs):
        sp = facts_sub.add_parser(name, allow_abbrev=False, **kwargs)
        sp.add_argument("--sink", required=True, metavar="NAME",
                        help="the wiki sink whose facts this instance decides")
        add_common(sp)
        sp.set_defaults(func=func)
        return sp

    facts_command("list", _cmd_facts_list,
                  help="the open proposals: id, page, fact, the day of the newest chat")
    pf_show = facts_command("show", _cmd_facts_show,
                            help="a proposal: its facts with their chats, the reason and the "
                                 "edit against the page as the clone has it")
    pf_show.add_argument("id", type=int, metavar="ID")
    for name, help_text in (
            ("confirm", "write each proposal's edit into the wiki: pull, commit the page "
                        "(needs author in spine.toml), push to the branch (a local wiki: "
                        "commit only); a clone with work origin lacks is refused: run spine "
                        "sync first"),
            ("reject", "drop each proposal; its facts are not proposed again unless a chat "
                       "changes them; the wiki is not touched"),
            ("release", "match again: drop each proposal and put its facts back for the next "
                        "run to match against the page anew; the wiki is not touched")):
        sp = facts_command(name, _cmd_facts_decide, help=help_text)
        sp.add_argument("ids", nargs="+", type=int, metavar="ID")
        if name == "reject":
            sp.add_argument("--fact", type=int, action="append", metavar="N",
                            help="reject only the fact N of the one proposal ID (`show` names "
                                 "its facts; repeat for more); its other facts go back to be "
                                 "matched again")

    pc = command("docs", help="list chats: document_id, source, last ts, events, title")
    pc.add_argument("--match", default=None, metavar="TEXT",
                    help="only chats whose title or document_id contains TEXT (any case)")
    pc.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    add_common(pc)
    pc.set_defaults(func=_cmd_docs)

    pk = command("check", help="check the configuration and what it reaches, read-only: the "
                               "database, the sources, [enrich], the sinks (no flag: all)")
    pk.add_argument("--ssot", action="store_true",
                    help="the database: opened read-only, its chats counted (a missing one is "
                         "not created)")
    pk.add_argument("--sources", action="store_true",
                    help="every [[sources]] entry: there, and how many files its format finds")
    pk.add_argument("--enrich", action="store_true",
                    help="[enrich]: the tag list, the prompts, the key and the LLM endpoint")
    pk.add_argument("--sink", action="append", default=None, metavar="NAME",
                    help="this sink: its key or token, its repo, and its service or forge "
                         "(repeatable)")
    add_common(pk)
    pk.set_defaults(func=_cmd_check)
    return p


def _only_reads(args) -> bool:
    """A recorded command that only reads and so writes no run: `spine facts list|show`."""
    return args.cmd == "facts" and getattr(args, "facts_cmd", None) in ("list", "show")


def main(argv=None) -> int:
    """Parse `argv`, load the config and run the command: a recorded one (_RECORDED_COMMANDS)
    inside its run record. A config error and a database the command cannot use end it with
    one line and rc 2."""
    args = _build_parser().parse_args(argv)
    args._config_error = None
    try:
        args._config = _resolve_config(args)
    except ConfigError as exc:
        if args.cmd != "restore":
            say(coded(f"config error: {exc}", exc))
            return 2
        # restore says it itself, unless it restores the part config, which replaces it.
        args._config, args._config_error = None, exc
    args._run_details = {}
    # A database the command cannot use (a folder, not SQLite, read-only, locked, ...) ends it
    # with one line wherever it shows, also while the run log is opened.
    try:
        if args.cmd in _RECORDED_COMMANDS and not _only_reads(args):
            return _run_recorded(args, _command)
        return _command(args)
    except sqlite3.Error as exc:
        if not _database_unusable(exc):
            raise
        say(_database_message(_resolve_db(args), exc))
        return 2
