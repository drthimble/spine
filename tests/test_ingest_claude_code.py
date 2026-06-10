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
