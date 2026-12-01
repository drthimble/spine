# tests/test_cli_facts.py
"""The CLI with a facts sink: `spine sync` pulls the facts wiki, runs the sink and prints its
counts and failed pages; `spine wiki init --sink facts` clones the facts wiki. Nothing reaches
the network: the forge is a FakeForge, origin a bare repo, the LLM a FakeChatClient."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta

from spine.cli import main
from spine.facts.store import FactStore
from spine.log import EventLog
from tests.cli_helpers import BASE, enrich_block, runs, toml
from tests.enrich_helpers import put_enrichment
from tests.helpers import ingest_copy, needs_git
from tests.test_sink_facts import PAGE, PAGE_TEXT, change, edits, hard_fact, routes

TOKEN = "s3cret-T0ken"
WEB_URL = "https://forge.invalid/o/facts"
FACTS = f"""
[wikis.facts]
web_url = "{WEB_URL}"
forge = "forgejo"
token_env = "SPINE_TEST_TOKEN"

[sinks.facts]
provider = "facts"
wiki = "facts"
repo = "facts"
"""


class _FactsSetup:
    """An SSOT with BASE, enriched yesterday with hard_fact(); the facts wiki's forge repository
    `origin` (a bare repo) holding PAGE, pushed from `web` (the forge's web editor); FORGES
    ["forgejo"] builds a FakeForge, the token is in SPINE_TEST_TOKEN, every wiki connection
    clones origin, and wiring.build_llm_client gives FakeChatClients of `replies`. With
    `clone`, the sink's repo is a clone of origin."""

    def __init__(self, tmp_path, monkeypatch, *, clone: bool = True):
        from spine import wiring
        from spine.wiki.forges import FORGES
        from tests.fakes import FakeChatClient
        from tests.wiki_helpers import FakeForge, clone_from, forgejo_stand_in, git, init_repo
        self.tmp = tmp_path
        self.db = tmp_path / "s.db"
        with closing(EventLog(self.db)) as log:
            ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
            (self.doc,) = log.document_ids()
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            put_enrichment(self.db, log, self.doc, chat_date=f"{yesterday}T10:00:00+00:00",
                           hard_facts=[hard_fact()])
        self.origin = tmp_path / "o" / "facts.git"
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))
        self.web_commit({PAGE: PAGE_TEXT}, "the facts wiki")
        self.repo = tmp_path / "facts"
        if clone:
            git(tmp_path, "clone", "-q", self.origin.as_uri(), str(self.repo))
        self.forge = FakeForge()
        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(lambda url, token: self.forge))
        clone_from(monkeypatch, self.origin)
        monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        self.replies: list = []
        self.clients: list = []

        def build(cfg):
            client = FakeChatClient(self.replies)
            self.replies = []
            self.clients.append(client)
            return client

        monkeypatch.setattr(wiring, "build_llm_client", build)
        self.cfg = toml(tmp_path, f'db = "{self.db}"\n' + FACTS + enrich_block(tmp_path))

    def web_commit(self, files: dict, message: str = "edit in the forge") -> None:
        from tests.wiki_helpers import git
        for path, text in files.items():
            (self.web / path).parent.mkdir(parents=True, exist_ok=True)
            (self.web / path).write_text(text, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", message)
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")

    def proposals(self):
        with closing(FactStore(self.db)) as store:
            return store.open("facts")


_SUMMARY = "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"
_QUIET = "new_events=0 conversations=0 items=0 deferred=0 excluded=0 failed=0 unapproved=0"


@needs_git
def test_sync_runs_the_facts_sink_and_prints_its_counts(tmp_path, monkeypatch, capsys):
    s = _FactsSetup(tmp_path, monkeypatch)
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"[1/1] {s.doc} -> 1 items", _SUMMARY,
        "  finish: inbox=1 new=1 expired=0 routed=1 unrouted=0 pages=1 proposals=1 same=0 "
        "calls=2 repairs=0 input_tokens=200 output_tokens=20"]
    (proposal,) = s.proposals()
    assert (proposal.page, proposal.new) == (PAGE, "| 3001 | Grafana |")
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT
    finish = runs(s.db)[0].details["sinks"]["facts"]["finish"]
    assert finish["proposals"] == 1 and finish["failed_pages"] == []
    assert TOKEN not in json.dumps(runs(s.db)[0].details)


@needs_git
def test_failed_page_keeps_entries_and_reports(tmp_path, monkeypatch, capsys):
    s = _FactsSetup(tmp_path, monkeypatch)
    s.replies = [routes(PAGE), "not json", "still not json"]
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [f"[1/1] {s.doc} -> 1 items", _SUMMARY]
    assert lines[2].startswith(f"  FACTS FAILED {PAGE}: ") and len(lines[2]) > 40
    assert lines[3:] == [
        "  finish: inbox=1 new=1 expired=0 routed=1 unrouted=0 pages=1 proposals=0 same=0 "
        "calls=3 repairs=1 input_tokens=300 output_tokens=30"]
    run = runs(s.db)[0]
    assert run.rc == 2
    (failure,) = run.details["sinks"]["facts"]["finish"]["failed_pages"]
    assert failure[0] == PAGE
    assert s.proposals() == []
    # The next sync tries again: no new chat, but the entry is routed and the page asked anew.
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        _QUIET,
        "  finish: inbox=1 new=0 expired=0 routed=1 unrouted=0 pages=1 proposals=1 same=0 "
        "calls=2 repairs=0 input_tokens=200 output_tokens=20"]
    assert len(s.proposals()) == 1


@needs_git
def test_sync_pulls_facts_wiki_before_run(tmp_path, monkeypatch, capsys):
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch)
    pulled = PAGE_TEXT + "| 9090 | Prometheus |\n"
    s.web_commit({PAGE: pulled}, "Prometheus in the forge")
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert git(s.repo, "log", "-1", "--format=%s").stdout.strip() == "Prometheus in the forge"
    assert (s.repo / PAGE).read_text(encoding="utf-8") == pulled
    page_call = s.clients[0].calls[1][0][-1]["content"]
    assert "| 9090 | Prometheus |" in page_call
    assert git(s.repo, "status", "--porcelain").stdout == ""


@needs_git
def test_sync_skips_a_facts_sink_without_its_clone(tmp_path, monkeypatch, capsys):
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"sink 'facts': wiki repo {s.repo} does not exist (run spine wiki init)"]
    assert s.proposals() == []


@needs_git
def test_sync_skips_a_facts_sink_whose_pull_fails(tmp_path, monkeypatch, capsys):
    s = _FactsSetup(tmp_path, monkeypatch)
    s.origin.rename(s.origin.with_name("away.git"))
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    out = capsys.readouterr().out
    assert out.startswith("sink 'facts': git fetch failed: ")
    assert runs(s.db)[0].details["sinks"]["facts"]["error"] == out.rstrip("\n")


@needs_git
def test_wiki_init_clones_the_facts_wiki(tmp_path, monkeypatch, capsys):
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {WEB_URL} into {s.repo}"]
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT
    assert git(s.repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert runs(s.db)[0].details == {"wiki": {"action": "init", "sink": "facts",
                                              "result": "cloned"}}
    assert main(["wiki", "init", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"wiki init: {s.repo} is already set up"]


@needs_git
def test_sync_closes_the_inbox_of_a_facts_sink_it_cannot_gate(tmp_path, monkeypatch, capsys):
    """A tags filter whose tag list cannot be read: the sink is built (its inbox's store opened)
    but cannot be gated; it is skipped (rc 2) with the store closed, which the suite's
    ResourceWarning filter would otherwise report."""
    import gc
    s = _FactsSetup(tmp_path, monkeypatch)
    s.cfg.write_text(s.cfg.read_text(encoding="utf-8").replace(
        'repo = "facts"\n', 'repo = "facts"\ntags = ["homelab"]\n'), encoding="utf-8")
    (tmp_path / "tags.txt").unlink()
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    assert "sink 'facts': " in capsys.readouterr().out
    gc.collect()
    assert s.proposals() == []
