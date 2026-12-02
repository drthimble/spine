# tests/test_sink_facts.py
"""The facts sink (spine/sink/facts.py): the hard facts of the chats' enrichments go into the
inbox, a run routes them to the pages of the facts wiki and asks the LLM per page for exact
edits, kept as open proposals. Nothing is written to the facts wiki. A SinkRunner drives the
sink as sync does; the LLM is a FakeChatClient, the facts wiki a local git repo."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta

import pytest

from spine.enrich.store import EnrichStore
from spine.facts.store import FactStore
from spine.log import EventLog
from spine.sink.cursor import CursorStore
from spine.sink.facts import FactsSink
from spine.sink.preconditions import EnrichmentCurrent
from spine.sink.runner import Gate, SinkRunner
from tests.cli_helpers import BASE, LORA
from tests.enrich_helpers import put_enrichment
from tests.fakes import FakeChatClient
from tests.helpers import ingest_copy, needs_git
from tests.wiki_helpers import git, init_repo

PAGE = "homelab/ports.md"
PAGE_TEXT = ("---\ntype: reference\ndescription: Ports of the homelab services\n---\n"
             "# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n")
TODAY = date(2026, 12, 1)


def hard_fact(value: str = "3001", key: str = "Grafana port", scope: str = "mini") -> dict:
    return {"topic": "homelab", "kind": "port", "key": key, "value": value, "scope": scope,
            "status": "confirmed", "origin": "observed"}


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


def days_ago(n: int) -> str:
    """The chat_date of a chat `n` days before TODAY, as the enrichment stores it."""
    return f"{(TODAY - timedelta(days=n)).isoformat()}T10:00:00+00:00"


class _Facts:
    """An SSOT and a facts wiki (a git repo with PAGE committed) for a FactsSink named "facts".
    `today` is the sink's clock; `run(*replies)` builds the sink with a FakeChatClient of
    `replies` and syncs it through a SinkRunner gated on a current enrichment."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "s.db"
        self.repo = init_repo(tmp_path / "facts")
        (self.repo / "homelab").mkdir()
        (self.repo / PAGE).write_text(PAGE_TEXT, encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "the facts wiki")
        self.today = TODAY
        self.client: FakeChatClient | None = None

    def chat(self, fixture=BASE, *, chat_date: str = days_ago(10), facts=None) -> str:
        """Ingest `fixture` and store a current enrichment of it with `facts` (hard_fact())."""
        with closing(EventLog(self.db)) as log:
            before = set(log.document_ids())
            ingest_copy(fixture, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
            (doc,) = set(log.document_ids()) - before
            put_enrichment(self.db, log, doc, chat_date=chat_date,
                           hard_facts=[hard_fact()] if facts is None else facts)
        return doc

    def run(self, *replies, replay: bool = False):
        self.client = FakeChatClient(list(replies))
        with (closing(EventLog(self.db)) as log, closing(CursorStore(self.db)) as cursor,
              closing(EnrichStore(self.db)) as enrich_store):
            sink = FactsSink(self.repo, name="facts", client=self.client,
                             enrichment_of=enrich_store.get, store=FactStore(self.db),
                             today=lambda: self.today)
            try:
                runner = SinkRunner(log, cursor, sink, provider="facts",
                                    gate=Gate(log, preconditions=[
                                        EnrichmentCurrent(log, enrich_store)]))
                return runner.replay() if replay else runner.sync()
            finally:
                sink.close()

    def proposals(self):
        with closing(FactStore(self.db)) as store:
            return store.open("facts")

    def inbox(self) -> int:
        with closing(FactStore(self.db)) as store:
            return store.inbox_count("facts")

    def unchanged(self) -> bool:
        """The facts wiki is as committed: nothing written, nothing committed."""
        return (git(self.repo, "status", "--porcelain").stdout == ""
                and git(self.repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"
                and (self.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT)


def counts(**given) -> dict:
    base = {"inbox": 0, "new": 0, "expired": 0, "reopened": 0, "routed": 0, "unrouted": 0,
            "pages": 0, "proposals": 0, "same": 0, "failed": 0, "calls": 0, "repairs": 0, "input_tokens": 0,
            "output_tokens": 0, "failed_pages": [], "dropped_edits": []}
    return base | given


@needs_git
def test_run_creates_proposal_for_changed_value(tmp_path):
    f = _Facts(tmp_path)
    doc = f.chat()
    summary = f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (1, 0, None)
    assert summary.finish == counts(inbox=1, new=1, routed=1, pages=1, proposals=1, calls=2,
                                    input_tokens=200, output_tokens=20)
    (proposal,) = f.proposals()
    assert (proposal.page, proposal.kind, proposal.old, proposal.new, proposal.reason) == (
        PAGE, "change", "| 3000 | Grafana |", "| 3001 | Grafana |",
        "The chat names another port.")
    (entry,) = proposal.entries
    assert (entry.fact.document_id, entry.fact.key, entry.fact.value, entry.fact.chat_date) == (
        doc, "Grafana port", "3001", days_ago(10))
    # The routing call saw the page index, the page call the page's text.
    route_user = f.client.calls[0][0][-1]["content"]
    assert PAGE in route_user and "3001" in route_user
    assert PAGE_TEXT.strip() in f.client.calls[1][0][-1]["content"]
    assert f.unchanged()


@needs_git
def test_same_drops_entry_without_proposal(tmp_path):
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact("3000")])
    summary = f.run(routes(PAGE), edits(same()))
    assert summary.finish == counts(routed=1, new=1, pages=1, same=1, calls=2,
                                    input_tokens=200, output_tokens=20)
    assert f.proposals() == [] and f.inbox() == 0 and f.unchanged()


@needs_git
def test_unrouted_dropped_and_counted(tmp_path):
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact("Fern", key="favourite plant", scope="balcony")])
    summary = f.run(routes(None))
    assert summary.finish == counts(new=1, unrouted=1, calls=1, input_tokens=100,
                                    output_tokens=10)
    assert f.proposals() == [] and f.inbox() == 0


@needs_git
def test_chat_beyond_max_age_not_put_and_old_entries_expire(tmp_path):
    f = _Facts(tmp_path)
    f.chat(chat_date=days_ago(31))               # the default max_chat_age_days is 30
    summary = f.run()                            # no LLM call
    assert (summary.n_conversations, summary.finish) == (1, counts())
    assert f.inbox() == 0

    # A chat 30 days old still counts; once it is older, its entry and proposal go.
    f.chat(LORA, chat_date=days_ago(30))
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    assert len(f.proposals()) == 1
    f.today += timedelta(days=1)
    summary = f.run()
    assert summary.finish == counts(expired=1)
    assert f.proposals() == [] and f.inbox() == 0


@needs_git
def test_newer_chat_overwrites_value_and_recomputes_page(tmp_path):
    f = _Facts(tmp_path)
    f.chat(chat_date=days_ago(10))
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    newer = f.chat(LORA, chat_date=days_ago(2), facts=[hard_fact("3002")])
    summary = f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3002 | Grafana |")))
    assert summary.finish == counts(inbox=1, new=1, routed=1, pages=1, proposals=1, calls=2,
                                    input_tokens=200, output_tokens=20)
    (proposal,) = f.proposals()
    assert proposal.new == "| 3002 | Grafana |"
    (entry,) = proposal.entries
    assert (entry.fact.document_id, entry.fact.value) == (newer, "3002")


@needs_git
def test_a_page_with_new_entries_is_recomputed_with_its_proposed_ones(tmp_path):
    """A fact newly routed to a page whose proposals are open: they are dropped and the page's
    entries go to one call together, the proposed ones first (by id)."""
    f = _Facts(tmp_path)
    f.chat()
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    f.chat(LORA, facts=[hard_fact("9090", key="Prometheus port")])
    summary = f.run(routes(PAGE), edits(
        change("| 3000 | Grafana |", "| 3001 | Grafana |\n| 9090 | Prometheus |", 0, 1,
               reason="Grafana moved, Prometheus is new.")))
    assert summary.finish == counts(inbox=2, new=1, routed=1, pages=1, proposals=1, calls=2,
                                    input_tokens=200, output_tokens=20)
    page_user = f.client.calls[1][0][-1]["content"]
    assert "0. homelab / Grafana port: 3001" in page_user
    assert "1. homelab / Prometheus port: 9090" in page_user
    (proposal,) = f.proposals()
    assert [e.fact.value for e in proposal.entries] == ["3001", "9090"]


@needs_git
def test_a_chat_delivered_again_keeps_its_proposal_without_a_call(tmp_path):
    """A replay delivers the chat again with the same facts: nothing is new, nothing is routed
    or asked, and the open proposal keeps its id (one a confirm may already name)."""
    f = _Facts(tmp_path)
    f.chat()
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    (before,) = f.proposals()
    summary = f.run(replay=True)                 # no reply queued: a call would fail
    assert (summary.n_items, summary.finish) == (1, counts(inbox=1))
    assert f.client.calls == []
    (after,) = f.proposals()
    assert after.id == before.id and after.new == "| 3001 | Grafana |"


@needs_git
@pytest.mark.parametrize("settled", ["confirmed", "rejected", "same", "unrouted"])
def test_a_settled_fact_delivered_again_is_not_proposed_again(tmp_path, settled):
    """A fact whose proposal was confirmed or rejected, that the page has already (`same`) or
    that fits no page stays settled in the inbox until it ages out: the chat delivered again (a
    replay, a re-enrichment, the chat grew) brings no new proposal and makes no call."""
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact("3000" if settled == "same" else "3001")])
    if settled == "same":
        f.run(routes(PAGE), edits(same()))
    elif settled == "unrouted":
        f.run(routes(None))
    else:
        f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
        (proposal,) = f.proposals()
        with closing(FactStore(f.db)) as store:
            store.resolve("facts", proposal.id, settled)
    assert f.proposals() == [] and f.inbox() == 0
    summary = f.run(replay=True)                 # no reply queued: a call would fail
    assert (summary.n_items, summary.finish) == (1, counts())
    assert f.client.calls == [] and f.proposals() == [] and f.inbox() == 0


@needs_git
def test_other_pages_keep_their_proposals(tmp_path):
    """New entries routed to page B recompute B only: A's proposal keeps its id, A gets no
    call."""
    f = _Facts(tmp_path)
    other = "homelab/hosts.md"
    (f.repo / other).write_text("# Hosts\n\n| Host | IP |\n|---|---|\n| nas | 10.0.0.2 |\n",
                                encoding="utf-8")
    git(f.repo, "add", "-A")
    git(f.repo, "commit", "-q", "-m", "hosts")
    f.chat(facts=[hard_fact(), hard_fact("10.0.0.3", key="nas IP")])
    f.run(routes(PAGE, other),                   # the pages are asked in path order
          edits(change("| nas | 10.0.0.2 |", "| nas | 10.0.0.3 |")),
          edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    ids = {p.page: p.id for p in f.proposals()}
    assert set(ids) == {PAGE, other}
    f.chat(LORA, facts=[hard_fact("10.0.0.9", key="mini IP")])
    summary = f.run(routes(other), edits(
        change("| nas | 10.0.0.2 |", "| nas | 10.0.0.3 |\n| mini | 10.0.0.9 |", 0, 1)))
    assert summary.finish == counts(inbox=3, new=1, routed=1, pages=1, proposals=1, calls=2,
                                    input_tokens=200, output_tokens=20)
    assert other in f.client.calls[1][0][-1]["content"] and len(f.client.calls) == 2
    after = {p.page: p.id for p in f.proposals()}
    assert after[PAGE] == ids[PAGE] and after[other] != ids[other]


@needs_git
def test_a_linked_page_never_reaches_the_llm(tmp_path):
    """A page of the facts wiki that is a symbolic link to a file outside the clone is not in
    the index the LLM sees, and its content is never sent."""
    f = _Facts(tmp_path)
    secret = tmp_path / "secret.md"
    secret.write_text("# Secret\n\nsecret-token-123\n", encoding="utf-8")
    (f.repo / "homelab" / "notes.md").symlink_to(secret)
    git(f.repo, "add", "-A")
    git(f.repo, "commit", "-q", "-m", "a link")
    f.chat()
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    sent = json.dumps(f.client.calls)
    assert "secret-token-123" not in sent and "homelab/notes.md" not in sent


@needs_git
def test_a_page_whose_answer_stays_invalid_lets_its_facts_rest(tmp_path):
    """The answer stays invalid after the repair round: the page is named in failed_pages and
    its new facts are settled as "failed", so the next run asks nothing (no routing, no page);
    only another value of the fact brings it back."""
    f = _Facts(tmp_path)
    f.chat()
    summary = f.run(routes(PAGE), "not json", "still not json")
    (failure,) = summary.finish["failed_pages"]
    assert failure[0] == PAGE and failure[1]
    assert summary.finish | {"failed_pages": []} == counts(
        new=1, routed=1, pages=1, failed=1, calls=3, repairs=1, input_tokens=300,
        output_tokens=30)
    assert f.proposals() == [] and f.inbox() == 0
    summary = f.run()                                        # nothing to ask
    assert summary.finish == counts() and f.client.calls == []
    f.chat(LORA, facts=[hard_fact("3002")], chat_date=days_ago(5))     # another value
    summary = f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3002 | Grafana |")))
    assert summary.finish == counts(inbox=1, new=1, routed=1, pages=1, proposals=1, calls=2,
                                    input_tokens=200, output_tokens=20)


@needs_git
def test_a_failed_request_lets_nothing_rest_and_keeps_the_page_s_proposals(tmp_path):
    """A request that fails (the server, the network) may work next time: the entry stays open
    and is routed again; the page's open proposals stay as they were."""
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact()])
    f.run(routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |")))
    (before,) = f.proposals()
    f.chat(LORA, facts=[hard_fact("9091", key="Prometheus port")])
    summary = f.run(routes(PAGE), OSError("connection refused"))
    assert summary.finish["failed_pages"][0][0] == PAGE and summary.finish["failed"] == 0
    assert [p.id for p in f.proposals()] == [before.id]                 # kept
    summary = f.run(routes(PAGE), edits(change(
        "| 3000 | Grafana |", "| 3001 | Grafana |\n| 9091 | Prometheus |", 0, 1)))
    assert (summary.finish["routed"], summary.finish["proposals"]) == (1, 1)
    (after,) = f.proposals()
    assert len(after.entries) == 2


@needs_git
def test_an_entry_no_kept_edit_names_rests_as_failed(tmp_path):
    """The answer stays invalid, but one edit holds: it becomes a proposal, the fact of the
    dropped edit is settled as "failed" and does not make the next run ask the page again."""
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact(), hard_fact("9091", key="Prometheus port")])
    answer = edits(change("| 3000 | Grafana |", "| 3001 | Grafana |", 0),
                   change("| 9090 | Prometheus |", "| 9091 | Prometheus |", 1))
    summary = f.run(routes(PAGE, PAGE), answer, answer)
    assert (summary.finish["proposals"], summary.finish["failed"]) == (1, 1)
    summary = f.run()
    assert summary.finish == counts(inbox=1) and f.client.calls == []


@needs_git
def test_a_new_page_routes_the_facts_without_a_page_again(tmp_path):
    """A fact that fitted no page is routed again once the facts wiki has a page it did not have
    at the last run."""
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact("10.0.0.3", key="nas IP")])
    summary = f.run(routes(None))
    assert summary.finish["unrouted"] == 1 and f.inbox() == 0
    assert f.run().finish == counts()                              # the same pages: nothing
    hosts = "homelab/hosts.md"
    (f.repo / hosts).write_text("# Hosts\n\n| Host | IP |\n|---|---|\n| nas | 10.0.0.2 |\n",
                                encoding="utf-8")
    git(f.repo, "add", "-A")
    git(f.repo, "commit", "-q", "-m", "hosts")
    summary = f.run(routes(hosts), edits(change("| nas | 10.0.0.2 |", "| nas | 10.0.0.3 |")))
    assert (summary.finish["reopened"], summary.finish["routed"],
            summary.finish["proposals"]) == (1, 1, 1)


@needs_git
def test_a_failed_routing_is_the_finish_error_and_keeps_the_inbox(tmp_path):
    f = _Facts(tmp_path)
    f.chat()
    summary = f.run("nope", "nope")
    assert summary.finish is None and "fact routing" in summary.finish_error
    assert f.inbox() == 1


@needs_git
def test_an_empty_facts_wiki_routes_nothing_without_a_call(tmp_path):
    f = _Facts(tmp_path)
    git(f.repo, "rm", "-q", PAGE)
    git(f.repo, "commit", "-q", "-m", "empty")
    f.chat()
    summary = f.run()
    assert summary.finish == counts(new=1, unrouted=1)


@needs_git
def test_only_confirmed_facts_with_scope_and_origin_reach_the_inbox(tmp_path):
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact() | {"status": "discussed"}, hard_fact() | {"scope": " "},
                  hard_fact() | {"origin": "recalled"}])
    summary = f.run()
    assert (summary.n_items, summary.finish) == (0, counts())


def test_a_chat_without_enrichment_fails_and_comes_back(tmp_path):
    sink = FactsSink(tmp_path, name="facts", enrichment_of=lambda doc: None)
    with pytest.raises(RuntimeError, match="no enrichment"):
        sink.render_chat("perplexity:x", [object()], ())
    assert sink.render_chat("perplexity:x", [], ()) == []
    assert sink.enrichment == "required"
    assert sink.namespace == str(tmp_path.resolve())
    assert sink.pull() == "local"


@needs_git
def test_an_invalid_edit_drops_alone_the_valid_ones_become_proposals(tmp_path):
    """Still invalid after the repair round: the valid edits of the page become proposals, the
    invalid one is named in dropped_edits and its fact rests as "failed"."""
    f = _Facts(tmp_path)
    f.chat(facts=[hard_fact(), hard_fact("9091", key="Prometheus port")])
    answer = edits(change("| 3000 | Grafana |", "| 3001 | Grafana |", 0),
                   change("| 9090 | Prometheus |", "| 9091 | Prometheus |", 1))
    summary = f.run(routes(PAGE, PAGE), answer, answer)
    ((page, reason),) = summary.finish["dropped_edits"]
    assert page == PAGE and "edit 1 (change): old text not found" in reason
    assert summary.finish | {"dropped_edits": []} == counts(
        inbox=1, new=2, routed=2, pages=1, proposals=1, failed=1, calls=3, repairs=1,
        input_tokens=300, output_tokens=30)
    (proposal,) = f.proposals()
    assert [e.fact.key for e in proposal.entries] == ["Grafana port"]
    assert f.unchanged()
