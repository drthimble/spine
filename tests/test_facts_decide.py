# tests/test_facts_decide.py
"""Deciding a proposal of a wiki sink whose facts this instance decides (spine/facts/decide.py):
confirm writes exactly its edit into the wiki (fast-forward pull, apply, commit of that page
alone, a direct push; a local wiki only commits) and removes the proposal and its entries;
reject removes them and leaves the wiki alone. A failure leaves the clone as origin has it and
keeps the proposal; a clone with work origin lacks is never reset. origin is a bare repo, the
forge a FakeForge."""
from __future__ import annotations

import subprocess
from contextlib import closing

import pytest

from spine.config import load_config
from spine.facts import decide
from spine.facts.decide import Decided, FactsError
from spine.facts.store import Fact, FactStore
from spine.wiki.git import WikiRepoError, author_of
from tests.cli_helpers import toml
from tests.helpers import needs_git
from tests.wiki_helpers import git

SINK = "w"
TOKEN = "s3cret-T0ken"
WEB_URL = "https://forge.invalid/o/facts"
WIKI = f"""
[wikis.w]
web_url = "{WEB_URL}"
forge = "forgejo"
token_env = "SPINE_TEST_TOKEN"

[sinks.w]
provider = "wiki"
wiki = "w"
repo = "facts"
"""
ANN_LINES = 'author = "Ann"\nauthor_email = "ann@example.org"\n'
LOCAL_WIKI = '\n[sinks.w]\nprovider = "wiki"\nrepo = "facts"\n'
PAGE = "homelab/ports.md"
PAGE_UPDATED = ("---\ntype: reference\nupdated: 2026-01-01\n---\n"
                "# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n"
                "| 9090 | Prometheus |\n")
FRONT = "---\ntype: reference\nupdated: 2026-01-01\n---\n"
OLD, NEW = "| 3000 | Grafana |", "| 3001 | Grafana |"


def fact(key: str = "Grafana port", value: str = "3001", doc: str = "doc-1",
         chat_date: str = "2026-11-30T10:00:00+00:00", user: str = "") -> Fact:
    return Fact(doc, chat_date, "homelab", "port", key, value, "mini", "confirmed", "observed",
                user=user)


class _Decide:
    """A wiki sink `w` whose facts this instance decides: the forge's repository `origin` (a bare
    repo) holding PAGE_UPDATED and the wiki's _meta/wiki.toml (accepts = ["facts"], the
    maintainer `maintainer`, by default spine.toml's author), pushed from `web` (the forge's
    web editor); `repo` its clone. FORGES["forgejo"] builds a FakeForge, the token is in
    SPINE_TEST_TOKEN, every wiki connection clones origin. spine.toml's `author` is Ann with her
    email (ANN_LINES). With `local`, the wiki has no forge: `repo` is a repository of its own, no
    origin. `propose` puts facts into the basket (FactStore.take, all facts so far) with one
    proposal."""

    def __init__(self, tmp_path, monkeypatch, *, settings: bool = True,
                 maintainer: str | None = None, local: bool = False):
        from spine.wiki.forges import FORGES
        from tests.wiki_helpers import (FakeForge, clone_from, forgejo_stand_in, init_repo,
                                        write_wiki_settings)
        self.tmp = tmp_path
        self.db = tmp_path / "s.db"
        name = "Ann"
        self.repo = tmp_path / "facts"
        self.web = self.repo if local else init_repo(tmp_path / "web")
        if local:
            init_repo(self.repo)
        else:
            self.origin = tmp_path / "o" / "facts.git"
            git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
            git(self.web, "remote", "add", "origin", str(self.origin))
        if settings:
            write_wiki_settings(self.web, commit=False, accepts=["facts"],
                                maintainer=maintainer or name)
        self.web_commit({PAGE: PAGE_UPDATED}, "the wiki", push=not local)
        if not local:
            git(tmp_path, "clone", "-q", self.origin.as_uri(), str(self.repo))
            self.forge = FakeForge()
            monkeypatch.setitem(FORGES, "forgejo",
                                forgejo_stand_in(lambda url, token: self.forge))
            clone_from(monkeypatch, self.origin)
            monkeypatch.setenv("SPINE_TEST_TOKEN", TOKEN)
        self.cfg = toml(tmp_path, f'db = "{self.db}"\n' + ANN_LINES
                        + (LOCAL_WIKI if local else WIKI))
        self.config = load_config(self.cfg)
        self.sink = self.config.sinks[SINK]
        self.author = author_of(self.config.author, self.config.author_email)
        self.taken: list[Fact] = []

    def web_commit(self, files: dict, message: str = "edit in the forge", *,
                   push: bool = True) -> None:
        for path, text in files.items():
            (self.web / path).parent.mkdir(parents=True, exist_ok=True)
            (self.web / path).write_text(text, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", message)
        if push:
            git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")

    def proposals(self):
        with closing(FactStore(self.db)) as store:
            return store.open(SINK)

    def propose(self, *facts: Fact, old: str = OLD, new: str = NEW) -> int:
        facts = facts or (fact(),)
        self.taken += facts
        with closing(FactStore(self.db)) as store:
            store.take(SINK, self.taken)
            keys = {f.key for f in facts}
            ids = [e.id for e in store.unassigned(SINK) if e.fact.key in keys]
            return store.add_proposal(SINK, PAGE, old, new, "The chat names another "
                                      "port.", ids, when="2026-12-01T00:00:00+00:00")

    def confirm(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.confirm(self.config, self.sink, store, proposal, author=self.author)

    def reject(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.reject(self.sink, store, proposal)

    def release(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.release(self.sink, store, proposal)

    def reject_facts(self, proposal: int, *entries: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.reject(self.sink, store, proposal, facts=entries)

    def entry_ids(self, proposal: int) -> list[int]:
        with closing(FactStore(self.db)) as store:
            return [e.id for e in store.get(SINK, proposal).entries]

    def inbox(self):
        with closing(FactStore(self.db)) as store:
            return store.unassigned(SINK), store.inbox_count(SINK)

    def settled_again(self) -> bool:
        """The facts taken so far taken again, as the instances' files still hold them: each
        decided one stays settled, nothing new, nothing to route."""
        with closing(FactStore(self.db)) as store:
            return store.take(SINK, self.taken) == (0, 0) and store.unassigned(SINK) == []

    def origin_log(self) -> list[str]:
        return git(self.origin, "log", "--format=%s", "main").stdout.splitlines()

    def clean_at_origin(self, *, exact: bool = True) -> bool:
        """The clone is clean and exactly at origin's main (not `exact`: at most behind it):
        nothing left behind, nothing ahead."""
        if git(self.repo, "status", "--porcelain").stdout != "":
            return False
        git(self.repo, "fetch", "-q", "origin")
        if not exact:
            return git(self.repo, "rev-list", "--count", "origin/main..HEAD").stdout == "0\n"
        return (git(self.repo, "rev-parse", "HEAD").stdout
                == git(self.origin, "rev-parse", "main").stdout)


@needs_git
def test_confirm_writes_page_commit_and_resolves(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(fact(), fact("Grafana bind", "0.0.0.0", doc="doc-2",
                                      chat_date="2026-11-29T08:00:00+00:00"))
    assert s.confirm(proposal) == Decided(proposal, "confirmed", f"{PAGE}, pushed to main")
    text = (s.repo / PAGE).read_text(encoding="utf-8")
    assert text == PAGE_UPDATED.replace(OLD, NEW)
    assert text.startswith(FRONT)                     # front matter and `updated` unchanged
    assert git(s.origin, "show", f"main:{PAGE}").stdout == text
    assert git(s.origin, "log", "-1", "--format=%B", "main").stdout.rstrip("\n") == (
        f"spine: facts: {PAGE}: homelab Grafana port = 3001 +1\n\n"
        "Confirmed by Ann\n\n"
        "homelab Grafana port = 3001, chat doc-1 (2026-11-30)\n"
        "homelab Grafana bind = 0.0.0.0, chat doc-2 (2026-11-29)")
    assert git(s.origin, "log", "-1", "--format=%an <%ae>", "main").stdout.strip() == (
        "Ann <ann@example.org>")
    assert git(s.origin, "show", "--name-only", "--format=", "main").stdout.split() == [PAGE]
    assert s.proposals() == [] and s.inbox() == ([], 0)
    assert s.clean_at_origin()
    assert s.settled_again()


@needs_git
def test_confirm_commits_the_page_alone(tmp_path, monkeypatch):
    """Another change in the clone (a file outside spine's paths) is neither committed nor
    pushed; it stays as it was."""
    s = _Decide(tmp_path, monkeypatch)
    (s.repo / "notes.md").write_text("mine\n", encoding="utf-8")
    proposal = s.propose()
    assert s.confirm(proposal).outcome == "confirmed"
    assert git(s.origin, "show", "--name-only", "--format=", "main").stdout.split() == [PAGE]
    assert git(s.repo, "status", "--porcelain").stdout == "?? notes.md\n"


@needs_git
def test_reject_resolves_and_leaves_facts_wiki_untouched(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    before = s.origin_log()
    assert s.reject(proposal) == Decided(proposal, "rejected", "")
    assert s.proposals() == [] and s.inbox() == ([], 0)
    assert s.settled_again()
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()


@needs_git
def test_confirm_place_changed_by_hand_releases_entries(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    s.web_commit({PAGE: PAGE_UPDATED.replace(OLD, "| 3002 | Grafana |")}, "by hand")
    before = s.origin_log()
    decided = s.confirm(proposal)
    assert (decided.id, decided.outcome) == (proposal, "changed")
    assert s.proposals() == []
    unassigned, count = s.inbox()
    assert count == 1 and [e.fact.value for e in unassigned] == ["3001"]
    assert s.origin_log() == before                   # nothing written
    assert s.clean_at_origin()                        # the pull brought the hand edit in


@needs_git
def test_push_refused_resets_clone_keeps_proposal_rc2(tmp_path, monkeypatch):
    """A push the remote rejects (a protected branch's hook) is a FactsError with git's report
    and the same hint at push rights as a run's push."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    hook = s.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no pushes today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    before = s.origin_log()
    with pytest.raises(FactsError, match="git push to main failed: .*no pushes today") as exc:
        s.confirm(proposal)
    assert str(exc.value).endswith(
        " (spine pushes straight to main: give the token push rights there)")
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()                        # the local commit is gone
    (kept,) = s.proposals()
    assert kept.id == proposal and len(kept.entries) == 1


@needs_git
def test_confirm_on_a_deleted_page_releases_entries(tmp_path, monkeypatch):
    """The page is gone on the forge: its place is gone too, the outcome "changed", the facts
    back in the basket, nothing written."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    git(s.web, "rm", "-q", PAGE)
    git(s.web, "commit", "-q", "-m", "gone")
    git(s.web, "push", "-q", "origin", "HEAD:refs/heads/main")
    before = s.origin_log()
    assert s.confirm(proposal).outcome == "changed"
    assert s.proposals() == [] and s.inbox()[1] == 1
    assert s.origin_log() == before and s.clean_at_origin()


@needs_git
def test_confirm_of_what_the_page_says_already_commits_nothing(tmp_path, monkeypatch):
    """An edit whose text the page holds already (`new` equal to `old`): nothing to commit or
    push, the proposal is confirmed and its facts settled."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(old=OLD, new=OLD)
    before = s.origin_log()
    assert s.confirm(proposal) == Decided(proposal, "confirmed", f"{PAGE} says so already")
    assert s.origin_log() == before and s.clean_at_origin()
    assert s.proposals() == [] and s.settled_again()


@needs_git
def test_a_failed_commit_with_a_forge_resets_the_clone(tmp_path, monkeypatch):
    """The commit of the edit fails (a refusing hook): the clone is reset to origin/main, the
    page as origin has it, the proposal stays. When the reset fails too, both are named and the
    clone is left for a hand."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    _refusing_hook(s.repo)
    with pytest.raises(FactsError, match=f"writing {PAGE} failed: .*no commits today"):
        s.confirm(proposal)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()
    assert [p.id for p in s.proposals()] == [proposal]
    real = decide.git.output

    def output(repo, *args, **kwargs):
        if args[:1] == ("reset",) and "--hard" in args:
            raise WikiRepoError("reset refused")
        return real(repo, *args, **kwargs)
    monkeypatch.setattr(decide.git, "output", output)
    with pytest.raises(FactsError) as exc:
        s.confirm(proposal)
    assert str(exc.value).startswith(f"writing {PAGE} failed: ")
    assert str(exc.value).endswith(
        f"; then reset refused; put {s.repo} back to origin/main by hand")
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_a_push_refused_for_the_token_names_its_source(tmp_path, monkeypatch):
    """The forge refuses the token on push: the clone is reset, the proposal stays, and the
    error ends with the hint at the token's source."""
    from spine.wiki.remote import Pushed
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    monkeypatch.setattr("spine.wiki.publish.push", lambda repo, branch, token: Pushed(
        False, "fatal: Authentication failed for 'https://forge.invalid/o/facts'"))
    with pytest.raises(FactsError) as exc:
        s.confirm(proposal)
    assert str(exc.value).endswith("(check the token in token_env SPINE_TEST_TOKEN)")
    assert s.clean_at_origin()
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_a_git_error_while_checking_a_local_page_is_refused(tmp_path, monkeypatch):
    """A local wiki whose page git cannot check for changes: confirm refuses, writes nothing."""
    s = _Decide(tmp_path, monkeypatch, local=True)
    proposal = s.propose()
    real = decide.git.output

    def output(repo, *args, **kwargs):
        if args[:1] == ("status",):
            raise WikiRepoError("git status failed: broken index")
        return real(repo, *args, **kwargs)
    monkeypatch.setattr(decide.git, "output", output)
    with pytest.raises(FactsError, match="broken index"):
        s.confirm(proposal)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_confirm_needs_the_wiki_settings(tmp_path, monkeypatch):
    """A wiki without _meta/wiki.toml (the CLI refuses it before: no wiki whose facts this
    instance decides): confirm fails after the pull with the coded wiki.settings_missing,
    nothing written or pushed, the proposal kept."""
    from spine.wiring import SinkSetupError
    s = _Decide(tmp_path, monkeypatch, settings=False)
    proposal = s.propose()
    before = s.origin_log()
    with pytest.raises(SinkSetupError, match="no _meta/wiki.toml; run `spine wiki init`"):
        s.confirm(proposal)
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()
    (kept,) = s.proposals()
    assert kept.id == proposal


def _moving_origin(s: _Decide, monkeypatch, edits: list[dict]) -> list[int]:
    """Before each push of decide, the forge's web editor commits the next of `edits` to origin
    (none left: nothing), so the push finds origin moved on. Returns the list of pushes made."""
    from spine.wiki import publish as module
    real, pushes = module.push, []

    def push(repo, ref, token, **kwargs):
        if edits:
            s.web_commit(edits.pop(0), f"concurrent {len(pushes)}")
        pushes.append(1)
        return real(repo, ref, token, **kwargs)

    monkeypatch.setattr(module, "push", push)
    return pushes


@needs_git
def test_concurrent_commit_on_origin_pull_and_retry_once(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    other = PAGE_UPDATED + "| 9100 | node exporter |\n"
    pushes = _moving_origin(s, monkeypatch, [{PAGE: other}])
    assert s.confirm(proposal).outcome == "confirmed"
    assert len(pushes) == 2
    assert git(s.origin, "show", f"main:{PAGE}").stdout == other.replace(OLD, NEW)
    log = s.origin_log()
    assert log[0].startswith(f"spine: facts: {PAGE}: ") and log[1] == "concurrent 0"
    assert git(s.origin, "rev-list", "--merges", "--count", "main").stdout.strip() == "0"
    assert s.proposals() == [] and s.clean_at_origin()


@needs_git
def test_concurrent_commit_that_changes_the_place_releases(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    _moving_origin(s, monkeypatch, [{PAGE: PAGE_UPDATED.replace(OLD, "| 3005 | Grafana |")}])
    assert s.confirm(proposal).outcome == "changed"
    assert s.origin_log()[0] == "concurrent 0"
    assert s.proposals() == [] and s.inbox()[1] == 1
    assert s.clean_at_origin()


@needs_git
def test_origin_moving_twice_resets_and_keeps_proposal(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    _moving_origin(s, monkeypatch, [{"a.md": "a\n"}, {"b.md": "b\n"}])
    with pytest.raises(FactsError, match="git push to main failed"):
        s.confirm(proposal)
    assert s.origin_log()[:2] == ["concurrent 1", "concurrent 0"]
    assert [p.id for p in s.proposals()] == [proposal]
    assert s.clean_at_origin(exact=False)             # at origin as last fetched, not ahead


@needs_git
def test_unknown_or_already_deleted_id_rc2_nothing_written(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    s.web_commit({"other.md": "x\n"}, "not pulled")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    for unknown in (proposal + 1, 999):
        with pytest.raises(FactsError, match=f"no open proposal {unknown} "):
            s.confirm(unknown)
        with pytest.raises(FactsError, match=f"no open proposal {unknown} "):
            s.reject(unknown)
    assert s.reject(proposal).outcome == "rejected"
    with pytest.raises(FactsError, match=f"no open proposal {proposal} "):
        s.confirm(proposal)
    with pytest.raises(FactsError, match=f"no open proposal {proposal} "):
        s.reject(proposal)
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert git(s.repo, "status", "--porcelain").stdout == ""


@needs_git
def test_edit_into_the_front_matter_is_refused(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(old="updated: 2026-01-01", new="updated: 2026-12-01")
    with pytest.raises(FactsError, match="front matter"):
        s.confirm(proposal)
    assert [p.id for p in s.proposals()] == [proposal]
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()


@needs_git
def test_local_commit_that_would_conflict_keeps_proposal_writes_nothing(tmp_path, monkeypatch):
    """A local commit in the clone that conflicts with origin: the pull fast-forwards only, so
    it refuses the commit origin lacks before any merge; nothing is written, the proposal
    stays."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    (s.repo / "x.md").write_text("mine\n", encoding="utf-8")
    git(s.repo, "add", "x.md")
    git(s.repo, "commit", "-q", "-m", "local")
    s.web_commit({"x.md": "theirs\n"}, "theirs")
    local = git(s.repo, "rev-parse", "HEAD").stdout
    with pytest.raises(FactsError, match="has 1 commit\\(s\\) that origin/main lacks"):
        s.confirm(proposal)
    assert git(s.repo, "rev-parse", "HEAD").stdout == local
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_confirm_refuses_unpushed_commit(tmp_path, monkeypatch):
    """Review Focus: the clone holds a commit of Spine's that the last run could not publish
    (a chat file), which would go along with the push. Yes is refused with the count and the
    hint to run spine sync; nothing is reset or pushed, Spine's commit stays, the proposal
    stays open."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    (s.repo / "chats").mkdir()
    (s.repo / "chats" / "c.md").write_text("a chat\n", encoding="utf-8")
    git(s.repo, "add", "chats/c.md")
    git(s.repo, "commit", "-q", "-m", "spine: 1 chat")
    head, before = git(s.repo, "rev-parse", "HEAD").stdout, s.origin_log()
    with pytest.raises(FactsError, match="has 1 commit\\(s\\) that origin/main lacks; .*; run "
                                         "spine sync first \\(it publishes what a run left\\)$"):
        s.confirm(proposal)
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert (s.repo / "chats" / "c.md").read_text(encoding="utf-8") == "a chat\n"
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert s.origin_log() == before
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_confirm_local_wiki(tmp_path, monkeypatch):
    """A wiki without a forge: the page is written and committed, nothing pulled or pushed (it
    has no origin); the proposal is done."""
    s = _Decide(tmp_path, monkeypatch, local=True)
    proposal = s.propose(fact(user="otto"))
    assert s.confirm(proposal) == Decided(proposal, "confirmed", f"{PAGE}, committed")
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED.replace(OLD, NEW)
    assert git(s.repo, "log", "-1", "--format=%B").stdout.rstrip("\n") == (
        f"spine: facts: {PAGE}: homelab Grafana port = 3001\n\n"
        "Confirmed by Ann\n\n"
        "homelab Grafana port = 3001, chat doc-1 of otto (2026-11-30)")
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert git(s.repo, "remote").stdout == ""
    assert s.proposals() == [] and s.settled_again()


def _refusing_hook(repo) -> object:
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commits today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    return hook


@needs_git
def test_a_failed_commit_on_a_local_wiki_leaves_the_page_as_it_was(tmp_path, monkeypatch):
    """A local wiki whose commit fails (a refusing hook): the page gets its text back, nothing
    staged, the proposal stays; once the commit works, a retry writes the edit exactly once
    (its `new` holds its `old`: applied twice it would show)."""
    s = _Decide(tmp_path, monkeypatch, local=True)
    added = f"{OLD}\n| 3100 | Loki |"
    proposal = s.propose(old=OLD, new=added)
    head = git(s.repo, "rev-parse", "HEAD").stdout
    hook = _refusing_hook(s.repo)
    with pytest.raises(FactsError, match=f"writing {PAGE} failed: .*no commits today"):
        s.confirm(proposal)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert [p.id for p in s.proposals()] == [proposal]
    hook.unlink()
    assert s.confirm(proposal).outcome == "confirmed"
    text = (s.repo / PAGE).read_text(encoding="utf-8")
    assert text == PAGE_UPDATED.replace(OLD, added) and text.count("| 3100 | Loki |") == 1
    assert git(s.repo, "rev-list", "--count", f"{head.strip()}..HEAD").stdout.strip() == "1"


@needs_git
def test_a_human_draft_of_the_page_on_a_local_wiki_is_refused(tmp_path, monkeypatch):
    """A local wiki pulls nothing, but a page with a human's uncommitted draft is refused as
    the forge's pull refuses it: the draft is neither committed nor thrown away."""
    s = _Decide(tmp_path, monkeypatch, local=True)
    proposal = s.propose()
    draft = PAGE_UPDATED + "| 9100 | node exporter (draft) |\n"
    (s.repo / PAGE).write_text(draft, encoding="utf-8")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    with pytest.raises(FactsError, match=f"uncommitted changes \\({PAGE}\\); commit or drop"):
        s.confirm(proposal)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == draft
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert git(s.repo, "status", "--porcelain").stdout == f" M {PAGE}\n"
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_a_maintainer_handed_over_on_the_forge_stops_confirm(tmp_path, monkeypatch):
    """The settings as pulled count: another maintainer named on the forge since the last run
    → FactsError after the pull, nothing written or pushed, the proposal stays."""
    from tests.wiki_helpers import write_wiki_settings
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    git(s.web, "pull", "-q", "origin", "main")
    write_wiki_settings(s.web, commit=False, accepts=["facts"], maintainer="otto")
    s.web_commit({}, "otto maintains")
    before = s.origin_log()
    with pytest.raises(FactsError, match="w is no wiki whose facts this instance decides "
                                         "\\(facts in accepts, maintainer = Ann\\)"):
        s.confirm(proposal)
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()
    assert [p.id for p in s.proposals()] == [proposal]


def test_fact_line_names_the_user():
    from spine.facts.store import Entry
    assert decide.fact_line(Entry(1, fact(user="otto"), None)) == (
        "homelab Grafana port = 3001, chat doc-1 of otto (2026-11-30)")
    assert decide.fact_line(Entry(1, fact(), None)) == (
        "homelab Grafana port = 3001, chat doc-1 (2026-11-30)")


CRLF_PAGE = PAGE_UPDATED.replace("\n", "\r\n").encode("utf-8")


def _crlf_page(s: _Decide) -> None:
    """PAGE on origin and in the clone with CRLF line ends, as bytes (git converts nothing)."""
    git(s.web, "pull", "-q", "origin", "main")
    (s.web / PAGE).write_bytes(CRLF_PAGE)
    git(s.web, "commit", "-q", "-am", "crlf")
    git(s.web, "push", "-q", "origin", "HEAD:refs/heads/main")


def _no_bare_lf(data: bytes) -> bool:
    return data.count(b"\n") == data.count(b"\r\n")


@needs_git
def test_crlf_page_multiline_change_keeps_crlf(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    _crlf_page(s)
    old = "| 3000 | Grafana |\n| 9090 | Prometheus |"            # as the LLM saw the page
    new = "| 3001 | Grafana |\n| 9091 | Prometheus |"
    proposal = s.propose(old=old, new=new)
    with closing(FactStore(s.db)) as store:
        git(s.repo, "pull", "-q", "origin", "main")
        assert decide.diff(s.sink, store.get(SINK, proposal)) is not None
    assert s.confirm(proposal).outcome == "confirmed"
    data = (s.repo / PAGE).read_bytes()
    assert data == CRLF_PAGE.replace(b"| 3000 | Grafana |\r\n| 9090 | Prometheus |",
                                     b"| 3001 | Grafana |\r\n| 9091 | Prometheus |")
    assert _no_bare_lf(data)
    pushed = subprocess.run(["git", "-C", str(s.origin), "cat-file", "blob", f"main:{PAGE}"],
                            capture_output=True, check=True).stdout     # bytes: no newline mapping
    assert pushed == data


@needs_git
def test_crlf_page_rows_added_by_a_change_keep_crlf_and_the_anchor_once(tmp_path, monkeypatch):
    """New rows come as a change of the row they follow (old) into that row and the new ones
    (new): the anchor row stays once, the page keeps CRLF, bytes exact."""
    s = _Decide(tmp_path, monkeypatch)
    _crlf_page(s)
    proposal = s.propose(old=OLD, new=f"{OLD}\n| 3100 | Loki |\n| 3200 | Tempo |")
    assert s.confirm(proposal).outcome == "confirmed"
    data = (s.repo / PAGE).read_bytes()
    assert data == CRLF_PAGE.replace(
        b"| 3000 | Grafana |\r\n",
        b"| 3000 | Grafana |\r\n| 3100 | Loki |\r\n| 3200 | Tempo |\r\n")
    assert data.count(OLD.encode()) == 1
    assert _no_bare_lf(data)


@needs_git
def test_dirty_tracked_page_is_refused_nothing_written(tmp_path, monkeypatch):
    """An uncommitted hand edit of a tracked file in the clone: confirm refuses before the pull,
    so the edit is neither committed nor pushed nor thrown away."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    hand = PAGE_UPDATED.replace("| 9090 | Prometheus |", "| 9090 | Prometheus (by hand) |")
    (s.repo / PAGE).write_text(hand, encoding="utf-8")
    s.web_commit({"other.md": "x\n"}, "not pulled")
    head, before = git(s.repo, "rev-parse", "HEAD").stdout, s.origin_log()
    with pytest.raises(FactsError, match=f"uncommitted changes \\({PAGE}\\)") as refused:
        s.confirm(proposal)
    assert "spine sync" not in str(refused.value)            # a hand edit is no run's to publish
    assert (s.repo / PAGE).read_text(encoding="utf-8") == hand
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert s.origin_log() == before
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_release_puts_facts_back_and_touches_nothing(tmp_path, monkeypatch):
    """Match again: the proposal is gone, its facts unassigned for the next run to match; the
    wiki is not pulled, written, committed or pushed, even when origin has the old text
    back."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(fact(), fact("Grafana bind", "0.0.0.0"))
    changed = PAGE_UPDATED.replace(OLD, "| 3002 | Grafana |")
    s.web_commit({PAGE: changed}, "by hand")
    git(s.repo, "pull", "-q", "origin", "main")
    s.web_commit({PAGE: PAGE_UPDATED}, "old text back")         # not pulled
    head, before = git(s.repo, "rev-parse", "HEAD").stdout, s.origin_log()
    assert s.release(proposal) == Decided(proposal, "released", "")
    assert git(s.repo, "rev-parse", "HEAD").stdout == head          # not pulled
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert (s.repo / PAGE).read_text(encoding="utf-8") == changed
    assert s.origin_log() == before                                 # nothing pushed
    assert s.proposals() == []
    unassigned, count = s.inbox()
    assert count == 2 and sorted(e.fact.value for e in unassigned) == ["0.0.0.0", "3001"]


@needs_git
def test_release_on_an_unreadable_page(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    (s.repo / PAGE).write_bytes(b"# Ports\n\xff\xfe\n")               # not UTF-8
    assert s.release(proposal).outcome == "released"
    assert (s.repo / PAGE).read_bytes() == b"# Ports\n\xff\xfe\n"
    assert s.proposals() == [] and s.inbox()[1] == 1


@needs_git
def test_release_unknown_id(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    with pytest.raises(FactsError, match=f"no open proposal {proposal + 1} "):
        s.release(proposal + 1)
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_reject_one_fact_releases_the_others(tmp_path, monkeypatch):
    """No for one fact of a proposal: that fact is settled as rejected, the others go back to be
    matched again; the wiki is not touched."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose(fact(), fact("Grafana bind", "0.0.0.0"), fact("Grafana user", "admin"))
    port, bind, user = s.entry_ids(proposal)
    before = s.origin_log()
    assert s.reject_facts(proposal, port, user) == Decided(
        proposal, "rejected",
        f"facts {port}, {user}; the other facts go back to be matched again")
    assert s.proposals() == []
    unassigned, count = s.inbox()
    assert count == 1 and [e.id for e in unassigned] == [bind]
    with closing(FactStore(s.db)) as store:                 # the rejected ones stay settled
        assert store.take(SINK, s.taken) == (0, 0)
        assert [e.id for e in store.unassigned(SINK)] == [bind]
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED


@needs_git
def test_reject_a_fact_of_another_proposal(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch)
    first = s.propose()
    second = s.propose(fact("Grafana bind", "0.0.0.0"))
    (other,) = s.entry_ids(second)
    with pytest.raises(FactsError, match=f"proposal {first} has no fact {other}"):
        s.reject_facts(first, other)
    assert len(s.proposals()) == 2


def test_confirm_needs_the_branch_on_the_forge():
    """A wiki whose branch the forge lacks yet (a new, empty repository): confirm writes
    nothing, as a failed push could not be undone (no origin/<branch> to reset to)."""
    class NoBranch:
        def fast_forward(self):
            return "no remote branch"
    with pytest.raises(FactsError, match="no branch"):
        decide._pull(NoBranch())
