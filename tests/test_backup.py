# tests/test_backup.py
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from spine.approvals import Approval, ApprovalStore
from spine.backup import SsotCounts, backup_database, ssot_counts
from spine.cli import main
from spine.log import EventLog, content_fingerprint
from spine.runlog import RunLog
from spine.sink.cursor import CursorStore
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


def test_ssot_counts_of_a_database_without_some_tables(tmp_path):
    """A missing table counts 0; the file is opened read-only and not altered."""
    db = tmp_path / "old.db"
    with closing(EventLog(db)) as log:
        ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    before = db.read_bytes()
    counts = ssot_counts(db)
    assert counts.chats == 1 and counts.events > 0 and counts.approvals == 0
    assert counts.newest_ts == _newest(db)
    assert db.read_bytes() == before


def test_ssot_counts_of_an_empty_database(tmp_path):
    db = tmp_path / "empty.db"
    sqlite3.connect(db).close()
    assert ssot_counts(db) == SsotCounts(chats=0, events=0, approvals=0, newest_ts=None)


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


def test_cli_backup_prints_one_line(tmp_path, capsys):
    db = _ssot(tmp_path)
    out = tmp_path / "copy.db"
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 0
    n_events = _count(db, "events")
    assert capsys.readouterr().out.splitlines() == [
        f"backup: {out} chats=2 events={n_events} approvals=1 bytes={out.stat().st_size}"]


@pytest.mark.parametrize("through_a_link", [False, True])
def test_backup_refuses_the_database_itself(tmp_path, capsys, through_a_link):
    db = _ssot(tmp_path)
    out = db
    if through_a_link:
        out = tmp_path / "latest.db"
        out.symlink_to(db)
    before = db.read_bytes()
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"backup failed: {out} is the database {db}"]
    assert db.read_bytes() == before


def test_backup_without_database(tmp_path, capsys):
    db = tmp_path / "none.db"
    out = tmp_path / "copy.db"
    assert main(["backup", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"backup failed: no database at {db}"]
    assert not db.exists() and not out.exists()


def test_backup_into_a_missing_folder_is_one_line(tmp_path, capsys):
    db = _ssot(tmp_path)
    out = tmp_path / "no" / "copy.db"
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith(f"backup failed: cannot write {out}: ")
    assert not out.parent.exists()


def test_a_failing_copy_is_a_backup_failure(tmp_path, monkeypatch, capsys):
    """An SQLite error while the copy is written (a full USB stick) is one `backup failed:`
    line naming both files, not a broken SSOT; an earlier backup stays, no temp file is left
    and no run is recorded."""
    from spine import backup

    db = _ssot(tmp_path)
    out = tmp_path / "stick" / "copy.db"
    out.parent.mkdir()
    out.write_text("old\n", encoding="utf-8")

    def disk_full(con):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(backup, "_counts", disk_full)     # runs on the copy, after backup()
    capsys.readouterr()
    assert main(["backup", str(out), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"backup failed: copying {db} to {out}: database or disk is full"]
    assert list(out.parent.iterdir()) == [out]
    assert out.read_text(encoding="utf-8") == "old\n"
    with closing(RunLog(db, readonly=True)) as runlog:
        assert [r for r in runlog.last(10) if r.command == "backup"] == []


def test_backup_records_a_finished_run(tmp_path):
    db = _ssot(tmp_path)
    out = tmp_path / "copy.db"
    assert main(["backup", str(out), "--db", str(db)]) == 0
    with closing(RunLog(db, readonly=True)) as runlog:
        (run,) = [r for r in runlog.last(10) if r.command == "backup"]
    assert run.rc == 0 and run.finished_at is not None
    assert run.details == {"backup": {"out": str(out), "chats": 2,
                                      "events": _count(db, "events")}}
    with closing(RunLog(out, readonly=True)) as runlog:
        assert [r for r in runlog.last(10) if r.command == "backup"] == []
