"""The wiki sink with a forge (spec §5.5.4): pull before a run, publish after every commit,
straight to the branch (direct_write) or as a pull request from spine/<name> (pr_only), and the
fallback to a pull request when the forge refuses the push on a protected branch. A local bare
repo is the forge's git side (`origin`), a fake forge its API, and a second clone its web
editor."""
import json
import subprocess
from pathlib import Path

import pytest

import spine.wiki.publish as publish_module
from spine.delete import delete_document
from spine.sink.wiki import WikiSink
from spine.wiki.forges.gitlab import gitlab_slug
from spine.wiki.forge import ForgeError
from spine.wiki.pagefile import validate_page
from spine.wiki.publish import Publisher
from spine.wiki.remote import Pushed
from spine.wiki.git import WikiRepoError
from tests.fakes import FakeChatClient
from tests.helpers import needs_git
from tests.wiki_helpers import (BASE, GROW, HEADINGS, LORA, PROMOTE, TODAY, FakeForge, Server,
                                Wiki, commits, committed_files, git, init_repo, page_file,
                                page_reply, section, unauthorized)

pytestmark = needs_git

TOKEN = "s3cret-T0ken"
SOURCE = "token_env SPINE_WIKI_TOKEN"
UPDATE = "spine: wiki update"
UNFINISHED = "spine: changes from an unfinished run"
# The keys publish adds to the details of finish.
PUBLISH_KEYS = {"pushed", "pull_request", "fallback", "updated", "push_retries",
                "publish_error"}


class _Forged(Wiki):
    """A Wiki on main whose origin is a bare repo (empty at first, its default branch main) at
    `o/wiki.git`, the repository of the fake forge `forge` (o/wiki), with the token TOKEN from
    SOURCE. `web` is another clone of origin and stands in for the forge's web editor."""

    def __init__(self, tmp_path):
        self.forge = FakeForge()
        self.origin = tmp_path / "o" / "wiki.git"
        super().__init__(tmp_path)
        self.root = self.repo.resolve()
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
        git(self.repo, "remote", "add", "origin", str(self.origin))
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))

    def use(self, client=None, **kw) -> None:
        """The sink built anew: the Publisher's keywords among `kw` build its Publisher on
        `forge` (the fake forge unless given; None: no Publisher), with `name` "wiki", `clone_url`
        the origin, `token` TOKEN and `token_source` SOURCE unless given; the rest go to the
        WikiSink."""
        keys = ("forge", "token", "token_source", "branch", "mode", "name", "push_attempts",
                "clone_url")
        publishing = {key: value for key, value in kw.items() if key in keys}
        rest = {key: value for key, value in kw.items() if key not in keys}
        forge = publishing.pop("forge", self.forge)
        publisher = None if forge is None else Publisher(
            self.repo, forge, **{"name": "wiki", "clone_url": str(self.origin), "token": TOKEN,
                                 "token_source": SOURCE, **publishing})
        super().use(client, publisher=publisher, **rest)

    def run(self):
        """What the CLI does for a wiki sync: pull, then the runner (its finish publishes)."""
        self.sink.pull()
        return self.runner.sync()

    def remote(self, branch: str = "main") -> str | None:
        """The commit of `branch` in origin; None without it."""
        done = git(self.origin, "rev-parse", "-q", "--verify", f"refs/heads/{branch}^{{commit}}",
                   check=False)
        return done.stdout.strip() or None

    def head(self) -> str:
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def web_commit(self, files: dict, message: str = "edit in the forge") -> str:
        """An edit in the forge's web editor: `files` (path -> text, or a function of the old
        text) committed on origin's main; the new commit."""
        self._web_sync()
        for path, text in files.items():
            file = self.web / path
            if callable(text):
                text = text(file.read_text(encoding="utf-8"))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", message)
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        return git(self.web, "rev-parse", "HEAD").stdout.strip()

    def squash_merge(self, head: str) -> str:
        """The forge squash-merges the pull request from `head` into main (and closes it)."""
        self._web_sync()
        git(self.web, "merge", "-q", "--squash", f"origin/{head}")
        git(self.web, "commit", "-q", "-m", "squash-merged pull request")
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.forge.open.pop((head, "main"), None)
        return git(self.web, "rev-parse", "HEAD").stdout.strip()

    def _web_sync(self):
        git(self.web, "fetch", "-q", "origin")
        if self.remote() is not None:
            git(self.web, "checkout", "-q", "-B", "main", "origin/main")

    def protect(self, refs: str = "refs/heads/main") -> None:
        """A protected branch: origin's pre-receive hook refuses every push to `refs` (a shell
        pattern)."""
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text('#!/bin/sh\nwhile read old new ref; do\n  case "$ref" in\n'
                        f'    {refs}) echo "$ref is protected" >&2; exit 1;;\n  esac\n'
                        'done\nexit 0\n', encoding="utf-8")
        hook.chmod(0o755)

    def unprotect(self) -> None:
        (self.origin / "hooks" / "pre-receive").unlink()

    def unreachable(self):
        """Moves origin away (the forge is down); returns the function that brings it back."""
        away = self.origin.with_name("away.git")
        self.origin.rename(away)
        return lambda: away.rename(self.origin)


@pytest.fixture
def wiki(tmp_path):
    w = _Forged(tmp_path)
    yield w
    w.close()


def _published(details: dict) -> dict:
    return {key: value for key, value in details.items() if key in PUBLISH_KEYS}


def _git_calls(monkeypatch, repo) -> list[list[str]]:
    """Records the arguments (after `git -C <repo>`) of every git command run in `repo` from
    here on."""
    calls = []
    real_run = subprocess.run

    def recording_run(args, **kwargs):
        if args[0] == "git" and Path(args[2]).resolve() == Path(repo).resolve():
            calls.append(list(args[3:]))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    return calls


def _steps(calls: list[list[str]]) -> list[str]:
    """The fetches, merges and pushes among recorded git calls (_git_calls): "fetch", "merge" or
    "push <branch>"."""
    return [f"push {args[-1].removeprefix('HEAD:refs/heads/')}" if args[0] == "push" else args[0]
            for args in calls if args[0] in ("fetch", "merge", "push")]


def _race(monkeypatch, wiki, *edits: dict) -> list[dict]:
    """Another instance pushes first: right before each of spine's next pushes to main, origin's
    main gets the next of `edits` (files, as web_commit takes them). Returns the edits not used
    yet (the list shrinks as they are)."""
    pending = list(edits)
    real_push = publish_module.push

    def racing_push(repo, ref, token, **kwargs):
        if ref == "main" and pending:
            wiki.web_commit(pending.pop(0), "another instance")
        return real_push(repo, ref, token, **kwargs)

    monkeypatch.setattr(publish_module, "push", racing_push)
    return pending


def _parents(repo, rev: str = "HEAD") -> list[str]:
    return git(repo, "rev-list", "--parents", "-n", "1", rev).stdout.split()[1:]


def _base(wiki) -> str:
    """The BASE chat synced and pushed to origin's main; its id."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.sink.pull() == "no remote branch"
    assert wiki.runner.sync().finish["pushed"] == "main"
    return doc


def test_pull_without_forge_is_local(wiki):
    remote = wiki.web_commit({"notes/remote.md": "remote\n"})
    wiki.use(forge=None)
    assert wiki.sink.pull() == "local"
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert summary.finish["committed"] is True
    assert not PUBLISH_KEYS & set(summary.finish)
    assert wiki.sink.publish(UPDATE, "body") == {}
    # Nothing fetched, nothing pushed.
    assert git(wiki.repo, "rev-parse", "-q", "--verify", "refs/remotes/origin/main",
               check=False).returncode != 0
    assert not (wiki.repo / "notes/remote.md").exists()
    assert wiki.remote() == remote
    assert wiki.forge.calls == []


def test_a_publisher_needs_the_sinks_name_and_clone_url(tmp_path):
    # The name goes into the branch of its pull requests (spine/<name>), clone_url is what origin
    # must be: never a default.
    with pytest.raises(TypeError, match="name"):
        Publisher(tmp_path, FakeForge(), clone_url="r")
    with pytest.raises(TypeError, match="clone_url"):
        Publisher(tmp_path, FakeForge(), name="wiki")


def test_pull_needs_origin_and_the_configured_branch(wiki, tmp_path):
    publisher = Publisher(tmp_path / "missing", FakeForge(), name="wiki", clone_url="r")
    missing = WikiSink(tmp_path / "missing", enrichment_of=lambda document_id: None,
                       pages=None, publisher=publisher, author="Ada")
    with pytest.raises(WikiRepoError) as exc:
        missing.pull()                                # check_repo first
    assert "does not exist" in str(exc.value)

    git(wiki.repo, "remote", "remove", "origin")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == f"wiki repo {wiki.root} has no remote 'origin' (forge needs one)"
    git(wiki.repo, "remote", "add", "origin", str(wiki.origin))

    # An unborn HEAD (git init on init.defaultBranch) is no error: it is pointed at the branch,
    # so the first commit lands on it and the next run finds the repo on it.
    git(wiki.repo, "symbolic-ref", "HEAD", "refs/heads/master")
    assert wiki.sink.pull() == "no remote branch"
    assert git(wiki.repo, "symbolic-ref", "--short", "HEAD").stdout.strip() == "main"
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.runner.sync().finish["pushed"] == "main"
    assert wiki.remote() == wiki.head()
    # A tag named like the branch makes its short name "heads/main"; the branch is still main.
    git(wiki.repo, "tag", "main")
    assert wiki.sink.pull() == "up to date"
    git(wiki.repo, "tag", "-d", "main")

    # Another branch is an error before anything is committed or fetched.
    git(wiki.repo, "checkout", "-q", "-b", "other")
    stray = wiki.repo / "chats" / "2026" / "stray.md"
    stray.write_text("stray\n", encoding="utf-8")
    wiki.web_commit({"notes/remote.md": "remote\n"})
    before = commits(wiki.repo)
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == f"wiki repo {wiki.root} is on branch 'other', not 'main'"
    # An unborn branch while the configured one exists is another branch too (an orphan).
    git(wiki.repo, "checkout", "-q", "--orphan", "fresh")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == f"wiki repo {wiki.root} is on branch 'fresh', not 'main'"
    git(wiki.repo, "checkout", "-q", "other")
    # So is a detached HEAD.
    git(wiki.repo, "checkout", "-q", "--detach", "main")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == f"wiki repo {wiki.root} has a detached HEAD, not branch 'main'"
    assert commits(wiki.repo) == before
    assert git(wiki.repo, "status", "--porcelain").stdout == "?? chats/2026/stray.md\n"
    assert git(wiki.repo, "rev-parse", "origin/main").stdout.strip() == wiki.head()  # unfetched

    # The configured branch is the one checked.
    git(wiki.repo, "checkout", "-q", "other")
    wiki.use(branch="other")
    assert wiki.sink.pull() == "no remote branch"


def test_origin_must_be_the_clone_url(wiki, monkeypatch):
    """With origin another URL than the clone URL, the token would go there and publishing would
    split (the branch pushed there, the pull request opened through web_url): pull and publish
    refuse before git fetches anything, without the credentials of origin's URL. Another URL of
    the same repository is refused too: only the clone URL counts."""
    git(wiki.repo, "remote", "set-url", "origin",
        "https://spine:pa55word@forge.invalid/other/wiki.git")
    calls = _git_calls(monkeypatch, wiki.repo)
    error = (f"wiki repo {wiki.root}: origin is not {wiki.origin}, the clone URL of its wiki "
             f"connection; clone it (spine wiki init)")
    for attempt in (wiki.sink.pull, lambda: wiki.sink.publish(UPDATE, "body")):
        git(wiki.repo, "commit", "-q", "--allow-empty", "-m", "news")
        with pytest.raises(WikiRepoError) as exc:
            attempt()
        assert str(exc.value) == error
    assert "fetch" not in [args[0] for args in calls]
    assert wiki.forge.calls == []
    assert "pa55word" not in error
    git(wiki.repo, "remote", "set-url", "origin", f"file://{wiki.origin}")
    with pytest.raises(WikiRepoError, match="the clone URL of its wiki connection"):
        wiki.sink.pull()
    git(wiki.repo, "remote", "set-url", "origin", str(wiki.origin))
    assert wiki.sink.pull() == "no remote branch"


def test_sync_pushes_to_main(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.sink.pull() == "no remote branch"
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
    assert details["committed"] is True
    assert _published(details) == {"pushed": "main"}
    assert wiki.remote() == wiki.head()
    assert git(wiki.origin, "log", "-1", "--format=%s", "main").stdout.strip() == commits(
        wiki.repo)[0]
    assert wiki.forge.calls == []
    assert TOKEN not in repr(details)

    # The next run brings the forge's edits in (a fast-forward) and has nothing to push.
    remote = wiki.web_commit({"notes/remote.md": "remote\n"})
    assert wiki.sink.pull() == "merged"
    assert wiki.head() == remote
    assert (wiki.repo / "notes/remote.md").read_text(encoding="utf-8") == "remote\n"
    assert wiki.sink.pull() == "up to date"


def test_failed_push_is_retried_by_the_next_run(wiki):
    _base(wiki)
    pushed = wiki.remote()
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert wiki.sink.pull() == "up to date"
    back = wiki.unreachable()
    summary = wiki.runner.sync()
    back()
    assert summary.finish_error is None
    details = summary.finish
    assert (details["chats_new"], details["committed"]) == (1, True)
    assert details["publish_error"].startswith("git push to main failed: ")
    assert "does not appear to be a git repository" in details["publish_error"]
    assert not {"pushed", "pull_request"} & set(details)
    assert wiki.forge.calls == [("branch_rights", "main")]
    assert wiki.remote() == pushed

    # The next run has no news, but pushes what the last one could not.
    wiki.use()
    summary = wiki.run()
    assert summary.n_conversations == 0
    assert summary.finish["committed"] is False
    assert _published(summary.finish) == {"pushed": "main"}
    assert wiki.remote() == wiki.head()
    assert wiki.path_of(lora) in git(wiki.origin, "ls-tree", "-r", "--name-only",
                                     "main").stdout.split()


def test_remote_edit_and_unpushed_commit_merge_and_push(wiki):
    """A summary edited in the forge while spine has a commit the forge does not
    have (its push failed): the next run merges without a conflict, keeps the edit and pushes
    both."""
    base = _base(wiki)
    path = wiki.path_of(base)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert wiki.sink.pull() == "up to date"
    back = wiki.unreachable()
    summary = wiki.runner.sync()
    back()
    assert "publish_error" in summary.finish
    unpushed = wiki.head()

    edited = wiki.web_commit(
        {path: lambda text: text.replace("## Zusammenfassung\n\n",
                                         "## Zusammenfassung\n\nEdited in the forge.\n", 1)})
    wiki.use()
    assert wiki.sink.pull() == "merged"
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    parents = git(wiki.repo, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:]
    assert parents == [unpushed, edited]
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert _published(summary.finish) == {"pushed": "main"}
    assert wiki.remote() == wiki.head()
    for rev in (unpushed, edited):
        assert git(wiki.origin, "merge-base", "--is-ancestor", rev, "main",
                   check=False).returncode == 0
    remote_text = git(wiki.origin, "show", f"main:{path}").stdout
    assert "## Zusammenfassung\n\nEdited in the forge.\n" in remote_text
    assert wiki.text(path) == remote_text
    assert git(wiki.origin, "cat-file", "-e", f"main:{wiki.path_of(lora)}",
               check=False).returncode == 0


def test_conflict_on_pull_leaves_the_repo_clean_and_pushes_nothing(wiki):
    """The same line changed here and in the forge."""
    base = _base(wiki)
    path = wiki.path_of(base)
    remote = wiki.web_commit({path: lambda text: text.replace("## Zusammenfassung\n\n",
                                                              "## Zusammenfassung\n\nForge.\n")})
    local = wiki.text(path).replace("## Zusammenfassung\n\n", "## Zusammenfassung\n\nLocal.\n")
    (wiki.repo / path).write_text(local, encoding="utf-8")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == (f"merging origin/main failed (conflict in {path}); resolve it in "
                              f"{wiki.root} by hand")
    # The local edit was committed first; the merge was aborted; the tree is clean.
    assert commits(wiki.repo)[0] == UNFINISHED
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.text(path) == local
    assert wiki.remote() == remote                     # nothing pushed

    # A merge left unfinished (here: started by hand) is commit_pending's error.
    git(wiki.repo, "merge", "--no-edit", "origin/main", check=False)
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == (f"wiki repo {wiki.root} has an unfinished merge (conflict in "
                              f"{path}); resolve it by hand")
    assert wiki.remote() == remote


def test_conflict_in_a_page_follows_the_forges_author(wiki):
    """Spine's topic page (`author: "spine"` here, its path in _meta/paths.toml) edited here and
    in the forge beside spine's generated files: while the forge's page is spine's this side
    wins; a page that is not spine's there (no `author`, a person's) keeps the forge's text, and
    the merge goes through all the same. A human page edited on both sides is the person's: the
    merge aborts."""
    _base(wiki)
    wiki.web_commit({"_meta/paths.toml": '[paths]\n"ai/ours" = "ai/ours-aaaaaa.md"\n'
                                         '"ai/theirs" = "ai/theirs-bbbbbb.md"\n'})
    assert wiki.sink.pull() == "merged"
    spine = 'author: "spine"\ntitle: Ours'
    for name, front, forge_front in (
            ("ours-aaaaaa.md", spine, spine),
            ("theirs-bbbbbb.md", spine, "title: Mine"),
            ("mine.md", "title: Mine", "title: Mine")):
        page = f"ai/{name}"
        own = f"---\n{front}\n---\n\nMy notes.\n"
        wiki.web_commit({page: own})
        assert wiki.sink.pull() == "merged"
        forge = f"---\n{forge_front}\n---\n\nMy notes, edited in the forge.\n"
        wiki.web_commit({page: forge, "README.md": f"index, edited in the forge {name}\n"})
        local = own.replace("My notes.", "My notes, edited here.")
        (wiki.repo / page).write_text(local, encoding="utf-8")
        (wiki.repo / "README.md").write_text(f"index, edited here {name}\n", encoding="utf-8")
        git(wiki.repo, "commit", "-q", "-am", "edited here")
        if name == "mine.md":
            with pytest.raises(WikiRepoError, match=f"conflict in README.md, {page}"):
                wiki.sink.pull()
        else:
            assert wiki.sink.pull() == "merged"
        assert git(wiki.repo, "status", "--porcelain").stdout == ""
        assert wiki.text(page) == (forge if name == "theirs-bbbbbb.md" else local)
        assert wiki.text("README.md") == f"index, edited here {name}\n"


def test_a_page_adopted_and_moved_in_the_forge_keeps_the_persons_text(wiki):
    """In one forge edit a person adopts spine's topic page and moves it, while spine's rewrite
    of the same lines waits unmerged here. git follows the move: the conflict lies at the new
    path, our side holds spine's page as HEAD has it at its kept path. The merge takes the
    person's text there and goes through; the next run makes the topic page anew at its kept
    path."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    b = wiki.ref(doc)
    wiki.use(FakeChatClient([page_reply("ai/x", b)]), rules=PROMOTE)
    assert wiki.run().finish["pushed"] == "main"
    page = page_file(wiki.repo, "ai/x")
    spine = wiki.text(page)
    line = f"Fact {b}"
    assert line in spine
    # Spine's rewrite, committed here, not published yet.
    (wiki.repo / page).write_text(spine.replace(line, f"{line}, rewritten"), encoding="utf-8")
    git(wiki.repo, "commit", "-qam", "spine: rewrite")
    # The forge: adopted and moved in one edit, the same line edited.
    moved = "homelab/backup.md"
    adopted = spine.replace('author: "spine"', 'author: "tcgoellnitz"').replace(
        line, f"{line}, checked by me")
    git(wiki.web, "fetch", "-q", "origin")
    git(wiki.web, "checkout", "-q", "-B", "main", "origin/main")
    (wiki.web / "homelab").mkdir()
    git(wiki.web, "mv", page, moved)
    (wiki.web / moved).write_text(adopted, encoding="utf-8")
    git(wiki.web, "commit", "-qam", "mine now, in homelab")
    git(wiki.web, "push", "-q", "origin", "HEAD:refs/heads/main")
    assert wiki.sink.pull() == "merged"
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.text(moved) == adopted and not (wiki.repo / page).exists()
    wiki.use(FakeChatClient([page_reply("ai/x", b)]), rules=PROMOTE)
    summary = wiki.run()
    assert summary.finish_error is None and summary.finish["page_failures"] == []
    assert page_file(wiki.repo, "ai/x") == page
    assert 'author: "spine"' in wiki.text(page) and wiki.text(moved) == adopted


def test_a_broken_paths_toml_heals_on_the_next_run(wiki):
    """An aborted run left _meta/paths.toml unreadable and a change uncommitted: the pull
    commits nothing and merges all the same; the page step writes the file anew and the run
    commits it."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    b = wiki.ref(doc)
    wiki.use(FakeChatClient([page_reply("ai/x", b)]), rules=PROMOTE)
    assert wiki.run().finish["pushed"] == "main"
    paths = wiki.text("_meta/paths.toml")
    (wiki.repo / "_meta/paths.toml").write_text("not toml [\n", encoding="utf-8")
    (wiki.repo / "_meta/review.md").write_text("# Review\n\nleft by an aborted run\n",
                                               encoding="utf-8")
    head = wiki.head()
    wiki.web_commit({"notes/remote.md": "remote\n"})
    assert wiki.sink.pull() == "merged"
    assert git(wiki.repo, "rev-parse", "HEAD^1").stdout.strip() == head   # nothing committed
    assert (wiki.repo / "notes/remote.md").exists()
    wiki.use(FakeChatClient([page_reply("ai/x", b)]), rules=PROMOTE)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert wiki.text("_meta/paths.toml") == paths
    assert git(wiki.repo, "status", "--porcelain").stdout == ""


def test_known_git_refusals_pass_through(wiki):
    """git's own message, with nothing added: a wiki whose history is unrelated to the forge's
    repo, and a staged topics.toml in the way of a merge that is no fast-forward."""
    wiki.web_commit({"notes/remote.md": "remote\n"})
    (wiki.repo / "chats").mkdir()
    (wiki.repo / "chats" / "README.md").write_text("mine\n", encoding="utf-8")
    git(wiki.repo, "add", "-A")
    git(wiki.repo, "commit", "-q", "-m", "a wiki of its own")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value) == "git merge failed: fatal: refusing to merge unrelated histories"

    git(wiki.repo, "reset", "-q", "--hard", "origin/main")
    git(wiki.repo, "commit", "-q", "--allow-empty", "-m", "local")
    wiki.web_commit({"topics.toml": "[topics]\n"})
    (wiki.repo / "topics.toml").write_text("[topics.mine]\n", encoding="utf-8")
    git(wiki.repo, "add", "topics.toml")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    message = str(exc.value)
    assert message.startswith("git merge failed: ")
    assert "topics.toml" in message and "(check the token" not in message


def test_protected_main_falls_back_to_a_pull_request(wiki):
    base = _base(wiki)
    pushed = wiki.remote()
    wiki.protect()
    wiki.forge.rights = (True, False)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    summary = wiki.run()
    assert summary.finish_error is None
    url = "https://forge.invalid/o/wiki/pulls/1"
    assert _published(summary.finish) == {"pull_request": url, "fallback": True}
    assert wiki.forge.opened == [("spine/wiki", "main", UPDATE, commits(wiki.repo)[0])]
    assert wiki.forge.calls == [("branch_rights", "main"), ("find_pull", "spine/wiki", "main"),
                                ("open_pull", "spine/wiki", "main")]
    assert wiki.remote("spine/wiki") == wiki.head()
    assert wiki.remote() == pushed

    # The next run with news updates the same pull request.
    wiki.ingest(GROW)
    wiki.enrich(base, "ai/x")
    wiki.use()
    summary = wiki.run()
    assert summary.finish["chats_rewritten"] == 1
    assert _published(summary.finish) == {"pull_request": url, "fallback": True,
                                                  "updated": True}
    assert len(wiki.forge.opened) == 1
    assert wiki.remote("spine/wiki") == wiki.head()
    assert wiki.remote() == pushed


def test_squash_merged_fallback_on_a_protected_main_publishes_nothing_more(wiki, monkeypatch):
    """Probe P1 of the final review: the fallback's pull request was squash-merged and main is
    still protected. HEAD is then a merge commit ahead of origin/main with the same tree: runs
    without news push nothing and ask the forge nothing."""
    _base(wiki)
    wiki.protect()
    wiki.forge.rights = (True, False)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert _published(wiki.run().finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/1", "fallback": True}
    wiki.unprotect()                                  # the forge's merge button is no push
    squashed = wiki.squash_merge("spine/wiki")
    wiki.protect()
    calls = _git_calls(monkeypatch, wiki.repo)
    for _ in range(2):
        wiki.use()
        wiki.forge.calls.clear()
        summary = wiki.run()
        assert summary.finish_error is None
        assert summary.finish["committed"] is False
        assert not PUBLISH_KEYS & set(summary.finish)
        assert wiki.head() != squashed                # a merge commit ahead, the same tree
        assert wiki.forge.calls == []
    assert "push" not in [args[0] for args in calls]
    assert wiki.remote() == squashed
    assert len(wiki.forge.opened) == 1


def test_other_push_failures_stay_errors(wiki):
    _base(wiki)
    pushed = wiki.remote()
    wiki.protect()                                    # refused, but the forge's rights say
    lora = wiki.ingest(LORA)                          # spine may push: (False, True)
    wiki.enrich(lora, "ai/y")
    summary = wiki.run()
    assert summary.finish_error is None
    error = summary.finish["publish_error"]
    assert error.startswith("git push to main failed: ")
    assert "refs/heads/main is protected" in error and "pre-receive hook declined" in error
    assert "pull_request" not in summary.finish
    assert wiki.forge.calls == [("branch_rights", "main")]
    assert wiki.forge.opened == []
    assert wiki.remote() == pushed
    assert wiki.remote("spine/wiki") is None
    # Only (protected, may not push) falls back.
    for rights in ((True, True), (False, False)):
        wiki.forge.rights = rights
        with pytest.raises(WikiRepoError) as exc:
            wiki.sink.publish(UPDATE, "body")
        assert str(exc.value).startswith("git push to main failed: ")
    assert wiki.forge.opened == []

    # A refused push of the pull request's branch is an error too.
    wiki.protect("refs/heads/*")
    wiki.forge.rights = (True, False)
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.publish(UPDATE, "body")
    assert str(exc.value).startswith("git push to spine/wiki failed: ")
    assert "refs/heads/spine/wiki is protected" in str(exc.value)
    assert wiki.forge.opened == []


# --- the retry loop: origin moved on before the push (§5.5.5) -----------------------------------

def test_a_push_behind_origin_merges_and_pushes_again(wiki, monkeypatch):
    """Two instances push at once. Another one pushed after this run fetched:
    git refuses the push (fetch first), the run fetches, merges and pushes again, and both
    commits reach origin, without a publish_error."""
    _base(wiki)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert wiki.sink.pull() == "up to date"
    other = wiki.web_commit({"notes/colleague.md": "a colleague's note\n"}, "another instance")
    calls = _git_calls(monkeypatch, wiki.repo)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
    assert details["committed"] is True
    assert _published(details) == {"pushed": "main", "push_retries": 1}
    assert _steps(calls) == ["push main", "fetch", "merge", "push main"]
    assert wiki.remote() == wiki.head()
    ours, theirs = _parents(wiki.repo)
    assert theirs == other
    assert git(wiki.repo, "log", "-1", "--format=%s", ours).stdout.startswith("spine: 1 new, ")
    assert wiki.path_of(lora) in git(wiki.origin, "ls-tree", "-r", "--name-only",
                                     "main").stdout.split()
    assert wiki.text("notes/colleague.md") == "a colleague's note\n"
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.forge.calls == []
    assert TOKEN not in repr(details)


def test_push_attempts_bounds_the_loop(wiki, monkeypatch):
    """origin moves on before every push: the run gives up after push_attempts pushes in all (3
    by default) with git's report of the last one, having merged what came before each retry
    (load_config refuses a push_attempts below 1)."""
    _base(wiki)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    wiki.use()
    assert wiki.sink.pull() == "up to date"
    pending = _race(monkeypatch, wiki, *({f"notes/{n}.md": f"{n}\n"} for n in range(1, 6)))
    calls = _git_calls(monkeypatch, wiki.repo)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    error = summary.finish["publish_error"]
    assert _published(summary.finish) == {"publish_error": error}
    assert error.startswith("git push to main failed: ")
    assert "! [rejected]" in error and "(fetch first)" in error
    assert error.endswith(" (origin/main kept moving: 3 attempts)")
    assert TOKEN not in error
    assert _steps(calls) == ["push main", "fetch", "merge", "push main", "fetch", "merge",
                             "push main"]
    assert len(pending) == 2
    # Each retry merged what came before it: the first two edits, not the third.
    assert [(wiki.repo / f"notes/{n}.md").exists() for n in (1, 2, 3)] == [True, True, False]
    assert wiki.path_of(lora) not in git(wiki.origin, "ls-tree", "-r", "--name-only",
                                         "main").stdout.split()
    assert wiki.forge.calls == []

    # One attempt: no retry; the pull before the run is the only fetch.
    wiki.use(push_attempts=1)
    calls.clear()
    summary = wiki.run()
    error = summary.finish["publish_error"]
    assert error.startswith("git push to main failed: ")
    assert error.endswith(" (origin/main kept moving: 1 attempts)")
    assert _steps(calls) == ["fetch", "merge", "push main"]
    assert len(pending) == 1
    assert wiki.forge.calls == []


def test_a_conflict_in_the_retry_merge_is_a_publish_error(wiki):
    """origin moved on with an edit of the same line as this run's: the retry's merge aborts,
    nothing is pushed, the tree is left clean, and the run reports merge_remote's error as its
    publish_error."""
    base = _base(wiki)
    path = wiki.path_of(base)
    assert wiki.sink.pull() == "up to date"
    remote = wiki.web_commit({path: lambda text: text.replace("## Zusammenfassung\n\n",
                                                              "## Zusammenfassung\n\nForge.\n")})
    local = wiki.text(path).replace("## Zusammenfassung\n\n", "## Zusammenfassung\n\nLocal.\n")
    (wiki.repo / path).write_text(local, encoding="utf-8")
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
    assert details["committed"] is True
    assert _published(details) == {"publish_error": (
        f"merging origin/main failed (conflict in {path}); resolve it in {wiki.root} by hand")}
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert git(wiki.repo, "rev-parse", "-q", "--verify", "MERGE_HEAD",
               check=False).returncode != 0
    assert wiki.text(path) == local
    assert wiki.remote() == remote                     # nothing pushed
    assert wiki.forge.calls == []


def test_nothing_left_to_publish_after_the_merge(wiki):
    """While this run went on, someone lifted main's protection and squash-merged spine's pull
    request of the last run (its fallback): the push is behind, and after the merge HEAD's tree
    is origin/main's. Nothing is left to push; the details say only push_retries."""
    _base(wiki)
    wiki.protect()
    wiki.forge.rights = (True, False)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert _published(wiki.run().finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/1", "fallback": True}
    wiki.unprotect()
    wiki.forge.rights = (False, True)
    wiki.use()
    assert wiki.sink.pull() == "up to date"
    squashed = wiki.squash_merge("spine/wiki")
    wiki.forge.calls.clear()
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
    assert details["committed"] is False
    assert _published(details) == {"push_retries": 1}
    assert wiki.remote() == squashed
    assert _parents(wiki.repo)[1] == squashed          # merged: a commit ahead, the same tree
    assert (git(wiki.repo, "rev-parse", "HEAD^{tree}").stdout
            == git(wiki.origin, "rev-parse", "main^{tree}").stdout)
    assert wiki.forge.calls == []


def test_a_protected_branch_still_falls_back(wiki, monkeypatch):
    """A refusal by the remote (`[remote rejected]`, here the hook of the protected main) is not
    behind: one push to main, no fetch or merge after it, and the fallback without
    push_retries."""
    _base(wiki)
    wiki.protect()
    wiki.forge.rights = (True, False)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert wiki.sink.pull() == "up to date"
    calls = _git_calls(monkeypatch, wiki.repo)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert _published(summary.finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/1", "fallback": True}
    assert _steps(calls) == ["push main", "push spine/wiki"]
    assert wiki.forge.calls == [("branch_rights", "main"), ("find_pull", "spine/wiki", "main"),
                                ("open_pull", "spine/wiki", "main")]


def test_behind_then_protected_merges_and_falls_back(wiki, monkeypatch):
    """The loop meets the fallback: another instance pushed to main after this
    run fetched, and then main was protected. git refuses the first push itself (fetch first,
    before the forge's hook runs); after the merge the hook refuses the second, and the merged
    state goes out as the pull request, with push_retries."""
    _base(wiki)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    assert wiki.sink.pull() == "up to date"
    other = wiki.web_commit({"notes/colleague.md": "a colleague's note\n"}, "another instance")
    wiki.protect()
    wiki.forge.rights = (True, False)
    calls = _git_calls(monkeypatch, wiki.repo)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert _published(summary.finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/1", "fallback": True,
        "push_retries": 1}
    assert _steps(calls) == ["push main", "fetch", "merge", "push main", "push spine/wiki"]
    assert wiki.remote() == other
    assert wiki.remote("spine/wiki") == wiki.head()
    assert _parents(wiki.repo)[1] == other
    assert wiki.forge.calls == [("branch_rights", "main"), ("find_pull", "spine/wiki", "main"),
                                ("open_pull", "spine/wiki", "main")]


def test_delete_retries_its_push_too(wiki, monkeypatch):
    """spine delete publishes through publish, so through the loop: another instance pushed
    between the fetch of delete's publish and its push. The deletion is merged and pushed
    again."""
    base = _base(wiki)
    path = wiki.path_of(base)
    wiki.use()                                         # spine delete does not pull
    pending = _race(monkeypatch, wiki, {"notes/colleague.md": "a colleague's note\n"})
    report = delete_document(base, log=wiki.log, sinks=[("wiki", wiki.sink)],
                             deleted_at="2026-11-13T00:00:00+00:00")
    assert report.sinks["wiki"] == "deleted"
    assert pending == []
    assert wiki.sink.last_publish == {"pushed": "main", "push_retries": 1}
    assert wiki.remote() == wiki.head()
    assert git(wiki.origin, "cat-file", "-e", f"main:{path}", check=False).returncode != 0
    assert git(wiki.origin, "show", "main:notes/colleague.md").stdout == "a colleague's note\n"


def test_pr_only_pushes_the_spine_branch_and_reuses_an_open_pull(wiki):
    start = wiki.web_commit({"notes/welcome.md": "welcome\n"})
    wiki.use(mode="pr_only", name="team")
    assert wiki.sink.pull() == "merged"
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    url = "https://forge.invalid/o/wiki/pulls/1"
    assert _published(summary.finish) == {"pull_request": url}
    assert wiki.forge.opened == [("spine/team", "main", UPDATE, commits(wiki.repo)[0])]
    assert wiki.remote("spine/team") == wiki.head()
    assert wiki.remote() == start                     # main is the forge's to merge into
    assert ("branch_rights", "main") not in wiki.forge.calls

    # More news: the same pull request, its branch moved on. The branch is spine's: a commit
    # the forge put on it is pushed over.
    git(wiki.web, "fetch", "-q", "origin")
    git(wiki.web, "checkout", "-q", "-B", "team", "origin/spine/team")
    git(wiki.web, "commit", "-q", "--allow-empty", "-m", "edited the pull request's branch")
    git(wiki.web, "push", "-q", "origin", "HEAD:refs/heads/spine/team")
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    wiki.use(mode="pr_only", name="team")
    summary = wiki.run()
    assert summary.finish_error is None
    assert _published(summary.finish) == {"pull_request": url, "updated": True}
    assert len(wiki.forge.opened) == 1
    assert wiki.remote("spine/team") == wiki.head()

    # Closed without a merge: the next run opens a new one, as long as there is something to
    # publish, even without news.
    wiki.forge.open.clear()
    summary = wiki.run()
    assert summary.finish["committed"] is False
    assert _published(summary.finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/2"}
    assert len(wiki.forge.opened) == 2
    assert wiki.remote() == start
    assert ("branch_rights", "main") not in wiki.forge.calls


def test_squash_merged_pull_opens_no_empty_pull_request(wiki):
    """The forge squash-merged spine's pull request (after another edit on main);
    the next run pulls without a conflict and opens no empty pull request."""
    wiki.web_commit({"notes/welcome.md": "welcome\n"})
    wiki.use(mode="pr_only")
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.run().finish["pull_request"] == "https://forge.invalid/o/wiki/pulls/1"
    branch = wiki.remote("spine/wiki")
    wiki.web_commit({"notes/other.txt": "other\n"})          # no page: changes no index
    squashed = wiki.squash_merge("spine/wiki")

    wiki.use(mode="pr_only")
    assert wiki.sink.pull() == "merged"
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.head() != squashed                    # a merge commit ahead, the same tree
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert summary.finish["committed"] is False
    assert _published(summary.finish) == {}
    assert len(wiki.forge.opened) == 1
    assert wiki.remote("spine/wiki") == branch        # not pushed again
    assert wiki.remote() == squashed
    assert (wiki.repo / "notes/other.txt").exists()


def test_squash_merge_of_an_older_state_resolves_itself(wiki):
    """Probe P2 of the final review: run 1 opens the pull request, run 2 commits more but cannot
    push it, and the forge squash-merges the pull request as it stood (run 1's state). Run 3's
    pull conflicts in spine's generated files only: it takes spine's side, and the run proposes
    run 2's state."""
    wiki.web_commit({"notes/welcome.md": "welcome\n"})
    wiki.use(mode="pr_only")
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.run().finish["pull_request"] == "https://forge.invalid/o/wiki/pulls/1"
    wiki.protect("refs/heads/spine/*")
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    wiki.use(mode="pr_only")
    error = wiki.run().finish["publish_error"]
    assert error.startswith("git push to spine/wiki failed: ")
    second = wiki.head()
    generated = {path: wiki.text(path)
                 for path in ("README.md", "_meta/mapping.toml", "chats/2026/README.md")}
    wiki.unprotect()
    squashed = wiki.squash_merge("spine/wiki")

    wiki.use(mode="pr_only")
    assert wiki.sink.pull() == "merged"
    parents = git(wiki.repo, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:]
    assert parents == [second, squashed]
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    for path, text in generated.items():
        assert wiki.text(path) == text, path
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert _published(summary.finish) == {
        "pull_request": "https://forge.invalid/o/wiki/pulls/2"}
    assert wiki.remote("spine/wiki") == wiki.head()
    assert wiki.path_of(lora) in git(wiki.origin, "ls-tree", "-r", "--name-only",
                                     "spine/wiki").stdout.split()


def test_publish_fetches_once_without_pull(wiki, monkeypatch):
    """Without pull in this process, publish fetches before it decides: after a squash-merged
    pull request (and nothing else on main) the trees match, so there is nothing to publish."""
    wiki.web_commit({"notes/welcome.md": "welcome\n"})
    wiki.use(mode="pr_only")
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    assert wiki.run().finish["pull_request"]
    wiki.squash_merge("spine/wiki")

    wiki.use(mode="pr_only")
    calls = _git_calls(monkeypatch, wiki.repo)
    assert wiki.sink.publish(UPDATE, "body") == {}
    assert wiki.sink.publish(UPDATE, "body") == {}
    assert [args[0] for args in calls].count("fetch") == 1
    assert len(wiki.forge.opened) == 1
    # After pull, publish fetches no more.
    wiki.use(mode="pr_only")
    wiki.sink.pull()
    calls.clear()
    wiki.sink.publish(UPDATE, "body")
    assert "fetch" not in [args[0] for args in calls]


def test_pull_commits_unfinished_changes_first(wiki):
    _base(wiki)
    remote = wiki.web_commit({"notes/remote.md": "remote\n"})
    # A run that stopped after writing a chat file, and a note of the user's.
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    (item,) = wiki.sink.render_chat(lora, wiki.log.events_for_document(lora))
    wiki.sink.upsert(item)
    (wiki.repo / "notes").mkdir()
    (wiki.repo / "notes" / "mine.md").write_text("mine\n", encoding="utf-8")
    assert wiki.sink.pull() == "merged"
    assert git(wiki.repo, "log", "-1", "--format=%s", "HEAD^1").stdout.strip() == UNFINISHED
    assert committed_files(wiki.repo, "HEAD^1") == [item.path]
    parents = git(wiki.repo, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:]
    assert parents[1] == remote
    assert git(wiki.repo, "status", "--porcelain").stdout == "?? notes/mine.md\n"


def test_a_page_added_on_the_forge_is_indexed_in_one_commit(wiki):
    """A person adds a page on the forge: the next run brings it in and makes one commit of the
    derived files (INDEX.md lists it, review.md names it as a page without an author), pushed;
    the run after that commits and pushes nothing."""
    _base(wiki)
    wiki.use()
    remote = wiki.web_commit({"notes/remote.md": "remote\n"})
    summary = wiki.run()
    assert (summary.finish_error, summary.finish["committed"]) == (None, True)
    assert git(wiki.repo, "rev-parse", "HEAD^1").stdout.strip() == remote
    assert committed_files(wiki.repo) == ["INDEX.md", "_meta/review.md"]
    assert "- [remote](notes/remote.md)" in wiki.text("INDEX.md")
    assert section(wiki.text("_meta/review.md"), "Without author")[1].startswith(
        "- notes/remote.md · [✎](")
    assert wiki.head() == wiki.remote()
    head = wiki.head()
    summary = wiki.run()
    assert summary.finish["committed"] is False
    assert not PUBLISH_KEYS & set(summary.finish)
    assert wiki.head() == head == wiki.remote()


def test_direct_write_without_news_pushes_nothing(wiki, monkeypatch):
    _base(wiki)
    wiki.use()
    calls = _git_calls(monkeypatch, wiki.repo)
    summary = wiki.run()
    assert summary.finish["committed"] is False
    assert not PUBLISH_KEYS & set(summary.finish)
    # After a fast-forward to the forge's edit HEAD is origin/main: nothing to push either. (A
    # file that is no page: a new page would change INDEX.md and review.md.)
    wiki.web_commit({"notes/remote.txt": "remote\n"})
    summary = wiki.run()
    assert not PUBLISH_KEYS & set(summary.finish)
    assert wiki.head() == wiki.remote()
    assert "push" not in [args[0] for args in calls]
    assert wiki.forge.calls == []


def test_publish_error_is_a_detail_not_an_exception(wiki):
    """A failing API call after a refused push keeps git's report of the push."""
    _base(wiki)
    wiki.protect()
    api = "Forgejo API GET /api/v1/repos/o/wiki/branches/main: HTTP 500"
    wiki.forge.fail["branch_rights"] = ForgeError(api)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    summary = wiki.run()
    assert summary.finish_error is None
    details = summary.finish
    error = details["publish_error"]
    assert error.startswith("git push to main failed: ")
    assert "refs/heads/main is protected" in error and "pre-receive hook declined" in error
    assert error.endswith(f"; reading the branch's protection failed: {api}")
    assert "(check the token" not in error
    # The counts of the run stay.
    assert (details["chats_new"], details["chats"], details["committed"],
            details["page_failures"]) == (1, 2, True, [])
    assert TOKEN not in repr(details)
    # publish itself raises a WikiRepoError, never the ForgeError.
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.publish(UPDATE, "body")
    assert str(exc.value) == error


def test_forge_api_refusals_name_the_token_source(wiki):
    """The forge's API refusing the token (401, 403) names its source like git's refusals do; a
    ForgeError of any API call is a WikiRepoError."""
    _base(wiki)
    wiki.protect()
    refused = ('Forgejo API GET /api/v1/repos/o/wiki/branches/main: HTTP 401: '
               '{"message":"token is invalid"}')
    wiki.forge.fail["branch_rights"] = ForgeError(refused)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    error = wiki.run().finish["publish_error"]
    assert error.startswith("git push to main failed: ")
    assert error.endswith(f"; reading the branch's protection failed: {refused} "
                          f"(check the token in {SOURCE})")

    # The pull request route: the branch is pushed, the pull request fails.
    wiki.unprotect()
    wiki.use(mode="pr_only")
    wiki.forge.fail = {"open_pull": ForgeError(
        "Forgejo API POST /api/v1/repos/o/wiki/pulls: HTTP 403: forbidden")}
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.publish(UPDATE, "body")
    assert str(exc.value) == (
        "pushed spine/wiki, but the pull request into main failed: Forgejo API POST "
        f"/api/v1/repos/o/wiki/pulls: HTTP 403: forbidden (check the token in {SOURCE})")
    assert wiki.remote("spine/wiki") == wiki.head()
    wiki.forge.fail = {"find_pull": ForgeError(
        "Forgejo API GET /api/v1/repos/o/wiki/pulls?state=open&limit=50: HTTP 500")}
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.publish(UPDATE, "body")
    assert str(exc.value) == (
        "pushed spine/wiki, but the pull request into main failed: Forgejo API GET "
        "/api/v1/repos/o/wiki/pulls?state=open&limit=50: HTTP 500")


def test_delete_publishes(wiki):
    base = _base(wiki)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    wiki.run()
    pushed = wiki.remote()
    path, lora_path = wiki.path_of(base), wiki.path_of(lora)

    # On a protected main the deletion goes out as a pull request with its own title.
    wiki.protect()
    wiki.forge.rights = (True, False)
    assert wiki.sink.delete([base]) is None
    assert commits(wiki.repo)[0] == "spine: delete 1 chat file(s)"
    assert wiki.forge.opened == [("spine/wiki", "main", "spine: delete chat files",
                                  "spine: delete 1 chat file(s)")]
    assert wiki.remote("spine/wiki") == wiki.head()
    assert wiki.remote() == pushed

    # A failed push: delete_document reports the wiki as failed; a re-run publishes, although
    # it has nothing left to delete.
    wiki.forge.rights = (False, True)
    report = delete_document(lora, log=wiki.log, sinks=[("wiki", wiki.sink)],
                             deleted_at="2026-11-13T00:00:00+00:00")
    assert report.sinks["wiki"].startswith("failed: publish failed: git push to main failed: ")
    assert not (wiki.repo / lora_path).exists()       # deleted and committed here
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.remote() == pushed
    wiki.unprotect()
    head = wiki.head()
    report = delete_document(lora, log=wiki.log, sinks=[("wiki", wiki.sink)],
                             deleted_at="2026-11-13T00:00:00+00:00")
    assert report.sinks["wiki"] == "deleted"
    assert wiki.head() == head                        # no new commit
    assert wiki.remote() == head
    for gone in (path, lora_path):
        assert git(wiki.origin, "cat-file", "-e", f"main:{gone}", check=False).returncode != 0


def test_page_has_no_edit_links(wiki):
    """A page of a wiki with a forge links its sources' chat files without a link to the
    forge's editor (a summary is corrected in the home wiki), and stays valid."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    path = wiki.path_of(doc)
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), rules=PROMOTE)
    summary = wiki.run()
    assert summary.finish_error is None
    assert summary.finish["page_failures"] == []

    page = page_file(wiki.repo, "ai/x")
    text = wiki.text(page)
    name = path.removeprefix("chats/2026/")
    assert text.endswith(f"\n## Quellen\n\n- 2026-06-06 [T](../chats/2026/{name})\n")
    for edit_link in ("[✎]", "/_edit/", "/-/edit/"):
        assert edit_link not in text
    assert validate_page(text, HEADINGS, lambda p: (wiki.repo / p).is_file(), page) == []


def test_review_keeps_edit_link_for_unreadable_chat(wiki):
    """review.md's unreadable chat files link the forge's editor, its pages written their
    history: on the configured branch, with pr_only too (never on spine/<name>). A run without
    changes renders the same links: it writes and commits nothing."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    broken = "chats/2026/broken.md"
    (wiki.repo / broken).parent.mkdir(parents=True)
    (wiki.repo / broken).write_text("no front matter\n", encoding="utf-8")
    edit, history = "https://forge.invalid/o/wiki/_edit/trunk/", (
        "https://forge.invalid/o/wiki/commits/branch/trunk/")
    use = {"rules": PROMOTE, "mode": "pr_only", "branch": "trunk"}
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), **use)
    summary = wiki.run()
    assert summary.finish_error is None
    assert summary.finish["page_failures"] == []
    assert summary.finish["pull_request"] == "https://forge.invalid/o/wiki/pulls/1"

    page = page_file(wiki.repo, "ai/x")
    review = wiki.text("_meta/review.md")
    (line,) = section(review, "Unreadable chat files")
    assert line.startswith(f"- {broken}: no front matter")
    assert line.endswith(f" · [✎]({edit}{broken})")
    assert section(review, "Pages written") == [
        f"- {TODAY} **ai/x** (new) · [history]({history}{page})"]
    assert "spine/" not in review and "/main/" not in review

    before, head = wiki.files(), wiki.head()
    wiki.use(FakeChatClient([]), **use)
    summary = wiki.run()
    assert summary.finish["committed"] is False
    assert wiki.files() == before
    assert wiki.head() == head


def test_pages_of_a_wiki_on_gitlab_carry_gitlab_anchors(wiki):
    """The contents line links each heading by the forge's anchor rule: a forge whose slug is
    GitLab's keeps every hyphen, and validate_page checks the page by the same rule."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    ref = wiki.ref(doc)
    reply = json.loads(page_reply("ai/x", ref))
    reply["sections"] = [{"heading": "Fragen & Antworten", "text": f"Prosa [{ref}]."},
                         {"heading": "Version 3.5", "text": "Prosa."}]
    # The fake forge stands in for GitLab's: its anchor rule, set on this instance only.
    wiki.forge.slug = gitlab_slug
    wiki.use(FakeChatClient([json.dumps(reply)]), rules=PROMOTE)
    summary = wiki.run()
    assert summary.finish_error is None
    assert summary.finish["page_failures"] == []
    page = page_file(wiki.repo, "ai/x")
    text = wiki.text(page)
    assert "[Fragen & Antworten](#fragen--antworten) · [Version 3.5](#version-35)" in text
    assert "(#fragen-antworten)" not in text and "(#version-3-5)" not in text
    exists = lambda p: (wiki.repo / p).is_file()
    assert validate_page(text, HEADINGS, exists, page, slug=gitlab_slug) == []


def _failing_fetch(message):
    """A remote.fetch that fails with git's `message`."""
    def fetch(repo, token):
        raise WikiRepoError(f"git fetch failed: {message}")
    return fetch


def test_auth_failures_name_the_token_source(wiki, monkeypatch):
    messages = ["fatal: unable to access 'https://forge.invalid/o/wiki.git/': The requested URL "
                "returned error: 401",
                "fatal: unable to access 'https://forge.invalid/o/wiki.git/': The requested URL "
                "returned error: 403",
                "remote: Unauthorized\nfatal: Authentication failed for "
                "'https://forge.invalid/o/wiki.git/'",
                "fatal: could not read Username for 'https://forge.invalid': terminal prompts "
                "disabled"]
    for message in messages:
        monkeypatch.setattr(publish_module, "fetch", _failing_fetch(message))
        with pytest.raises(WikiRepoError) as exc:
            wiki.sink.pull()
        assert str(exc.value) == f"git fetch failed: {message} (check the token in {SOURCE})"
    wiki.use(token=None, token_source="")
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.pull()
    assert str(exc.value).endswith(" (no token configured: set token_env or token_file)")
    # Other failures, and 401/403 as digits of a path or a commit, get no hint.
    for message in ("fatal: '/tmp/pytest-403/origin.git' does not appear to be a git repository",
                    "fatal: bad object a401b2c"):
        monkeypatch.setattr(publish_module, "fetch", _failing_fetch(message))
        with pytest.raises(WikiRepoError) as exc:
            wiki.sink.pull()
        assert str(exc.value) == f"git fetch failed: {message}"
    monkeypatch.undo()

    # A refused push.
    wiki.use()
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.run()
    refused = "fatal: Authentication failed for 'https://forge.invalid/o/wiki.git/'"
    monkeypatch.setattr(publish_module, "push", lambda *args, **kw: Pushed(False, refused))
    (wiki.repo / "notes").mkdir()
    (wiki.repo / "notes" / "news.md").write_text("news\n", encoding="utf-8")
    git(wiki.repo, "add", "notes/news.md")
    git(wiki.repo, "commit", "-q", "-m", "news")
    wiki.forge.calls.clear()
    with pytest.raises(WikiRepoError) as exc:
        wiki.sink.publish(UPDATE, "body")
    assert str(exc.value) == f"git push to main failed: {refused} (check the token in {SOURCE})"
    assert wiki.forge.calls == []                     # the token, not the branch's protection


@pytest.mark.usefixtures("loopback")
def test_a_refused_token_names_its_source(wiki):
    """git's own message for a forge that answers 401 (git may not prompt for a login)."""
    forge = Server(unauthorized)
    url = f"http://127.0.0.1:{forge.port}/o/wiki.git"
    git(wiki.repo, "remote", "set-url", "origin", url)
    wiki.use(clone_url=url)
    try:
        with pytest.raises(WikiRepoError) as exc:
            wiki.sink.pull()
    finally:
        forge.close()
    message = str(exc.value)
    assert message.startswith("git fetch failed: ")
    assert message.endswith(f" (check the token in {SOURCE})")
    assert TOKEN not in message


def test_without_pages_pulls_and_publishes_only_chat_files(wiki):
    """With a forge: the maintaining instance pushed its page, review.md,
    mapping.toml and index; an instance that builds no pages pulls them, commits only
    its chat file and pushes it to main, and the maintained files on main stay as they were,
    without an LLM call. The pull request route (on a protected main) works the same."""
    maintained = {"ai/x-7f3a9c.md": "maintained page\n", "_meta/review.md": "review\n",
                  "_meta/mapping.toml": "# mapping\n", "README.md": "index\n"}
    wiki.web_commit(maintained, "the maintaining instance")
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, pages=False)
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    summary = wiki.run()
    assert summary.finish_error is None
    assert summary.finish == {"chats_new": 1, "chats_rewritten": 0,
                                      "chats_unchanged": 0, "committed": True, "foreign": [],
                                      "pushed": "main"}
    assert wiki.remote() == wiki.head()
    assert commits(wiki.repo)[0] == "spine: 1 new, 0 rewritten chats"
    assert committed_files(wiki.repo) == [wiki.path_of(doc)]
    for path, text in maintained.items():
        assert git(wiki.origin, "show", f"main:{path}").stdout == text

    wiki.protect()
    wiki.forge.rights = (True, False)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/y")
    wiki.use(llm, rules=PROMOTE, pages=False)
    details = wiki.run().finish
    assert _published(details) == {"pull_request": "https://forge.invalid/o/wiki/pulls/1",
                                   "fallback": True}
    assert committed_files(wiki.repo) == [wiki.path_of(lora)]
    assert llm.calls == []
