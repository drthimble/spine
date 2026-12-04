"""Every instance writes its user's facts file `_facts/<name>.json` from its wiki sink: the facts
of the chats the wiki's gate would deliver (one verdict per young chat and per chat of the file as
it was), the newest per key and scope, written only when it changes and committed with the run;
`delete` takes a chat's facts out in the same commit as its chat file. The gate here is a fake
verdict per chat, as wiring.gate_for hands the real one in (use_gate)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from spine.facts.shared import FactsSetup
from spine.sink.runner import Verdict
from tests.helpers import needs_git
from tests.wiki_helpers import (BASE, LORA, Wiki, commits, committed_files, init_repo,
                                write_wiki_settings)

pytestmark = needs_git

USER = "tcgoellnitz"
FACTS = f"_facts/{USER}.json"
TODAY = date(2026, 12, 1)


def hard_fact(value: str = "8888", key: str = "hindsight port", scope: str = "mini") -> dict:
    return {"topic": "homelab", "kind": "port", "key": key, "value": value, "scope": scope,
            "status": "confirmed", "origin": "observed"}


def on(day: str) -> str:
    """The chat_date of a chat on `day` (MM-DD of 2026), as the enrichment stores it: the
    timestamp of its last turn."""
    return f"2026-{day}T10:00:00+00:00"


class _Own:
    """A Wiki whose sink writes USER's facts file: `kinds` is the fake gate's verdict per chat
    (deliver unless named)."""

    def __init__(self, tmp_path):
        self.wiki = Wiki(tmp_path)
        self.kinds: dict[str, str] = {}

    def build(self, *, accepts=("chats", "facts"), gate: bool = True, pages: bool = False):
        """Build the sink anew as the next command does: with `facts` in `accepts` a
        FactsSetup for USER; with `gate` the fake verdict handed in (gate_for), else none (as
        sink_for builds it)."""
        facts = (FactsSetup(USER, self.wiki.store.recent, 30, today=lambda: TODAY)
                 if "facts" in accepts else None)
        self.wiki.use(pages=pages, author=USER, accepts_chats="chats" in accepts, facts=facts)
        if gate:
            self.wiki.sink.use_gate(lambda doc: Verdict(self.kinds.get(doc, "deliver")))

    def chat(self, fixture: str, *, day: str = "11-20", facts=None, tags=("homelab",),
             title: str = "Hindsight setup") -> str:
        doc = self.wiki.ingest(fixture)
        self.enrich(doc, day=day, facts=facts, tags=tags, title=title)
        return doc

    def enrich(self, doc: str, *, day: str = "11-20", facts=None, tags=("homelab",),
               title: str = "Hindsight setup") -> None:
        self.wiki.enrich(doc, chat_date=on(day), tags=tags, title=title,
                         hard_facts=[hard_fact()] if facts is None else facts)

    def sync(self):
        summary = self.wiki.runner.sync()
        assert (summary.n_failed, summary.finish_error) == (0, None), summary
        return summary

    def entries(self) -> list[dict]:
        return json.loads(self.wiki.text(FACTS))["facts"]

    def close(self):
        self.wiki.close()


@pytest.fixture
def own(tmp_path):
    o = _Own(tmp_path)
    yield o
    o.close()


@pytest.mark.parametrize("pages", [False, True])
def test_own_file_written_and_committed(own, pages):
    own.build(pages=pages)
    a = own.chat(BASE)
    summary = own.sync()
    assert own.entries() == [{
        "topic": "homelab", "key": "hindsight port", "value": "8888", "scope": "mini",
        "kind": "port", "status": "confirmed", "origin": "observed", "tags": ["homelab"],
        "chat_id": a, "chat_date": "2026-11-20", "title": "Hindsight setup",
        "chat_path": own.wiki.path_of(a)}]
    assert own.wiki.path_of(a).startswith("chats/2026/")
    assert summary.finish["facts_shared"] == 1
    assert "facts_files" not in summary.finish
    assert FACTS in committed_files(own.wiki.repo)
    assert own.wiki.path_of(a) in committed_files(own.wiki.repo)


def test_unchanged_file_not_written(own):
    own.build()
    own.chat(BASE)
    own.sync()
    before, head = own.wiki.files()[FACTS], own.wiki.head()
    own.build()
    summary = own.sync()
    assert summary.finish["committed"] is False
    assert own.wiki.head() == head
    assert own.wiki.files()[FACTS] == before


def test_deferred_chat_keeps_facts(own):
    """Review focus: a chat that waits (newly enriched, the home wiki lacks its file yet) keeps
    its entries; the file does not change."""
    own.build()
    a = own.chat(BASE)
    own.sync()
    before, head = own.wiki.files()[FACTS], own.wiki.head()
    own.enrich(a, facts=[hard_fact("9999")])        # what a delivery would take now
    own.kinds[a] = "deferred"
    own.build()
    summary = own.sync()
    assert own.wiki.files()[FACTS] == before
    assert own.wiki.head() == head
    assert summary.finish["facts_shared"] == 1


def test_unshared_or_old_chat_leaves_file(own):
    own.build()
    a = own.chat(BASE)
    own.sync()
    assert [entry["chat_id"] for entry in own.entries()] == [a]
    own.kinds[a] = "excluded"
    b = own.chat(LORA, day="10-20", facts=[hard_fact("1234", key="grafana port")])
    own.build()
    summary = own.sync()
    assert own.entries() == []
    assert summary.finish["facts_shared"] == 0
    assert FACTS in committed_files(own.wiki.repo)
    assert b not in own.wiki.text(FACTS)


def test_old_chat_in_the_file_leaves_it(own):
    own.build()
    a = own.chat(BASE, day="11-20")
    own.sync()
    assert [entry["chat_id"] for entry in own.entries()] == [a]
    own.wiki.sink.use_gate(lambda doc: Verdict("deferred"))
    own.wiki.sink.facts = FactsSetup(USER, own.wiki.store.recent, 30,
                                     today=lambda: TODAY + timedelta(days=30))
    own.sync()
    assert own.entries() == []


def test_newer_chat_overwrites(own):
    own.build()
    own.chat(BASE, day="11-10", facts=[hard_fact("8888")])
    b = own.chat(LORA, day="11-20", facts=[hard_fact("9999")])
    own.sync()
    assert [(entry["value"], entry["chat_id"]) for entry in own.entries()] == [("9999", b)]


def test_same_day_is_decided_by_the_key_not_the_time(own):
    """A delivered chat (its enrichment holds the full timestamp) and a deferred one (its entry
    in the file holds the day) of the same day: the greater chat id wins, as `newest` says, not
    the timestamp's string form."""
    own.build()
    a = own.chat(BASE, day="11-20", facts=[hard_fact("1111")])
    b = own.chat(LORA, day="11-20", facts=[hard_fact("2222")])
    low, high = sorted([a, b])
    own.kinds[low] = "excluded"
    own.sync()
    assert [entry["chat_id"] for entry in own.entries()] == [high]
    own.kinds.pop(low)
    own.kinds[high] = "deferred"                    # its entry now comes from the file (the day)
    own.sync()
    assert [entry["chat_id"] for entry in own.entries()] == [high]


def test_facts_only_wiki(own):
    own.build(accepts=("facts",))
    own.chat(BASE)
    summary = own.sync()
    assert [entry["chat_path"] for entry in own.entries()] == [None]
    assert not (own.wiki.repo / "chats").exists()
    assert summary.finish["facts_shared"] == 1
    assert committed_files(own.wiki.repo) == [FACTS]


def test_no_facts_no_file(own):
    own.build(accepts=("chats",))
    own.chat(BASE)
    summary = own.sync()
    assert not (own.wiki.repo / "_facts").exists()
    assert "facts_shared" not in summary.finish


def test_without_gate_file_kept(own):
    own.build()
    a = own.chat(BASE)
    own.sync()
    before = own.wiki.files()[FACTS]
    own.enrich(a, facts=[hard_fact("9999")])
    own.build(gate=False)
    summary = own.sync()
    assert own.wiki.files()[FACTS] == before
    assert "facts_shared" not in summary.finish


def test_an_unreadable_own_file_is_named_and_written_anew(own):
    own.build()
    own.chat(BASE)
    (own.wiki.repo / "_facts").mkdir()
    (own.wiki.repo / FACTS).write_text("<<<<<<< merge rest\n", encoding="utf-8")
    summary = own.sync()
    ((path, reason),) = summary.finish["facts_files"]
    assert path == FACTS and reason.startswith("not JSON")
    assert [entry["value"] for entry in own.entries()] == ["8888"]


def test_delete_removes_facts_in_same_commit(own):
    own.build()
    a = own.chat(BASE, facts=[hard_fact("8888")])
    b = own.chat(LORA, facts=[hard_fact("1234", key="grafana port")])
    own.sync()
    path_a = own.wiki.path_of(a)
    n = len(commits(own.wiki.repo))
    own.build(accepts=(), gate=False)                # as sink_for builds it: no facts setup
    own.wiki.sink.delete([a])
    assert len(commits(own.wiki.repo)) == n + 1
    assert committed_files(own.wiki.repo) == sorted([FACTS, path_a])
    assert not (own.wiki.repo / path_a).exists()
    assert [entry["chat_id"] for entry in own.entries()] == [b]


def test_delete_commits_a_smaller_facts_file_alone(own):
    own.build(accepts=("facts",))
    a = own.chat(BASE)
    own.sync()
    n = len(commits(own.wiki.repo))
    own.build(accepts=(), gate=False)
    own.wiki.sink.delete([a])
    assert len(commits(own.wiki.repo)) == n + 1
    assert committed_files(own.wiki.repo) == [FACTS]
    assert own.entries() == []
    own.wiki.sink.delete([a])                        # nothing left to take out: no commit
    assert len(commits(own.wiki.repo)) == n + 1


def test_name_refused(tmp_path, close_after):
    from spine import wiring
    from spine.config import EnrichConfig, SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import ResolvedSink
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), accepts=["chats", "facts"],
                               pages=False)
    config = SinkConfig(name="wiki", provider="wiki", repo=str(repo), max_chat_age_days=30)
    enrich = EnrichConfig(base_url="http://x", model="m", tags=str(tmp_path / "tags.txt"))
    store = close_after(EnrichStore(tmp_path / "t.db"))
    with pytest.raises(wiring.SinkSetupError, match=r"^sink 'wiki': .*_facts"):
        wiring._prepare_wiki(ResolvedSink(config, author="a/b"), enrich, store, None)
    prepared = wiring._prepare_wiki(ResolvedSink(config, author=USER), enrich, store, None)
    setup = prepared["facts"]
    assert (setup.user, setup.max_chat_age_days, setup.recent) == (USER, 30, store.recent)
    # Without facts in accepts, no setup and no check of the name.
    write_wiki_settings(repo, accepts=["chats"], pages=False)
    assert "facts" not in wiring._prepare_wiki(ResolvedSink(config, author="a/b"), enrich,
                                               store, None)


def test_gate_for_hands_the_gate_to_the_sink(monkeypatch):
    from spine import wiring
    from spine.config import SinkConfig
    from spine.sink import ResolvedSink

    class Built:
        enrichment = None
        handed = None

        def use_gate(self, verdict):
            self.handed = verdict

    built = Built()
    resolved = ResolvedSink(SinkConfig(name="wiki", provider="wiki"))
    monkeypatch.setattr(wiring, "prepared_sink_for", lambda *a, **k: (resolved, built))
    _, sink, gate = wiring.gate_for(SimpleNamespace(enrich=None), resolved.config, log=None,
                                    enrich_store=None, approval_store=None, tag_error=None)
    assert sink is built and built.handed == gate.verdict
