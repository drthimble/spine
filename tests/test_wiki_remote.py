"""The wiki repo and its remote: fetch, merge and push against a local bare repo as `origin`, and
the token, which reaches git only as an entry of its environment."""
import base64
import http.server
import os
import shutil
import subprocess
import threading

import pytest

from spine.wiki.remote import (Pushed, auth_env, commit_pending, differs, fetch, has_origin,
                               head_commit, merge_remote, push, remote_commit)
from spine.wiki.repo import WikiRepoError, _run
from tests.wiki_helpers import commits, committed_files, git, init_repo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

TOKEN = "s3cret-T0ken"
BASIC = base64.b64encode(f"spine:{TOKEN}".encode()).decode("ascii")


def _origin(tmp_path):
    """An empty bare repo whose default branch is main."""
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(bare))
    return bare


def _clone(tmp_path, name, origin):
    """A work tree on an unborn main with `origin` as its remote 'origin'. Not `git clone`: the
    tests bring the remote's state in with the functions under test."""
    repo = init_repo(tmp_path / name)
    git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    git(repo, "remote", "add", "origin", str(origin))
    return repo


def _commit(repo, message, files):
    """Write `files` (path -> text) and commit them; the new commit's id."""
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return _head(repo)


def _head(repo, rev="HEAD"):
    return git(repo, "rev-parse", rev).stdout.strip()


def _status(repo):
    return git(repo, "status", "--porcelain").stdout


def _merging(repo):
    return git(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode == 0


def _base(tmp_path, files):
    """origin with one commit of `files` on main, the forge's clone `a` and spine's clone `b`,
    both at that commit."""
    origin = _origin(tmp_path)
    a = _clone(tmp_path, "a", origin)
    b = _clone(tmp_path, "b", origin)
    _commit(a, "base", files)
    assert push(a, "main", None).ok
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    return origin, a, b


class _Server:
    """A loopback HTTP server for git to talk to. `answer(handler)` writes the reply; `seen`
    keeps each request as (method, path, Authorization header)."""

    def __init__(self, answer):
        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_request(self):
                seen.append((self.command, self.path, self.headers.get("Authorization")))
                answer(self)

            do_GET = do_POST = handle_request

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _unauthorized(handler):
    handler.send_response(401)
    handler.send_header("WWW-Authenticate", 'Basic realm="wiki"')
    handler.send_header("Content-Length", "0")
    handler.end_headers()


@pytest.fixture
def loopback(monkeypatch):
    """git talks to 127.0.0.1 and localhost directly, without the user's system and global
    configuration (and so without his keychain)."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)


@pytest.fixture
def askpass(tmp_path, monkeypatch):
    """A prompt program where git and ssh look for one (as IDE terminals set it); it answers
    "wrong" and notes each call in the returned log."""
    log = tmp_path / "askpass.log"
    script = tmp_path / "askpass.sh"
    script.write_text(f'#!/bin/sh\necho "$1" >> "{log}"\necho wrong\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("GIT_ASKPASS", str(script))
    monkeypatch.setenv("SSH_ASKPASS", str(script))
    return script, log


def _squash_into_main(a, branch):
    """What the forge does with a squash-merged pull request: the changes of `branch` as one
    commit on main, pushed."""
    fetch(a, None)
    assert merge_remote(a, "main") in ("up to date", "merged")
    git(a, "merge", "-q", "--squash", f"origin/{branch}")
    git(a, "commit", "-q", "-m", "squash")
    assert push(a, "main", None).ok


def test_auth_env_carries_the_token_only_as_a_header(tmp_path):
    env = auth_env(TOKEN)
    assert not any(TOKEN in value or f"spine:{TOKEN}" in value for value in env.values())
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    prefix = "Authorization: Basic "
    assert env["GIT_CONFIG_VALUE_0"].startswith(prefix)
    assert base64.b64decode(env["GIT_CONFIG_VALUE_0"][len(prefix):]) == f"spine:{TOKEN}".encode()
    # git reads the entries as configuration of the command it runs.
    repo = init_repo(tmp_path / "wiki")
    done = _run(repo, "config", "--get", "http.extraHeader", extra_env=env)
    assert done.stdout.strip() == f"Authorization: Basic {BASIC}"
    # Without a token there is no header.
    assert "http.extraHeader" not in auth_env(None).values()
    assert _run(repo, "config", "--get", "http.extraHeader",
                extra_env=auth_env(None)).returncode == 1


def test_auth_env_disables_credential_helpers_and_prompts(tmp_path, monkeypatch, askpass):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    repo = init_repo(tmp_path / "wiki")
    for env in (auth_env(None), auth_env(TOKEN)):
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ASKPASS"] == ""            # empty: no askpass, not even SSH_ASKPASS
        assert env["GIT_SSH_COMMAND"] == "ssh -o BatchMode=yes"
        assert env["GIT_TRACE_REDACT"] == "1"      # a trace never shows the header
        assert (env["LC_ALL"], env["LANGUAGE"]) == ("C", "C")   # spine matches git's English
        assert _run(repo, "config", "--get", "http.followRedirects",
                    extra_env=env).stdout.strip() == "false"
    env = auth_env(TOKEN)
    assert (env["GIT_CONFIG_KEY_1"], env["GIT_CONFIG_VALUE_1"]) == ("credential.helper", "")
    # Without a token the user's helper stays: it may hold his login to the forge.
    assert "credential.helper" not in auth_env(None).values()
    # A command the user set stays his.
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -i /keys/wiki")
    assert "GIT_SSH_COMMAND" not in auth_env(TOKEN)
    # What git does with it: a configured helper (like the keychain, here one with a stale
    # password) is not asked, and git fails instead of prompting. The user's configuration is
    # left out, so the test never asks his keychain.
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    script, log = askpass
    git(repo, "config", "core.askPass", str(script))
    git(repo, "config", "credential.helper",
        "!f() { echo username=someone; echo password=stale; }; f")

    def fill(extra):
        return subprocess.run(["git", "-C", str(repo), "credential", "fill"],
                              input="protocol=https\nhost=forge.invalid\n\n",
                              capture_output=True, text=True, env={**os.environ, **extra})

    assert "password=stale" in fill({"GIT_TERMINAL_PROMPT": "0"}).stdout   # the helper works
    refused = fill(auth_env(TOKEN))
    assert refused.returncode != 0
    assert "password=stale" not in refused.stdout
    assert "terminal prompts disabled" in refused.stderr
    assert not log.exists()                        # the prompt program was never called


def test_token_reaches_the_server_as_a_header_and_nowhere_else(tmp_path, monkeypatch,
                                                                loopback, askpass):
    """Review Focus 3: without a token or with a wrong one the forge answers 401; git fails with
    its message, which holds neither the token nor the header, instead of prompting (a prompt
    program is set, as in an IDE terminal; a curl trace is on, its redaction off)."""
    monkeypatch.setenv("GIT_TRACE_CURL", "1")
    monkeypatch.setenv("GIT_TRACE_REDACT", "0")
    script, log = askpass
    calls = []
    real_run = subprocess.run

    def recording_run(args, **kwargs):
        calls.append(list(args))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    forge = _Server(_unauthorized)
    repo = init_repo(tmp_path / "wiki")
    git(repo, "config", "core.askPass", str(script))
    git(repo, "remote", "add", "origin", f"http://127.0.0.1:{forge.port}/wiki.git")
    _commit(repo, "first", {"README.md": "first\n"})
    try:
        with pytest.raises(WikiRepoError) as missing:
            fetch(repo, None)
        assert forge.seen and all(auth is None for _, _, auth in forge.seen)
        forge.seen.clear()
        with pytest.raises(WikiRepoError) as exc:
            fetch(repo, TOKEN)
        pushed = push(repo, "main", TOKEN)
    finally:
        forge.close()
    assert forge.seen and all(auth == f"Basic {BASIC}" for _, _, auth in forge.seen)
    assert all(TOKEN not in path for _, path, _ in forge.seen)
    assert "terminal prompts disabled" in str(missing.value)
    message = str(exc.value)
    assert message.startswith("git fetch failed: ")
    assert "terminal prompts disabled" in message
    assert "Authorization: Basic <redacted>" in message      # the trace is there, redacted
    assert not pushed.ok
    assert not log.exists()
    for text in (message, pushed.stderr, (repo / ".git" / "config").read_text(), repr(calls)):
        assert TOKEN not in text and BASIC not in text


def test_git_follows_no_redirect(tmp_path, loopback, askpass):
    """A redirect to another host: git would take that host for the remote and send it the
    header with its next request. git does not follow it, so that host sees nothing."""
    other = _Server(_unauthorized)

    def redirect(handler):
        handler.send_response(302)
        handler.send_header("Location", f"http://localhost:{other.port}{handler.path}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    forge = _Server(redirect)
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", f"http://127.0.0.1:{forge.port}/wiki.git")
    _commit(repo, "first", {"README.md": "first\n"})
    try:
        with pytest.raises(WikiRepoError) as exc:
            fetch(repo, TOKEN)
        pushed = push(repo, "main", TOKEN)
        fetch_without_token = _run(repo, "fetch", "origin", extra_env=auth_env(None))
    finally:
        forge.close()
        other.close()
    assert len(forge.seen) == 3
    assert other.seen == []
    assert not pushed.ok and fetch_without_token.returncode != 0
    for text in (str(exc.value), pushed.stderr):
        assert TOKEN not in text and BASIC not in text


def test_fetch_failure_is_a_wiki_repo_error_with_gits_message(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    assert not has_origin(repo)
    with pytest.raises(WikiRepoError) as exc:
        fetch(repo, TOKEN)
    assert str(exc.value).startswith("git fetch failed: ")
    assert "'origin' does not appear to be a git repository" in str(exc.value)
    git(repo, "remote", "add", "origin", str(tmp_path / "missing.git"))
    assert has_origin(repo)
    with pytest.raises(WikiRepoError) as exc:
        fetch(repo, TOKEN)
    assert "does not appear to be a git repository" in str(exc.value)
    assert TOKEN not in str(exc.value) and BASIC not in str(exc.value)


def test_fetch_and_merge_fast_forward(tmp_path):
    origin = _origin(tmp_path)
    a = _clone(tmp_path, "a", origin)
    b = _clone(tmp_path, "b", origin)
    first = _commit(a, "first", {"README.md": "hello\n"})
    assert push(a, "main", None).ok
    # b is unborn, like a fresh `git init` with the forge as origin.
    assert head_commit(b) is None
    fetch(b, None)
    assert remote_commit(b, "main") == first
    assert merge_remote(b, "main") == "merged"
    assert (b / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert head_commit(b) == first
    assert merge_remote(b, "main") == "up to date"
    second = _commit(a, "second", {"chats/2026/c-1.md": "chat\n"})
    assert push(a, "main", TOKEN).ok
    fetch(b, TOKEN)
    assert merge_remote(b, "main") == "merged"
    assert head_commit(b) == second                # a fast-forward: no merge commit
    assert commits(b) == ["second", "first"]
    assert _status(b) == ""


def test_merge_fast_forwards_whatever_the_merge_config_says(tmp_path):
    origin = _origin(tmp_path)
    a = _clone(tmp_path, "a", origin)
    b = _clone(tmp_path, "b", origin)
    git(b, "config", "merge.ff", "false")
    first = _commit(a, "first", {"README.md": "first\n"})
    assert push(a, "main", None).ok
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"     # into the unborn branch
    assert head_commit(b) == first
    second = _commit(a, "second", {"chats/2026/c-1.md": "chat\n"})
    assert push(a, "main", None).ok
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert head_commit(b) == second                # no merge commit of its own
    git(b, "config", "merge.ff", "only")
    remote = _commit(a, "remote", {"chats/2026/a.md": "a\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {"chats/2026/b.md": "b\n"})
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"     # a real merge all the same
    assert git(b, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:] == [local, remote]


def test_every_git_call_runs_without_prompts_in_the_c_locale(tmp_path, monkeypatch):
    """The local commands too (a partial clone fetches missing objects on its own)."""
    origin, a, b = _base(tmp_path, {"README.md": "line\n"})
    _commit(a, "remote", {"README.md": "remote\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"README.md": "local\n"})
    (b / "chats/2026").mkdir(parents=True)
    (b / "chats/2026/c-1.md").write_text("chat\n", encoding="utf-8")
    calls = []
    real_run = subprocess.run

    def recording_run(args, **kwargs):
        calls.append((list(args), kwargs["env"]))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    assert has_origin(b)
    assert commit_pending(b, "spine: changes from an unfinished run")
    fetch(b, TOKEN)
    assert head_commit(b) and remote_commit(b, "main") and differs(b, "main")
    assert not push(b, "main", TOKEN).ok
    with pytest.raises(WikiRepoError):
        merge_remote(b, "main")                    # a conflict, aborted
    monkeypatch.undo()
    assert ["merge", "--abort"] in [args[3:] for args, _ in calls]
    assert any(args[3] == "commit" for args, _ in calls)
    for args, env in calls:
        assert (env["GIT_TERMINAL_PROMPT"], env["GIT_ASKPASS"], env["GIT_TRACE_REDACT"],
                env["LC_ALL"], env["LANGUAGE"]) == ("0", "", "1", "C", "C"), args


def test_merge_without_remote_branch(tmp_path):
    repo = _clone(tmp_path, "wiki", _origin(tmp_path))
    fetch(repo, None)                              # an empty remote fetches fine
    assert remote_commit(repo, "main") is None
    assert merge_remote(repo, "main") == "no remote branch"
    _commit(repo, "local", {"README.md": "local\n"})
    assert merge_remote(repo, "main") == "no remote branch"
    assert remote_commit(repo, "other") is None


def test_merge_with_both_sides_changed_merges(tmp_path):
    origin, a, b = _base(tmp_path, {"README.md": "base\n"})
    _commit(a, "remote", {"chats/2026/a.md": "a\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {"chats/2026/b.md": "b\n"})
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert (b / "chats/2026/a.md").exists() and (b / "chats/2026/b.md").exists()
    parents = git(b, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:]
    assert parents == [local, _head(a)]            # a merge commit of both sides
    assert _status(b) == ""
    assert push(b, "main", None).ok
    assert _head(origin, "main") == _head(b)


def test_squashed_changes_merge_without_conflict(tmp_path):
    """Review Focus 2: spine's commits went out as a pull request that the forge squash-merged
    (after another edit on main); the same changes on both sides merge without a conflict."""
    origin, a, b = _base(tmp_path, {"README.md": "base\n", "pages/topic.md": "old\n"})
    _commit(b, "chat", {"chats/2026/c-1.md": "chat\n"})
    _commit(b, "page", {"pages/topic.md": "new\n"})
    assert push(b, "spine/wiki", None, force=True).ok
    _commit(a, "edit in the forge", {"README.md": "edited\n"})
    assert push(a, "main", None).ok
    _squash_into_main(a, "spine/wiki")
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert (b / "pages/topic.md").read_text(encoding="utf-8") == "new\n"
    assert (b / "README.md").read_text(encoding="utf-8") == "edited\n"
    assert _status(b) == ""
    assert not _merging(b)


def test_conflict_aborts_and_leaves_a_clean_tree(tmp_path):
    """Review Focus 4: the same lines changed here and in the forge."""
    origin, a, b = _base(tmp_path, {"README.md": "line\n", "SCHEMA.md": "schema\n",
                                    "chats/2026/c-1.md": "chat\n"})
    _commit(a, "remote", {"README.md": "remote\n", "SCHEMA.md": "remote\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {"README.md": "local\n", "SCHEMA.md": "local\n",
                                 "chats/2026/c-1.md": "chat, local\n"})
    fetch(b, None)
    conflict = (f"merging origin/main failed (conflict in README.md, SCHEMA.md); "
                f"resolve it in {b} by hand")
    with pytest.raises(WikiRepoError) as exc:
        merge_remote(b, "main")
    assert str(exc.value) == conflict
    assert _status(b) == ""
    assert not _merging(b)
    assert head_commit(b) == local
    assert (b / "README.md").read_text(encoding="utf-8") == "local\n"
    # A merge left unfinished (here: started by hand) is the same error, and stays as it is.
    git(b, "merge", "--no-edit", "origin/main", check=False)
    assert _merging(b)
    with pytest.raises(WikiRepoError) as exc:
        merge_remote(b, "main")
    assert str(exc.value) == conflict
    assert _merging(b)


def test_commit_pending_refuses_an_unfinished_merge(tmp_path):
    """Staging the WIKI_PATHS would mark the conflicts resolved, with their markers in the files."""
    origin, a, b = _base(tmp_path, {"README.md": "line\n"})
    _commit(a, "remote", {"README.md": "remote\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"README.md": "local\n"})
    fetch(b, None)
    git(b, "merge", "--no-edit", "origin/main", check=False)
    (b / "chats/2026").mkdir(parents=True)
    (b / "chats/2026/c-1.md").write_text("chat\n", encoding="utf-8")
    with pytest.raises(WikiRepoError) as exc:
        commit_pending(b, "spine: changes from an unfinished run")
    assert str(exc.value) == (f"wiki repo {b} has an unfinished merge (conflict in README.md); "
                              f"resolve it by hand")
    assert git(b, "diff", "--name-only", "--diff-filter=U").stdout.split() == ["README.md"]
    assert _merging(b)


def test_merge_failure_without_conflict_is_gits_message(tmp_path):
    origin, a, b = _base(tmp_path, {"README.md": "base\n"})
    other = _clone(tmp_path, "other", origin)
    local = _commit(other, "unrelated", {"README.md": "other\n"})
    fetch(other, None)
    with pytest.raises(WikiRepoError) as exc:
        merge_remote(other, "main")
    assert str(exc.value) == "git merge failed: fatal: refusing to merge unrelated histories"
    assert head_commit(other) == local
    assert _status(other) == ""


def test_push_reports_a_rejected_push(tmp_path):
    origin, a, b = _base(tmp_path, {"README.md": "base\n"})
    remote = _commit(a, "remote", {"chats/2026/a.md": "a\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"chats/2026/b.md": "b\n"})
    pushed = push(b, "main", TOKEN)
    assert isinstance(pushed, Pushed)
    assert not pushed.ok
    assert "[rejected]" in pushed.stderr and "HEAD -> main" in pushed.stderr
    assert TOKEN not in pushed.stderr and BASIC not in pushed.stderr
    assert _head(origin, "main") == remote
    # A branch only spine writes to takes a rewritten history with force.
    assert push(b, "spine/wiki", None).ok
    git(b, "commit", "-q", "--amend", "-m", "rewritten")
    assert not push(b, "spine/wiki", None).ok
    assert push(b, "spine/wiki", None, force=True).ok
    assert _head(origin, "spine/wiki") == _head(b)
    assert remote_commit(b, "spine/wiki") == _head(b)   # the push moved origin/spine/wiki too


def test_differs_compares_trees_not_commits(tmp_path):
    origin = _origin(tmp_path)
    a = _clone(tmp_path, "a", origin)
    b = _clone(tmp_path, "b", origin)
    assert differs(b, "main") is False             # no commit: nothing to publish
    _commit(b, "first", {"README.md": "first\n"})
    assert differs(b, "main") is True              # no remote branch
    assert push(b, "main", None).ok
    assert differs(b, "main") is False
    _commit(b, "chat", {"chats/2026/c-1.md": "chat\n"})
    assert differs(b, "main") is True
    # The chat goes out as a pull request, squash-merged in the forge; after the merge, HEAD is
    # a merge commit ahead of origin/main but has the same tree.
    assert push(b, "spine/wiki", None, force=True).ok
    _squash_into_main(a, "spine/wiki")
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert head_commit(b) != remote_commit(b, "main")
    assert differs(b, "main") is False


def test_commit_pending_commits_only_wiki_paths(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    for path in ("chats/2026/c-1.md", "topics.toml", "notes/mine.md"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("x\n", encoding="utf-8")
    git(repo, "add", "topics.toml")
    assert commit_pending(repo, "spine: changes from an unfinished run") is True
    assert commits(repo) == ["spine: changes from an unfinished run"]
    assert committed_files(repo) == ["chats/2026/c-1.md"]
    assert git(repo, "diff", "--cached", "--name-only").stdout.split() == ["topics.toml"]
    assert commit_pending(repo, "again") is False
