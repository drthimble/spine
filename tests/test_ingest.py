# tests/test_ingest.py
from pathlib import Path
from spine.ingest import ingest_path, IngestSummary
from spine.log import EventLog

FIX = Path(__file__).parent / "fixtures" / "perplexity"
FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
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


ING = "2026-06-06T00:00:00+00:00"


def test_ingest_dir_finds_conversations_json_only(tmp_path):
    # ChatGPT export = a conversations.json in a folder with junk siblings.
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (tmp_path / "conversations.json").write_text(src, encoding="utf-8")
    (tmp_path / "user.json").write_text('{"email": "x"}', encoding="utf-8")  # junk sibling
    log = EventLog(tmp_path / "db")
    summary = ingest_path(tmp_path, source="chatgpt", log=log, now=ING)
    log.close()
    assert summary.n_files == 1        # only conversations.json discovered
    assert summary.n_rejected == 0     # junk sibling not picked up
    assert summary.n_new > 0


def test_ingest_dir_still_globs_md_for_perplexity(tmp_path):
    log = EventLog(tmp_path / "db")
    summary = ingest_path(FIX, source="perplexity", log=log, now=ING)
    log.close()
    assert summary.n_files == 4        # 4 .md fixtures, *.md glob unchanged


def test_ingest_missing_path_is_rejected_not_crash(tmp_path):
    log = EventLog(tmp_path / "db")
    missing = tmp_path / "does-not-exist.md"
    s = ingest_path(missing, source="perplexity", log=log, now=NOW)
    assert s.n_files == 1 and s.n_rejected == 1 and s.n_new == 0
    assert s.rejected[0][0].endswith("does-not-exist.md")
    assert log.stats()["count"] == 0
    log.close()


def test_ingest_missing_path_strict_raises_normalization_error(tmp_path):
    import pytest
    from spine.schema import NormalizationError
    log = EventLog(tmp_path / "db")
    with pytest.raises(NormalizationError):
        ingest_path(tmp_path / "nope.md", source="perplexity", log=log, strict=True, now=NOW)
    log.close()
