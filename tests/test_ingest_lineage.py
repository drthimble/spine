# tests/test_ingest_lineage.py
import pytest
from spine.schema import RawEvent, NormalizationError
from spine.ingest import build_events

ING = "2026-06-06T00:00:00+00:00"


def _raw(key, parent_key, content, document_id="perplexity:abc", role="user"):
    return RawEvent(source="perplexity", document_id=document_id, role=role, content=content,
                    ts=None, ts_source="ingest", meta={}, key=key, parent_key=parent_key)


def test_linear_chain_threads_prev_id():
    evs = build_events([_raw("0", None, "Q"), _raw("1", "0", "A", role="assistant")], ING)
    assert evs[0].prev_id is None
    assert evs[1].prev_id == evs[0].id


def test_tree_two_children_share_parent():
    nodes = [_raw("0", None, "Q"),
             _raw("1", "0", "A1", role="assistant"),
             _raw("2", "0", "A2", role="assistant")]
    evs = build_events(nodes, ING)
    assert evs[1].prev_id == evs[0].id and evs[2].prev_id == evs[0].id
    assert evs[1].id != evs[2].id            # different content -> different identity


def test_split_two_conversations_have_independent_roots():
    nodes = [_raw("a", None, "Q1", document_id="perplexity:d1"),
             _raw("b", None, "Q2", document_id="perplexity:d2")]
    evs = build_events(nodes, ING)
    assert evs[0].prev_id is None and evs[1].prev_id is None
    assert evs[0].document_id == "perplexity:d1" and evs[1].document_id == "perplexity:d2"


def test_full_document_is_single_role_none_node():
    evs = build_events([_raw("0", None, "A whole document.", role=None)], ING)
    assert len(evs) == 1 and evs[0].role is None and evs[0].prev_id is None


def test_dangling_parent_key_raises():
    with pytest.raises(NormalizationError):
        build_events([_raw("1", "0", "orphan")], ING)


def test_duplicate_key_raises():
    with pytest.raises(NormalizationError):
        build_events([_raw("0", None, "Q"), _raw("0", None, "dup")], ING)


def test_child_document_id_must_match_parent():
    nodes = [_raw("0", None, "Q", document_id="perplexity:d1"),
             _raw("1", "0", "A", document_id="perplexity:d2")]
    with pytest.raises(NormalizationError):
        build_events(nodes, ING)
