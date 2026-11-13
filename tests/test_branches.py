# tests/test_branches.py
from spine.branches import enumerate_branches, label_turn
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


def test_nested_fork_combines_divergences_into_distinct_ids():
    # R -> A ; A forks {B1 trunk, B2} ; B2 forks {C1 trunk, C2}
    r = _ev("Q1", None)
    a = _ev("A1", r.id, role="assistant")
    b1 = _ev("B1", a.id)                       # first-seen child of A -> stays trunk
    b2 = _ev("B2", a.id)                       # divergent at A
    c1 = _ev("C1", b2.id, role="assistant")    # first-seen child of B2
    c2 = _ev("C2", b2.id, role="assistant")    # divergent at B2
    branches = enumerate_branches([r, a, b1, b2, c1, c2])
    assert len(branches) == 3                  # leaves: b1, c1, c2
    trunk = [x for x in branches if x.fork_doc_id == DOC]
    assert len(trunk) == 1 and trunk[0].turns[-1].content == "B1"
    suffixed = [x for x in branches if x.fork_doc_id != DOC]
    assert len(suffixed) == 2
    assert all(x.fork_doc_id.startswith(DOC + "#") for x in suffixed)
    assert suffixed[0].fork_doc_id != suffixed[1].fork_doc_id   # distinct divergence sets


def test_a_fork_doc_id_is_pinned():
    evs = _linear("Q1", "A1")
    fork = _ev("A1-fork", evs[0].id, role="assistant")
    assert [b.fork_doc_id for b in enumerate_branches(evs + [fork])] == [
        DOC, "perplexity:abc#b76a51d67bd9f97d"]


def test_label_turn_names_the_role():
    assert label_turn(_ev("Was ist X?", None, "user")) == "User: Was ist X?"
    assert label_turn(_ev("X ist Y.", None, "assistant")) == "Assistant: X ist Y."
    assert label_turn(_ev("Anhang", None, None)) == "Note: Anhang"
