# tests/test_ingest.py
from pathlib import Path
from spine.ingest import ingest_path, IngestSummary
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
NOW = "2026-06-05T10:00:00+00:00"

def test_ingest_single_file_reports_new_counts(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_path(FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md",
                    source="perplexity", log=log, now=NOW)
    assert s.n_files == 1
    assert s.n_new == 4 and s.n_duplicate == 0 and s.n_rejected == 0
    log.close()

def test_ingest_rejects_non_perplexity_without_writing(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# Not perplexity\njust text", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(bad, source="perplexity", log=log, now=NOW)
    assert s.n_rejected == 1 and s.n_new == 0
    assert log.stats()["count"] == 0
    assert s.rejected[0][0].endswith("bad.md")
    log.close()

def test_ingest_directory_processes_all_md(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_path(FIX, source="perplexity", log=log, now=NOW)
    assert s.n_files == 4
    assert s.n_new > 0 and s.n_rejected == 0
    log.close()
