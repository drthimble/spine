# tests/test_facts_decide.py
"""Deciding a proposal of the facts sink (spine/facts/decide.py): confirm writes exactly its edit
into the facts wiki (pull, apply, commit of that page alone, a direct push) and removes the
proposal and its entries; reject removes them and leaves the facts wiki alone. A failure leaves
the clone as origin has it and keeps the proposal. origin is a bare repo, the forge a FakeForge
(_FactsSetup of the CLI tests)."""
from __future__ import annotations

import subprocess
from contextlib import closing
from dataclasses import replace

import pytest

from spine.config import load_config
from spine.facts import decide
from spine.facts.decide import Decided, FactsError
from spine.facts.store import Fact, FactStore
from spine.wiki.git import author_of
from tests.helpers import AUTHOR_LINE, needs_git
from tests.test_cli_facts import _FactsSetup
from tests.test_sink_facts import PAGE
from tests.wiki_helpers import git

PAGE_UPDATED = ("---\ntype: reference\nupdated: 2026-01-01\n---\n"
                "# Ports\n\n| Port | Service |\n|------|---------|\n| 3000 | Grafana |\n"
                "| 9090 | Prometheus |\n")
FRONT = "---\ntype: reference\nupdated: 2026-01-01\n---\n"
OLD, NEW = "| 3000 | Grafana |", "| 3001 | Grafana |"


def fact(key: str = "Grafana port", value: str = "3001", doc: str = "doc-1",
         chat_date: str = "2026-11-30T10:00:00+00:00") -> Fact:
    return Fact(doc, chat_date, "homelab", "port", key, value, "mini", "confirmed", "observed")


class _Decide(_FactsSetup):
    """_FactsSetup with PAGE_UPDATED on origin and in the clone, spine.toml's `author` Ann and her
    email (unless `author` is False: then the loaded config has no author, which load_config
    refuses for a facts sink, so decide's own check is what is tested), and `propose` putting
    facts into the inbox with one proposal."""

    def __init__(self, tmp_path, monkeypatch, *, author: bool = True, settings: bool = True):
        super().__init__(tmp_path, monkeypatch, settings=settings)
        if author:
            self.cfg.write_text(self.cfg.read_text(encoding="utf-8").replace(
                AUTHOR_LINE, 'author = "Ann"\nauthor_email = "ann@example.org"\n'),
                encoding="utf-8")
        self.web_commit({PAGE: PAGE_UPDATED}, "updated")
        git(self.repo, "pull", "-q", "origin", "main")
        self.config = load_config(self.cfg)
        if not author:
            self.config = replace(self.config, author=None, author_email=None)
        self.sink = self.config.sinks["facts"]
        self.author = (author_of(self.config.author, self.config.author_email) if author
                       else None)

    def propose(self, *facts: Fact, old: str = OLD, new: str = NEW) -> int:
        with closing(FactStore(self.db)) as store:
            ids = []
            for f in facts or (fact(),):
                store.put("facts", f)
                ids.append(next(e.id for e in store.unassigned("facts")
                                if e.fact.key == f.key))
            return store.add_proposal("facts", PAGE, "change", old, new, "The chat names another "
                                      "port.", ids, when="2026-12-01T00:00:00+00:00")

    def confirm(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.confirm(self.config, self.sink, store, proposal, author=self.author)

    def reject(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.reject(self.config, self.sink, store, proposal)

    def release(self, proposal: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.release(self.config, self.sink, store, proposal)

    def reject_facts(self, proposal: int, *entries: int) -> Decided:
        with closing(FactStore(self.db)) as store:
            return decide.reject(self.config, self.sink, store, proposal, facts=entries)

    def entry_ids(self, proposal: int) -> list[int]:
        with closing(FactStore(self.db)) as store:
            return [e.id for e in store.get("facts", proposal).entries]

    def inbox(self):
        with closing(FactStore(self.db)) as store:
            return store.unassigned("facts"), store.inbox_count("facts")

    def settled_again(self, *facts: Fact) -> bool:
        """The decided `facts` (fact()) put again, as the same chat delivered once more: each
        stays settled, nothing to route."""
        with closing(FactStore(self.db)) as store:
            return (not any(store.put("facts", f) for f in facts or (fact(),))
                    and store.unassigned("facts") == [])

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
    s = _Decide(tmp_path, monkeypatch, author=False)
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
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    hook = s.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'no pushes today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    before = s.origin_log()
    with pytest.raises(FactsError, match="git push to main failed: .*no pushes today"):
        s.confirm(proposal)
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()                        # the local commit is gone
    (kept,) = s.proposals()
    assert kept.id == proposal and len(kept.entries) == 1


@needs_git
def test_confirm_needs_the_facts_wiki_settings(tmp_path, monkeypatch, capsys):
    """A facts wiki without _meta/wiki.toml: confirm fails after the pull with the coded
    wiki.settings_missing (rc 2), nothing written or pushed, the proposal kept."""
    from spine.cli import main
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    s = _Decide(tmp_path, monkeypatch, settings=False)
    proposal = s.propose()
    before = s.origin_log()
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["facts", "confirm", str(proposal), "--sink", "facts",
                 "--config", str(s.cfg)]) == 2
    assert_said(capsys.readouterr().out, "wiki.settings_missing",
                f"{proposal}: sink 'facts': {s.repo}: no _meta/wiki.toml; run `spine wiki init`")
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED
    assert s.clean_at_origin()
    (kept,) = s.proposals()
    assert kept.id == proposal


def _moving_origin(s: _Decide, monkeypatch, edits: list[dict]) -> list[int]:
    """Before each push of decide, the forge's web editor commits the next of `edits` to origin
    (none left: nothing), so the push finds origin moved on. Returns the list of pushes made."""
    from spine.facts import decide as module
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
def test_no_author_is_error_before_any_change(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch, author=False)
    proposal = s.propose()
    s.web_commit({"other.md": "x\n"}, "not pulled")
    head = git(s.repo, "rev-parse", "HEAD").stdout
    with pytest.raises(FactsError, match="author"):
        s.confirm(proposal)
    assert git(s.repo, "rev-parse", "HEAD").stdout == head           # not even pulled
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert [p.id for p in s.proposals()] == [proposal]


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
def test_clone_ahead_of_origin_is_refused_nothing_pushed(tmp_path, monkeypatch):
    """A commit in the clone that origin lacks would go along with the push: confirm refuses,
    writes nothing and leaves that commit alone."""
    s = _Decide(tmp_path, monkeypatch)
    proposal = s.propose()
    (s.repo / "mine.md").write_text("mine\n", encoding="utf-8")
    git(s.repo, "add", "mine.md")
    git(s.repo, "commit", "-q", "-m", "local")
    local, before = git(s.repo, "rev-parse", "HEAD").stdout, s.origin_log()
    with pytest.raises(FactsError, match="has 1 commit\\(s\\) that origin/main lacks"):
        s.confirm(proposal)
    assert git(s.repo, "rev-parse", "HEAD").stdout == local
    assert git(s.repo, "status", "--porcelain").stdout == ""
    assert s.origin_log() == before
    assert [p.id for p in s.proposals()] == [proposal]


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
        assert decide.diff(s.sink, store.get("facts", proposal)) is not None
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
    with pytest.raises(FactsError, match=f"uncommitted changes \\({PAGE}\\)"):
        s.confirm(proposal)
    assert (s.repo / PAGE).read_text(encoding="utf-8") == hand
    assert git(s.repo, "rev-parse", "HEAD").stdout == head
    assert s.origin_log() == before
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_release_puts_facts_back_and_touches_nothing(tmp_path, monkeypatch):
    """Match again: the proposal is gone, its facts unassigned for the next run to match; the
    facts wiki is not pulled, written, committed or pushed, even when origin has the old text
    back (no author needed: nothing is committed)."""
    s = _Decide(tmp_path, monkeypatch, author=False)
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
    s = _Decide(tmp_path, monkeypatch, author=False)
    proposal = s.propose()
    (s.repo / PAGE).write_bytes(b"# Ports\n\xff\xfe\n")               # not UTF-8
    assert s.release(proposal).outcome == "released"
    assert (s.repo / PAGE).read_bytes() == b"# Ports\n\xff\xfe\n"
    assert s.proposals() == [] and s.inbox()[1] == 1


@needs_git
def test_release_unknown_id(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch, author=False)
    proposal = s.propose()
    with pytest.raises(FactsError, match=f"no open proposal {proposal + 1} "):
        s.release(proposal + 1)
    assert [p.id for p in s.proposals()] == [proposal]


@needs_git
def test_reject_one_fact_releases_the_others(tmp_path, monkeypatch):
    """No for one fact of a proposal: that fact is settled as rejected, the others go back to be
    matched again; the facts wiki is not touched."""
    s = _Decide(tmp_path, monkeypatch, author=False)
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
        assert not store.put("facts", fact())
        assert not store.put("facts", fact("Grafana user", "admin"))
        assert [e.id for e in store.unassigned("facts")] == [bind]
    assert s.origin_log() == before
    assert (s.repo / PAGE).read_text(encoding="utf-8") == PAGE_UPDATED


@needs_git
def test_reject_a_fact_of_another_proposal(tmp_path, monkeypatch):
    s = _Decide(tmp_path, monkeypatch, author=False)
    first = s.propose()
    second = s.propose(fact("Grafana bind", "0.0.0.0"))
    (other,) = s.entry_ids(second)
    with pytest.raises(FactsError, match=f"proposal {first} has no fact {other}"):
        s.reject_facts(first, other)
    assert len(s.proposals()) == 2


def test_confirm_needs_the_branch_on_the_forge():
    """A facts wiki whose branch the forge lacks yet (a new, empty repository): confirm writes
    nothing, as a failed push could not be undone (no origin/<branch> to reset to)."""
    class NoBranch:
        def fast_forward(self):
            return "no remote branch"
    with pytest.raises(FactsError, match="no branch"):
        decide._pull(NoBranch())
