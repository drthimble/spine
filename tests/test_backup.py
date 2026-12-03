# tests/test_backup.py
import functools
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
from spine.facts.store import Fact, FactStore
from spine.log import EventLog, content_fingerprint
from spine.runlog import RunLog
from spine.sink.cursor import CursorStore
from spine.messages import MESSAGES_ENV
from tests.cli_helpers import ONE_SINK, WIKI, assert_said, toml
from tests.enrich_helpers import put_enrichment
from tests.helpers import AUTHOR_LINE, ingest_copy, read_events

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
    with closing(spine.log.connect(db, readonly=True)) as con:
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
    with closing(FactStore(db)) as facts:
        for doc, key in ((first, "a"), (second, "b")):
            facts.put("facts", Fact(doc, "2026-11-30", "t", "port", key, "1", "s", "confirmed",
                                    "observed"))
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log, closing(EnrichStore(db)) as enrich, \
            closing(ApprovalStore(db)) as approvals, closing(FactStore(db)) as facts:
        delete_document(second, log=log, sinks=[], deleted_at=LATER, enrichments=enrich,
                        approvals=approvals, facts=facts)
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
    with closing(FactStore(db, readonly=True)) as facts:
        assert [e.fact.document_id for e in facts.unassigned("facts")] == [first]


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
def test_restore_refuses_a_jsonl_dump(tmp_path, capsys, in_tmp, yes):
    db = _ssot(tmp_path)
    dump = tmp_path / "dump.jsonl"
    assert main(["export", str(dump), "--db", str(db)]) == 0
    before = db.read_bytes()
    argv = (str(dump), "--db", str(db), *yes)
    rc, lines = _restore(*argv, capsys=capsys)
    _assert_refused(db, before, rc, lines,
                    f"restore failed: {dump} is no Spine backup (a zip made by spine backup)",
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
                    f"restore failed: {src} is no Spine backup (a zip made by spine backup)",
                    code="restore.not_a_backup", argv=argv, capsys=capsys)
    with pytest.raises(RestoreRefused) as refused:
        check_backup(src, db)
    assert refused.value.message.code == "restore.is_database"


def test_restore_with_uncheckpointed_wal(tmp_path, capsys, in_tmp):
    """Another connection wrote to the current database after its last checkpoint and is still
    open, but reads nothing: the checkpoint empties the -wal, the restored SSOT holds exactly
    the backup's events, and the replaced database keeps those writes."""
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
            assert [e.id for e in read_events(log)] == [r[1] for r in _rows(src, "events")]
    finally:
        writer.close()
    with closing(EventLog(_old(db), readonly=True)) as old:
        assert len(old.document_ids()) == 2


def test_restore_while_a_reader_blocks_the_checkpoint(tmp_path, capsys, in_tmp, monkeypatch):
    """A reader holds a snapshot, so the checkpoint cannot empty the -wal of the current
    database: that -wal moves along with it, so it is not applied to the restored SSOT (which
    holds exactly the backup's events), and the replaced database keeps the writes it holds."""
    # the checkpoint gives up after 0.1 s instead of sqlite3's default 5 s
    monkeypatch.setattr(sqlite3, "connect", functools.partial(sqlite3.connect, timeout=0.1))
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    writer = EventLog(db)
    reader = sqlite3.connect(db)
    try:
        writer._con.execute("PRAGMA wal_autocheckpoint=0")
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM events").fetchall()     # holds a snapshot
        ingest_copy(FIX / LORA, source="perplexity", log=writer, now=ING)
        assert Path(f"{db}-wal").stat().st_size > 0
        rc, _ = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
        assert rc == 0
        assert Path(f"{_old(db)}-wal").stat().st_size > 0             # not emptied, moved along
    finally:
        reader.close()
        writer.close()
    with closing(EventLog(db)) as log:
        assert [e.id for e in read_events(log)] == [r[1] for r in _rows(src, "events")]
    with closing(EventLog(_old(db), readonly=True)) as old:
        assert len(old.document_ids()) == 2


def test_restore_over_orphan_side_files(tmp_path, capsys, in_tmp):
    """The database is gone but its -wal is still there: the restore removes that -wal, so it
    is not applied to the restored SSOT."""
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    writer = EventLog(db)
    try:
        writer._con.execute("PRAGMA wal_autocheckpoint=0")
        ingest_copy(FIX / LORA, source="perplexity", log=writer, now=ING)
        wal = Path(f"{db}-wal").read_bytes()
    finally:
        writer.close()
    db.unlink()
    for side in ("-wal", "-shm"):
        Path(f"{db}{side}").unlink(missing_ok=True)
    Path(f"{db}-wal").write_bytes(wal)                  # an orphan -wal, no database
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--yes", capsys=capsys)
    assert rc == 0, lines
    with closing(EventLog(db)) as log:
        assert [e.id for e in read_events(log)] == [r[1] for r in _rows(src, "events")]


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
        cursor.set("hindsight", "main/knowledge", 3)
        cursor.set("hindsight", "other/knowledge", 3)     # the same bank on another server
        cursor.set("wiki", str((tmp_path / "wiki").resolve()), 3)
        cursor.set("radar", "", 3)
    src = _backup_of(one, tmp_path / "b" / "copy.db")
    cfg = toml(tmp_path, AUTHOR_LINE + ONE_SINK + WIKI)
    lora = second if first == base else first
    rc, lines = _restore(str(_zip(src)), "--db", str(db), "--config", str(cfg), capsys=capsys)
    assert rc == 2
    assert lines[4:] == [
        "deleted again: 1 (gone)",                  # listed in the current database only
        f"only in the current database: 1 chats ({lora}) — gone from the SSOT afterwards; they "
        f"come back only if their source files are still there; one that does not may still be "
        f"in the sinks and can then no longer be deleted (neither from the app nor with spine "
        f"delete): delete a sensitive one before restoring",
        "unknown sinks: hindsight/other/knowledge, old-wiki, radar — is this a backup of another "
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


def _restore_temp_files(folder: Path) -> list[str]:
    """What a restore of `folder`/spine.db may leave beside it: its copy and the temp files of
    replace_atomically that make the copy."""
    return sorted(p.name for p in folder.iterdir()
                  if p.name.startswith(("spine.db.restore-tmp", ".spine.db.restore-tmp.")))


def test_restore_database_moves_the_database_back_when_the_swap_fails(tmp_path, monkeypatch):
    """The copy cannot take the place of the database once that was moved aside: the database
    (with its side files) is moved back, the copy goes, and the error is raised as it was."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    events, deleted = _rows(db, "events"), _rows(db, "deleted_documents")
    tmp = Path(f"{db}.restore-tmp")
    journal = Path(f"{db}-journal")
    real, real_checkpoint = os.replace, backup._checkpoint

    def checkpoint(path):
        real_checkpoint(path)
        journal.write_bytes(b"side file")     # past the checkpoint, which would remove a real one

    def replace(a, b):
        if Path(a) == tmp and Path(b) == db:
            raise OSError("disk hiccup")
        return real(a, b)

    monkeypatch.setattr(backup, "_checkpoint", checkpoint)
    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(OSError, match="^disk hiccup$"):
        backup.restore_database(src, db, None)
    assert journal.read_bytes() == b"side file"
    assert not Path(f"{_old(db)}-journal").exists()
    journal.unlink()                        # no hot journal for the reads below
    assert (_rows(db, "events"), _rows(db, "deleted_documents")) == (events, deleted)
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


def test_restore_database_leaves_the_database_when_it_fails_before_moving_it(tmp_path,
                                                                            monkeypatch):
    """Catching up the delete list in the copy fails: the database stays where and as it was,
    the copy goes, and the error is raised as it was."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    before = db.read_bytes()

    def catch_up(copy, current):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(backup, "_catch_up_deletions", catch_up)
    with pytest.raises(sqlite3.OperationalError, match="^disk I/O error$"):
        backup.restore_database(src, db, None)
    assert db.read_bytes() == before
    assert _restore_temp_files(tmp_path) == []
    assert not _old(db).exists()


def test_restore_database_replaces_the_side_files_of_an_earlier_replaced_database(tmp_path):
    """Side files an earlier `.before-restore` database left are removed before the current
    database takes its place, so they are not applied to it."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    deleted = _rows(db, "deleted_documents")
    _old(db).write_bytes(b"an earlier replaced database")
    for side in ("-wal", "-shm", "-journal"):
        Path(f"{_old(db)}{side}").write_bytes(b"stale")
    backup.restore_database(src, db, None)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(_old(db).name)] == [
        _old(db).name]
    assert _rows(_old(db), "deleted_documents") == deleted


def test_restore_database_overwrites_a_leftover_copy(tmp_path):
    """A copy an earlier restore left (`<db>.restore-tmp` and its side files) is no obstacle."""
    from spine import backup

    db = _ssot(tmp_path)
    src = _backup_of(db, tmp_path / "b" / "copy.db")
    with closing(EventLog(db)) as log:
        log.mark_deleted("later", ["later"], LATER)        # differs from the backup
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(f"{db}.restore-tmp{suffix}").write_bytes(b"garbage")
    backup.restore_database(src, db, None)
    assert _rows(db, "events") == _rows(src, "events")
    assert ("later", '["later"]', LATER) in _rows(db, "deleted_documents")
    assert _restore_temp_files(tmp_path) == []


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
