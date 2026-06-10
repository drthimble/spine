# tests/test_ingest_claude_code.py
from collections import Counter
from pathlib import Path

from spine.normalizer.claude_code import ClaudeCodeNormalizer
from spine.cli import main
from spine.ingest import build_events, ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from spine.sink.branches import enumerate_branches

FIX = Path(__file__).parent / "fixtures" / "claude_code"
ING = "2026-06-10T00:00:00+00:00"
FORKS_SID = "77777777-7777-7777-7777-777777777777"
DOC_FORKS = compute_document_id("claude-code", FORKS_SID)


def _events(name):
    text = (FIX / name).read_text(encoding="utf-8")
    raws = ClaudeCodeNormalizer().parse(FIX / name, text)
    return build_events(raws, ING)


def test_forks_one_document_two_branches():
    evs = _events("forks.jsonl")
    assert {e.document_id for e in evs} == {DOC_FORKS}
    roots = [e for e in evs if e.prev_id is None]
    assert len(roots) == 1                                  # single user root
    by_prev = Counter(e.prev_id for e in evs if e.prev_id is not None)
    assert max(by_prev.values()) == 2                       # u1 has two assistant children


def test_forks_enumerate_two_branches():
    evs = _events("forks.jsonl")
    branches = enumerate_branches(evs)
    assert len(branches) == 2
    assert {b.turns[-1].content for b in branches} == {"Answer A", "Answer B"}


def test_dir_ingest_finds_sessions_and_rejects_subagents(tmp_path):
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(FIX, source="claude-code", log=log, now=ING)
    # linear.jsonl, messy.jsonl, forks.jsonl accepted; subagents/agent-*.jsonl skipped
    # (foreign sibling in a directory scan -> skipped, not rejected, to keep reports clean)
    assert summary.n_files == 4
    assert summary.n_skipped == 1
    assert summary.n_rejected == 0
    assert any("subagents" in p or "agent-" in p for p in summary.skipped)
    assert summary.n_new > 0
    log.close()


def test_reingest_is_noop(tmp_path):
    log = EventLog(tmp_path / "t.db")
    s1 = ingest_path(FIX / "linear.jsonl", source="claude-code", log=log, now=ING)
    s2 = ingest_path(FIX / "linear.jsonl", source="claude-code", log=log, now=ING)
    assert s1.n_new == 4 and s2.n_new == 0
    log.close()


def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(FIX / "linear.jsonl"), "--source", "claude-code", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "count=4" in out and "claude-code" in out
