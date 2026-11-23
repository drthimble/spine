# tests/test_ingest_hermes_legacy.py
from pathlib import Path

from spine.normalizer.hermes_legacy import HermesLegacyNormalizer
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from tests.helpers import ingest_copy

FIX = Path(__file__).parent / "fixtures" / "hermes_legacy"
ING = "2026-06-24T00:00:00+00:00"
MULTI = "session_export_multi.jsonl"
DOC_A = compute_document_id("hermes", "20260604_080000_ddd444")
DOC_B = compute_document_id("hermes", "20260604_090000_eee555")


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    return build_events(HermesLegacyNormalizer().parse(FIX / name, text), ING)


def test_multi_session_yields_one_document_each():
    evs = _events(MULTI)
    assert {e.document_id for e in evs} == {DOC_A, DOC_B}
    assert len(evs) == 4                                   # 2 turns x 2 sessions


def test_each_session_is_an_independent_chain():
    evs = _events(MULTI)
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 2                                 # one root per session


def test_empty_session_yields_nothing():
    # a session whose every message is dropped produces no events (no crash).
    text = ('{"session": {"id": "sX", "source": "cron"}, "messages": '
            '[{"id": 1, "role": "session_meta", "content": null}, '
            '{"id": 2, "role": "tool", "content": "x", "tool_name": "t"}]}')
    assert list(HermesLegacyNormalizer().parse(None, text)) == []


def test_dir_scan_uses_narrow_glob(tmp_path):
    log = EventLog(tmp_path / "t.db")
    summary = ingest_copy(FIX, source="hermes-legacy", log=log, now=ING)
    # only session_export_multi.jsonl matches files_glob; linear/messy/attachment ignored.
    assert summary.n_files == 1
    assert summary.n_new == 4
    log.close()


def test_a_file_with_a_truncated_line_is_rejected_and_stays(tmp_path):
    """A truncated last line (an export cut off) rejects the whole file: nothing of it is
    appended and the file is not removed, so no session of it is lost."""
    folder = tmp_path / "in"
    folder.mkdir()
    export = folder / MULTI
    export.write_text((FIX / MULTI).read_text(encoding="utf-8")
                      + '{"session": {"id": "20260604_100000_fff666", "source": "cron"\n',
                      encoding="utf-8")
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(folder, source="hermes-legacy", log=log, now=ING)
    assert (summary.n_new, summary.n_removed) == (0, 0)
    ((path, reason),) = summary.rejected
    assert path == str(export)
    assert reason.startswith("lines that are not JSON objects: 1 (first: line 3): ")
    assert export.exists() and log.stats()["count"] == 0
    log.close()
