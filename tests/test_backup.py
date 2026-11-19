# tests/test_backup.py
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import spine.log
from spine.approvals import Approval, ApprovalStore
from spine.backup import SsotCounts, _counts, backup_database
from spine.backup_zip import open_backup, write_backup_zip
from spine.cli import main
from spine.config import DEFAULT_DB
from spine.delete import delete_document
from spine.enrich.store import EnrichStore
from spine.log import EventLog, content_fingerprint
from spine.runlog import RunLog
from spine.sink.cursor import CursorStore
from spine.messages import MESSAGES_ENV
from tests.cli_helpers import ONE_SINK, WIKI, assert_said, toml
from tests.enrich_helpers import put_enrichment
from tests.helpers import ingest_copy

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
TABLES = ("events", "approvals", "enrichments", "sink_cursors", "deleted_documents", "runs")


def _ssot(tmp_path) -> Path:
    """An SSOT with 2 chats, one approval, one enrichment, one sink cursor, one chat on the
    delete list and one finished run: every table of the SSOT has rows."""
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        for name in (BASE, LORA):
            ingest_copy(FIX / name, source="perplexity", log=log, now=ING)
        first, second = log.document_ids()
        put_enrichment(db, log, first)
        fp = content_fingerprint(log.event_ids_for_document(second))
        log.mark_deleted("gone", ["gone"], ING)
    with closing(ApprovalStore(db)) as approvals:
        approvals.set(Approval("wiki", second, "approved", fp, ING))
    with closing(CursorStore(db)) as cursor:
        cursor.set("hindsight", "", 3)
    with closing(RunLog(db)) as runlog:
        runlog.finish(runlog.start("ingest", ING), ING, 0, {})
    return db


def _rows(db: Path, table: str) -> list[tuple]:
    with closing(sqlite3.connect(db)) as con:
        return con.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()


def test_backup_copies_every_table(tmp_path):
    db = _ssot(tmp_path)
    out = tmp_path / "backup" / "spine-copy.db"
    out.parent.mkdir()
    counts = backup_database(db, out)
    for table in TABLES:
        assert _rows(db, table), table               # a table without rows proves nothing
        assert _rows(out, table) == _rows(db, table), table
    assert counts == SsotCounts(chats=2, events=_count(db, "events"), approvals=1,
                                newest_ts=_newest(db))
    assert list(out.parent.iterdir()) == [out]      # no temp, journal or WAL file left


def _count(db: Path, table: str) -> int:
    with closing(sqlite3.connect(db)) as con:
        return con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _newest(db: Path) -> str:
    with closing(sqlite3.connect(db)) as con:
        return con.execute("SELECT MAX(ts) FROM events").fetchone()[0]


def test_the_backup_is_a_file_on_its_own(tmp_path):
    """The copy needs no -wal file beside it: it is in rollback-journal mode, so it can be
    moved, uploaded or opened read-only as one file."""
    db = _ssot(tmp_path)
    out = tmp_path / "copy.db"
    backup_database(db, out)
    with closing(sqlite3.connect(out)) as con:
        assert con.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_backup_counts_a_database_without_some_tables(tmp_path):
    """A missing table counts 0; the file is opened read-only and not altered."""
    db = tmp_path / "old.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    before = db.read_bytes()
    counts = backup_database(db, tmp_path / "copy.db")
    assert counts.chats == 1 and counts.events > 0 and counts.approvals == 0
    assert counts.newest_ts == _newest(db)
    assert db.read_bytes() == before


def test_backup_counts_an_empty_database(tmp_path):
    db = tmp_path / "empty.db"
    sqlite3.connect(db).close()
    assert backup_database(db, tmp_path / "copy.db") == SsotCounts(
        chats=0, events=0, approvals=0, newest_ts=None)


def test_backup_replaces_an_earlier_backup(tmp_path):
    db = _ssot(tmp_path)
    out = tmp_path / "copy.db"
    out.write_text("old\n", encoding="utf-8")
    backup_database(db, out)
    assert _rows(out, "events") == _rows(db, "events")


def test_backup_writes_through_a_symlink(tmp_path):
    db = _ssot(tmp_path)
    real = tmp_path / "keep" / "copy.db"
    real.parent.mkdir()
    link = tmp_path / "latest.db"
    link.symlink_to(real)
    backup_database(db, link)
    assert link.is_symlink() and link.resolve() == real.resolve()
    assert _rows(real, "events") == _rows(db, "events")


def _db_of(out: Path, tmp_path: Path) -> Path:
    """The database of the backup zip `out`, unpacked into tmp_path."""
    db = tmp_path / "unpacked.db"
    with open_backup(out) as z:
        z.extract_db(db)
    return db


def test_cli_backup_prints_the_database_line_first(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    out = tmp_path / "copy.zip"
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 0
    n_events = _count(db, "events")
    assert capsys.readouterr().out.splitlines()[0] == (
        f"backup: {out} chats=2 events={n_events} approvals=1 bytes={out.stat().st_size}")
    for table in TABLES[:-1]:                       # runs: the backup's own run came later
        assert _rows(_db_of(out, tmp_path), table) == _rows(db, table), table


@pytest.mark.parametrize("through_a_link", [False, True])
def test_backup_refuses_the_database_itself(tmp_path, capsys, in_tmp, through_a_link):
    db = _ssot(tmp_path)
    out = db
    if through_a_link:
        out = tmp_path / "latest.db"
        out.symlink_to(db)
    before = db.read_bytes()
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    line = f"backup failed: {out} is the database {db}"
    assert capsys.readouterr().out.splitlines() == [line]
    assert_said(_said(["backup", str(out), "--db", str(db)], capsys), "database.is_output", line)
    assert db.read_bytes() == before


def test_backup_without_database(tmp_path, capsys, in_tmp):
    db = tmp_path / "none.db"
    out = tmp_path / "copy.zip"
    argv = ["backup", str(out), "--db", str(db), "--only", "db"]
    assert main(argv) == 2
    line = f"backup failed: no database at {db}"
    assert capsys.readouterr().out.splitlines() == [line]
    assert_said(_said(argv, capsys), "database.missing", line)
    assert not db.exists() and not out.exists()


def test_backup_without_database_config_and_wiki_has_nothing_to_back_up(tmp_path, capsys,
                                                                         in_tmp):
    db = Path(DEFAULT_DB)                              # no --db: the default, not there
    out = tmp_path / "copy.zip"
    argv = ["backup", str(out)]
    assert main(argv) == 2
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"backup failed: nothing to back up: database: no database at {db}; "
                           f"home wiki: ")
    assert_said(_said(argv, capsys), "backup.nothing", line)
    assert not db.exists() and not out.exists()


def test_backup_with_a_mistyped_db_fails_without_only(tmp_path, capsys, in_tmp):
    """--db chooses the database as --only does: one that is not there is no part left out."""
    (tmp_path / "spine.toml").write_text("", encoding="utf-8")
    db = tmp_path / "typo.db"
    out = tmp_path / "copy.zip"
    assert main(["backup", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"backup failed: no database at {db}"]
    assert not out.exists()


def test_backup_into_a_missing_folder_is_one_line(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    out = tmp_path / "no" / "copy.zip"
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"backup failed: cannot write {out}: ")
    said = _said(["backup", str(out), "--db", str(db)], capsys)   # another temp file's name
    assert_said(said, "backup.failed", said.splitlines()[-1])
    assert said.splitlines()[-1].startswith(f"backup failed: cannot write {out}: ")
    assert not out.parent.exists()


def test_a_failing_copy_is_a_backup_failure(tmp_path, monkeypatch, capsys, in_tmp):
    """An SQLite error while the copy is written (a full USB stick) is one `backup failed:`
    line naming both files, not a broken SSOT; an earlier backup stays, no temp file is left
    and no run is recorded."""
    from spine import backup

    db = _ssot(tmp_path)
    out = tmp_path / "stick" / "copy.zip"
    out.parent.mkdir()
    out.write_text("old\n", encoding="utf-8")

    def disk_full(con):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backup, "_counts", disk_full)     # runs on the copy, after backup()
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    line = f"backup failed: copying {db} to {out}: database or disk is full"
    assert capsys.readouterr().out.splitlines() == [line]
    assert_said(_said(["backup", str(out), "--db", str(db)], capsys), "backup.copy_failed", line)
    assert list(out.parent.iterdir()) == [out]
    assert out.read_text(encoding="utf-8") == "old\n"
    with closing(RunLog(db, readonly=True)) as runlog:
        assert [r for r in runlog.last(10) if r.command == "backup"] == []


def test_backup_records_a_finished_run(tmp_path, in_tmp):
    db = _ssot(tmp_path)
    out = tmp_path / "copy.zip"
    assert main(["backup", str(out), "--db", str(db)]) == 0
    with closing(RunLog(db, readonly=True)) as runlog:
        (run,) = [r for r in runlog.last(10) if r.command == "backup"]
    assert run.rc == 0 and run.finished_at is not None
    assert run.details == {"backup": {"out": str(out), "chats": 2,
                                      "events": _count(db, "events"), "parts": ["db"]}}
    with closing(RunLog(_db_of(out, tmp_path), readonly=True)) as runlog:
        assert [r for r in runlog.last(10) if r.command == "backup"] == []


# --- spine restore ---------------------------------------------------------------------------

LATER = "2026-07-01T00:00:00+00:00"


@pytest.fixture
def in_tmp(tmp_path, monkeypatch):
    """Run the CLI in tmp_path, so no ./spine.toml of the checkout is read."""
    monkeypatch.chdir(tmp_path)


def _restore(*args: str, capsys) -> tuple[int, list[str]]:
    capsys.readouterr()
    rc = main(["restore", *args])
    return rc, capsys.readouterr().out.splitlines()


def _backup_of(db: Path, out: Path) -> Path:
    out.parent.mkdir(exist_ok=True)
    backup_database(db, out)
    return out


def _zip(src: Path) -> Path:
    """The backup zip of the part db alone (spine backup --only db) holding the database `src`,
    beside it with the suffix .zip."""
    out = src.with_suffix(".zip")
    write_backup_zip(out, created=ING, db_file=src, wiki=(), config=())
    return out


def _db_lines(lines: list[str]) -> list[str]:
    """The lines of the block of the part db of a restore's output (after `--- db ---`, up to
    the next block or the question)."""
    start = lines.index("--- db ---") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("---")
                or lines[i] == "re-run with --yes to restore" or lines[i].startswith("restored ")),
               len(lines))
    return lines[start:end]


def _old(db: Path) -> Path:
    return Path(f"{db}.before-restore")


def _counts_line(prefix: str, db: Path) -> str:
    with closing(spine.log.connect(db, "", readonly=True)) as con:
        c = _counts(con)
    return (f"{prefix}: chats={c.chats} events={c.events} approvals={c.approvals} "
            f"newest={c.newest_ts}")


def _chats(db: Path) -> tuple[str, str]:
    with closing(EventLog(db, readonly=True)) as log:
        first, second = log.document_ids()
    return first, second


def test_restore_preview_puts_the_code_before_its_question(tmp_path, capsys, in_tmp,
                                                           monkeypatch):
    # The app (SPINE_MESSAGES=json) knows the preview by the code of its last line; without the
    # variable the output is the same but for the code's line.
    from spine.messages import MESSAGES_ENV, Message
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    rc, plain = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert rc == 2 and plain[-1] == "re-run with --yes to restore"
    monkeypatch.setenv(MESSAGES_ENV, "json")
    rc, lines = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert rc == 2
    assert lines == [*plain[:-1], Message("restore.ask", {}).json_line(), plain[-1]]


def test_restore_preview_changes_nothing(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    before = db.read_bytes()
    rc, lines = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert rc == 2
    assert lines == ["parts: db", "--- db ---", _counts_line("backup", src),
                     _counts_line("current", db), "re-run with --yes to restore"]
    assert db.read_bytes() == before
    assert not _old(db).exists() and not Path(f"{db}.restore-tmp").exists()
    assert not [p for p in tmp_path.iterdir() if ".restore-zip." in p.name]


def test_restore_replaces_and_keeps_the_old_database(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    one = tmp_path / "one" / "spine.db"
    one.parent.mkdir()
    with closing(EventLog(one)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    src = _backup_of(one, tmp_path / "b" / "one.db")
    current_events = _rows(db, "events")
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert lines[-2:] == [f"restored db from {_zip(src)}",
                          f"the replaced database is {_old(db)}"]
    assert _rows(db, "events") == _rows(src, "events")
    assert _rows(_old(db), "events") == current_events
    restored_events = _rows(db, "events")
    # A second restore replaces the earlier `.before-restore`.
    src2 = _backup_of(_old(db), tmp_path / "b" / "old.db")
    assert main(["restore", str(_zip(src2)), "--db", str(db), "--yes"]) == 0
    assert _rows(_old(db), "events") == restored_events
    assert _rows(db, "events") == current_events
    leftovers = sorted(p.name for p in tmp_path.iterdir() if "spine.db" in p.name)
    assert leftovers == ["spine.db", "spine.db.before-restore"]


def test_restore_deletes_again_what_was_deleted_since(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    first, second = _chats(db)
    with closing(EventLog(db)) as log:
        put_enrichment(db, log, second)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log, closing(EnrichStore(db)) as enrich, \
            closing(ApprovalStore(db)) as approvals:
        delete_document(second, log=log, sinks=[], deleted_at=LATER, enrichments=enrich,
                        approvals=approvals)
        listed = log.get_deleted(second)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert f"deleted again: 1 ({second})" in lines
    with closing(EventLog(db, readonly=True)) as log:
        assert log.events_for_document(second) == []
        assert log.get_deleted(second) == listed
        assert log.events_for_document(first)                 # the other chat is untouched
    with closing(EnrichStore(db, readonly=True)) as enrich:
        assert enrich.get(second) is None and enrich.get(first) is not None
    assert _rows(db, "approvals") == []


def test_restore_keeps_an_incomplete_deletion_incomplete(tmp_path, capsys, in_tmp):
    """A chat on the current delete list that still has its events (a sink has not deleted it
    yet) is listed in the restored SSOT too, but keeps its events, enrichment and approvals, so
    a later `spine delete` finishes it."""
    db = _ssot(tmp_path)
    first, second = _chats(db)
    with closing(EventLog(db)) as log:
        put_enrichment(db, log, second)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted(second, ["b1"], LATER)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert f"deleted again: 1 ({second})" in lines
    with closing(EventLog(db, readonly=True)) as log:
        assert log.get_deleted(second).branch_ids == ("b1",)
        assert log.get_deleted(second).deleted_at == LATER
    assert [r for r in _rows(db, "events") if r[3] == second] == \
        [r for r in _rows(src, "events") if r[3] == second]
    with closing(EnrichStore(db, readonly=True)) as enrich:
        assert enrich.get(second) is not None
    assert _rows(db, "approvals") == _rows(src, "approvals") != []


def test_restore_finishes_a_deletion_that_was_incomplete_in_the_backup(tmp_path, capsys,
                                                                        in_tmp):
    """A chat listed with its events in the backup and fully deleted since: the restored SSOT
    does not bring its events, enrichment or approvals back."""
    db = _ssot(tmp_path)
    first, second = _chats(db)
    with closing(EventLog(db)) as log:
        log.mark_deleted(second, ["b1"], LATER)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log, closing(ApprovalStore(db)) as approvals:
        log.purge_document(second)
        approvals.forget(second)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert not any(line.startswith("deleted again") for line in lines)
    with closing(EventLog(db, readonly=True)) as log:
        assert log.events_for_document(second) == []
    assert _rows(db, "approvals") == []


def test_restore_without_current_database_warns(tmp_path, capsys, in_tmp):
    src = _backup_of(_ssot(tmp_path), tmp_path / "b" / "copy.db")
    db = tmp_path / "new" / "spine.db"
    db.parent.mkdir()
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert _db_lines(lines)[1] == ("current: none (missing) — chats deleted since the backup "
                                   "are not known and come back; delete them again by hand")
    assert lines[-1] == f"restored db from {_zip(src)}"
    assert _rows(db, "events") == _rows(src, "events")
    assert sorted(p.name for p in db.parent.iterdir()) == ["spine.db"]     # no unpacked copy


def test_restore_over_an_unreadable_database(tmp_path, capsys, in_tmp):
    src = _backup_of(_ssot(tmp_path), tmp_path / "b" / "copy.db")
    db = tmp_path / "broken" / "spine.db"
    db.parent.mkdir()
    db.write_bytes(b"garbage, not a database" * 100)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert _db_lines(lines)[1].startswith("current: none (file is not a database) — ")
    assert _old(db).read_bytes() == b"garbage, not a database" * 100
    assert _rows(db, "events") == _rows(src, "events")


def _assert_refused(db: Path, before: bytes, rc: int, lines: list[str], line: str, *,
                    code: str, argv: tuple[str, ...], capsys) -> None:
    """`spine restore <argv>` gave rc 2 and the one `line`, the database untouched; with
    SPINE_MESSAGES=json (the app) the line follows the JSON line of `code`."""
    assert rc == 2
    assert lines == [line]
    assert db.read_bytes() == before
    assert not _old(db).exists() and not Path(f"{db}.restore-tmp").exists()
    assert not [p for p in db.parent.iterdir() if ".restore-zip." in p.name]
    assert_said(_said(["restore", *argv], capsys), code, line)
    assert db.read_bytes() == before


def _said(argv: list[str], capsys) -> str:
    """The output of `spine <argv>` with SPINE_MESSAGES=json."""
    capsys.readouterr()
    os.environ[MESSAGES_ENV] = "json"
    try:
        main(argv)
    finally:
        del os.environ[MESSAGES_ENV]
    return capsys.readouterr().out


@pytest.mark.parametrize("yes", [[], ["--yes"]])
def test_restore_refuses_a_jsonl_dump(tmp_path, capsys, in_tmp, yes):      # Review Focus 1
    db = _ssot(tmp_path)
    dump = tmp_path / "dump.jsonl"
    assert main(["export", str(dump), "--db", str(db)]) == 0
    before = db.read_bytes()
    argv = (str(dump), "--db", str(db), *yes)
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines,
                    f"restore failed: {dump} is no Spine backup (a backup from before 2026-11-19 "
                    f"is a bare .db and is no longer read)",
                    code="restore.not_a_backup", argv=argv, capsys=capsys)


@pytest.mark.parametrize("yes", [[], ["--yes"]])
def test_restore_refuses_a_zip_whose_database_is_none(tmp_path, capsys, in_tmp, yes):
    db = _ssot(tmp_path)
    src = tmp_path / "b" / "garbage.db"
    src.parent.mkdir()
    src.write_bytes(b"garbage, not a database" * 100)
    before = db.read_bytes()
    argv = (str(_zip(src)), "--db", str(db), *yes)
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines,
                    f"restore failed: {_zip(src)} is not a SQLite database",
                    code="restore.not_sqlite", argv=argv, capsys=capsys)


@pytest.mark.parametrize("yes", [[], ["--yes"]])
@pytest.mark.parametrize("kind", ["missing", "no-events", "v1"])
def test_restore_refuses_v1_and_missing_events_table(tmp_path, capsys, in_tmp, kind, yes):
    db = _ssot(tmp_path)
    src = tmp_path / "b" / "copy.db"
    if kind == "no-events":
        src.parent.mkdir()
        with closing(sqlite3.connect(src)) as con:
            con.execute("CREATE TABLE approvals (sink TEXT)")
        expected, code = f"restore failed: {_zip(src)} has no events table", "restore.no_events"
    elif kind == "v1":
        _backup_of(db, src)
        with closing(sqlite3.connect(src)) as con:
            con.execute("CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
                        "BEGIN SELECT RAISE(ABORT, 'x'); END;")
            con.commit()
        expected = (f"restore failed: {_zip(src)}: this SSOT still has the V1 append-only "
                    f"trigger; "
                    f"import it into a fresh V2 database first")
        code = "restore.v1_database"
    else:
        expected, code = f"restore failed: no backup at {src}", "restore.no_backup"
    if kind != "missing":
        src = _zip(src)                     # the line names the zip, not its database
    before = db.read_bytes()
    argv = (str(src), "--db", str(db), *yes)
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines, expected, code=code, argv=argv, capsys=capsys)


@pytest.mark.parametrize("yes", [[], ["--yes"]])
def test_restore_refuses_a_backup_that_fails_the_integrity_check(tmp_path, capsys, in_tmp, yes):
    """A backup SQLite can read but whose index no longer matches its table."""
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(sqlite3.connect(src)) as con:
        con.execute("CREATE TABLE t (a)")
        con.execute("CREATE INDEX t_a ON t (a)")
        con.executemany("INSERT INTO t VALUES (?)", [(1,), (2,), (3,)])
        con.execute("PRAGMA writable_schema=ON")
        con.execute("UPDATE sqlite_master SET sql = 'CREATE INDEX t_a ON t (a DESC)' "
                    "WHERE name = 't_a'")
        con.commit()
    before = db.read_bytes()
    argv = (str(_zip(src)), "--db", str(db), *yes)
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines,
                    f"restore failed: {_zip(src)} failed the integrity check: "
                    f"row 1 missing from index t_a", code="restore.integrity", argv=argv,
                    capsys=capsys)


@pytest.mark.skipif(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="needs a file its owner cannot read (POSIX, not root)")
@pytest.mark.parametrize("yes", [[], ["--yes"]])
def test_restore_refuses_a_backup_it_cannot_read(tmp_path, capsys, in_tmp, yes):
    db = _ssot(tmp_path)
    src = _zip(_backup_of(db, tmp_path / "b" / "copy.db"))
    src.chmod(0)
    before = db.read_bytes()
    argv = (str(src), "--db", str(db), *yes)
    try:
        rc, lines = _restore(*argv, capsys=capsys)
        _assert_refused(db, before, rc, lines,
                        f"restore failed: cannot read {src}: Permission denied",
                        code="restore.unreadable", argv=argv, capsys=capsys)
    finally:
        src.chmod(0o600)


@pytest.mark.parametrize("through_a_link", [False, True])
def test_restore_refuses_the_database_itself(tmp_path, capsys, in_tmp, through_a_link):
    # The database is a bare .db, no backup zip; check_backup still refuses it as `db` itself.
    from spine.backup import RestoreRefused, check_backup
    db = _ssot(tmp_path)
    src = db
    if through_a_link:
        src = tmp_path / "latest.db"
        src.symlink_to(db)
    before = db.read_bytes()
    argv = (str(src), "--db", str(db), "--yes")
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines,
                    f"restore failed: {src} is no Spine backup (a backup from before 2026-11-19 "
                    f"is a bare .db and is no longer read)",
                    code="restore.not_a_backup", argv=argv, capsys=capsys)
    with pytest.raises(RestoreRefused) as refused:
        check_backup(src, db)
    assert refused.value.message.code == "restore.is_database"


def test_restore_with_uncheckpointed_wal(tmp_path, capsys, in_tmp):         # Review Focus 2
    """Another connection wrote to the current database after its last checkpoint and is still
    open: the restored SSOT holds exactly the backup's events (the old -wal is not applied to
    it), and the replaced database keeps those writes."""
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    writer = EventLog(db)
    try:
        writer._con.execute("PRAGMA wal_autocheckpoint=0")
        ingest_copy(FIX / LORA, source="perplexity", log=writer, now=ING)
        assert Path(f"{db}-wal").stat().st_size > 0
        rc, _ = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
        assert rc == 0
        wal = Path(f"{db}-wal")
        assert not wal.exists() or wal.stat().st_size == 0
        with closing(EventLog(db)) as log:
            assert [e.id for e in log.read()] == [r[1] for r in _rows(src, "events")]
    finally:
        writer.close()
    with closing(EventLog(_old(db), readonly=True)) as old:
        assert len(old.document_ids()) == 2


def test_restore_names_unknown_sinks_and_only_current_chats(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    first, second = _chats(db)
    one = tmp_path / "one" / "spine.db"
    one.parent.mkdir()
    with closing(EventLog(one)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
        (base,) = log.document_ids()
        fp = content_fingerprint(log.event_ids_for_document(base))
    with closing(ApprovalStore(one)) as approvals:
        approvals.set(Approval("main", base, "approved", fp, ING))
        approvals.set(Approval("old-wiki", base, "approved", fp, ING))
    with closing(CursorStore(one)) as cursor:
        cursor.set("hindsight", "knowledge", 3)
        cursor.set("hindsight", "otherbank", 3)
        cursor.set("wiki", str((tmp_path / "wiki").resolve()), 3)
        cursor.set("radar", "", 3)
    src = _backup_of(one, tmp_path / "b" / "copy.db")
    cfg = toml(tmp_path, ONE_SINK + WIKI)
    lora = second if first == base else first
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--config", str(cfg), capsys=capsys)
    assert rc == 2
    assert lines[4:] == [
        "deleted again: 1 (gone)",                  # listed in the current database only
        f"only in the current database: 1 chats ({lora}) — gone from the SSOT afterwards; they "
        f"come back only if their source files are still there; one that does not may still be "
        f"in the sinks and can then no longer be deleted (neither from the app nor with spine "
        f"delete): delete a sensitive one before restoring",
        "unknown sinks: hindsight/otherbank, old-wiki, radar — is this a backup of another "
        "instance?",
        "re-run with --yes to restore"]


def test_restore_records_its_run_in_the_new_database(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    assert main(["restore", str(_zip(src)), "--db", str(db), "--yes"]) == 0
    with closing(RunLog(db, readonly=True)) as runlog:
        (run,) = [r for r in runlog.last(10) if r.command == "restore"]
    assert run.rc == 0 and run.finished_at is not None
    assert run.details == {"restore": {"from": str(_zip(src)), "parts": ["db"], "chats": 2,
                                       "events": _count(src, "events"), "deleted_again": 0}}
    with closing(RunLog(_old(db), readonly=True)) as runlog:
        assert [r for r in runlog.last(10) if r.command == "restore"] == []


def test_restore_keeps_the_mode_of_the_database(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    db.chmod(0o600)
    assert main(["restore", str(_zip(src)), "--db", str(db), "--yes"]) == 0
    assert db.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("yes", [[], ["--yes"]])
def test_restore_refuses_a_database_in_use(tmp_path, capsys, in_tmp, yes, monkeypatch):
    """A current database that is locked is not an unreadable one: restoring over it would skip
    catching up its delete list and bring a deleted chat back. Nothing is replaced."""
    monkeypatch.setattr(spine.log, "BUSY_TIMEOUT", 0.05)     # the lock is never released
    db = _ssot(tmp_path)
    first, second = _chats(db)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted(second, ["b1"], LATER)
        log.purge_document(second)
    locker = sqlite3.connect(db, timeout=0)
    try:
        locker.execute("PRAGMA locking_mode=EXCLUSIVE")
        locker.execute("BEGIN EXCLUSIVE")
        rc, lines = _restore(str(_zip(src)), "--db", str(db), *yes, capsys=capsys)
        said = _said(["restore", str(_zip(src)), "--db", str(db), *yes], capsys)
    finally:
        locker.close()
    assert rc == 2
    line = (f"restore failed: the database {db} is in use or cannot be opened: database is "
            f"locked; try again")
    assert lines == [line]
    assert_said(said, "restore.in_use", line)
    assert not _old(db).exists() and not Path(f"{db}.restore-tmp").exists()
    with closing(EventLog(db, readonly=True)) as log:
        assert log.events_for_document(second) == [] and log.is_deleted(second)


def _failing_replace(monkeypatch, *suffixes: str) -> None:
    """os.replace fails for a source path ending in one of `suffixes`."""
    real = os.replace

    def replace(a, b):
        if str(a).endswith(suffixes):
            raise OSError("disk hiccup")
        return real(a, b)

    monkeypatch.setattr(os, "replace", replace)


def test_a_failing_swap_puts_the_old_database_back(tmp_path, capsys, in_tmp, monkeypatch):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    before = _rows(db, "deleted_documents")
    _failing_replace(monkeypatch, ".restore-tmp")
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 2
    assert lines == [f"restore failed: cannot replace {db}: disk hiccup; it was left as it was"]
    assert_said(_said(["restore", str(_zip(src)), "--db", str(db), "--yes"], capsys),
                "restore.failed", lines[0])
    assert _rows(db, "deleted_documents") == before
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("spine.db")) == \
        ["spine.db"]


def test_an_sqlite_failure_of_a_restore_says_its_code(tmp_path, capsys, in_tmp, monkeypatch):
    # A database SQLite cannot use while previewing: `restore failed: <SQLite's reason>`, coded.
    from spine import backup_run
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")

    def broken(*args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(backup_run, "restore_preview", broken)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert (rc, lines) == (2, ["restore failed: disk I/O error"])
    assert_said(_said(["restore", str(_zip(src)), "--db", str(db)], capsys), "restore.failed",
                "restore failed: disk I/O error")


def test_a_swap_that_cannot_be_rolled_back_keeps_both_files(tmp_path, capsys, in_tmp,
                                                           monkeypatch):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    old, tmp = _old(db), Path(f"{db}.restore-tmp")
    _failing_replace(monkeypatch, ".restore-tmp", ".before-restore")
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 2
    assert lines == [f"restore failed: replacing {db} failed halfway (disk hiccup) and it could "
                     f"not be moved back (disk hiccup): the old database is {old}, the restored "
                     f"one {tmp}"]
    assert not db.exists()
    assert _rows(tmp, "events") == _rows(src, "events")
    assert _rows(old, "events") == _rows(src, "events")      # the backup was made from it


def _restore_temp_files(folder: Path) -> list[str]:
    """What a restore of `folder`/spine.db may leave beside it: its copy and the temp files of
    replace_atomically that make the copy."""
    return sorted(p.name for p in folder.iterdir()
                  if p.name.startswith(("spine.db.restore-tmp", ".spine.db.restore-tmp.")))


def test_an_interrupt_during_the_copy_stops_it_between_steps(tmp_path, monkeypatch):
    """The restore copies in steps, and a SIGTERM (KeyboardInterrupt) is handled after a step,
    not only after the whole copy: the copy stops, nothing of it is left, the database is as it
    was."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    before = db.read_bytes()
    steps = []

    def step(status, remaining, total):
        steps.append(remaining)
        if len(steps) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(backup, "RESTORE_STEP_PAGES", 1)
    monkeypatch.setattr(backup, "_between_steps", step)
    with pytest.raises(KeyboardInterrupt):
        backup.restore_database(src, db, None)
    assert len(steps) == 2 and steps[-1] > 0                 # stopped in the middle of the copy
    assert db.read_bytes() == before
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


def test_backup_copies_in_one_step(tmp_path, monkeypatch):
    """`spine backup` copies a database that may be written meanwhile: in one step, since a copy
    in steps starts over whenever another connection writes it."""
    from spine import backup

    db = _ssot(tmp_path)
    monkeypatch.setattr(backup, "_between_steps", lambda *a: pytest.fail("copied in steps"))
    backup.backup_database(db, tmp_path / "copy.db")
    assert _rows(tmp_path / "copy.db", "events") == _rows(db, "events")


def _stale_restore_files(folder: Path) -> Path:
    """Write what a restore killed by SIGKILL may leave beside spine.db in `folder`, and return
    an unrelated file there that must stay (its name only starts like a temp file of the copy)."""
    for name in ("spine.db.restore-tmp", "spine.db.restore-tmp-wal",
                 ".spine.db.restore-tmp.x1y2.tmp"):
        (folder / name).write_bytes(b"SQLite format 3\x00")
    unrelated = folder / ".spine.db.restore-tmp-old.x1y2.tmp"
    unrelated.write_text("unrelated", encoding="utf-8")
    return unrelated


def test_restore_removes_what_a_killed_restore_left(tmp_path, capsys, in_tmp):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    unrelated = _stale_restore_files(tmp_path)
    rc, _ = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert _restore_temp_files(tmp_path) == []
    assert unrelated.read_text(encoding="utf-8") == "unrelated"


def test_remove_restore_leftovers_without_any(tmp_path):
    from spine.backup import remove_restore_leftovers

    remove_restore_leftovers(tmp_path / "spine.db")             # nothing there: no error
    remove_restore_leftovers(tmp_path / "missing" / "spine.db")  # not even the folder


def _interrupt_after_replace(monkeypatch, done: callable) -> None:
    """os.replace(a, b) does the replace, then raises KeyboardInterrupt if done(a, b): a SIGTERM
    that arrives right after it returned."""
    real = os.replace

    def replace(a, b):
        real(a, b)
        if done(Path(a), Path(b)):
            raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", replace)


def test_an_interrupt_right_after_the_swap_is_too_late_to_cancel(tmp_path, monkeypatch):
    """The copy is in place: the restore is done, and a retry would move it onto the only copy of
    the old database."""
    from spine import backup

    db, src = _restored_one_chat(tmp_path)
    original = _rows(db, "events")
    _interrupt_after_replace(monkeypatch, lambda a, b: a.name == "spine.db.restore-tmp"
                             and b == db)
    try:
        preview = backup.restore_database(src, db, None)
    except KeyboardInterrupt:       # as it is, it would end the whole test run
        pytest.fail("the restore was cancelled after the swap")
    with closing(spine.log.connect(src, "", readonly=True)) as con:
        assert preview.backup == _counts(con)
    assert _rows(db, "events") == _rows(src, "events")
    assert _rows(_old(db), "events") == original
    assert _restore_temp_files(tmp_path) == []


def test_an_interrupt_right_after_moving_the_database_aside_moves_it_back(tmp_path,
                                                                          monkeypatch):
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    before = _rows(db, "deleted_documents")
    _interrupt_after_replace(monkeypatch, lambda a, b: a == db and b == _old(db))
    with pytest.raises(KeyboardInterrupt):
        backup.restore_database(src, db, None)
    assert _rows(db, "deleted_documents") == before
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


def _restored_one_chat(tmp_path) -> tuple[Path, Path]:
    """The SSOT (2 chats) and a backup with one chat, which differs from it."""
    db = _ssot(tmp_path)
    one = tmp_path / "one" / "spine.db"
    one.parent.mkdir()
    with closing(EventLog(one)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    return db, _backup_of(one, tmp_path / "b" / "one.db")


@pytest.mark.skipif(os.name != "posix", reason="no SIGTERM handler on Windows")
def test_cli_a_sigterm_after_the_restore_returned_is_ignored(tmp_path, capsys, in_tmp,
                                                             monkeypatch):
    """A SIGTERM once restore_database returned (the app's Cancel came too late) neither
    cancels nor ends the command: the database is replaced, so it is recorded and `restored …`,
    rc 0. Afterwards the earlier handler is back."""
    import signal

    from spine import cli

    db, src = _restored_one_chat(tmp_path)
    real = cli.record_restore

    def record_restore(*args, **kwargs):
        handler = signal.getsignal(signal.SIGTERM)
        if handler is not signal.SIG_IGN:
            assert callable(handler), f"a SIGTERM now would end the command ({handler})"
            try:
                handler(signal.SIGTERM, None)
            except KeyboardInterrupt:
                pytest.fail("a SIGTERM after the restore cancels it")
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "record_restore", record_restore)
    before = signal.getsignal(signal.SIGTERM)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert signal.getsignal(signal.SIGTERM) == before
    assert rc == 0
    assert lines[-2:] == [f"restored db from {_zip(src)}",
                          f"the replaced database is {_old(db)}"]
    assert _rows(db, "events") == _rows(src, "events")
    with closing(RunLog(db, readonly=True)) as runlog:
        assert [r.command for r in runlog.last(1)] == ["restore"]


def _removing_the_copy_in_the_catch_up(monkeypatch, db: Path) -> None:
    """Something removes the copy (remove_restore_leftovers of an app started meanwhile) before
    the delete list is caught up in it, which would create an empty database in its place."""
    from spine import backup

    real = backup._catch_up_deletions

    def catch_up(copy, current):
        backup.remove_restore_leftovers(db)
        real(copy, current)

    monkeypatch.setattr(backup, "_catch_up_deletions", catch_up)


def test_a_copy_removed_during_the_restore_is_not_swapped_in(tmp_path, monkeypatch):
    """The copy goes while the delete list is caught up in it: the restore fails
    (restore.copy_removed), the database stays as it was."""
    from spine import backup
    from spine.messages import Message

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    before = db.read_bytes()
    _removing_the_copy_in_the_catch_up(monkeypatch, db)
    with pytest.raises(backup.RestoreRefused) as refused:
        backup.restore_database(src, db, None)
    assert refused.value.message == Message("restore.copy_removed",
                                            {"path": f"{db}.restore-tmp"})
    assert db.read_bytes() == before
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


def test_cli_a_copy_removed_during_the_restore_says_its_code(tmp_path, capsys, in_tmp,
                                                            monkeypatch):
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    before = db.read_bytes()
    _removing_the_copy_in_the_catch_up(monkeypatch, db)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    line = f"restore failed: {db}.restore-tmp was removed during the restore; try again"
    assert (rc, lines) == (2, [line])
    assert_said(_said(["restore", str(_zip(src)), "--db", str(db), "--yes"], capsys),
                "restore.copy_removed", line)
    assert db.read_bytes() == before


def test_a_database_removed_before_it_is_moved_aside_is_not_replaced_by_an_earlier_one(
        tmp_path, monkeypatch):
    """The database goes (removed from outside) right before the restore moves it aside: the
    move fails, and the `.before-restore` of an earlier restore is not taken for it."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    _old(db).write_bytes(b"an earlier restore")
    real = os.replace

    def replace(a, b):
        if Path(a) == db and Path(b) == _old(db):
            os.remove(db)
        return real(a, b)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(FileNotFoundError):
        backup.restore_database(src, db, None)
    assert not db.exists()
    assert _old(db).read_bytes() == b"an earlier restore"
    assert _restore_temp_files(tmp_path) == []


def test_a_copy_removed_before_the_swap_and_an_interrupt_is_no_success(tmp_path, monkeypatch):
    """The copy goes after it was checked (a sweep), and an interrupt comes before the database
    is moved aside: the copy is not in place, so the restore is cancelled, not done."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    before = db.read_bytes()
    real = os.replace

    def replace(a, b):
        if Path(a) == db and Path(b) == _old(db):
            backup.remove_restore_leftovers(db)
            raise KeyboardInterrupt
        return real(a, b)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(KeyboardInterrupt):
        backup.restore_database(src, db, None)
    assert db.read_bytes() == before
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


@pytest.mark.skipif(os.name != "posix", reason="symlinks")
def test_remove_restore_leftovers_through_a_symlinked_copy(tmp_path):
    """replace_atomically writes `<db>.restore-tmp` through a symlink beside the file it points
    to: its temp files are found there, not beside the link."""
    from spine.backup import remove_restore_leftovers

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (tmp_path / "spine.db.restore-tmp").symlink_to(elsewhere / "copy.db")
    temp = elsewhere / ".copy.db.x1y2.tmp"
    temp.write_bytes(b"SQLite format 3\x00")
    remove_restore_leftovers(tmp_path / "spine.db")
    assert not (tmp_path / "spine.db.restore-tmp").is_symlink()
    assert not temp.exists()


def test_restore_preview_names_incomplete_deletions(tmp_path, capsys, in_tmp):
    """A chat on the current delete list whose events are still there (a sink has not deleted
    it) has its own line, after the chats deleted again. Restored from a backup that lacks the
    chat, it stays on the delete list without its events, where spine delete still finishes
    it."""
    db = _ssot(tmp_path)
    first, second = _chats(db)
    one = tmp_path / "one" / "spine.db"
    one.parent.mkdir()
    with closing(EventLog(one)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
        (base,) = log.document_ids()
    lora = second if first == base else first
    src = _backup_of(one, tmp_path / "b" / "one.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted(lora, ["b1"], LATER)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert rc == 2
    assert lines[4:] == [
        f"deleted again: 2 (gone, {lora})",
        f"deletion incomplete: 1 chats ({lora}) — finish it with spine delete before restoring; "
        f"afterwards it stays on the delete list until spine delete finishes it, without its "
        f"events if the backup lacks the chat (the app then no longer lists it)",
        "re-run with --yes to restore"]
    assert main(["restore", str(_zip(src)), "--db", str(db), "--yes"]) == 0
    with closing(EventLog(db, readonly=True)) as log:
        assert log.events_for_document(lora) == []
        assert log.get_deleted(lora).branch_ids == ("b1",)


def test_restore_preview_without_incomplete_deletions_has_no_such_line(tmp_path, capsys, in_tmp):
    """A chat deleted completely (no events left) is deleted again, not incomplete."""
    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    rc, lines = _restore(str(_zip(src)), "--db", str(db), capsys=capsys)
    assert rc == 2
    assert not any(line.startswith("deletion incomplete") for line in lines)


class _NoRunLog:
    def __init__(self, *args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")


def test_a_run_log_that_cannot_be_written_after_the_restore_is_no_failure(tmp_path, capsys,
                                                                          in_tmp, monkeypatch):
    """The database is replaced already: a run record that cannot be written is a line after
    the success line, rc 0 (a retry would move the restored database onto the only copy of the
    original)."""
    from spine import backup_run

    db = _ssot(tmp_path)
    one = tmp_path / "one" / "spine.db"
    one.parent.mkdir()
    with closing(EventLog(one)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    src = _backup_of(one, tmp_path / "b" / "one.db")
    original = _rows(db, "events")
    monkeypatch.setattr(backup_run, "RunLog", _NoRunLog)
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0
    assert lines[-3:] == [f"restored db from {_zip(src)}",
                          f"the replaced database is {_old(db)}",
                          "the run could not be recorded: disk I/O error"]
    assert _rows(db, "events") == _rows(src, "events")
    assert _rows(_old(db), "events") == original


def test_a_run_log_that_cannot_be_written_after_the_backup_is_no_failure(tmp_path, capsys,
                                                                         monkeypatch, in_tmp):
    """The copy is made: a run record that cannot be written is a line after the success line,
    rc 0 (the app would otherwise throw the good copy away)."""
    from spine import cli

    db = _ssot(tmp_path)
    out = tmp_path / "copy.zip"
    monkeypatch.setattr(cli, "RunLog", _NoRunLog)
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db), "--only", "db"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"backup: {out} chats=2 events={_count(db, 'events')} approvals=1 "
        f"bytes={out.stat().st_size}",
        "the run could not be recorded: disk I/O error"]
    assert _rows(_db_of(out, tmp_path), "events") == _rows(db, "events")


# The child of the SIGTERM test: `spine restore` whose copy (or swap) stops at one point, writes
# the file argv[1] there and waits for the signal.
_CHILD = """
import os, sys, time
from pathlib import Path
import spine.backup as backup
from spine.cli import main

ready, where, argv = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]

def wait():
    ready.write_text("waiting")
    while True:
        time.sleep(0.05)

if where == "copy":
    real = backup.write_output
    def write_output(out, fill):
        def slow(temp):
            fill(temp)
            wait()
        real(out, slow)
    backup.write_output = write_output
else:
    real_replace = os.replace
    def replace(a, b):
        if str(a).endswith("spine.db-wal"):        # after the database was moved aside
            wait()
        return real_replace(a, b)
    os.replace = replace
sys.exit(main(argv))
"""


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM ends a Windows process at once")
@pytest.mark.parametrize("where", ["copy", "swap"])
def test_sigterm_during_the_restore_leaves_the_database_as_it_was(tmp_path, where):
    """The app's Cancel terminates the job's child: the restore's cleanup runs (no temp
    file of the copy is left beside the database) or its swap is rolled back, rc 130."""
    import signal
    import subprocess
    import sys
    import time

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    before = db.read_bytes()
    names = sorted(p.name for p in tmp_path.iterdir())
    script = tmp_path / "child.py"
    script.write_text(_CHILD, encoding="utf-8")
    ready = tmp_path / "b" / "ready"
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": str(root)}
    child = subprocess.Popen([sys.executable, str(script), str(ready), where, "restore",
                              str(_zip(src)), "--db", str(db), "--yes"], cwd=tmp_path / "b",
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 30
        while not ready.exists():
            assert child.poll() is None, child.stdout.read()
            assert time.monotonic() < deadline, "the child never reached its point"
            time.sleep(0.01)
        child.send_signal(signal.SIGTERM)
        out, _ = child.communicate(timeout=30)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
    assert child.returncode == 130, out
    assert out.splitlines()[-1] == "restore cancelled"
    # No temp file of the copy, no spine.db.restore-tmp, no .before-restore; the -wal and
    # -shm a read-only look at the database leaves beside it hold nothing.
    left = {p.name for p in tmp_path.iterdir()} - {"spine.db-wal", "spine.db-shm"}
    assert left == {*names, "child.py"}
    wal = Path(f"{db}-wal")
    assert not wal.exists() or wal.stat().st_size == 0
    assert db.read_bytes() == before
