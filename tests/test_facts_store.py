# tests/test_facts_store.py
import sqlite3

import pytest

from spine.facts.store import Fact, FactStore, norm


def fact(key="Grafana Port", value="3000", scope="myhost", chat_date="2026-01-10",
         document_id="doc1", topic="Monitoring", **kw):
    return Fact(document_id=document_id, chat_date=chat_date, topic=topic,
                kind=kw.get("kind", "port"), key=key, value=value, scope=scope,
                status=kw.get("status", "current"), origin=kw.get("origin", "chat"),
                tags=kw.get("tags", ()), user=kw.get("user", ""), title=kw.get("title", ""),
                chat_path=kw.get("chat_path"))


@pytest.fixture
def store(tmp_path):
    s = FactStore(tmp_path / "spine.db")
    yield s
    s.close()


def test_norm():
    assert norm("  Grafana \t Port\n") == "grafana port"


def test_put_new_then_newer_overwrites_older_does_not(store):
    assert store.put("s", fact(value="3000", chat_date="2026-01-10"))
    entry_id = store.unassigned("s")[0].id
    assert store.put("s", fact(value="3001", chat_date="2026-01-12", document_id="doc2"))
    (entry,) = store.unassigned("s")
    assert entry.id == entry_id
    assert (entry.fact.value, entry.fact.document_id) == ("3001", "doc2")
    assert not store.put("s", fact(value="2999", chat_date="2026-01-11", document_id="doc3"))
    assert store.unassigned("s")[0].fact.value == "3001"
    # same date, another value: the later-processed chat wins
    assert store.put("s", fact(value="3002", chat_date="2026-01-12", document_id="doc4"))
    assert store.unassigned("s")[0].fact.value == "3002"
    assert store.inbox_count("s") == 1


def test_put_compares_the_day_not_the_time(store):
    """A stored day (from a facts file) and a full timestamp of the same day (an enrichment) are
    the same date: neither is older, so the other value replaces the entry either way."""
    assert store.put("s", fact(value="3000", chat_date="2026-01-10T23:00:00+00:00"))
    assert store.put("s", fact(value="3001", chat_date="2026-01-10", document_id="doc2"))
    assert store.unassigned("s")[0].fact.value == "3001"
    assert not store.put("s", fact(value="3002", chat_date="2026-01-09T23:59:00+00:00"))


def test_put_same_value_refreshes_chat_and_date_and_keeps_the_proposal(store):
    """The same chat delivered again (it grew, it was enriched again, a replay), or a later chat
    that repeats the fact: no change that needs routing, the proposal stays; a chat not older
    gives the entry its document and date, so it ages from the newest chat."""
    pid, ids = _two_entries_one_proposal(store)
    assert not store.put("s", fact(key="a"))                    # the very same fact again
    assert not store.put("s", fact(key="a", chat_date="2026-01-20", document_id="doc9"))
    (proposal,) = store.open("s")
    assert proposal.id == pid and [e.id for e in proposal.entries] == ids
    entry = next(e for e in proposal.entries if e.id == ids[0])
    assert (entry.fact.document_id, entry.fact.chat_date) == ("doc9", "2026-01-20")
    # An older chat with the same value changes nothing, not even the date.
    assert not store.put("s", fact(key="a", chat_date="2026-01-15", document_id="doc8"))
    entry = next(e for e in store.get("s", pid).entries if e.id == ids[0])
    assert (entry.fact.document_id, entry.fact.chat_date) == ("doc9", "2026-01-20")
    assert store.unassigned("s") == [] and store.count("s") == 1


def test_put_normalizes_key_and_scope_keeps_value(store):
    store.put("s", fact(key="Grafana  Port", scope=" myhost", value="`*3000*`"))
    store.put("s", fact(key="grafana port", scope="myhost", value="*4000*",
                        chat_date="2026-01-11"))
    (entry,) = store.unassigned("s")
    assert entry.fact.value == "*4000*"
    assert entry.fact.key == "grafana port"
    assert store.inbox_count("s") == 1


def test_put_keys_by_topic_and_key_and_sink(store):
    store.put("s", fact(topic="A"))
    store.put("s", fact(topic="B"))
    store.put("t", fact(topic="A"))
    assert store.inbox_count("s") == 2
    assert store.inbox_count("t") == 1


def _two_entries_one_proposal(store):
    store.put("s", fact(key="a"))
    store.put("s", fact(key="b", chat_date="2026-01-11"))
    ids = [e.id for e in store.unassigned("s")]
    pid = store.add_proposal("s", "monitoring.md", "change", "old", "new", "why", ids,
                             when="2026-02-01T00:00:00Z")
    return pid, ids


def test_overwrite_drops_its_proposal_and_releases_siblings(store):
    pid, ids = _two_entries_one_proposal(store)
    assert store.unassigned("s") == []
    assert store.put("s", fact(key="a", value="9", chat_date="2026-01-20"))
    assert store.get("s", pid) is None
    assert store.count("s") == 0
    assert sorted(e.id for e in store.unassigned("s")) == sorted(ids)


def test_expire_removes_old_entries_and_their_proposals(store):
    pid, ids = _two_entries_one_proposal(store)
    store.put("s", fact(key="c", chat_date="2026-01-30"))
    assert store.expire("s", "2026-01-11") == 1
    assert store.get("s", pid) is None
    remaining = {e.fact.key for e in store.unassigned("s")}
    assert remaining == {"b", "c"}
    assert store.expire("s", "2026-01-01") == 0


def test_drop_page_proposals_releases_entries(store):
    pid, ids = _two_entries_one_proposal(store)
    store.drop_page_proposals("s", "monitoring.md")
    assert store.count("s") == 0
    assert len(store.unassigned("s")) == 2
    assert store.entries_of_page("s", "monitoring.md") == []


def test_release_keeps_entries_resolve_settles_them(store):
    pid, ids = _two_entries_one_proposal(store)
    assert [e.id for e in store.entries_of_page("s", "monitoring.md")] == ids
    store.release("s", pid)
    assert store.count("s") == 0 and len(store.unassigned("s")) == 2
    pid = store.add_proposal("s", "p.md", "change", "", "new", "r", ids, when="2026-02-01")
    store.resolve("s", pid, "confirmed")
    assert store.get("s", pid) is None
    assert store.inbox_count("s") == 0 and store.unassigned("s") == []
    assert _settled(store) == {"a": "confirmed", "b": "confirmed"}


def _settled(store, sink="s") -> dict[str, str | None]:
    """key -> settled of every entry of `sink`, settled or not (the store's methods show no
    settled entry)."""
    return dict(store._con.execute("SELECT key, settled FROM fact_inbox WHERE sink = ?",
                                   (sink,)).fetchall())


def test_settle(store):
    _two_entries_one_proposal(store)
    store.put("s", fact(key="c"))
    (c,) = store.unassigned("s")
    store.settle("s", [c.id], "unrouted")
    assert store.unassigned("s") == [] and store.inbox_count("s") == 2
    assert _settled(store) == {"a": None, "b": None, "c": "unrouted"}


@pytest.mark.parametrize("why", ["confirmed", "rejected", "same", "unrouted", "failed"])
def test_a_settled_entry_stays_settled_for_the_same_value(store, why):
    """A decided, `same`, unrouted or failed entry is kept, settled, until it ages out: the same
    chat delivered again (it grew, it was enriched again, a replay) or a later chat with the same
    value neither routes nor proposes it again. It ages from its decision: a later chat with the
    same value does not refresh its chat and date (else a fact the chats keep naming would never
    age out, nor be routed again)."""
    store.put("s", fact(key="a", chat_date="2026-01-10"))
    (entry,) = store.unassigned("s")
    if why in ("confirmed", "rejected"):
        store.resolve("s", store.add_proposal("s", "p.md", "change", "o", "n", "r", [entry.id],
                                              when="w"), why)
    else:
        store.settle("s", [entry.id], why)
    assert not store.put("s", fact(key="a", chat_date="2026-01-10"))
    assert not store.put("s", fact(key="a", chat_date="2026-01-20", document_id="doc9"))
    assert not store.put("s", fact(key="a", chat_date="2026-01-15", document_id="doc8"))
    assert store.unassigned("s") == [] and store.count("s") == 0
    row = store._con.execute("SELECT id, document_id, chat_date, settled FROM fact_inbox"
                             ).fetchone()
    assert row == (entry.id, "doc9", "2026-01-20", why)
    # An older chat with another value changes nothing; one not older re-opens the entry.
    assert not store.put("s", fact(key="a", value="1", chat_date="2026-01-19"))
    assert store.unassigned("s") == []
    assert store.put("s", fact(key="a", value="1", chat_date="2026-01-20", document_id="doc7"))
    (reopened,) = store.unassigned("s")
    assert (reopened.id, reopened.fact.value, reopened.fact.document_id) == (entry.id, "1",
                                                                              "doc7")
    assert _settled(store) == {"a": None} and store.inbox_count("s") == 1


def test_expire_ages_out_settled_entries(store):
    store.put("s", fact(key="a", chat_date="2026-01-10"))
    store.settle("s", [store.unassigned("s")[0].id], "same")
    assert store.expire("s", "2026-01-11") == 1          # a settled one counts too
    assert _settled(store) == {}
    # Gone: the same fact from a chat still young enough is new again.
    assert store.put("s", fact(key="a", chat_date="2026-01-12"))


def test_forget_removes_a_chats_entries_and_their_proposals(store):
    """A deleted chat: its entries go, settled or not, and so do their proposals; the other
    entries of those proposals become unassigned; other chats' entries stay as they are."""
    store.put("s", fact(key="a", document_id="gone"))
    store.put("s", fact(key="b", document_id="kept"))
    store.put("s", fact(key="c", document_id="gone"))
    store.put("t", fact(key="d", document_id="gone"))
    store.put("s", fact(key="e", document_id="kept"))
    by_key = {e.fact.key: e.id for e in store.unassigned("s")}
    pid = store.add_proposal("s", "p.md", "change", "o", "n", "r", [by_key["a"], by_key["b"]],
                             when="w")
    store.settle("s", [by_key["c"]], "same")
    other = store.add_proposal("s", "q.md", "change", "o", "n", "r", [by_key["e"]], when="w")
    store.forget("gone")
    assert store.get("s", pid) is None and store.count("t") == 0
    assert [e.fact.key for e in store.unassigned("s")] == ["b"]
    assert _settled(store) == {"b": None, "e": None} and _settled(store, "t") == {}
    assert [e.fact.key for e in store.get("s", other).entries] == ["e"]


def test_open_sorted_by_page_then_newest(store):
    for key, day in (("a", "01"), ("b", "05"), ("c", "03")):
        store.put("s", fact(key=key, chat_date=f"2026-01-{day}"))
    by_key = {e.fact.key: e.id for e in store.unassigned("s")}
    store.add_proposal("s", "z.md", "change", "", "n", "r", [by_key["a"]], when="w")
    store.add_proposal("s", "a.md", "change", "", "n", "r", [by_key["c"]], when="w")
    store.add_proposal("s", "a.md", "change", "o", "n", "r", [by_key["b"]], when="w")
    opened = store.open("s")
    assert [(p.page, p.entries[0].fact.key) for p in opened] == [
        ("a.md", "b"), ("a.md", "c"), ("z.md", "a")]
    assert opened[0].kind == "change" and opened[0].old == "o"
    assert store.get("s", opened[0].id) == opened[0]
    assert store.count("s") == 3


def test_readonly_store_on_db_without_tables_is_empty(tmp_path):
    db = tmp_path / "old.db"
    sqlite3.connect(db).close()
    ro = FactStore(db, readonly=True)
    try:
        assert ro.inbox_count("s") == 0 and ro.open("s") == [] and ro.unassigned("s") == []
        assert ro.count("s") == 0 and ro.get("s", 1) is None
    finally:
        ro.close()


def test_a_proposal_is_a_change(store):
    """`change` is the only kind of a stored proposal (`same` is settled, never stored)."""
    store.put("s", fact(key="a"))
    [entry] = store.unassigned("s")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        store.add_proposal("s", "p.md", "add", "o", "n", "r", [entry.id], when="w")
    assert store.count("s") == 0 and len(store.unassigned("s")) == 1


def test_reject_fact_settles_it_and_releases_the_others(store):
    """One fact of a proposal rejected: it stays settled as "rejected", the proposal goes, its
    other facts are unassigned for the next run."""
    pid, (a, b) = _two_entries_one_proposal(store)
    store.reject_facts("s", pid, [a])
    assert store.get("s", pid) is None
    assert [e.id for e in store.unassigned("s")] == [b]
    assert _settled(store) == {"a": "rejected", "b": None}
    store.put("s", fact(key="c"))
    (c,) = [e.id for e in store.unassigned("s") if e.fact.key == "c"]
    pid = store.add_proposal("s", "p.md", "change", "", "new", "r", [b, c], when="2026-02-01")
    store.reject_facts("s", pid, [b, c])                    # all of them: as a plain reject
    assert _settled(store) == {"a": "rejected", "b": "rejected", "c": "rejected"}


def test_a_proposal_of_another_sink_is_left_alone(store):
    """release, resolve and reject_facts name the sink: a proposal id of another sink changes
    nothing there, its entries stay on it."""
    pid, ids = _two_entries_one_proposal(store)
    store.release("t", pid)
    store.resolve("t", pid, "rejected")
    store.reject_facts("t", pid, ids[:1])
    assert [e.id for e in store.get("s", pid).entries] == ids
    assert _settled(store) == {"a": None, "b": None}


def test_new_pages_reopen_the_unrouted_entries(store):
    """A page the wiki did not have before re-opens every unrouted entry (it may fit the new
    page); a page gone or the same pages re-open nothing; other settled entries stay as they
    are. A wiki without pages at first re-opens them when its first page comes."""
    assert not store.note_pages("s", {})                         # the first run: no pages yet
    for key in ("a", "b", "c"):
        store.put("s", fact(key=key))
    a, b, c = (e.id for e in store.unassigned("s"))
    store.settle("s", [a, b], "unrouted")
    store.settle("s", [c], "failed")
    assert not store.note_pages("s", {})                         # still none
    assert store.note_pages("s", {"p.md": [], "q.md": []}) == 2  # the first pages
    assert sorted(e.id for e in store.unassigned("s")) == [a, b]
    store.settle("s", [a, b], "unrouted")
    assert not store.note_pages("s", {"q.md": [], "p.md": []})   # the same pages
    assert not store.note_pages("s", {"p.md": []})               # one gone
    assert store.unassigned("s") == []
    assert store.note_pages("s", {"p.md": [], "r.md": []}) == 2  # r.md is new
    assert sorted(e.id for e in store.unassigned("s")) == [a, b]
    assert _settled(store) == {"a": None, "b": None, "c": "failed"}
    assert not store.note_pages("t", {"x.md": []})               # another sink: its own index


def test_note_pages_retag_reopens(store):
    """A human tags a page anew: the unrouted entries open again (they may fit it now); the
    same tags in another order are no change."""
    assert store.note_pages("s", {"a.md": ["kitchen"]}) == 0
    store.put("s", fact(key="a"))
    store.settle("s", [store.unassigned("s")[0].id], "unrouted")
    assert store.note_pages("s", {"a.md": ["kitchen", "homelab"]}) == 1
    assert [e.fact.key for e in store.unassigned("s")] == ["a"]
    store.settle("s", [store.unassigned("s")[0].id], "unrouted")
    assert store.note_pages("s", {"a.md": ["kitchen", "homelab"]}) == 0
    assert store.note_pages("s", {"a.md": ["homelab", "kitchen"]}) == 0
    assert store.unassigned("s") == []


# --- take: the basket follows the users' fact files --------------------------------------------

def test_take_new_and_evidence(store):
    new = fact(tags=("homelab",), user="otto", title="Ports", chat_path="chats/2026/a-1.md")
    assert store.take("w", [new]) == (1, 0)
    (entry,) = store.unassigned("w")
    assert entry.fact == new
    assert entry.proposal is None


def test_take_same_value_keeps_proposal(store):
    """The same value from another chat (Karl's): only the evidence changes; the proposal stays."""
    store.take("w", [fact(key="a", user="otto"), fact(key="b", user="otto")])
    ids = [e.id for e in store.unassigned("w")]
    pid = store.add_proposal("w", "p.md", "change", "o", "n", "r", ids, when="w")
    karl = fact(key="a", user="karl", document_id="doc2", chat_date="2026-01-20",
                title="Karls chat", chat_path="chats/2026/k.md", tags=("homelab",),
                kind="setting", status="planned", origin="observed")
    assert store.take("w", [karl, fact(key="b", user="otto")]) == (0, 0)
    proposal = store.get("w", pid)
    assert [e.id for e in proposal.entries] == ids
    assert proposal.entries[0].fact == karl
    assert proposal.entries[0].fact.user == "karl"


def test_take_older_other_value_is_new(store):
    """Karl's newer value is gone from every file, Otto's older one comes forward: a new value,
    open, without a proposal, whatever its date."""
    store.take("w", [fact(key="a", value="3001", user="karl", chat_date="2026-11-20"),
                     fact(key="b")])
    ids = [e.id for e in store.unassigned("w")]
    pid = store.add_proposal("w", "p.md", "change", "o", "n", "r", ids, when="w")
    otto = fact(key="a", value="3000", user="otto", chat_date="2026-11-10", document_id="doc3")
    assert store.take("w", [otto, fact(key="b")]) == (1, 0)
    assert store.get("w", pid) is None
    unassigned = {e.fact.key: e for e in store.unassigned("w")}
    assert unassigned["a"].fact == otto and unassigned["a"].id == ids[0]
    assert set(unassigned) == {"a", "b"}
    assert _settled(store, "w") == {"a": None, "b": None}


def test_take_same_value_keeps_tombstone(store):
    """A rejected value comes again, from an older chat of another user: it stays rejected."""
    store.take("w", [fact(key="a", value="8888", user="karl", chat_date="2026-11-20")])
    (entry,) = store.unassigned("w")
    store.reject_facts("w", store.add_proposal("w", "p.md", "change", "o", "n", "r",
                                               [entry.id], when="w"), [entry.id])
    older = fact(key="a", value="8888", user="otto", chat_date="2026-11-10", document_id="doc2")
    assert store.take("w", [older]) == (0, 0)
    assert store.unassigned("w") == [] and store.inbox_count("w") == 0
    assert _settled(store, "w") == {"a": "rejected"}


def test_take_other_value_overwrites_a_tombstone(store):
    """Another value for a rejected or confirmed key: open again, counted as new."""
    store.take("w", [fact(key="a", value="1"), fact(key="b", value="1")])
    a, b = (e.id for e in store.unassigned("w"))
    store.reject_facts("w", store.add_proposal("w", "p.md", "change", "o", "n", "r", [a],
                                               when="w"), [a])
    store.resolve("w", store.add_proposal("w", "p.md", "change", "o", "n", "r", [b], when="w"),
                  "confirmed")
    assert _settled(store, "w") == {"a": "rejected", "b": "confirmed"}
    assert store.take("w", [fact(key="a", value="2"), fact(key="b", value="2")]) == (2, 0)
    assert _settled(store, "w") == {"a": None, "b": None}
    assert {e.fact.key: (e.id, e.fact.value) for e in store.unassigned("w")} == {
        "a": (a, "2"), "b": (b, "2")}


def test_take_same_value_with_new_tags_reopens_unrouted(store):
    """An unrouted entry whose chat now carries other tags (a page may match them now) is open
    again; with the same tags it stays unrouted, and other tombstones stay as they are."""
    store.take("w", [fact(key="a", tags=("kitchen",)), fact(key="b", tags=("kitchen",))])
    a, b = (e.id for e in store.unassigned("w"))
    store.settle("w", [a], "unrouted")
    store.settle("w", [b], "same")
    assert store.take("w", [fact(key="a", tags=("kitchen",)),
                            fact(key="b", tags=("homelab",))]) == (0, 0)
    assert _settled(store, "w") == {"a": "unrouted", "b": "same"}
    assert store.take("w", [fact(key="a", tags=("homelab", "kitchen")),
                            fact(key="b", tags=("homelab",))]) == (0, 0)
    assert _settled(store, "w") == {"a": None, "b": "same"}
    assert [(e.id, e.fact.tags) for e in store.unassigned("w")] == [(a, ("homelab", "kitchen"))]


def test_take_gone_drops_entry_and_proposal(store):
    """A value gone from every file: its open entry goes, and the proposal it was on; that
    proposal's other entry is back in the basket."""
    store.take("w", [fact(key="a"), fact(key="b")])
    a, b = (e.id for e in store.unassigned("w"))
    pid = store.add_proposal("w", "p.md", "change", "o", "n", "r", [a, b], when="w")
    store.take("t", [fact(key="a")])                       # another sink is left alone
    assert store.take("w", [fact(key="b")]) == (0, 1)
    assert store.get("w", pid) is None and store.count("w") == 0
    assert [e.id for e in store.unassigned("w")] == [b]
    assert [e.fact.key for e in store.unassigned("t")] == ["a"]


def test_take_gone_keeps_tombstones(store):
    """A settled entry missing from every file stays settled; it ages out from its decision."""
    store.take("w", [fact(key="a", chat_date="2026-01-10")])
    (entry,) = store.unassigned("w")
    store.resolve("w", store.add_proposal("w", "p.md", "change", "o", "n", "r", [entry.id],
                                          when="w"), "confirmed")
    assert store.take("w", []) == (0, 0)
    assert _settled(store, "w") == {"a": "confirmed"}
    assert store.expire("w", "2026-01-10") == 0
    assert _settled(store, "w") == {"a": "confirmed"}
    assert store.expire("w", "2026-01-11") == 1
    assert _settled(store, "w") == {}


def test_take_one_fact_per_key_and_scope(store):
    with pytest.raises(ValueError, match="twice"):
        store.take("w", [fact(key="Grafana Port"), fact(key="grafana  port", value="1")])
    assert store.inbox_count("w") == 0


def test_a_settled_entry_ages_from_its_decision(store):
    """A fact the chats keep naming: once settled, it ages out from its decision, and the next
    chat that names it puts it in anew, to be routed again."""
    store.put("s", fact(key="a", chat_date="2026-01-10"))
    (entry,) = store.unassigned("s")
    store.settle("s", [entry.id], "unrouted")
    assert not store.put("s", fact(key="a", chat_date="2026-02-20"))
    assert store.expire("s", "2026-02-01") == 1                 # aged from its decision
    assert store.put("s", fact(key="a", chat_date="2026-02-21"))
    assert [e.fact.chat_date for e in store.unassigned("s")] == ["2026-02-21"]
