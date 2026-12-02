# tests/test_facts_store.py
import sqlite3

import pytest

from spine.facts.store import Fact, FactStore, norm
from spine.log import EventLog


def fact(key="Grafana Port", value="3000", scope="myhost", chat_date="2026-01-10",
         document_id="doc1", topic="Monitoring", **kw):
    return Fact(document_id=document_id, chat_date=chat_date, topic=topic,
                kind=kw.get("kind", "port"), key=key, value=value, scope=scope,
                status=kw.get("status", "current"), origin=kw.get("origin", "chat"))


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


def test_release_keeps_entries_resolve_removes_them(store):
    pid, ids = _two_entries_one_proposal(store)
    assert [e.id for e in store.entries_of_page("s", "monitoring.md")] == ids
    store.release("s", pid)
    assert store.count("s") == 0 and len(store.unassigned("s")) == 2
    pid = store.add_proposal("s", "p.md", "add", "", "new", "r", ids, when="2026-02-01")
    store.resolve("s", pid)
    assert store.get("s", pid) is None
    assert store.inbox_count("s") == 0


def test_drop_entries(store):
    _two_entries_one_proposal(store)
    store.drop_entries("s", [e.id for e in store.entries_of_page("s", "monitoring.md")][:1])
    assert store.inbox_count("s") == 1


def test_open_sorted_by_page_then_newest(store):
    for key, day in (("a", "01"), ("b", "05"), ("c", "03")):
        store.put("s", fact(key=key, chat_date=f"2026-01-{day}"))
    by_key = {e.fact.key: e.id for e in store.unassigned("s")}
    store.add_proposal("s", "z.md", "add", "", "n", "r", [by_key["a"]], when="w")
    store.add_proposal("s", "a.md", "add", "", "n", "r", [by_key["c"]], when="w")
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
