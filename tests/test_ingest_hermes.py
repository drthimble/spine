# tests/test_ingest_hermes.py
from pathlib import Path

from spine.normalizer.hermes import HermesNormalizer
from spine.cli import main
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id

FIX = Path(__file__).parent / "fixtures" / "hermes"
ING = "2026-06-24T00:00:00+00:00"
MULTI = "session_export_multi.jsonl"
DOC_A = compute_document_id("hermes", "20260604_080000_ddd444")
DOC_B = compute_document_id("hermes", "20260604_090000_eee555")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return build_events(HermesNormalizer().parse(FIX / name, text), ING)


def test_multi_session_yields_one_document_each():
    evs = _events(MULTI)
    assert {e.document_id for e in evs} == {DOC_A, DOC_B}
    assert len(evs) == 4                                   # 2 turns x 2 sessions
    # the truncated third line is skipped, not raised
    assert compute_document_id("hermes", "20260604_100000_fff666") not in {
        e.document_id for e in evs}


def test_each_session_is_an_independent_chain():
    evs = _events(MULTI)
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2                                 # one root per session


def test_empty_session_yields_nothing():
    # a session whose every message is dropped produces no events (no crash).
    text = ('{"session": {"id": "sX", "source": "cron"}, "messages": '
            '[{"id": 1, "role": "session_meta", "content": null}, '
            '{"id": 2, "role": "tool", "content": "x", "tool_name": "t"}]}')
    assert list(HermesNormalizer().parse(None, text)) == []


def test_dir_scan_uses_narrow_glob(tmp_path):
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(FIX, source="hermes", log=log, now=ING)
    # only session_export_multi.jsonl matches files_glob; linear/messy/attachment ignored.
    assert summary.n_files == 1
    assert summary.n_new == 4
    log.close()


def test_reingest_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / MULTI, source="hermes", log=log, now=ING)
    s2 = ingest_path(FIX / MULTI, source="hermes", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / MULTI), "--source", "hermes", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "hermes" in out
