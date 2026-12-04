# tests/test_cli_facts.py
"""The CLI with a wiki whose facts this instance decides: `spine sync` writes the user's facts file
and runs the maintainer's basket, printing its counts (facts_*) and failed pages; `spine facts`
lists, shows and decides the proposals. Nothing reaches the network: the forge is a FakeForge,
origin a bare repo, the LLM a FakeChatClient."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, timedelta

import pytest

from spine.cli import main
from spine.facts.store import FactStore
from spine.log import EventLog
from tests.cli_helpers import BASE, enrich_block, runs, toml
from tests.enrich_helpers import put_enrichment
from tests.helpers import AUTHOR, AUTHOR_LINE, ingest_copy, needs_git

TOKEN = "s3cret-T0ken"
WEB_URL = "https://forge.invalid/o/facts"
FACTS = f"""
[wikis.facts]
web_url = "{WEB_URL}"
forge = "forgejo"
token_env = "SPINE_TEST_TOKEN"

[sinks.facts]
provider = "wiki"
wiki = "facts"
repo = "facts"
"""
PAGE = "homelab/ports.md"
PAGE_TEXT = ("---\nauthor: otto\ntags: [homelab]\ndescription: Ports of the homelab services\n"
             "---\n# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n")
INSTANCE_LINE = 'instance = "laptop"\n'
OWN_FILE = "_facts/laptop.json"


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


class _FactsSetup:
    """An SSOT with BASE, enriched yesterday (tagged homelab) with hard_fact(); the forge
    repository `origin` (a bare repo) of the wiki sink `facts` holding PAGE (Otto's human page,
    tagged homelab) and the wiki's _meta/wiki.toml (spine.toml's author its maintainer,
    accepts = ["facts"], no topic pages), pushed from `web` (the forge's web editor); `repo` its
    clone. FORGES["forgejo"] builds a FakeForge, the token is in SPINE_TEST_TOKEN, every wiki
    connection clones origin, and wiring.build_llm_client gives FakeChatClients of `replies`
    (the EnrichConfig of each kept in `built`). Without `settings` origin has no
    _meta/wiki.toml, without `clone` the repo is not cloned yet."""

    def __init__(self, tmp_path, monkeypatch, *, settings: bool = True, clone: bool = True):
        from spine import wiring
        from spine.wiki.forges import FORGES
        from tests.fakes import FakeChatClient
        from tests.wiki_helpers import (FakeForge, clone_from, forgejo_stand_in, git, init_repo,
                                        write_wiki_settings)
        self.tmp = tmp_path
        self.db = tmp_path / "s.db"
        with closing(EventLog(self.db)) as log:
            ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
            (self.doc,) = log.document_ids()
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            put_enrichment(self.db, log, self.doc, chat_date=f"{yesterday}T10:00:00+00:00",
                           tags=("homelab",), hard_facts=[hard_fact()])
        self.origin = tmp_path / "o" / "facts.git"
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))
        if settings:
            write_wiki_settings(self.web, commit=False, accepts=["facts"], pages=False)
        (self.web / PAGE).parent.mkdir(parents=True)
        (self.web / PAGE).write_text(PAGE_TEXT, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", "the facts wiki")
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.repo = tmp_path / "facts"
        if clone:
            git(tmp_path, "clone", "-q", self.origin.as_uri(), str(self.repo))
        self.forge = FakeForge()
        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(lambda url, token: self.forge))
        clone_from(monkeypatch, self.origin)
        monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        self.replies: list = []
        self.clients: list = []
        self.built: list = []

        def build(cfg):
            self.built.append(cfg)
            client = FakeChatClient(self.replies)
            self.replies = []
            self.clients.append(client)
            return client

        monkeypatch.setattr(wiring, "build_llm_client", build)
        self.cfg = toml(tmp_path, f'db = "{self.db}"\n' + AUTHOR_LINE + INSTANCE_LINE + FACTS
                        + enrich_block(tmp_path))

    def proposals(self):
        with closing(FactStore(self.db)) as store:
            return store.open("facts")


@needs_git
def test_sync_runs_the_facts_step_and_prints_its_counts(tmp_path, monkeypatch, capsys):
    """The wiki sink writes and pushes the user's facts file, then reconciles the basket: one
    proposal for PAGE, the page itself unchanged; the counts stand in its finish line with the
    prefix facts_, no failed page, the token nowhere in the run."""
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch)
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 0
    out = capsys.readouterr().out
    assert "FACTS" not in out
    finish = runs(s.db)[0].details["sinks"]["facts"]["finish"]
    assert (finish["facts_shared"], finish["facts_proposals"], finish["facts_failed_pages"],
            finish["facts_calls"]) == (1, 1, [], 2)
    assert "facts_proposals=1" in out
    (proposal,) = s.proposals()
    assert (proposal.page, proposal.new) == (PAGE, "| 3001 | Grafana |")
    (entry,) = proposal.entries
    assert (entry.fact.user, entry.fact.document_id) == (AUTHOR, s.doc)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT
    assert OWN_FILE in git(s.origin, "ls-tree", "-r", "--name-only", "main").stdout
    assert TOKEN not in json.dumps(runs(s.db)[0].details)


@needs_git
def test_sync_without_an_instance_is_a_facts_error(tmp_path, monkeypatch, capsys):
    """A wiki that accepts facts on an instance without `instance` in spine.toml: the run says
    so (`FACTS ERROR this wiki accepts facts: …`, rc 2), writes no facts file and runs no
    basket; nothing is asked of the LLM."""
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch)
    s.cfg.write_text(s.cfg.read_text(encoding="utf-8").replace(INSTANCE_LINE, ""),
                     encoding="utf-8")
    s.replies = []
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    out = capsys.readouterr().out
    assert ("  FACTS ERROR this wiki accepts facts: spine.toml needs a top-level instance = "
            '"...", the name of this instance\'s facts file _facts/<instance>.json') in out
    assert runs(s.db)[0].rc == 2
    assert s.proposals() == []
    assert "_facts/" not in git(s.origin, "ls-tree", "-r", "--name-only", "main").stdout


@needs_git
def test_a_failed_page_reports_and_its_fact_rests(tmp_path, monkeypatch, capsys):
    """The page's answer stays invalid after the repair round: a `FACTS FAILED <page>: …` line,
    rc 2, the page in the run's facts_failed_pages; the fact rests ("failed"), so the next sync
    asks nothing."""
    s = _FactsSetup(tmp_path, monkeypatch)
    s.replies = [routes(PAGE), "not json", "still not json"]
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    failed = [line for line in capsys.readouterr().out.splitlines() if "FACTS" in line]
    assert len(failed) == 1 and failed[0].startswith(f"  FACTS FAILED {PAGE}: ")
    run = runs(s.db)[0]
    assert run.rc == 2
    (failure,) = run.details["sinks"]["facts"]["finish"]["facts_failed_pages"]
    assert failure[0] == PAGE
    assert s.proposals() == []
    assert main(["sync", "--config", str(s.cfg)]) == 0
    assert "FACTS" not in capsys.readouterr().out
    assert runs(s.db)[0].details["sinks"]["facts"]["finish"]["facts_calls"] == 0
    assert s.proposals() == []


@needs_git
def test_the_facts_step_asks_the_llm_in_the_strict_mode(tmp_path, monkeypatch, capsys):
    """The facts calls copy text exactly: their client takes the sampling of [enrich.strict]
    (STRICT_SAMPLING without one), not the one of [enrich] that the summaries use."""
    s = _FactsSetup(tmp_path, monkeypatch)
    with s.cfg.open("a", encoding="utf-8") as f:
        f.write("temperature = 0.7\npresence_penalty = 1.5\n")
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0
    assert [c.sampling for c in s.built] == [{"temperature": 0.2}]
    assert s.built[0].model == "m"
    with s.cfg.open("a", encoding="utf-8") as f:
        f.write("\n[enrich.strict]\ntemperature = 0\ntop_p = 0.9\n")
    s.built.clear()
    main(["sync", "--config", str(s.cfg)])
    assert [c.sampling for c in s.built] == [{"temperature": 0.0, "top_p": 0.9}]


@needs_git
@pytest.mark.parametrize("pages", ["yes", "no"])
def test_wiki_init_makes_a_new_facts_only_wiki(tmp_path, monkeypatch, capsys, pages):
    """A new wiki without _meta/wiki.toml: `spine wiki init --sink facts --accepts facts` writes
    it with accepts = ["facts"] (you its maintainer, pages as --pages says), commits it alone and
    pushes it; the next sync writes no chat file, only the user's facts file, and proposes."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, committed_files, git
    s = _FactsSetup(tmp_path, monkeypatch, settings=False, clone=False)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "facts", "--accepts", "facts", "--pages", pages,
                 "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {WEB_URL} into {s.repo}",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages {pages})",
        "  pushed to main"]
    assert read_settings(s.repo) == WikiSettings(AUTHOR, ("facts",), pages == "yes", False)
    assert commits(s.repo) == ["spine: wiki settings", "the facts wiki"]
    assert committed_files(s.repo) == ["_meta/wiki.toml"]
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0
    files = git(s.origin, "ls-tree", "-r", "--name-only", "main").stdout.splitlines()
    assert OWN_FILE in files and not any(f.startswith("chats/") for f in files)
    assert len(s.proposals()) == 1


@needs_git
def test_wiki_init_accepts_only_what_a_wiki_takes(tmp_path, monkeypatch, capsys):
    """--accepts with a value a wiki does not take: rc 2 before anything is cloned; a settings
    file that is there wins over --accepts."""
    from spine.wiki.settings import read_settings
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "facts", "--accepts", "facts,pages",
                 "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "wiki init: _meta/wiki.toml: accepts: 'pages' is not one of chats, facts"]
    assert not s.repo.exists()
    assert main(["wiki", "init", "--sink", "facts", "--accepts", "chats",
                 "--config", str(s.cfg)]) == 0
    assert read_settings(s.repo).accepts == ("facts",)


@needs_git
def test_facts_list_show_confirm_reject_output_and_rc(tmp_path, monkeypatch, capsys):
    from tests.test_facts_decide import PAGE, _Decide, fact
    from tests.wiki_helpers import git
    s = _Decide(tmp_path, monkeypatch)
    first = s.propose(fact(), fact("Grafana bind", "0.0.0.0", doc="doc-2",
                                   chat_date="2026-11-29T08:00:00+00:00"))
    second = s.propose(fact("Prometheus port", "9091", doc="doc-3"),
                       old="| 9090 | Prometheus |", new="| 9091 | Prometheus |")
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    capsys.readouterr()
    assert main(["facts", "list", *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{first}  {PAGE}  homelab Grafana port = 3001 +1  2026-11-30",
        f"{second}  {PAGE}  homelab Prometheus port = 9091  2026-11-30"]
    assert main(["facts", "show", str(first), *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"proposal {first}: {PAGE} (change)",
        f"fact {s.entry_ids(first)[0]}: homelab Grafana port = 3001, chat doc-1 (2026-11-30)",
        f"fact {s.entry_ids(first)[1]}: homelab Grafana bind = 0.0.0.0, chat doc-2 (2026-11-29)",
        "reason: The chat names another port.",
        " ---", " # Ports", " ", " | Port | Service |", " |------|---------|",
        "-| 3000 | Grafana |", "+| 3001 | Grafana |", " | 9090 | Prometheus |"]
    # One confirmed, one unknown: each id its line, rc 2 for the unknown one.
    assert main(["facts", "confirm", str(first), "999", *cfg]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"{first}: confirmed ({PAGE}, pushed to main)",
        "999: no open proposal 999 for sink 'w'"]
    assert git(s.origin, "log", "-1", "--format=%s", "main").stdout.startswith(
        f"spine: facts: {PAGE}: homelab Grafana port = 3001 +1")
    run = runs(s.db)[0]
    assert run.rc == 2 and run.details["facts"] == {
        "action": "confirm", "sink": "w", "ids": [first, 999], "confirmed": [first],
        "rejected": [], "changed": [], "released": [], "failed": [999]}
    assert run.details["error"] == "999: no open proposal 999 for sink 'w'"
    # The second proposal's place is gone after a hand edit: show says so.
    git(s.web, "pull", "-q", "origin", "main")
    s.web_commit({PAGE: (s.repo / PAGE).read_text(encoding="utf-8").replace("9090", "9092")})
    git(s.repo, "pull", "-q", "origin", "main")
    assert main(["facts", "show", str(second), *cfg]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "the place changed"
    assert main(["facts", "reject", str(second), *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [f"{second}: rejected"]
    assert main(["facts", "list", *cfg]) == 0
    assert capsys.readouterr().out == ""
    assert main(["facts", "show", str(second), *cfg]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"no open proposal {second} for sink 'w'"]


@needs_git
def test_facts_without_author_is_a_config_error(tmp_path, monkeypatch, capsys):
    """A wiki commits as spine.toml's author: without one the config is refused
    (config.author_missing) before any decision; the proposals stay."""
    from tests.test_facts_decide import _Decide, fact
    s = _Decide(tmp_path, monkeypatch, author=False)
    first, second = s.propose(), s.propose(fact("Grafana bind", "0.0.0.0"))
    s.cfg.write_text(s.cfg.read_text(encoding="utf-8").replace(AUTHOR_LINE, ""),
                     encoding="utf-8")
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    capsys.readouterr()
    for command in ("confirm", "reject"):
        assert main(["facts", command, str(first), str(second), *cfg]) == 2
        assert capsys.readouterr().out.splitlines() == [
            "config error: [sinks.w]: provider 'wiki' needs a top-level author = \"...\" in "
            "spine.toml: chat files and commits carry the name"]
    assert len(s.proposals()) == 2


@needs_git
def test_facts_release_without_author_touches_no_wiki(tmp_path, monkeypatch, capsys):
    from tests.test_facts_decide import _Decide, fact
    from tests.wiki_helpers import git
    s = _Decide(tmp_path, monkeypatch, author=False)
    first, second = s.propose(), s.propose(fact("Grafana bind", "0.0.0.0"))
    head = git(s.repo, "rev-parse", "HEAD").stdout
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    capsys.readouterr()
    assert main(["facts", "release", str(first), "999", str(second), *cfg]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"{first}: released", "999: no open proposal 999 for sink 'w'", f"{second}: released"]
    assert s.proposals() == [] and s.inbox()[1] == 2
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    run = runs(s.db)[0]
    assert run.rc == 2 and run.details["facts"] == {
        "action": "release", "sink": "w", "ids": [first, 999, second], "confirmed": [],
        "rejected": [], "changed": [], "released": [first, second], "failed": [999]}


@needs_git
def test_facts_refuses_an_unknown_sink(tmp_path, monkeypatch, capsys):
    from tests.test_facts_decide import _Decide
    s = _Decide(tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["facts", "list", "--sink", "nope", "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.startswith("facts: unknown --sink 'nope'")


@needs_git
def test_cli_facts_on_wiki_sink(tmp_path, monkeypatch, capsys):
    """The maintainer's wiki with a proposal of Otto's fact: list shows it, confirm writes the
    page, names Otto's chat in the commit message and pushes to origin."""
    from tests.test_facts_decide import PAGE, NEW, OLD, PAGE_UPDATED, _Decide, fact
    from tests.wiki_helpers import git
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(fact(doc="chat-7", user="otto"))
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    capsys.readouterr()
    assert main(["facts", "list", *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{proposal}  {PAGE}  homelab Grafana port = 3001  2026-11-30"]
    assert main(["facts", "show", str(proposal), *cfg]) == 0
    assert (f"fact {s.entry_ids(proposal)[0]}: homelab Grafana port = 3001, chat chat-7 of otto "
            "(2026-11-30)") in capsys.readouterr().out.splitlines()
    assert main(["facts", "confirm", str(proposal), *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{proposal}: confirmed ({PAGE}, pushed to main)"]
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED.replace(OLD, NEW)
    assert git(s.origin, "show", f"main:{PAGE}").stdout == PAGE_UPDATED.replace(OLD, NEW)
    assert "chat chat-7 of otto" in git(s.origin, "log", "-1", "--format=%B", "main").stdout
    assert s.proposals() == []


@needs_git
@pytest.mark.parametrize("command", [["list"], ["show", "1"], ["confirm", "1"], ["reject", "1"],
                                     ["release", "1"]])
def test_cli_facts_refuses_other_wiki(tmp_path, monkeypatch, capsys, command):
    """A wiki whose facts another maintainer decides (or one that takes no facts, or a sink
    that is no wiki): rc 2 before anything is read or written; its proposals stay (a former
    maintainer's are only hidden)."""
    from tests.test_facts_decide import _Decide
    s = _Decide(tmp_path, monkeypatch, maintainer="otto")
    proposal = s.propose()
    capsys.readouterr()
    assert main(["facts", *command, "--sink", "w", "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "facts: w is no wiki whose facts this instance decides (facts in accepts, "
        "maintainer = Ann)"]
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_facts_reject_one_fact(tmp_path, monkeypatch, capsys):
    """`reject ID --fact N [--fact M]`: only those facts are rejected, the proposal's other
    facts go back to be matched again; --fact takes exactly one ID."""
    from tests.test_facts_decide import _Decide, fact
    s = _Decide(tmp_path, monkeypatch, author=False)
    first = s.propose(fact(), fact("Grafana bind", "0.0.0.0"), fact("Grafana user", "admin"))
    second = s.propose(fact("Prometheus port", "9091"))
    port, bind, user = s.entry_ids(first)
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    capsys.readouterr()
    assert main(["facts", "reject", str(first), str(second), "--fact", str(port), *cfg]) == 2
    assert "--fact takes one proposal" in capsys.readouterr().out
    assert len(s.proposals()) == 2
    assert main(["facts", "reject", str(first), "--fact", str(port), "--fact", str(user),
                 *cfg]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{first}: rejected (facts {port}, {user}; the other facts go back to be matched again)"]
    unassigned, _ = s.inbox()
    assert [e.id for e in unassigned] == [bind]
    assert runs(s.db)[0].details["facts"]["facts"] == [port, user]


@needs_git
def test_facts_confirm_without_a_readable_token_is_one_line_not_a_traceback(tmp_path,
                                                                           monkeypatch, capsys):
    """The facts wiki's token cannot be read: each id gets its line, rc 2, nothing written; no
    traceback (the app shows the job's output)."""
    from tests.test_facts_decide import _Decide
    s = _Decide(tmp_path, monkeypatch)
    first = s.propose()
    monkeypatch.delenv("SPINE_TEST_TOKEN")
    capsys.readouterr()
    assert main(["facts", "confirm", str(first), "--sink", "w", "--config", str(s.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1 and out[0].startswith(f"{first}: sink 'w': ")
    assert "SPINE_TEST_TOKEN" in out[0]
    assert len(s.proposals()) == 1
    assert runs(s.db)[0].details["facts"]["failed"] == [first]


@needs_git
def test_facts_list_and_show_write_no_run(tmp_path, monkeypatch, capsys):
    """Only a decision is a run: list and show only read."""
    from tests.test_facts_decide import _Decide
    s = _Decide(tmp_path, monkeypatch, author=False)
    first = s.propose()
    cfg = ["--sink", "w", "--config", str(s.cfg)]
    assert main(["facts", "list", *cfg]) == 0
    assert main(["facts", "show", str(first), *cfg]) == 0
    assert runs(s.db) == []
    assert main(["facts", "reject", str(first), *cfg]) == 0
    assert [r.details["facts"]["action"] for r in runs(s.db)] == ["reject"]
