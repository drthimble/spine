# tests/test_cli_facts.py
"""The CLI with a facts sink: `spine sync` pulls the facts wiki, runs the sink and prints its
counts and failed pages; `spine wiki init --sink facts` clones the facts wiki. Nothing reaches
the network: the forge is a FakeForge, origin a bare repo, the LLM a FakeChatClient."""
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
    `origin` (a bare repo) holding PAGE and, with `settings`, the wiki's _meta/wiki.toml (the
    author its maintainer, accepts = ["facts"]), pushed from `web` (the forge's web editor);
    FORGES["forgejo"] builds a FakeForge, the token is in SPINE_TEST_TOKEN, every wiki
    connection clones origin, and wiring.build_llm_client gives FakeChatClients of `replies`.
    With `clone`, the sink's repo is a clone of origin."""

    def __init__(self, tmp_path, monkeypatch, *, clone: bool = True, settings: bool = True):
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
                           hard_facts=[hard_fact()])
        self.origin = tmp_path / "o" / "facts.git"
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))
        if settings:
            write_wiki_settings(self.web, commit=False, accepts=["facts"])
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

        self.built: list = []               # the EnrichConfig of each client built

        def build(cfg):
            self.built.append(cfg)
            client = FakeChatClient(self.replies)
            self.replies = []
            self.clients.append(client)
            return client

        monkeypatch.setattr(wiring, "build_llm_client", build)
        self.cfg = toml(tmp_path, f'db = "{self.db}"\n' + AUTHOR_LINE + FACTS
                        + enrich_block(tmp_path))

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
        "  finish: inbox=1 new=1 expired=0 reopened=0 routed=1 unrouted=0 pages=1 proposals=1 "
        "same=0 failed=0 calls=2 repairs=0 input_tokens=200 output_tokens=20"]
    (proposal,) = s.proposals()
    assert (proposal.page, proposal.new) == (PAGE, "| 3001 | Grafana |")
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT
    finish = runs(s.db)[0].details["sinks"]["facts"]["finish"]
    assert finish["proposals"] == 1 and finish["failed_pages"] == []
    assert TOKEN not in json.dumps(runs(s.db)[0].details)


@needs_git
def test_failed_page_reports_and_its_fact_rests(tmp_path, monkeypatch, capsys):
    s = _FactsSetup(tmp_path, monkeypatch)
    s.replies = [routes(PAGE), "not json", "still not json"]
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [f"[1/1] {s.doc} -> 1 items", _SUMMARY]
    assert lines[2].startswith(f"  FACTS FAILED {PAGE}: ") and len(lines[2]) > 40
    assert lines[3:] == [
        "  finish: inbox=0 new=1 expired=0 reopened=0 routed=1 unrouted=0 pages=1 proposals=0 "
        "same=0 failed=1 calls=3 repairs=1 input_tokens=300 output_tokens=30"]
    run = runs(s.db)[0]
    assert run.rc == 2
    (failure,) = run.details["sinks"]["facts"]["finish"]["failed_pages"]
    assert failure[0] == PAGE
    assert s.proposals() == []
    # The fact rests ("failed"): the next sync asks nothing.
    assert main(["sync", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        _QUIET,
        "  finish: inbox=0 new=0 expired=0 reopened=0 routed=0 unrouted=0 pages=0 proposals=0 "
        "same=0 failed=0 calls=0 repairs=0 input_tokens=0 output_tokens=0"]
    assert s.proposals() == []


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
def test_sync_skips_a_facts_sink_whose_clone_has_uncommitted_changes(tmp_path, monkeypatch,
                                                                     capsys):
    """The facts wiki is pulled fast-forward only, never as a wiki's pull: an uncommitted change
    of a tracked file (README.md, which a wiki's pull would commit) skips the sink, rc 2,
    nothing committed or pulled, the change left as it is."""
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch)
    s.web_commit({"README.md": "# Facts\n"}, "readme")
    git(s.repo, "pull", "-q", "origin", "main")
    s.web_commit({PAGE: PAGE_TEXT + "| 9090 | Prometheus |\n"}, "not pulled")
    (s.repo / "README.md").write_text("# Facts, by hand\n", encoding="utf-8")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out == [f"sink 'facts': the clone {s.repo.resolve()} has uncommitted changes "
                   "(README.md); commit or drop them by hand first"]
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert git(s.repo, "status", "--porcelain").stdout == " M README.md\n"
    assert s.proposals() == []


@needs_git
def test_sync_skips_a_facts_sink_whose_clone_is_ahead(tmp_path, monkeypatch, capsys):
    """A commit in the clone that origin lacks: no merge, the sink is skipped (rc 2)."""
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch)
    (s.repo / "mine.md").write_text("mine\n", encoding="utf-8")
    git(s.repo, "add", "mine.md")
    git(s.repo, "commit", "-q", "-m", "local")
    s.web_commit({"theirs.md": "theirs\n"}, "theirs")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"sink 'facts': the clone {s.repo.resolve()} has 1 commit(s) that origin/main lacks; "
        "push or drop them by hand first"]
    assert git(s.repo, "rev-parse", "HEAD").stdout == head


@needs_git
def test_wiki_init_clones_the_facts_wiki(tmp_path, monkeypatch, capsys):
    """`spine wiki init --sink facts` clones the facts wiki; its _meta/wiki.toml from the forge
    stays as it is (nothing committed), the second call finds both set up."""
    from tests.wiki_helpers import commits, git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {WEB_URL} into {s.repo}",
        f"wiki init: _meta/wiki.toml is there (maintainer {AUTHOR!r}, pages yes)"]
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_TEXT
    assert git(s.repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert runs(s.db)[0].details == {"wiki": {"action": "init", "sink": "facts",
                                              "result": "cloned", "settings": "present"}}
    assert main(["wiki", "init", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: {s.repo} is already set up",
        f"wiki init: _meta/wiki.toml is there (maintainer {AUTHOR!r}, pages yes)"]
    assert commits(s.repo) == ["the facts wiki"]


@needs_git
@pytest.mark.parametrize("pages", ["yes", "no"])
def test_wiki_init_gives_the_facts_wiki_its_settings(tmp_path, monkeypatch, capsys, pages):
    """A facts wiki without _meta/wiki.toml: `spine wiki init --sink facts` writes it (spine.toml's
    author its maintainer, accepts = ["facts"], pages as --pages says, agents = false), commits
    it alone and pushes it to the facts wiki's branch; the sink then runs."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, committed_files, git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False, settings=False)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "facts", "--pages", pages,
                 "--config", str(s.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {WEB_URL} into {s.repo}",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages {pages})",
        "  pushed to main"]
    assert read_settings(s.repo) == WikiSettings(AUTHOR, ("facts",), pages == "yes", False)
    assert commits(s.repo) == ["spine: wiki settings", "the facts wiki"]
    assert committed_files(s.repo) == ["_meta/wiki.toml"]
    assert git(s.origin, "show", "main:_meta/wiki.toml").stdout == (
        s.repo / "_meta" / "wiki.toml").read_text(encoding="utf-8")
    assert runs(s.db)[0].details["wiki"]["settings"] == "written"
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0


@needs_git
def test_wiki_settings_of_the_facts_wiki(tmp_path, monkeypatch, capsys):
    """`spine wiki settings --sink facts` shows the facts wiki's settings; --pages no writes them
    on the forge's branch as it is (fast-forwarded first), commits the file alone and pushes."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, committed_files, git
    s = _FactsSetup(tmp_path, monkeypatch)
    s.web_commit({"notes.md": "remote\n"}, "edit in the forge")
    capsys.readouterr()
    assert main(["wiki", "settings", "--sink", "facts", "--config", str(s.cfg)]) == 0
    assert "accepts = [\"facts\"]" in capsys.readouterr().out.splitlines()
    assert main(["wiki", "settings", "--sink", "facts", "--pages", "no",
                 "--config", str(s.cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "wiki settings: _meta/wiki.toml written"
    assert out[-1] == "  pushed to main"
    assert read_settings(s.repo) == WikiSettings(AUTHOR, ("facts",), False, False)
    assert (s.repo / "notes.md").exists()
    assert commits(s.repo)[0] == "spine: wiki settings"
    assert committed_files(s.repo) == ["_meta/wiki.toml"]
    assert git(s.origin, "show", "main:_meta/wiki.toml").stdout.count("pages = false") == 1
    assert runs(s.db)[0].details == {"wiki": {"action": "settings", "sink": "facts",
                                              "result": "written"}}


@needs_git
def test_a_failed_push_of_the_facts_wiki_settings_leaves_a_clean_clone(tmp_path, monkeypatch,
                                                                       capsys):
    """The facts wiki's sync only fast-forwards, so its settings are never left committed in the
    clone: a push that fails puts the clone back at origin (no commit ahead, no file), rc 2, and
    says nothing was published; the same command again, once pushing works, publishes. So for
    `wiki settings`: the clone keeps origin's settings."""
    from spine.wiki.settings import read_settings
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False, settings=False)
    hook = s.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no pushes today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    origin_head = git(s.origin, "rev-parse", "main").stdout
    init = ["wiki", "init", "--sink", "facts", "--config", str(s.cfg)]
    capsys.readouterr()
    assert main(init) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [f"wiki init: cloned {WEB_URL} into {s.repo}",
                       f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages yes)"]
    error = "\n".join(out[2:])                     # git's report may span lines
    assert error.startswith("sink 'facts': _meta/wiki.toml not published: git push to main "
                            "failed: ") and "no pushes today" in error
    assert error.endswith("; the clone is back at origin/main; run the command again once "
                          "pushing works")
    assert git(s.repo, "rev-parse", "HEAD").stdout == origin_head
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert not (s.repo / "_meta" / "wiki.toml").exists()
    hook.unlink()
    assert main(init) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: {s.repo} is already set up",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages yes)",
        "  pushed to main"]
    assert git(s.origin, "show", "main:_meta/wiki.toml").stdout == (
        s.repo / "_meta" / "wiki.toml").read_text(encoding="utf-8")
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    origin_head = git(s.origin, "rev-parse", "main").stdout
    assert main(["wiki", "settings", "--sink", "facts", "--pages", "no",
                 "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.rstrip("\n").endswith(
        "; the clone is back at origin/main; run the command again once pushing works")
    assert git(s.repo, "rev-parse", "HEAD").stdout == origin_head
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert read_settings(s.repo).pages is True
    hook.unlink()
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0


@needs_git
def test_a_facts_sink_without_settings_does_not_run(tmp_path, monkeypatch, capsys):
    """A facts wiki without _meta/wiki.toml: the sink is skipped (rc 2) with the coded
    wiki.settings_missing, before any LLM client is built; nothing goes into its inbox."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    s = _FactsSetup(tmp_path, monkeypatch, settings=False)
    error = f"sink 'facts': {s.repo}: no _meta/wiki.toml; run `spine wiki init`"
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    assert_said(capsys.readouterr().out, "wiki.settings_missing", error)
    monkeypatch.delenv(MESSAGES_ENV)
    assert main(["sync", "--config", str(s.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert s.built == [] and s.clients == []
    with closing(FactStore(s.db)) as store:
        assert store.inbox_count("facts") == 0


@needs_git
def test_a_facts_sink_with_an_invalid_maintainer_does_not_run(tmp_path, monkeypatch, capsys):
    """A maintainer the settings refuse (`a:b`): the sink is skipped (rc 2), the message names
    the file and the key, no LLM client is built."""
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch, settings=False)
    (s.repo / "_meta").mkdir()
    (s.repo / "_meta" / "wiki.toml").write_text('maintainer = "a:b"\n', encoding="utf-8")
    git(s.repo, "add", "_meta/wiki.toml")
    git(s.repo, "commit", "-q", "-m", "settings")
    git(s.repo, "push", "-q", "origin", "main")
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 2
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith("sink 'facts': _meta/wiki.toml: maintainer")
    assert s.built == []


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
def test_delete_is_not_stopped_by_a_dirty_facts_clone(tmp_path, monkeypatch, capsys):
    """delete never writes into the facts wiki (the facts sink cannot delete; its inbox is purged
    with the chat), so a facts clone with an uncommitted change and a commit origin lacks is not
    pulled and does not stop `spine delete --yes`; the chat's facts leave the inbox. Only sinks
    that can delete are pulled: the facts sink's pull is not even called."""
    from spine.facts.store import Fact
    from spine.sink.facts import FactsSink
    from spine.wiki.git import WikiRepoError
    from tests.wiki_helpers import git

    def refuse(self):
        raise WikiRepoError("the clone has uncommitted changes")

    s = _FactsSetup(tmp_path, monkeypatch)
    monkeypatch.setattr(FactsSink, "pull", refuse)
    (s.repo / "mine.md").write_text("mine\n", encoding="utf-8")
    git(s.repo, "add", "mine.md")
    git(s.repo, "commit", "-q", "-m", "local")
    (s.repo / PAGE).write_text(PAGE_TEXT + "by hand\n", encoding="utf-8")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    with closing(FactStore(s.db)) as store:
        store.put("facts", Fact(s.doc, "2026-11-30", "homelab", "port", "Grafana port", "3001",
                                "mini", "confirmed", "observed"))
    capsys.readouterr()
    assert main(["delete", s.doc, "--yes", "--config", str(s.cfg)]) == 0
    with closing(FactStore(s.db)) as store:
        assert store.inbox_count("facts") == 0
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert git(s.repo, "status", "--porcelain").stdout == f" M {PAGE}\n"


@needs_git
def test_facts_needs_a_known_sink(tmp_path, monkeypatch, capsys):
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
def test_the_facts_sink_asks_the_llm_in_the_strict_mode(tmp_path, monkeypatch, capsys):
    """The facts sink copies text exactly: its client takes the sampling of [enrich.strict]
    (STRICT_SAMPLING without one), not the one of [enrich] that the summaries use."""
    s = _FactsSetup(tmp_path, monkeypatch)
    with s.cfg.open("a", encoding="utf-8") as f:
        f.write("temperature = 0.7\npresence_penalty = 1.5\n")
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0
    (cfg,) = s.built
    assert cfg.sampling == {"temperature": 0.2} and cfg.model == "m"
    with s.cfg.open("a", encoding="utf-8") as f:
        f.write("\n[enrich.strict]\ntemperature = 0\ntop_p = 0.9\n")
    s.built.clear()
    main(["sync", "--config", str(s.cfg)])
    assert [c.sampling for c in s.built] == [{"temperature": 0.0, "top_p": 0.9}]


def _two_facts_sinks(tags_a: str = "", tags_b: str = "") -> str:
    """Two facts sinks, "work" and "home", each with a wiki connection of its own and a clone of
    its own (both forge URLs clone origin here); `tags_*` a line `tags = [...]` or ""."""
    def one(name: str, tags: str) -> str:
        return (f'\n[wikis.{name}]\nweb_url = "https://forge.invalid/o/{name}"\nforge = "forgejo"\n'
                f'token_env = "SPINE_TEST_TOKEN"\n\n[sinks.{name}]\nprovider = "facts"\n'
                f'wiki = "{name}"\nrepo = "{name}"\n{tags}\n')
    return one("work", tags_a) + one("home", tags_b)


@needs_git
def test_two_facts_sinks_keep_their_inboxes_apart(tmp_path, monkeypatch, capsys):
    """Several facts wikis side by side (by tags, say work and home): each facts sink has its
    own clone, inbox and proposals; a tags filter keeps a chat of other tags out of a sink (no
    LLM call for it). (`spine facts` decides only a wiki sink's facts: tests/test_facts_decide.py.)"""
    from spine import wiring
    from tests.fakes import FakeChatClient
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    for name in ("work", "home"):
        git(tmp_path, "clone", "-q", s.origin.as_uri(), str(tmp_path / name))
    s.cfg = toml(tmp_path, f'db = "{s.db}"\n' + AUTHOR_LINE + _two_facts_sinks()
                 + enrich_block(tmp_path))
    answer = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: FakeChatClient(list(answer)))
    capsys.readouterr()
    assert main(["sync", "--config", str(s.cfg)]) == 0
    with closing(FactStore(s.db, readonly=True)) as store:
        work, home = store.open("work"), store.open("home")
    assert len(work) == len(home) == 1 and work[0].id != home[0].id


@needs_git
def test_a_tags_filter_keeps_a_chat_out_of_the_other_facts_wiki(tmp_path, monkeypatch, capsys):
    from tests.wiki_helpers import git
    s = _FactsSetup(tmp_path, monkeypatch, clone=False)
    for name in ("work", "home"):
        git(tmp_path, "clone", "-q", s.origin.as_uri(), str(tmp_path / name))
    s.cfg = toml(tmp_path, f'db = "{s.db}"\n' + AUTHOR_LINE
                 + _two_facts_sinks('tags = ["ai"]', 'tags = ["garden"]') + enrich_block(tmp_path))
    s.replies = [routes(PAGE), edits(change("| 3000 | Grafana |", "| 3001 | Grafana |"))]
    assert main(["sync", "--config", str(s.cfg)]) == 0
    with closing(FactStore(s.db, readonly=True)) as store:
        assert (len(store.open("work")), store.inbox_count("home")) == (1, 0)
    assert sum(len(c.calls) for c in s.clients) == 2           # the home sink asked nothing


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
