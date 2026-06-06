# tests/test_sink_branches.py
from spine.sink.branches import enumerate_branches
from spine.schema import RawEvent, finalize

ING = "2026-06-06T00:00:00+00:00"
DOC = "perplexity:abc"


def _ev(content, prev_id, role="user"):
    return finalize(RawEvent(source="perplexity", document_id=DOC, role=role,
                             content=content, ts=None, ts_source="ingest", meta={"title": "T"}),
                    prev_id=prev_id, ingested_at=ING)


def _linear(*contents):
    evs, prev = [], None
    for c in contents:
        e = _ev(c, prev); evs.append(e); prev = e.id
    return evs


def test_linear_conversation_is_one_branch_with_base_doc_id():
    evs = _linear("Q1", "A1", "Q2")
    branches = enumerate_branches(evs)
    assert len(branches) == 1
    assert branches[0].fork_doc_id == DOC
    assert [t.content for t in branches[0].turns] == ["Q1", "A1", "Q2"]


def test_fork_yields_two_branches_trunk_keeps_base_id():
    evs = _linear("Q1", "A1")            # root Q1 -> A1
    fork = _ev("A1-fork", evs[0].id, role="assistant")   # sibling of A1
    branches = enumerate_branches(evs + [fork])
    ids = {b.fork_doc_id for b in branches}
    assert DOC in ids                    # trunk (first-seen A1) keeps base id
    assert len(branches) == 2
    other = [b for b in branches if b.fork_doc_id != DOC][0]
    assert other.fork_doc_id.startswith(DOC + "#")
    assert all(b.turns[0].content == "Q1" for b in branches)


def test_fork_doc_id_is_growth_stable():
    evs = _linear("Q1", "A1")
    fork = _ev("A1-fork", evs[0].id, role="assistant")
    before = {b.fork_doc_id for b in enumerate_branches(evs + [fork])}
    grow = _ev("Q2-on-fork", fork.id)   # append a turn to the fork branch's leaf
    after = {b.fork_doc_id for b in enumerate_branches(evs + [fork, grow])}
    assert before == after               # appending a leaf changes no fork-doc-id
