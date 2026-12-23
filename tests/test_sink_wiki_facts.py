"""Every instance writes its author's facts file `_facts/<author>.json` from its
wiki sink: the facts of the chats the wiki's gate would deliver (one verdict per young chat and per chat of the file as
it was), the newest per key and scope, written only when it changes and committed with the run;
`delete` takes a chat's facts out in the same commit as its chat file. The maintainer's instance
then reads every author's file and reconciles its basket (spine/facts/run.py) in the same run. The
gate here is a fake verdict per chat, as wiring.gate_for hands the real one in (use_gate)."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from spine.facts.shared import FactsSetup, render_facts_file
from spine.facts.store import Fact, FactStore
from spine.sink.runner import Verdict
from tests.fakes import FakeChatClient
from tests.helpers import needs_git
from tests.wiki_helpers import (BASE, LORA, Wiki, commits, committed_files, git, init_repo,
                                write_wiki_settings)

pytestmark = needs_git

USER = "tcgoellnitz"
FACTS = f"_facts/{USER}.json"
TODAY = date(2026, 12, 1)
OTTO = "_facts/otto.json"
PAGE = "homelab/ports.md"
PAGE_TEXT = ("---\nauthor: otto\ntags: [homelab]\ndescription: Ports of the homelab services\n"
             "---\n# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n")
GRAFANA = {"kind": "change", "entries": [0], "old": "| 3000 | Grafana |",
           "new": "| 3001 | Grafana |", "reason": "The chat names another port."}


def hard_fact(value: str = "8888", key: str = "hindsight port", scope: str = "mini") -> dict:
    return {"topic": "homelab", "kind": "port", "key": key, "value": value, "scope": scope,
            "status": "confirmed", "origin": "observed"}


def on(day: str) -> str:
    """The chat_date of a chat on `day` (MM-DD of 2026), as the enrichment stores it: the
    timestamp of its last turn."""
    return f"2026-{day}T10:00:00+00:00"


class _Own:
    """A Wiki whose sink writes the facts file of USER: `kinds` is the fake gate's verdict per
    chat (deliver unless named)."""

    def __init__(self, tmp_path):
        self.wiki = Wiki(tmp_path)
        self.kinds: dict[str, str] = {}

    def build(self, *, accepts=("chats", "facts"), gate: bool = True, pages: bool = False,
              replies=None, author: str = USER):
        """Build the sink anew as the next command does: with `facts` in `accepts` a
        FactsSetup for `author`; with `replies` they are the maintainer: the setup gets a
        FakeChatClient of them (kept in `client`) and the SSOT file; with `gate` the fake
        verdict handed in and whether this SSOT knows a chat (gate_for), else none (as sink_for
        builds it)."""
        self.client = None if replies is None else FakeChatClient(list(replies))
        facts = (FactsSetup(author, self.wiki.store.recent, 30, today=lambda: TODAY,
                            client=self.client,
                            db=None if replies is None else self.wiki.db)
                 if "facts" in accepts else None)
        self.wiki.use(pages=pages, author=author,
                      accepts_chats="chats" in accepts, facts=facts)
        if gate:
            self.wiki.sink.use_gate(lambda doc: Verdict(self.kinds.get(doc, "deliver")),
                                    self.wiki.log.knows)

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

    def hand(self, path: str, text: str) -> None:
        """A file a human (or another instance) put into the wiki, committed."""
        (self.wiki.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (self.wiki.repo / path).write_text(text, encoding="utf-8")
        git(self.wiki.repo, "add", path)
        git(self.wiki.repo, "commit", "-q", "-m", f"hand: {path}")

    def otto(self, value: str = "3001") -> None:
        """Otto's facts file with his Grafana port, from a chat of 2026-11-25."""
        self.hand(OTTO, render_facts_file("otto", [Fact(
            "c-otto", "2026-11-25", "homelab", "port", "Grafana port", value, "mini",
            "confirmed", "observed", ("homelab",), "otto", "Otto's chat",
            "chats/2026/otto.md")]))

    def proposals(self):
        with closing(FactStore(self.wiki.db)) as store:
            return store.open("wiki")

    def inbox_rows(self) -> int:
        with closing(FactStore(self.wiki.db)) as store:
            return store._con.execute("SELECT COUNT(*) FROM fact_inbox").fetchone()[0]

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
    assert json.loads(own.wiki.text(FACTS))["author"] == USER      # the file keeps its author


def _other_instances(own, *, day: str = "2026-11-25", value: str = "3001") -> dict:
    """Add to USER's facts file an entry of a chat this instance's SSOT does not know (another
    instance of USER shares it), committed; the entry."""
    data = json.loads(own.wiki.text(FACTS))
    entry = {"topic": "homelab", "key": "grafana port", "value": value, "scope": "mini",
             "kind": "port", "status": "confirmed", "origin": "observed", "tags": ["homelab"],
             "chat_id": "c-mini", "chat_date": day, "title": "On the mini", "chat_path": None}
    data["facts"].append(entry)
    own.hand(FACTS, json.dumps(data))
    return entry


def test_delete_leaves_the_entries_of_another_instances_chats(own):
    """Delete takes the deleted chat's facts out of the author's file; the entries of a chat
    this instance does not know (another instance of the author shares it) stay."""
    own.build()
    a = own.chat(BASE)
    own.sync()
    other = _other_instances(own)
    own.build(accepts=(), gate=False)
    own.wiki.sink.delete([a])
    assert own.entries() == [other]


def test_the_entries_of_a_chat_this_instance_does_not_know_stay(own):
    """An author with a second instance has the one file `_facts/<author>.json`: a run decides
    on the chats this instance knows and leaves the others' entries as they are, until their
    chat is too old; the gate is not asked about them."""
    own.build()
    a = own.chat(BASE)
    own.sync()
    other = _other_instances(own)
    own.build()
    own.sync()
    assert [e["chat_id"] for e in own.entries()] == sorted([a, "c-mini"], key=lambda c: (
        "grafana port" if c == "c-mini" else "hindsight port"))
    own.kinds[a] = "excluded"                        # no longer shared here
    own.build()
    own.sync()
    assert own.entries() == [other]
    _ = _other_instances  # the entry of a chat older than max_chat_age_days leaves, whoever's
    data = json.loads(own.wiki.text(FACTS))
    data["facts"][0]["chat_date"] = "2026-10-01"
    own.hand(FACTS, json.dumps(data))
    own.build()
    own.sync()
    assert own.entries() == []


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


def test_prepare_wiki_gives_the_facts_setup(tmp_path, close_after):
    """_prepare_wiki gives a wiki that accepts facts its FactsSetup, of the author; a wiki that
    does not accept facts gets none."""
    from spine import wiring
    from spine.config import EnrichConfig, SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import ResolvedSink
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), accepts=["chats", "facts"],
                               pages=False)
    config = SinkConfig(name="wiki", provider="wiki", repo=str(repo), max_chat_age_days=30)
    enrich = EnrichConfig(base_url="http://x", model="m", tags=str(tmp_path / "tags.txt"))
    store = close_after(EnrichStore(tmp_path / "t.db"))
    db = tmp_path / "t.db"
    prepared = wiring._prepare_wiki(ResolvedSink(config, author=USER), enrich, store, None, db)
    setup = prepared["facts"]
    assert (setup.user, setup.max_chat_age_days, setup.recent) == (USER, 30, store.recent)
    write_wiki_settings(repo, accepts=["chats"], pages=False)
    assert "facts" not in wiring._prepare_wiki(ResolvedSink(config, author=USER), enrich,
                                               store, None, db)


def test_an_author_that_cannot_name_a_file_is_a_facts_error(own):
    """A wiki that accepts facts and an author whose name cannot be a file's (a slash): no
    facts file is written and the basket does not run (this author's facts would be missing
    from it, and their open entries deleted): the coded wiki.facts_author is `facts_error`
    (rc 2). The chat files are written and committed all the same."""
    from spine.cli import _print_finish
    own.hand(PAGE, PAGE_TEXT)
    own.otto()
    own.build(author="a/b", replies=[])
    a = own.chat(BASE)
    summary = own.sync()
    finish = summary.finish
    assert finish["facts_error"] == ("this wiki accepts facts: the author 'a/b' cannot name "
                                     "the facts file _facts/<author>.json: the name has a "
                                     "slash or a backslash")
    assert [m.code for m in finish["facts_error"].messages] == ["wiki.facts_author"]
    assert sorted(p.name for p in (own.wiki.repo / "_facts").iterdir()) == ["otto.json"]
    assert own.inbox_rows() == 0 and own.client.calls == []
    assert own.wiki.path_of(a) in committed_files(own.wiki.repo)
    assert _print_finish(finish) is True
    own.wiki.sink.delete([a])                        # no own file: nothing to take out
    assert sorted(p.name for p in (own.wiki.repo / "_facts").iterdir()) == ["otto.json"]


@pytest.mark.parametrize("maintainer, decides", [(USER, True), ("otto", False)])
def test_prepare_wiki_gives_the_maintainer_its_basket(tmp_path, close_after, monkeypatch,
                                                      maintainer, decides):
    """The FactsSetup gets the strict LLM client and the SSOT file exactly where this instance
    decides the facts (decides_facts: the maintainer), pages or not; another instance gets
    neither and builds no client for them."""
    from spine import wiring
    from spine.config import EnrichConfig, SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import ResolvedSink
    built = []
    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: built.append(cfg) or cfg)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), accepts=["facts"], pages=False,
                               maintainer=maintainer)
    config = SinkConfig(name="wiki", provider="wiki", repo=str(repo), max_chat_age_days=30)
    enrich = EnrichConfig(base_url="http://x", model="m", tags=str(tmp_path / "tags.txt"))
    store = close_after(EnrichStore(tmp_path / "t.db"))
    db = tmp_path / "s.db"
    setup = wiring._prepare_wiki(ResolvedSink(config, author=USER), enrich, store, None,
                                 db)["facts"]
    if decides:
        assert (setup.client, setup.db) == (enrich.strict_config(), db)
        assert built == [enrich.strict_config()]
    else:
        assert (setup.client, setup.db, built) == (None, None, [])


def test_gate_for_hands_the_gate_to_the_sink(monkeypatch):
    from spine import wiring
    from spine.config import SinkConfig
    from spine.sink import ResolvedSink

    class Built:
        enrichment = None
        handed = None

        def use_gate(self, verdict, known):
            self.handed = (verdict, known)

    built = Built()
    log = SimpleNamespace(knows=lambda chat_id: chat_id == "a")
    resolved = ResolvedSink(SinkConfig(name="wiki", provider="wiki"))
    monkeypatch.setattr(wiring, "prepared_sink_for", lambda *a, **k: (resolved, built))
    _, sink, gate = wiring.gate_for(SimpleNamespace(enrich=None), resolved.config, log=log,
                                    enrich_store=None, approval_store=None, tag_error=None)
    assert sink is built and built.handed == (gate.verdict, log.knows)


def routes(*paths) -> str:
    return json.dumps({"routes": [{"index": i, "path": p} for i, p in enumerate(paths)]})


def _maintained(own, *, pages: bool) -> SimpleNamespace:
    """The maintainer's run: PAGE (Otto's human page, tagged homelab), Otto's file and USER's
    own chat, whose fact fits no page (tagged cooking: no call); Otto's fact is routed to PAGE
    and gets a proposal."""
    own.hand(PAGE, PAGE_TEXT)
    own.otto()
    own.build(pages=pages, replies=[routes(PAGE), json.dumps({"edits": [GRAFANA]})])
    own.chat(BASE, tags=("cooking",))
    return own.sync()


def test_maintainer_reads_all_files(own):
    summary = _maintained(own, pages=True)
    (proposal,) = own.proposals()
    assert (proposal.page, proposal.old, proposal.new) == (
        PAGE, "| 3000 | Grafana |", "| 3001 | Grafana |")
    (entry,) = proposal.entries
    assert (entry.fact.user, entry.fact.document_id, entry.fact.chat_path) == (
        "otto", "c-otto", "chats/2026/otto.md")
    finish = summary.finish
    assert (finish["facts_proposals"], finish["facts_new"], finish["facts_routed"],
            finish["facts_unrouted"], finish["facts_calls"]) == (1, 2, 1, 1, 2)
    assert finish["facts_failed_pages"] == [] and finish["facts_dropped_edits"] == []
    assert "facts_files" not in finish and "facts_error" not in finish
    assert finish["facts_shared"] == 1 and "pages" in finish         # the pages ran too
    assert len(own.client.calls) == 2
    assert own.wiki.text(PAGE) == PAGE_TEXT                          # nothing written
    assert FACTS in committed_files(own.wiki.repo)


def test_facts_without_pages(own):
    """Decision 12: the maintainer reconciles wherever it decides the facts, pages or not."""
    summary = _maintained(own, pages=False)
    assert summary.finish["facts_proposals"] == 1
    assert [p.entries[0].fact.user for p in own.proposals()] == ["otto"]
    assert "pages" not in summary.finish


def test_other_instance_no_basket(own):
    """Another maintainer: the own file is written, no call, no row in the basket."""
    own.hand(PAGE, PAGE_TEXT)
    own.otto()
    own.build()                                    # FactsSetup without client and db
    own.chat(BASE)
    summary = own.sync()
    assert [entry["value"] for entry in own.entries()] == ["8888"]
    assert own.inbox_rows() == 0
    assert not any(key.startswith("facts_") and key != "facts_shared" for key in summary.finish)


def test_broken_file_stops_basket(own, capsys):
    """Review focus: another user's file breaks; the run over the basket stops for this run
    (FACTS FILE, rc 2), no open entry and no proposal is lost, no call is made."""
    from spine.cli import _print_finish
    _maintained(own, pages=False)
    (before,) = own.proposals()
    own.hand(OTTO, "<<<<<<< merge rest\n")
    own.build(replies=[])
    summary = own.sync()
    ((path, reason),) = summary.finish["facts_files"]
    assert path == OTTO and reason.startswith("not JSON")
    assert not any(key.startswith("facts_") and key not in ("facts_shared", "facts_files")
                   for key in summary.finish)
    assert own.proposals() == [before]
    assert own.client.calls == []
    capsys.readouterr()
    assert _print_finish(summary.finish) is True
    lines = capsys.readouterr().out.splitlines()
    assert f"  FACTS FILE {OTTO}: {reason}" in lines
    # Repaired, the next run reconciles again: Otto's value is the same, no new call.
    own.otto()
    own.build(replies=[])
    summary = own.sync()
    assert "facts_files" not in summary.finish and summary.finish["facts_calls"] == 0
    assert own.proposals() == [before]


def test_a_broken_own_file_stops_basket(own):
    """The user's own file cannot be read: _share_facts writes it anew from the young chats
    only, so the basket would see a part of the user's facts and drop open entries. The run
    over the basket waits for the next run (FACTS FILE as for another user's file); the
    proposals stay, no call is made."""
    _maintained(own, pages=False)
    (before,) = own.proposals()
    own.hand(FACTS, "<<<<<<< merge rest\n")
    own.build(replies=[])
    summary = own.sync()
    ((path, reason),) = summary.finish["facts_files"]
    assert path == FACTS and reason.startswith("not JSON")
    assert not any(key.startswith("facts_") and key not in ("facts_shared", "facts_files")
                   for key in summary.finish)
    assert own.proposals() == [before]
    assert own.client.calls == []
    # Its file is whole again: the next run reconciles.
    own.build(replies=[])
    summary = own.sync()
    assert "facts_files" not in summary.finish and summary.finish["facts_calls"] == 0
    assert own.proposals() == [before]


def test_a_failed_routing_is_facts_error_and_the_pages_still_run(own):
    """Decision 27: the routing call fails: `facts_error`, the basket stays, the wiki's run goes
    on (pages, commit)."""
    own.hand(PAGE, PAGE_TEXT)
    own.otto()
    own.build(pages=True, replies=[ConnectionError("forge out of reach")])
    own.chat(BASE, tags=("cooking",))
    summary = own.sync()
    assert "forge out of reach" in summary.finish["facts_error"]
    assert "pages" in summary.finish and summary.finish["committed"] is True
    assert own.proposals() == []
    with closing(FactStore(own.wiki.db)) as store:
        # Nothing settled: both entries are routed again next run.
        assert sorted(e.fact.user for e in store.unassigned("wiki")) == ["otto", USER]


def test_a_broken_fact_table_does_not_stop_the_wiki_run(own):
    """A fact_inbox the basket cannot use (columns missing): the basket cannot run,
    `facts_error` says why (rc 2); the chat files and the pages are still built and
    committed."""
    import sqlite3

    from spine.cli import _print_finish
    con = sqlite3.connect(own.wiki.db)
    with con:
        con.execute("DROP TABLE fact_inbox")
        con.execute("CREATE TABLE fact_inbox (id INTEGER PRIMARY KEY, sink TEXT, "
                    "norm_key TEXT, norm_scope TEXT, value TEXT, document_id TEXT, "
                    "chat_date TEXT, proposal INTEGER)")
    con.close()
    own.hand(PAGE, PAGE_TEXT)
    own.otto()
    own.build(pages=True, replies=[])
    a = own.chat(BASE)
    summary = own.sync()
    finish = summary.finish
    assert "the facts basket in" in finish["facts_error"], finish
    assert finish["committed"] is True and "pages" in finish
    assert own.wiki.path_of(a) in committed_files(own.wiki.repo)
    assert FACTS in committed_files(own.wiki.repo)
    assert own.client.calls == []
    assert _print_finish(finish) is True


def test_a_key_twice_is_no_facts_error(own, monkeypatch):
    """A ValueError from the basket (FactStore.take: a key twice, a programming error) is not a
    facts_error: the finish fails."""
    import spine.sink.wiki as wiki_module

    def twice(*args, **kwargs):
        raise ValueError("a key twice")
    monkeypatch.setattr(wiki_module, "reconcile", twice)
    own.build(replies=[])
    own.chat(BASE)
    summary = own.wiki.runner.sync()
    assert "a key twice" in summary.finish_error


def test_problem_paths_are_stored_safely(own, monkeypatch):
    """A name in `_facts/` may carry a lone surrogate (surrogateescape): the details hold it
    replaced, so they can be printed and stored as UTF-8."""
    import spine.sink.wiki as wiki_module
    monkeypatch.setattr(wiki_module, "read_facts_files",
                        lambda root: ([], [("_facts/\udcff.json", "name \udcff refused")]))
    own.build(replies=[])
    own.chat(BASE)
    summary = own.sync()
    assert summary.finish["facts_files"] == [["_facts/?.json", "name ? refused"]]
    assert own.client.calls == []


# --- two instances on one forge: the central path --------------------------------------------

@pytest.mark.parametrize("other_author", ["otto", USER],
                         ids=["two authors", "one author, two instances"])
def test_two_instances_push_at_once_and_the_maintainer_reads_all_facts(tmp_path, other_author):
    """Two instances share a wiki on a forge (a bare origin). The maintainer pushes first; the
    other instance, which pulled before that, is behind: git refuses its push, it merges origin
    and pushes again. Two authors have a file each. Two instances of one author (a laptop and a
    Mac mini) write the one file `_facts/<author>.json`: the merge conflict in it merges both
    sides, and each instance leaves the entries of the other's chats as they are. Either way
    the maintainer's next run (pull, then the run) reads all facts: none lost, each with its
    author."""
    from spine.wiki.publish import Publisher
    from tests.wiki_helpers import FakeForge
    origin = tmp_path / "o" / "wiki.git"
    git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(origin))
    seed = write_wiki_settings(init_repo(tmp_path / "seed"), maintainer=USER,
                               accepts=["chats", "facts"], pages=False)
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/main")
    authors = {"laptop": USER, "mini": other_author}
    wikis: dict[str, Wiki] = {}
    clients: dict[str, FakeChatClient] = {}
    try:
        for instance in authors:
            (tmp_path / instance).mkdir()
            wiki = wikis[instance] = Wiki(tmp_path / instance)
            git(wiki.repo, "remote", "add", "origin", str(origin))
            git(wiki.repo, "fetch", "-q", "origin")
            git(wiki.repo, "checkout", "-q", "-B", "main", "origin/main")

        def build(instance: str) -> Wiki:
            """The sink of the instance `instance` as the next command builds it: an instance of
            the maintainer USER decides the facts (a client without replies: no page, no
            call), as decides_facts has it."""
            wiki, author = wikis[instance], authors[instance]
            client = clients[instance] = FakeChatClient([])
            maintainer = author == USER
            facts = FactsSetup(author, wiki.store.recent, 30, today=lambda: TODAY,
                               client=client if maintainer else None,
                               db=wiki.db if maintainer else None)
            publisher = Publisher(wiki.repo, FakeForge(), clone_url=str(origin),
                                  token="t", token_source="token_env T")
            wiki.use(pages=False, author=author, accepts_chats=True,
                     facts=facts, publisher=publisher)
            wiki.sink.use_gate(lambda doc: Verdict("deliver"), wiki.log.knows)
            return wiki

        mine, other = build("laptop"), build("mini")
        for wiki, fixture, fact in ((mine, BASE, hard_fact()),
                                    (other, LORA, hard_fact("3001", key="grafana port"))):
            doc = wiki.ingest(fixture)
            wiki.enrich(doc, chat_date=on("11-20"), tags=("homelab",), title="Setup",
                        hard_facts=[fact])
            assert wiki.sink.pull() == "up to date"
        first = mine.runner.sync()
        assert (first.n_failed, first.finish_error) == (0, None)
        assert first.finish["pushed"] == "main" and not first.finish.get("push_retries")
        assert first.finish["facts_new"] == 1
        behind = other.runner.sync()                 # pulled before the maintainer's push
        assert (behind.n_failed, behind.finish_error) == (0, None)
        assert (behind.finish["pushed"], behind.finish["push_retries"]) == ("main", 1)
        assert other.sink.publisher.facts_kept == []         # merged, nothing lost
        on_origin = git(origin, "ls-tree", "-r", "--name-only", "main").stdout.split()
        files = {f"_facts/{author}.json" for author in authors.values()}
        assert files == {name for name in on_origin if name.startswith("_facts/")}
        keys = sorted(entry["key"] for name in files
                      for entry in json.loads(git(origin, "show", f"main:{name}").stdout)["facts"])
        assert keys == ["grafana port", "hindsight port"]
        mine = build("laptop")
        mine.sink.pull()
        again = mine.runner.sync()
        assert (again.n_failed, again.finish_error) == (0, None)
        assert "facts_files" not in again.finish and "facts_error" not in again.finish
        assert again.finish["facts_new"] == 1                         # the other instance's
        with closing(FactStore(mine.db)) as store:
            rows = store._con.execute("SELECT user, key, value FROM fact_inbox "
                                      "ORDER BY key").fetchall()
        assert rows == [(other_author, "grafana port", "3001"), (USER, "hindsight port", "8888")]
        assert clients["laptop"].calls == []
        # The laptop's run left the mini's entry in the file (it does not know that chat).
        assert not again.finish.get("committed") or FACTS not in committed_files(mine.repo)
    finally:
        for wiki in wikis.values():
            wiki.close()
