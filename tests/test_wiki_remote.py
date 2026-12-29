"""The wiki repo and its remote: fetch, merge and push against a local bare repo as `origin`, and
the token, which reaches git only as an entry of its environment."""
import base64
import os
import socket
import subprocess
import threading

import pytest

from spine.wiki import git as spine_git
from spine.wiki.git import WikiRepoError, auth_env
from spine.wiki.remote import (Pushed, auth_refused, behind, check_origin, commit_pending,
                               commits_ahead, differs, fetch, has_origin, head_commit,
                               merge_remote, push, remote_commit, uncommitted)
from tests.helpers import needs_git
from tests.wiki_helpers import Server, commits, committed_files, git, init_repo, unauthorized

pytestmark = needs_git

TOKEN = "s3cret-T0ken"
# The head of a chat file spine wrote: commit_pending commits only spine's chat files.
CHAT = '---\nauthor: "spine:Ada"\n---\n\n'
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


class _Stalling:
    """A loopback port that accepts every connection and never answers: a stalled forge.
    `held` keeps the accepted connections; close() closes them, which ends a git still
    waiting."""

    def __init__(self):
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self.held = []
        self.stopped = False
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self.stopped:
            try:
                self.held.append(self.listener.accept()[0])
            except OSError:
                pass                                   # the timeout: look at `stopped` again

    def close(self):
        self.stopped = True
        for connection in self.held:
            connection.close()
        self.listener.close()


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
    """Someone squash-merges origin's `branch` into main on the forge: the changes of `branch`
    as one commit on main, pushed."""
    fetch(a, None)
    assert merge_remote(a, "main") in ("up to date", "merged")
    git(a, "merge", "-q", "--squash", f"origin/{branch}")
    git(a, "commit", "-q", "-m", "squash")
    assert push(a, "main", None).ok


def test_auth_env_carries_the_token_only_as_a_header(tmp_path):
    env = auth_env(TOKEN)
    assert not any(TOKEN in value or f"spine:{TOKEN}" in value for value in env.values())
    assert env["GIT_CONFIG_COUNT"] == "7"
    # An empty value first: any extra header configured before is dropped.
    assert (env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == ("http.extraHeader", "")
    assert env["GIT_CONFIG_KEY_1"] == "http.extraHeader"
    prefix = "Authorization: Basic "
    assert env["GIT_CONFIG_VALUE_1"].startswith(prefix)
    assert base64.b64decode(env["GIT_CONFIG_VALUE_1"][len(prefix):]) == f"spine:{TOKEN}".encode()
    # git reads the entries as configuration of the command it runs.
    repo = init_repo(tmp_path / "wiki")
    done = spine_git.run(repo, "config", "--get", "http.extraHeader", token=TOKEN)
    assert done.stdout.strip() == f"Authorization: Basic {BASIC}"
    # Without a token there is no header.
    assert "http.extraHeader" not in auth_env(None).values()
    assert spine_git.run(repo, "config", "--get", "http.extraHeader").returncode == 1


def test_auth_env_disables_credential_helpers_and_prompts(tmp_path, monkeypatch, askpass):
    repo = init_repo(tmp_path / "wiki")
    for token in (None, TOKEN):
        env = auth_env(token)
        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ASKPASS"] == ""            # empty: no askpass, not even SSH_ASKPASS
        # A wiki is cloned over http(s) only (web_url + ".git"): spine sets nothing for ssh.
        assert "GIT_SSH_COMMAND" not in env
        assert env["GIT_TRACE_REDACT"] == "1"      # a trace never shows the header
        assert (env["LC_ALL"], env["LANGUAGE"]) == ("C", "C")   # spine matches git's English
        for key, value in (("http.followRedirects", "false"), ("http.lowSpeedLimit", "1000"),
                           ("http.lowSpeedTime", "60"), ("core.longpaths", "true")):
            assert spine_git.run(repo, "config", "--get", key,
                                 token=token).stdout.strip() == value
    env = auth_env(TOKEN)
    assert (env["GIT_CONFIG_KEY_2"], env["GIT_CONFIG_VALUE_2"]) == ("credential.helper", "")
    # Without a token the user's helper stays: it may hold his login to the forge.
    assert "credential.helper" not in auth_env(None).values()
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
                              capture_output=True, check=False, text=True,
                              env={**os.environ, **extra})

    assert "password=stale" in fill({"GIT_TERMINAL_PROMPT": "0"}).stdout   # the helper works
    refused = fill(auth_env(TOKEN))
    assert refused.returncode != 0
    assert "password=stale" not in refused.stdout
    assert "terminal prompts disabled" in refused.stderr
    assert not log.exists()                        # the prompt program was never called


def test_auth_env_keeps_the_inherited_config_entries_and_appends_its_own(tmp_path, monkeypatch):
    """GIT_CONFIG_* entries of the user's environment (here safe.directory and user.name) stay in
    force; spine's entries come after them, so its single-valued keys win and its empty
    credential.helper still resets the helper list."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "safe.directory")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "/srv/wikis/*")
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", "Inherited Name")
    env = auth_env(TOKEN)
    assert env["GIT_CONFIG_COUNT"] == "9"
    assert [env[f"GIT_CONFIG_KEY_{index}"] for index in range(9)] == [
        "safe.directory", "user.name",
        "http.extraHeader", "http.extraHeader", "credential.helper", "http.followRedirects",
        "http.lowSpeedLimit", "http.lowSpeedTime", "core.longpaths"]
    repo = init_repo(tmp_path / "wiki")
    for key, value in (("safe.directory", "/srv/wikis/*"), ("user.name", "Inherited Name"),
                       ("http.followRedirects", "false"),
                       ("http.extraHeader", f"Authorization: Basic {BASIC}")):
        assert spine_git.run(repo, "config", "--get", key,
                             token=TOKEN).stdout.strip() == value
    # The hardening is last: an inherited redirect setting does not win over it.
    monkeypatch.setenv("GIT_CONFIG_KEY_1", "http.followRedirects")
    monkeypatch.setenv("GIT_CONFIG_VALUE_1", "true")
    assert spine_git.run(repo, "config", "--get", "http.followRedirects",
                         token=TOKEN).stdout.strip() == "false"


def test_an_inherited_extra_header_is_not_sent_with_the_token(tmp_path, monkeypatch, loopback):
    """An Authorization header from a GIT_CONFIG_* entry of the environment never goes out next
    to (or instead of) the token's; without a token it stays the user's."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.extraHeader")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Authorization: Bearer other")
    forge = Server(unauthorized)
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", f"http://127.0.0.1:{forge.port}/wiki.git")
    try:
        with pytest.raises(WikiRepoError):
            fetch(repo, TOKEN)
        with_token = list(forge.seen)
        forge.seen.clear()
        with pytest.raises(WikiRepoError):
            fetch(repo, None)
    finally:
        forge.close()
    assert with_token and all(auth == f"Basic {BASIC}" for _, _, auth in with_token)
    assert forge.seen and all(auth == "Bearer other" for _, _, auth in forge.seen)


def _inherit(monkeypatch, entries):
    """`entries` ((key, value), ...) as the GIT_CONFIG_* entries of the environment."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(entries)))
    for index, (key, value) in enumerate(entries):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{index}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{index}", value)


def test_with_a_token_inherited_http_credential_and_url_entries_are_left_out(tmp_path,
                                                                             monkeypatch,
                                                                             loopback):
    """git takes a URL-scoped key over spine's plain one, wherever it comes from: with a token the
    inherited entries of http., credential. and url. (any case) are left out, the others stay.
    Without a token they all stay."""
    url = "http://127.0.0.1:9/"
    _inherit(monkeypatch, [("safe.directory", "/srv/wikis/*"),
                           (f"http.{url}.followRedirects", "true"),
                           (f"Credential.{url}.helper", "store"),
                           (f"url.{url}.insteadOf", "http://elsewhere.invalid/"),
                           ("user.name", "Inherited Name")])
    repo = init_repo(tmp_path / "wiki")

    def get(*args, token):
        return spine_git.run(repo, "config", *args, token=token).stdout.strip()

    assert get("--get-urlmatch", "http.followRedirects", f"{url}wiki.git", token=TOKEN) == "false"
    assert get("--get-all", "credential.helper", token=TOKEN) == ""
    assert get("--get-regexp", r"^url\.", token=TOKEN) == ""
    assert get("--get", "safe.directory", token=TOKEN) == "/srv/wikis/*"
    assert get("--get", "user.name", token=TOKEN) == "Inherited Name"
    assert get("--get-urlmatch", "http.followRedirects", f"{url}wiki.git", token=None) == "true"
    assert get("--get-urlmatch", "credential.helper", f"{url}wiki.git", token=None) == "store"
    assert get("--get-regexp", r"^url\.", token=None) == (
        f"url.{url}.insteadof http://elsewhere.invalid/")


def test_with_a_token_inherited_includes_are_left_out(tmp_path, monkeypatch, loopback):
    """An inherited include.path / includeIf.<cond>.path pulls in a whole file, which could carry
    URL-scoped http, credential or url keys: with a token both are left out, without one they stay."""
    url = "http://127.0.0.1:9/"
    extra = tmp_path / "extra.cfg"
    extra.write_text(f'[http "{url}"]\n\tfollowRedirects = true\n', encoding="utf-8")
    _inherit(monkeypatch, [("include.path", str(extra)),
                           (f"includeIf.gitdir:{tmp_path}/.path", str(extra))])
    repo = init_repo(tmp_path / "wiki")

    def get(*args, token):
        return spine_git.run(repo, "config", *args, token=token).stdout.strip()

    assert get("--get-urlmatch", "http.followRedirects", f"{url}wiki.git", token=TOKEN) == "false"
    assert get("--get-regexp", r"^include", token=TOKEN) == ""
    assert get("--get-urlmatch", "http.followRedirects", f"{url}wiki.git", token=None) == "true"


def test_with_a_token_git_config_parameters_are_left_out(tmp_path, monkeypatch, loopback):
    """GIT_CONFIG_PARAMETERS (what `git -c` hands down, to an alias or a hook) is read after the
    GIT_CONFIG_* entries: with a token it is left out, without one it stays."""
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS",
                       "'http.followredirects'='true' 'credential.helper'='store'")
    repo = init_repo(tmp_path / "wiki")

    def get_all(key, token):
        return spine_git.run(repo, "config", "--get-all", key, token=token).stdout.split("\n")

    assert get_all("http.followRedirects", TOKEN) == ["false", ""]
    assert get_all("credential.helper", TOKEN) == ["", ""]
    assert get_all("http.followRedirects", None) == ["false", "true", ""]


def test_an_inherited_url_scoped_extra_header_is_not_sent_with_the_token(tmp_path, monkeypatch,
                                                                         loopback):
    forge = Server(unauthorized)
    url = f"http://127.0.0.1:{forge.port}/"
    _inherit(monkeypatch, [(f"http.{url}.extraHeader", "Authorization: Bearer other")])
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", f"{url}wiki.git")
    try:
        with pytest.raises(WikiRepoError):
            fetch(repo, TOKEN)
        with_token = list(forge.seen)
        forge.seen.clear()
        with pytest.raises(WikiRepoError):
            fetch(repo, None)
    finally:
        forge.close()
    assert with_token and all(auth == f"Basic {BASIC}" for _, _, auth in with_token)
    assert forge.seen and all(auth == "Bearer other" for _, _, auth in forge.seen)


@pytest.mark.parametrize("missing", ["GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1"])
def test_auth_env_refuses_an_inherited_entry_that_is_missing(monkeypatch, missing):
    _inherit(monkeypatch, [("user.name", "A"), ("user.email", "a@b")])
    monkeypatch.delenv(missing)
    with pytest.raises(WikiRepoError) as exc:
        auth_env(None)
    assert str(exc.value) == (f"{missing} is missing in the environment (GIT_CONFIG_COUNT is 2)")


def test_auth_env_refuses_a_bogus_inherited_config_count(monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "two")
    with pytest.raises(WikiRepoError, match="GIT_CONFIG_COUNT"):
        auth_env(None)


def test_token_reaches_the_server_as_a_header_and_nowhere_else(tmp_path, monkeypatch,
                                                                loopback, askpass):
    """Without a token or with a wrong one the forge answers 401; git fails with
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
    forge = Server(unauthorized)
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
    other = Server(unauthorized)

    def redirect(handler):
        handler.send_response(302)
        handler.send_header("Location", f"http://localhost:{other.port}{handler.path}")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    forge = Server(redirect)
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", f"http://127.0.0.1:{forge.port}/wiki.git")
    _commit(repo, "first", {"README.md": "first\n"})
    try:
        with pytest.raises(WikiRepoError) as exc:
            fetch(repo, TOKEN)
        pushed = push(repo, "main", TOKEN)
        fetch_without_token = spine_git.run(repo, "fetch", "origin")
    finally:
        forge.close()
        other.close()
    assert len(forge.seen) == 3
    assert other.seen == []
    assert not pushed.ok and fetch_without_token.returncode != 0
    for text in (str(exc.value), pushed.stderr):
        assert TOKEN not in text and BASIC not in text


def test_a_stalled_forge_fails_the_fetch_instead_of_hanging(tmp_path, monkeypatch, loopback):
    """A forge that accepts the connection and never answers: git gives up once less than
    http.lowSpeedLimit bytes a second came for LOW_SPEED_TIME seconds (lowered here), a
    WikiRepoError instead of a run that hangs."""
    monkeypatch.setattr(spine_git, "LOW_SPEED_TIME", 2)
    forge = _Stalling()
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", f"http://127.0.0.1:{forge.port}/o/wiki.git")
    outcome = {}

    def run():
        try:
            fetch(repo, TOKEN)
        except WikiRepoError as exc:
            outcome["error"] = str(exc)

    thread = threading.Thread(target=run, daemon=True)
    try:
        thread.start()
        thread.join(30)
        hung = thread.is_alive()
    finally:
        forge.close()                                  # ends a git that still waits
        thread.join(10)
    assert not hung, "git fetch still waits for the stalled forge"
    assert forge.held                                  # git did connect
    assert outcome["error"].startswith("git fetch failed: ")
    assert "Operation too slow" in outcome["error"]
    assert TOKEN not in outcome["error"] and BASIC not in outcome["error"]


def test_check_origin_takes_the_clone_url_exactly(tmp_path):
    """origin must be exactly the clone URL (web_url + ".git"), as git fetches from it: no other
    form of it, another case, another host, ssh for https, a slash at the end. Only git's
    configuration is read: nothing goes over the network; the message names the clone URL, never
    origin's (it may hold a password)."""
    url = "https://git.example/Karl/wiki.git"
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", url)
    check_origin(repo, url)
    refused = (f"wiki repo {repo}: origin is not {url}, the clone URL of its wiki connection; "
               f"clone it (spine wiki init)")
    for other in ("https://git.example/Karl/wiki", "https://git.example/karl/wiki.git",
                  "https://git.example/Karl/wiki.git/", "git@git.example:Karl/wiki.git",
                  "https://spine:pa55word@git.example/Karl/wiki.git",
                  "https://forgejo.lan/Karl/wiki.git"):
        git(repo, "remote", "set-url", "origin", other)
        with pytest.raises(WikiRepoError) as exc:
            check_origin(repo, url)
        assert str(exc.value) == refused, other
        assert "pa55word" not in str(exc.value)
    # Where git pushes counts too: the branch would go to another repository.
    git(repo, "remote", "set-url", "origin", url)
    git(repo, "config", "remote.origin.pushurl", "https://spine:pa55word@git.example/fork/wiki")
    with pytest.raises(WikiRepoError) as exc:
        check_origin(repo, url)
    assert str(exc.value) == refused and "pa55word" not in str(exc.value)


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
    origin, a, b = _base(tmp_path, {"_meta/topics.toml": "line\n"})
    _commit(a, "remote", {"_meta/topics.toml": "remote\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"_meta/topics.toml": "local\n"})
    (b / "chats/2026").mkdir(parents=True)
    (b / "chats/2026/c-1.md").write_text(f"{CHAT}chat\n", encoding="utf-8")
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


def test_uncommitted_names_changed_tracked_files_only(tmp_path):
    repo = _clone(tmp_path, "wiki", _origin(tmp_path))
    _commit(repo, "first", {"a.md": "a\n", "b.md": "b\n", "c.md": "c\n"})
    assert uncommitted(repo) == []
    (repo / "a.md").write_text("changed\n", encoding="utf-8")
    git(repo, "mv", "b.md", "renamed.md")
    (repo / "new.md").write_text("untracked\n", encoding="utf-8")
    assert sorted(uncommitted(repo)) == ["a.md", "renamed.md"]


def test_commits_ahead(tmp_path):
    origin = _origin(tmp_path)
    repo = _clone(tmp_path, "wiki", origin)
    assert commits_ahead(repo, "main") == 0                  # unborn
    _commit(repo, "one", {"a.md": "a\n"})
    _commit(repo, "two", {"b.md": "b\n"})
    assert commits_ahead(repo, "main") == 2                  # no remote branch: all of HEAD's
    assert push(repo, "main", None).ok
    fetch(repo, None)
    assert commits_ahead(repo, "main") == 0
    _commit(repo, "three", {"c.md": "c\n"})
    assert commits_ahead(repo, "main") == 1


def test_fast_forward_never_merges_or_commits(tmp_path):
    """Publisher.fast_forward (the facts wiki's pull): fetch and fast-forward only; uncommitted
    changes of tracked files and commits origin lacks are refused, left as they are."""
    from spine.wiki.publish import Publisher
    from tests.wiki_helpers import FakeForge
    origin = _origin(tmp_path)
    a = _clone(tmp_path, "a", origin)
    b = _clone(tmp_path, "b", origin)

    def pull():
        return Publisher(b, FakeForge(), clone_url=str(origin)).fast_forward()
    assert pull() == "no remote branch"
    first = _commit(a, "first", {"README.md": "hello\n"})
    assert push(a, "main", None).ok
    assert pull() == "fast-forwarded" and head_commit(b) == first          # from unborn
    assert pull() == "up to date"
    second = _commit(a, "second", {"page.md": "page\n"})
    assert push(a, "main", None).ok
    (b / "README.md").write_text("by hand\n", encoding="utf-8")
    with pytest.raises(WikiRepoError, match=r"uncommitted changes \(README.md\)"):
        pull()
    assert head_commit(b) == first and _status(b) == " M README.md\n"
    git(b, "checkout", "-q", "README.md")
    _commit(b, "local", {"mine.md": "mine\n"})
    local = head_commit(b)
    with pytest.raises(WikiRepoError, match=r"1 commit\(s\) that origin/main lacks"):
        pull()
    assert head_commit(b) == local and remote_commit(b, "main") == second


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
    """spine's commits reached main as one squashed commit (a copy on another branch, merged by
    hand after another edit on main); the same changes on both sides merge without a
    conflict."""
    origin, a, b = _base(tmp_path, {"README.md": "base\n", "pages/topic.md": "old\n"})
    _commit(b, "chat", {"chats/2026/c-1.md": "chat\n"})
    _commit(b, "page", {"pages/topic.md": "new\n"})
    assert push(b, "copy", None).ok
    _commit(a, "edit in the forge", {"README.md": "edited\n"})
    assert push(a, "main", None).ok
    _squash_into_main(a, "copy")
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert (b / "pages/topic.md").read_text(encoding="utf-8") == "new\n"
    assert (b / "README.md").read_text(encoding="utf-8") == "edited\n"
    assert _status(b) == ""
    assert not _merging(b)


def test_conflict_aborts_and_leaves_a_clean_tree(tmp_path):
    """The same lines changed here and in the forge, a chat file among them
    (spine's generated files alone would be resolved, see below)."""
    origin, a, b = _base(tmp_path, {"README.md": "line\n", "SCHEMA.md": "schema\n",
                                    "chats/2026/c-1.md": "chat\n"})
    _commit(a, "remote", {"README.md": "remote\n", "SCHEMA.md": "remote\n",
                          "chats/2026/c-1.md": "chat, remote\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {"README.md": "local\n", "SCHEMA.md": "local\n",
                                 "chats/2026/c-1.md": "chat, local\n"})
    fetch(b, None)
    conflict = (f"merging origin/main failed (conflict in README.md, SCHEMA.md, "
                f"chats/2026/c-1.md); resolve it in {b} by hand")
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


# Every file spine generates.
_GENERATED = ("README.md", "INDEX.md", "SCHEMA.md", "wiki-schema.toml", "_meta/mapping.toml",
              "_meta/review.md", "_meta/candidates.md", "chats/2026/README.md",
              "_meta/pages/ai/x.json")
# Spine's topic pages, in free folders, and where _meta/paths.toml keeps them.
X = "homelab/backup-mac-aaaaaa.md"
GONE, KEPT = "ai/gone-bbbbbb.md", "ai/kept-cccccc.md"
_PAGES = (X, GONE, KEPT)
PATHS = ('[paths]\n"ai/gone" = "ai/gone-bbbbbb.md"\n"ai/kept" = "ai/kept-cccccc.md"\n'
         '"homelab/backup-mac" = "homelab/backup-mac-aaaaaa.md"\n')


def _page(body: str, front: str = 'author: "spine"\ntopic_id: "t/x"\nsynthesized: true') -> str:
    """A page with the front matter `front`: by default one spine wrote; an own page has a
    person's `author`, or none."""
    return f"---\ntitle: A page\n{front}\n---\n\n{body}"


def _side(text: str, *paths: str) -> dict:
    """`paths` with the content `text`: a page spine wrote for a topic page, the bare text
    elsewhere."""
    return {path: _page(text) if path in _PAGES else text for path in paths}


def _remove(repo, message, *paths):
    """Delete `paths` and commit that; the new commit's id."""
    git(repo, "rm", "-q", "--", *paths)
    git(repo, "commit", "-q", "-m", message)
    return _head(repo)


def _facts_file(author: str, *values: tuple[str, str, str]) -> str:
    """A facts file of `author` with one fact per (key, value, chat_date)."""
    from spine.facts.shared import render_facts_file
    from spine.facts.store import Fact
    return render_facts_file(author, [
        Fact(f"perplexity:{key}{day}", day, "homelab", "port", key, value, "nas", "confirmed",
             "observed", ("homelab",), author, "Ports", None) for key, value, day in values])


def test_conflict_in_the_authors_facts_file_merges_both_sides(tmp_path):
    """Two instances of one author wrote the author's facts file at once: the file differs on
    both sides. The merge keeps what each added, per key the newest chat, with the forge's other
    changes; nothing is named in `facts_kept`."""
    facts = "_facts/otto.json"
    origin, a, b = _base(tmp_path, {facts: _facts_file("otto"), "README.md": "base\n"})
    remote = _commit(a, "remote", {
        facts: _facts_file("otto", ("a", "1", "2026-11-10"), ("b", "remote", "2026-11-20")),
        "chats/2026/c-2.md": "chat 2\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {
        facts: _facts_file("otto", ("b", "local", "2026-11-12"), ("c", "3", "2026-11-11"))})
    fetch(b, None)
    kept: list[str] = []
    assert merge_remote(b, "main", facts_kept=kept) == "merged"
    assert kept == []
    assert git(b, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:] == [local, remote]
    assert _status(b) == "" and not _merging(b)
    assert (b / facts).read_text(encoding="utf-8") == _facts_file(
        "otto", ("a", "1", "2026-11-10"), ("b", "remote", "2026-11-20"), ("c", "3", "2026-11-11"))
    assert (b / "chats/2026/c-2.md").exists()


def test_conflict_in_a_facts_file_that_cannot_be_merged_takes_spines_side(tmp_path):
    """A side that is no facts file of this author (a hand edit): the merge takes this side's
    file (the next run writes it anew anyway) and names it in `facts_kept`."""
    facts = "_facts/otto.json"
    origin, a, b = _base(tmp_path, {facts: _facts_file("otto"), "README.md": "base\n"})
    _commit(a, "remote", {facts: '{"facts": ["by hand"]}\n'})
    assert push(a, "main", None).ok
    mine = _facts_file("otto", ("b", "local", "2026-11-12"))
    _commit(b, "local", {facts: mine})
    fetch(b, None)
    kept: list[str] = []
    assert merge_remote(b, "main", facts_kept=kept) == "merged"
    assert kept == [facts]
    assert _status(b) == "" and not _merging(b)
    assert (b / facts).read_text(encoding="utf-8") == mine


def test_conflict_in_generated_files_only_takes_spines_side(tmp_path, monkeypatch):
    """A conflict in spine's generated files and topic pages alone (an older state of spine's
    commits reached main squashed, by hand) resolves itself: spine's side wins, also where one side
    deleted the file, and the merge is committed, with the forge's other changes. The next run
    rewrites the files anyway. A topic page counts by its head and _meta/paths.toml, wherever it
    lies."""
    origin, a, b = _base(tmp_path, {**_side("base\n", *_GENERATED, GONE, KEPT),
                                    "_meta/paths.toml": PATHS, "chats/2026/c-1.md": "chat\n"})
    _commit(a, "remote", {**_side("remote\n", *_GENERATED, GONE),
                          "notes/remote.md": "remote\n", "chats/2026/c-2.md": "chat 2\n"})
    remote = _remove(a, "remote removes", KEPT)
    assert push(a, "main", None).ok
    _commit(b, "local", _side("local\n", *_GENERATED, KEPT))
    local = _remove(b, "local removes", GONE)
    fetch(b, None)
    calls = []
    real_run = subprocess.run

    def recording_run(args, **kwargs):
        calls.append((list(args), kwargs["env"]))
        return real_run(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", recording_run)
    assert merge_remote(b, "main") == "merged"
    monkeypatch.undo()
    assert git(b, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:] == [local, remote]
    assert _status(b) == "" and not _merging(b)
    for path, text in _side("local\n", *_GENERATED, KEPT).items():
        assert (b / path).read_text(encoding="utf-8") == text, path
    assert not (b / GONE).exists()
    assert (b / "notes/remote.md").exists() and (b / "chats/2026/c-2.md").exists()
    assert (b / "chats/2026/c-1.md").read_text(encoding="utf-8") == "chat\n"
    message = git(b, "log", "-1", "--format=%B").stdout
    assert message.strip() == "Merge remote-tracking branch 'origin/main'"
    assert ["merge", "--abort"] not in [args[3:] for args, _ in calls]
    for args, env in calls:
        assert (env["GIT_TERMINAL_PROMPT"], env["LC_ALL"]) == ("0", "C"), args
    assert push(b, "main", None).ok


def test_conflict_with_a_users_file_is_never_resolved(tmp_path):
    """A conflict in _meta/topics.toml, notes/ or a chat file beside generated files aborts the
    merge, as any conflict did; so does a README.md that is no year list, and a file below
    pages/ (no topic page by its path alone)."""
    for path in ("_meta/topics.toml", "notes/n.md", "chats/2026/c-1.md", "chats/README.md",
                 "notes/README.md", "pages/ai/x.md"):
        base = tmp_path / path.replace("/", "_")
        base.mkdir()
        origin, a, b = _base(base, {"README.md": "base\n", path: "base\n"})
        _commit(a, "remote", {"README.md": "remote\n", path: "remote\n"})
        assert push(a, "main", None).ok
        local = _commit(b, "local", {"README.md": "local\n", path: "local\n"})
        fetch(b, None)
        with pytest.raises(WikiRepoError) as exc:
            merge_remote(b, "main")
        files = ", ".join(sorted(["README.md", path]))
        assert str(exc.value) == (f"merging origin/main failed (conflict in {files}); "
                                  f"resolve it in {b} by hand"), path
        assert head_commit(b) == local and _status(b) == "" and not _merging(b)


def _page_conflict(folder, base, remote, local, *, path=X, paths=PATHS):
    """README.md and the page `path` (by default spine's topic page X, kept in `paths`, the
    _meta/paths.toml of both sides) changed on both sides (`local` None: deleted here); the
    merge fetched, not run: (the clone b, its HEAD)."""
    folder.mkdir()
    origin, a, b = _base(folder, {"README.md": "base\n", "_meta/paths.toml": paths, path: base})
    _commit(a, "remote", {"README.md": "remote\n", path: remote})
    assert push(a, "main", None).ok
    _commit(b, "local", {"README.md": "local\n"})
    if local is None:
        local_head = _remove(b, "local removes", path)
    else:
        local_head = _commit(b, "local page", {path: local})
    fetch(b, None)
    return b, local_head


# A page's own front matter: a person adopted it.
_ADOPTED = 'author: "tcgoellnitz"'


def test_conflict_in_a_page_takes_spines_side_while_the_forges_page_is_spines(tmp_path):
    """Spine's topic page X (`author: spine` here, its path in this side's _meta/paths.toml):
    while the forge's side is spine's too, this side wins, also where it deleted the page (the
    page the merge base had was spine's), as spine's generated files do."""
    for name, base, remote, local in (
            ("spine's on both sides", _page("base\n"), _page("remote\n"), _page("local\n")),
            ("deleted here", _page("base\n"), _page("remote\n"), None)):
        b, local_head = _page_conflict(tmp_path / name.replace(" ", "-"), base, remote, local)
        assert merge_remote(b, "main") == "merged", name
        assert head_commit(b) != local_head and _status(b) == "" and not _merging(b), name
        assert (b / "README.md").read_text(encoding="utf-8") == "local\n", name
        if local is None:
            assert not (b / X).exists(), name
        else:
            assert (b / X).read_text(encoding="utf-8") == local, name


def test_conflict_in_a_page_adopted_in_the_forge_keeps_the_persons_text(tmp_path):
    """The forge's side of spine's topic page is not spine's (a person's `author`, none, a front
    matter that cannot be read): a person adopted it, so that side wins there and spine's rewrite
    is dropped; the other generated files take spine's side, and the merge is committed. Nothing
    is lost, and the next pull does not meet the same conflict again."""
    for name, remote, local in (
            ("adopted in the forge", _page("remote\n", _ADOPTED), _page("local\n")),
            ("no author in the forge", _page("remote\n", "title: Mine"), _page("local\n")),
            ("unreadable front matter", "no front matter\n", _page("local\n")),
            ("adopted there, deleted here", _page("remote\n", _ADOPTED), None)):
        b, local_head = _page_conflict(tmp_path / name.replace(" ", "-").replace(",", ""),
                                       _page("base\n"), remote, local)
        assert merge_remote(b, "main") == "merged", name
        assert head_commit(b) != local_head and _status(b) == "" and not _merging(b), name
        assert (b / X).read_text(encoding="utf-8") == remote, name
        assert (b / "README.md").read_text(encoding="utf-8") == "local\n", name
        assert merge_remote(b, "main") == "up to date", name


def test_conflict_in_a_page_not_spines_here_aborts(tmp_path):
    """A page is spine's topic page by this side's head and this side's _meta/paths.toml: a
    human page, a page adopted here, a page of spine's head at a path paths.toml does not keep
    (or a paths.toml that cannot be read), and a human page deleted here are the user's; the
    merge aborts, the tree as before."""
    human = _page("base\n", _ADOPTED)
    broken = PATHS + "not toml\n"
    for name, base, remote, local, paths in (
            ("a human page", human, _page("remote\n", _ADOPTED), _page("local\n", _ADOPTED),
             PATHS),
            ("adopted here", _page("base\n"), _page("remote\n"), _page("local\n", _ADOPTED),
             PATHS),
            ("not in paths.toml", _page("base\n"), _page("remote\n"), _page("local\n"),
             '[paths]\n"ai/kept" = "ai/kept-cccccc.md"\n'),
            ("paths.toml unreadable", _page("base\n"), _page("remote\n"), _page("local\n"),
             broken),
            ("a human page deleted here", human, _page("remote\n", _ADOPTED), None, PATHS)):
        b, local_head = _page_conflict(tmp_path / name.replace(" ", "-").replace(".", "-"),
                                       base, remote, local, paths=paths)
        with pytest.raises(WikiRepoError) as exc:
            merge_remote(b, "main")
        assert str(exc.value) == (f"merging origin/main failed (conflict in README.md, {X}); "
                                  f"resolve it in {b} by hand"), name
        assert head_commit(b) == local_head and _status(b) == "" and not _merging(b), name
        assert (b / "README.md").read_text(encoding="utf-8") == "local\n", name


def test_a_page_counts_by_this_sides_paths_toml_when_that_is_in_conflict_too(tmp_path):
    """_meta/paths.toml in conflict itself: this side's (stage 2) tells which pages are spine's
    and wins, as every generated file does; the forge's names the page under another path."""
    folder = tmp_path / "w"
    folder.mkdir()
    ours = PATHS + '"kitchen" = "kitchen/kitchen-dddddd.md"\n'
    theirs = '[paths]\n"homelab/backup-mac" = "elsewhere/backup-mac-aaaaaa.md"\n'
    origin, a, b = _base(folder, {"_meta/paths.toml": PATHS, X: _page("base\n")})
    _commit(a, "remote", {"_meta/paths.toml": theirs, X: _page("remote\n")})
    assert push(a, "main", None).ok
    _commit(b, "local", {"_meta/paths.toml": ours, X: _page("local\n")})
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert (b / "_meta/paths.toml").read_text(encoding="utf-8") == ours
    assert (b / X).read_text(encoding="utf-8") == _page("local\n")
    assert _status(b) == "" and not _merging(b)


def test_a_refused_resolution_aborts_the_merge(tmp_path):
    """Committing the resolved merge fails (a pre-commit hook refuses): the merge is aborted,
    the tree left as before, and the error says so."""
    origin, a, b = _base(tmp_path, {"README.md": "base\n"})
    _commit(a, "remote", {"README.md": "remote\n"})
    assert push(a, "main", None).ok
    local = _commit(b, "local", {"README.md": "local\n"})
    hook = b / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'no commits today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    fetch(b, None)
    with pytest.raises(WikiRepoError) as exc:
        merge_remote(b, "main")
    assert str(exc.value) == (
        "merging origin/main failed (conflict in README.md); taking spine's side failed: "
        f"git commit failed: no commits today; resolve it in {b} by hand")
    assert head_commit(b) == local and _status(b) == "" and not _merging(b)
    assert (b / "README.md").read_text(encoding="utf-8") == "local\n"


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
    # A push that goes through moves origin's branch and the clone's origin/<branch> alike.
    assert push(b, "other", None).ok
    assert _head(origin, "other") == _head(b)
    assert remote_commit(b, "other") == _head(b)


def test_behind_on_fetch_first_and_non_fast_forward(tmp_path):
    """Another clone pushed first: git refuses the push as behind, "fetch first" while this repo
    has not seen origin's new commit, "non-fast-forward" once it has. A fetch and a merge make
    the next push go through; a push that went through is not behind."""
    origin, a, b = _base(tmp_path, {"README.md": "base\n"})
    _commit(a, "remote", {"chats/2026/a.md": "a\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"chats/2026/b.md": "b\n"})
    first = push(b, "main", TOKEN)
    assert not first.ok and "! [rejected]" in first.stderr and "(fetch first)" in first.stderr
    assert behind(first) is True
    fetch(b, None)
    second = push(b, "main", TOKEN)
    assert not second.ok and "(non-fast-forward)" in second.stderr
    assert behind(second) is True
    assert merge_remote(b, "main") == "merged"
    done = push(b, "main", TOKEN)
    assert done.ok
    assert behind(done) is False
    assert _head(origin, "main") == _head(b)


def test_remote_rejected_is_not_behind():
    """A refusal by the remote is never behind, whatever its hook prints: a hook (a protected
    branch), or a ref another push held at that moment. Nor is another refusal of git's."""
    to = "To /srv/o/wiki.git"
    failed = "error: failed to push some refs to '/srv/o/wiki.git'"
    for report in (
            "remote: refs/heads/main is protected\n"
            "remote:  ! [rejected]        HEAD -> main (fetch first)\n"
            f"{to}\n ! [remote rejected] HEAD -> main (pre-receive hook declined)\n{failed}",
            f"{to}\n ! [remote rejected] HEAD -> main (cannot lock ref 'refs/heads/main': is at "
            f"0123abc but expected 4567def)\n{failed}",
            f"{to}\n ! [rejected]        HEAD -> main (stale info)\n{failed}",
            "fatal: '/srv/o/wiki.git' does not appear to be a git repository"):
        assert behind(Pushed(ok=False, stderr=report)) is False
    assert behind(Pushed(ok=False, stderr=f"{to}\n ! [rejected]        HEAD -> main "
                                          f"(fetch first)\n{failed}")) is True


@pytest.mark.parametrize("message, refused", [
    ("fatal: unable to access 'https://h/o/r.git/': The requested URL returned error: 403", True),
    ("remote: HTTP 401\nfatal: Authentication failed for 'https://h/o/r.git/'", True),
    ("fatal: could not read Username for 'https://h': terminal prompts disabled", True),
    ("error: failed to push some refs to '/tmp/pytest-403/o/wiki.git'", False),
    ("fatal: '/tmp/pytest-403' does not appear to be a git repository", False),
    ("! [remote rejected] main -> main (pre-receive hook declined) 4031abc", False),
])
def test_auth_refused_reads_a_status_of_its_own(message, refused):
    assert auth_refused(message) is refused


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
    # The chat reaches main squashed (a copy on another branch, merged by hand); after the merge,
    # HEAD is a merge commit ahead of origin/main but has the same tree.
    assert push(b, "copy", None).ok
    _squash_into_main(a, "copy")
    fetch(b, None)
    assert merge_remote(b, "main") == "merged"
    assert head_commit(b) != remote_commit(b, "main")
    assert differs(b, "main") is False


def test_differs_ignores_the_users_diff_tools(tmp_path):
    """The trees' ids decide, not porcelain `git diff`: an external diff tool whose exit code git
    trusts (or a textconv) could call different trees the same."""
    origin = _origin(tmp_path)
    b = _clone(tmp_path, "b", origin)
    _commit(b, "first", {"README.md": "first\n"})
    assert push(b, "main", None).ok
    _commit(b, "chat", {"README.md": "second\n"})
    same = tmp_path / "same.sh"
    same.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    same.chmod(0o755)
    git(b, "config", "diff.external", same.as_posix())
    git(b, "config", "diff.trustExitCode", "true")
    assert git(b, "diff", "--quiet", "origin/main", "HEAD", "--", check=False).returncode == 0
    assert differs(b, "main") is True


def test_commit_pending_commits_only_wiki_paths(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    for path in ("chats/2026/c-1.md", "topics.toml", "notes/mine.md"):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(f"{CHAT}x\n", encoding="utf-8")
    git(repo, "add", "topics.toml")
    assert commit_pending(repo, "spine: changes from an unfinished run") is True
    assert commits(repo) == ["spine: changes from an unfinished run"]
    assert committed_files(repo) == ["chats/2026/c-1.md"]
    assert git(repo, "diff", "--cached", "--name-only").stdout.split() == ["topics.toml"]
    assert commit_pending(repo, "again") is False


def test_commit_pending_commits_spines_topic_pages_of_paths_toml(tmp_path):
    """What an aborted run left: the topic pages at the paths of _meta/paths.toml that are
    spine's go in with it; one a person adopted (not committed yet) and a human page stay out."""
    repo = init_repo(tmp_path / "wiki")
    files = {"_meta/paths.toml": PATHS, X: _page("spine's\n"),
             KEPT: _page("mine now\n", _ADOPTED), "homelab/ports.md": _page("ports\n", _ADOPTED)}
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    assert commit_pending(repo, "spine: changes from an unfinished run") is True
    assert committed_files(repo) == ["_meta/paths.toml", X]
    assert git(repo, "status", "--porcelain", "-uall").stdout.splitlines() == [
        f"?? {KEPT}", "?? homelab/ports.md"]


def test_commit_pending_commits_nothing_while_paths_toml_cannot_be_read(tmp_path):
    """No commit (P11), and no error either: the pull goes on, and the run's page step writes
    the file anew."""
    repo = init_repo(tmp_path / "wiki")
    for path, text in {"_meta/paths.toml": "not toml [\n", X: _page("spine's\n"),
                       "chats/2026/c-1.md": f"{CHAT}x\n"}.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    assert commit_pending(repo, "spine: changes from an unfinished run") is False
    assert commits(repo) == []


# --- the configured author (spine.toml's `author`, `author_email`) --------------------------------

AUTHOR = spine_git.Author("Jörg Müller", "joerg@example.org")


def test_commit_pending_names_the_author(tmp_path):
    from tests.wiki_helpers import MACHINE, idents
    repo = init_repo(tmp_path / "wiki")
    (repo / "chats/2026").mkdir(parents=True)
    (repo / "chats/2026/c-1.md").write_text(f"{CHAT}x\n", encoding="utf-8")
    assert commit_pending(repo, "spine: changes from an unfinished run", author=AUTHOR)
    assert idents(repo) == ("Jörg Müller", "joerg@example.org", *MACHINE)


def test_a_merge_commit_names_the_author(tmp_path):
    """merge_remote's merge commit (diverged histories) carries the author; the commits it
    merges keep theirs."""
    from tests.wiki_helpers import MACHINE, idents
    origin, a, b = _base(tmp_path, {"chats/2026/a.md": "a\n"})
    _commit(a, "remote", {"chats/2026/b.md": "b\n"})
    assert push(a, "main", None).ok
    _commit(b, "local", {"chats/2026/c.md": "c\n"})
    fetch(b, None)
    assert merge_remote(b, "main", author=AUTHOR) == "merged"
    assert len(git(b, "rev-list", "--parents", "-n", "1", "HEAD").stdout.split()) == 3
    assert idents(b) == ("Jörg Müller", "joerg@example.org", *MACHINE)
    assert idents(b, "HEAD^2") == (*MACHINE, *MACHINE)


def test_taking_spines_side_commits_the_merge_with_the_author(tmp_path):
    from tests.wiki_helpers import MACHINE, idents
    origin, a, b = _base(tmp_path, _side("base\n", "README.md"))
    _commit(a, "remote", _side("remote\n", "README.md"))
    assert push(a, "main", None).ok
    _commit(b, "local", _side("local\n", "README.md"))
    fetch(b, None)
    assert merge_remote(b, "main", author=AUTHOR) == "merged"
    assert (b / "README.md").read_text(encoding="utf-8") == "local\n"
    assert idents(b) == ("Jörg Müller", "joerg@example.org", *MACHINE)
