# tests/test_facts_run.py
"""The maintainer's run over the basket (spine/facts/run.py): the facts of all instances' files set
the basket, the open entries are routed to the human pages with matching tags and each page with
newly routed entries gets one LLM call for exact edits, kept as open proposals. Nothing is written
to the wiki. The LLM is a FakeChatClient, the wiki a local folder."""
from __future__ import annotations

import json
from contextlib import closing

import pytest

from spine.facts.llm import FactsLLMError
from spine.facts.run import reconcile
from spine.facts.store import Fact, FactStore
from tests.fakes import FakeChatClient

SINK = "wiki"
PAGE = "homelab/ports.md"
PAGE_TEXT = ("---\nauthor: otto\ntags: [homelab]\ndescription: Ports of the homelab services\n"
             "---\n# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n")
OLDEST = "2026-11-01"


def fact(value: str = "3001", *, user: str = "otto", chat: str = "c1",
         chat_date: str = "2026-11-20", key: str = "Grafana port",
         tags: tuple[str, ...] = ("homelab",)) -> Fact:
    return Fact(chat, chat_date, "homelab", "port", key, value, "mini", "confirmed", "observed",
                tags, user, f"Chat {chat}", f"chats/{chat}.md")


def routes(*paths) -> str:
    return json.dumps({"routes": [{"index": i, "path": p} for i, p in enumerate(paths)]})


def edits(*items: dict) -> str:
    return json.dumps({"edits": list(items)})


def change(old: str, new: str, *entries: int, reason: str = "The chat names another port.") -> dict:
    return {"kind": "change", "entries": list(entries or (0,)), "old": old, "new": new,
            "reason": reason}


def same(*entries: int) -> dict:
    return {"kind": "same", "entries": list(entries or (0,)), "old": "", "new": "",
            "reason": "The page says so already."}


GRAFANA = change("| 3000 | Grafana |", "| 3001 | Grafana |")


def counts(**given) -> dict:
    base = {"inbox": 0, "new": 0, "gone": 0, "expired": 0, "reopened": 0, "routed": 0,
            "unrouted": 0, "pages": 0, "proposals": 0, "same": 0, "failed": 0, "calls": 0,
            "repairs": 0, "input_tokens": 0, "output_tokens": 0, "failed_pages": [],
            "dropped_edits": []}
    return base | given


class _Wiki:
    """A wiki folder with PAGE and the SSOT of the maintainer. `run(facts, *replies)` reconciles
    the basket with `facts` and a FakeChatClient of `replies` (kept in `client`)."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "s.db"
        self.repo = tmp_path / "wiki"
        self.write(PAGE, PAGE_TEXT)
        self.client: FakeChatClient | None = None

    def write(self, path: str, text: str) -> None:
        (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.repo / path).write_text(text, encoding="utf-8")

    def run(self, facts, *replies, oldest: str = OLDEST) -> dict:
        self.client = FakeChatClient(list(replies))
        with closing(FactStore(self.db)) as store:
            return reconcile(self.repo, SINK, facts, store=store, client=self.client,
                             oldest=oldest)

    def proposals(self):
        with closing(FactStore(self.db)) as store:
            return store.open(SINK)

    def inbox(self) -> int:
        with closing(FactStore(self.db)) as store:
            return store.inbox_count(SINK)


def test_reconcile_two_users(tmp_path):
    """Otto and Karl name the same key: one entry with Karl's newer value, one routing call, one
    call for the page, one proposal with Karl's evidence."""
    w = _Wiki(tmp_path)
    otto = fact("3001", user="otto", chat="c1", chat_date="2026-11-20")
    karl = fact("3002", user="karl", chat="c2", chat_date="2026-11-25")
    result = w.run([otto, karl], routes(PAGE),
                   edits(change("| 3000 | Grafana |", "| 3002 | Grafana |")))
    assert result == counts(inbox=1, new=1, routed=1, pages=1, proposals=1, calls=2,
                            input_tokens=200, output_tokens=20)
    (proposal,) = w.proposals()
    assert (proposal.page, proposal.old, proposal.new) == (
        PAGE, "| 3000 | Grafana |", "| 3002 | Grafana |")
    (entry,) = proposal.entries
    assert (entry.fact.value, entry.fact.user, entry.fact.document_id, entry.fact.title,
            entry.fact.chat_path) == ("3002", "karl", "c2", "Chat c2", "chats/c2.md")
    route_user = w.client.calls[0][0][-1]["content"]
    assert PAGE in route_user and "3002" in route_user and "3001" not in route_user
    assert PAGE_TEXT.strip() in w.client.calls[1][0][-1]["content"]
    assert (w.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT


def test_reconcile_value_gone(tmp_path):
    """Karl's newer value leaves the files, Otto's older one stays: the old proposal goes, Otto's
    value is a new value with a new proposal (nothing is gone, the key is still there). Without
    both, the entry is gone, with no proposal and no call."""
    w = _Wiki(tmp_path)
    otto = fact("3001", user="otto", chat="c1", chat_date="2026-11-20")
    karl = fact("3002", user="karl", chat="c2", chat_date="2026-11-25")
    w.run([otto, karl], routes(PAGE), edits(change("| 3000 | Grafana |", "| 3002 | Grafana |")))
    (before,) = w.proposals()

    result = w.run([otto], routes(PAGE), edits(GRAFANA))
    assert result == counts(inbox=1, new=1, routed=1, pages=1, proposals=1, calls=2,
                            input_tokens=200, output_tokens=20)
    (after,) = w.proposals()
    assert after.id != before.id and after.new == "| 3001 | Grafana |"
    (entry,) = after.entries
    assert (entry.fact.value, entry.fact.user) == ("3001", "otto")

    result = w.run([])                                   # no reply queued: a call would fail
    assert result == counts(gone=1)
    assert w.proposals() == [] and w.inbox() == 0 and w.client.calls == []


def test_reconcile_retag_reopens(tmp_path):
    """A fact whose tags are on no human page stays unrouted without a call; once a page gets the
    tag, the next run re-opens it and routes it."""
    w = _Wiki(tmp_path)
    untagged = PAGE_TEXT.replace("tags: [homelab]\n", "")
    w.write(PAGE, untagged)
    result = w.run([fact()])
    assert result == counts(new=1, unrouted=1)
    assert w.client.calls == [] and w.inbox() == 0
    assert w.run([fact()]) == counts()                   # nothing changed: nothing to do

    w.write(PAGE, PAGE_TEXT)                             # the human tags the page
    result = w.run([fact()], routes(PAGE), edits(GRAFANA))
    assert result == counts(inbox=1, reopened=1, routed=1, pages=1, proposals=1, calls=2,
                            input_tokens=200, output_tokens=20)
    (proposal,) = w.proposals()
    assert proposal.new == "| 3001 | Grafana |"


def test_the_same_facts_again_keep_their_proposal_without_a_call(tmp_path):
    w = _Wiki(tmp_path)
    w.run([fact()], routes(PAGE), edits(GRAFANA))
    (before,) = w.proposals()
    assert w.run([fact()]) == counts(inbox=1)            # no reply queued: a call would fail
    assert w.client.calls == []
    (after,) = w.proposals()
    assert after.id == before.id


def test_same_settles_the_entry(tmp_path):
    w = _Wiki(tmp_path)
    result = w.run([fact("3000")], routes(PAGE), edits(same()))
    assert result == counts(new=1, routed=1, pages=1, same=1, calls=2, input_tokens=200,
                            output_tokens=20)
    assert w.proposals() == [] and w.inbox() == 0
    assert w.run([fact("3000")]) == counts() and w.client.calls == []


def test_an_answer_that_stays_invalid_lets_its_facts_rest(tmp_path):
    """Still invalid after the repair round: the page is in failed_pages, its new facts are
    settled as "failed" and the next run asks nothing; another value brings the fact back."""
    w = _Wiki(tmp_path)
    result = w.run([fact()], routes(PAGE), "not json", "still not json")
    ((page, reason),) = result["failed_pages"]
    assert page == PAGE and reason
    assert result | {"failed_pages": []} == counts(
        new=1, routed=1, pages=1, failed=1, calls=3, repairs=1, input_tokens=300,
        output_tokens=30)
    assert w.proposals() == [] and w.inbox() == 0
    assert w.run([fact()]) == counts() and w.client.calls == []
    result = w.run([fact("3002", chat="c2", chat_date="2026-11-25")], routes(PAGE),
                   edits(change("| 3000 | Grafana |", "| 3002 | Grafana |")))
    assert (result["new"], result["proposals"]) == (1, 1)


def test_a_failed_request_settles_nothing_and_keeps_the_page_s_proposals(tmp_path):
    """A request that fails (the server, the network) may work next time: the new entry stays
    open and is routed again; the page's open proposal stays as it was."""
    w = _Wiki(tmp_path)
    grafana = fact()
    w.run([grafana], routes(PAGE), edits(GRAFANA))
    (before,) = w.proposals()
    prometheus = fact("9091", chat="c2", key="Prometheus port")
    result = w.run([grafana, prometheus], routes(PAGE), OSError("connection refused"))
    assert result["failed_pages"][0][0] == PAGE and result["failed"] == 0
    assert [p.id for p in w.proposals()] == [before.id]
    result = w.run([grafana, prometheus], routes(PAGE), edits(change(
        "| 3000 | Grafana |", "| 3001 | Grafana |\n| 9091 | Prometheus |", 0, 1)))
    assert (result["routed"], result["proposals"]) == (1, 1)
    (after,) = w.proposals()
    assert len(after.entries) == 2


def test_an_invalid_edit_drops_alone_the_valid_ones_become_proposals(tmp_path):
    """Still invalid after the repair round, one edit holds: it becomes a proposal, the other is
    named in dropped_edits and its fact rests as "failed", so the next run asks nothing."""
    w = _Wiki(tmp_path)
    facts = [fact(), fact("9091", chat="c2", key="Prometheus port")]
    answer = edits(change("| 3000 | Grafana |", "| 3001 | Grafana |", 0),
                   change("| 9090 | Prometheus |", "| 9091 | Prometheus |", 1))
    result = w.run(facts, routes(PAGE, PAGE), answer, answer)
    ((page, reason),) = result["dropped_edits"]
    assert page == PAGE and "edit 1 (change): old text not found" in reason
    assert result | {"dropped_edits": []} == counts(
        inbox=1, new=2, routed=2, pages=1, proposals=1, failed=1, calls=3, repairs=1,
        input_tokens=300, output_tokens=30)
    (proposal,) = w.proposals()
    assert [e.fact.key for e in proposal.entries] == ["Grafana port"]
    assert w.run(facts) == counts(inbox=1) and w.client.calls == []


def test_an_entry_older_than_oldest_goes_with_its_proposal(tmp_path):
    """A fact older than `oldest` counts as absent: its open entry is gone with its proposal."""
    w = _Wiki(tmp_path)
    old = fact(chat_date="2026-11-01")
    w.run([old], routes(PAGE), edits(GRAFANA))           # the oldest day still counts
    assert len(w.proposals()) == 1
    result = w.run([old], oldest="2026-11-02")
    assert result == counts(gone=1)
    assert w.proposals() == [] and w.inbox() == 0 and w.client.calls == []


def test_expired_counts_the_tombstones_that_aged_out(tmp_path):
    """A decided entry ages out from its decision: `expired` counts it."""
    w = _Wiki(tmp_path)
    otto = fact("3001", chat_date="2026-11-20")
    w.run([otto], routes(PAGE), edits(GRAFANA))
    (proposal,) = w.proposals()
    with closing(FactStore(w.db)) as store:
        store.resolve(SINK, proposal.id, "rejected")
    assert w.run([otto]) == counts()                      # still young: the tombstone stays
    assert w.run([], oldest="2026-11-21") == counts(expired=1)
    assert w.run([], oldest="2026-11-21") == counts()


def test_a_stale_fact_in_another_file_neither_churns_nor_overwrites_a_tombstone(tmp_path):
    """Karl's instance no longer syncs: his file keeps a fact older than `oldest`. Run after run
    it changes nothing (no entry, no call), and the rejected tombstone of Otto's other value
    stays: when Otto's value comes back, it is still rejected."""
    w = _Wiki(tmp_path)
    otto = fact("3001", user="otto", chat="c1", chat_date="2026-11-20")
    w.run([otto], routes(PAGE), edits(GRAFANA))
    (proposal,) = w.proposals()
    with closing(FactStore(w.db)) as store:
        store.resolve(SINK, proposal.id, "rejected")
    stale = fact("3005", user="karl", chat="c9", chat_date="2026-10-15")
    for _ in range(3):
        assert w.run([stale]) == counts()                # no reply queued: a call would fail
        assert w.client.calls == [] and w.inbox() == 0
    assert w.run([otto, stale]) == counts() and w.client.calls == []
    assert w.proposals() == [] and w.inbox() == 0


def test_a_linked_page_never_reaches_the_llm(tmp_path):
    w = _Wiki(tmp_path)
    secret = tmp_path / "secret.md"
    secret.write_text("---\ntags: [homelab]\n---\n# Secret\n\nsecret-token-123\n",
                      encoding="utf-8")
    (w.repo / "homelab" / "notes.md").symlink_to(secret)
    w.run([fact()], routes(PAGE), edits(GRAFANA))
    sent = json.dumps(w.client.calls)
    assert "secret-token-123" not in sent and "homelab/notes.md" not in sent


def test_a_page_that_cannot_be_read_fails_its_routed_facts(tmp_path, monkeypatch):
    """A routed page that cannot be read when its edits are asked for (it became a link, or no
    longer UTF-8): no call for it, the page is in failed_pages with the reason, its new facts
    are settled as "failed"."""
    w = _Wiki(tmp_path)

    def refuse(repo, path):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr("spine.facts.run.refuse_linked", refuse)
    result = w.run([fact()], routes(PAGE))
    assert result == counts(new=1, routed=1, pages=1, failed=1, calls=1, input_tokens=100,
                            output_tokens=10, failed_pages=[[PAGE, "Permission denied"]])
    assert w.proposals() == [] and w.inbox() == 0


def test_a_failed_routing_raises_and_keeps_the_basket(tmp_path):
    w = _Wiki(tmp_path)
    with pytest.raises(FactsLLMError, match="fact routing"):
        w.run([fact()], "nope", "nope")
    assert w.inbox() == 1 and w.proposals() == []


def test_other_pages_keep_their_proposals(tmp_path):
    """New entries routed to page B recompute B only: A's proposal keeps its id, A gets no
    call."""
    w = _Wiki(tmp_path)
    other = "homelab/hosts.md"
    w.write(other, "---\nauthor: otto\ntags: [homelab]\n---\n# Hosts\n\n| Host | IP |\n"
                   "|---|---|\n| nas | 10.0.0.2 |\n")
    grafana, nas = fact(), fact("10.0.0.3", chat="c2", key="nas IP")
    w.run([grafana, nas], routes(PAGE, other),          # the pages are asked in path order
          edits(change("| nas | 10.0.0.2 |", "| nas | 10.0.0.3 |")), edits(GRAFANA))
    ids = {p.page: p.id for p in w.proposals()}
    assert set(ids) == {PAGE, other}
    mini = fact("10.0.0.9", chat="c3", key="mini IP")
    result = w.run([grafana, nas, mini], routes(other), edits(
        change("| nas | 10.0.0.2 |", "| nas | 10.0.0.3 |\n| mini | 10.0.0.9 |", 0, 1)))
    assert result == counts(inbox=3, new=1, routed=1, pages=1, proposals=1, calls=2,
                            input_tokens=200, output_tokens=20)
    assert other in w.client.calls[1][0][-1]["content"] and len(w.client.calls) == 2
    after = {p.page: p.id for p in w.proposals()}
    assert after[PAGE] == ids[PAGE] and after[other] != ids[other]


def test_a_confirmed_fact_stays_settled(tmp_path):
    """A fact whose proposal was confirmed stays settled in the basket until it ages out: the
    same facts again bring no new proposal and make no call."""
    w = _Wiki(tmp_path)
    w.run([fact()], routes(PAGE), edits(GRAFANA))
    (proposal,) = w.proposals()
    with closing(FactStore(w.db)) as store:
        store.resolve(SINK, proposal.id, "confirmed")
    assert w.proposals() == [] and w.inbox() == 0
    assert w.run([fact()]) == counts()                   # no reply queued: a call would fail
    assert w.client.calls == [] and w.proposals() == [] and w.inbox() == 0


def test_a_fact_the_llm_routes_nowhere_rests_unrouted(tmp_path):
    """The routing call names no page for the fact (`null`): it rests as unrouted, no page call,
    and the next run asks nothing."""
    w = _Wiki(tmp_path)
    result = w.run([fact("Fern", key="favourite plant")], routes(None))
    assert result == counts(new=1, unrouted=1, calls=1, input_tokens=100, output_tokens=10)
    assert w.proposals() == [] and w.inbox() == 0
    assert w.run([fact("Fern", key="favourite plant")]) == counts() and w.client.calls == []


def test_an_empty_wiki_routes_nothing_without_a_call(tmp_path):
    w = _Wiki(tmp_path)
    (w.repo / PAGE).unlink()
    result = w.run([fact()])                             # no reply queued: a call would fail
    assert result == counts(new=1, unrouted=1) and w.client.calls == []
