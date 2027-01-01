"""Fixtures for the tests of several modules."""
import os
import re
import shutil
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path

import pytest

from tests.posix_only import POSIX_ONLY

# The global git configuration of the test session, in place of the user's: a commit needs no
# identity of his and is never signed. init.defaultBranch is git's own default, set only so
# `git init` prints no hint; the tests that check how an unborn HEAD is put on a branch keep
# starting from a branch other than main. core.autocrlf is what spine sets in the wikis it makes
# (Git for Windows has it on). maintenance.auto is off, since git would tidy up in the background
# after a commit, with lock files that come and go while a test reads the repo.
SESSION_GITCONFIG = """\
[user]
\tname = Spine Test
\temail = spine-test@example.invalid
[commit]
\tgpgsign = false
[init]
\tdefaultBranch = master
[core]
\tautocrlf = false
[maintenance]
\tauto = false
"""


def _real_git(folder: Path) -> Path | None:
    """On macOS /usr/bin/git is a shim that asks xcrun for the real git on every call (about
    three times the cost of a git call). A folder that holds the real git: `folder`/bin/git, a
    link to it, beside links to the other entries of its prefix (libexec, share, ...), so git
    finds its helper programs and templates from there as from its own prefix. None elsewhere
    or when xcrun does not answer."""
    if sys.platform != "darwin" or shutil.which("git") != "/usr/bin/git":
        return None
    try:
        found = subprocess.run(["xcrun", "--find", "git"], capture_output=True, text=True,
                               check=True, timeout=10).stdout.strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    real = Path(found)
    if not found or real.parent.name != "bin" or not real.is_file():
        return None
    (folder / "bin").mkdir(parents=True)
    (folder / "bin" / "git").symlink_to(real)
    for entry in real.parent.parent.iterdir():
        if entry.name != "bin":
            (folder / entry.name).symlink_to(entry)
    return folder / "bin"


@pytest.fixture(scope="session", autouse=True)
def session_gitconfig(tmp_path_factory):
    """Every test runs git with SESSION_GITCONFIG as its global configuration (GIT_CONFIG_GLOBAL;
    the system one stays) and, on macOS, with the real git first on PATH (see _real_git). A
    test that sets GIT_CONFIG_GLOBAL itself (loopback, the identity tests) wins for its run."""
    folder = tmp_path_factory.mktemp("git")
    config = folder / "gitconfig"
    config.write_text(SESSION_GITCONFIG, encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CONFIG_GLOBAL", str(config))
        # GIT_CONFIG_* entries of the user's shell would shift the ones spine adds (git.auth_env),
        # a `git -c` above the test run would add its own.
        patch.delenv("GIT_CONFIG_COUNT", raising=False)
        patch.delenv("GIT_CONFIG_PARAMETERS", raising=False)
        bin_dir = _real_git(folder / "prefix")
        if bin_dir is not None:
            patch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
        yield config


@pytest.fixture(scope="session", autouse=True)
def shared_template_code():
    """Every app a test makes (spine_app.web.create_app) has a Jinja environment of its own, which
    compiled the app's templates anew for each test. One in-memory bytecode cache for the session
    lets them share the compiled templates (Jinja checks each against its template's source).
    Without Flask (the app's extra) there is nothing to share."""
    try:
        import flask
        import jinja2
    except ImportError:
        yield
        return

    class SessionCache(jinja2.BytecodeCache):
        def __init__(self) -> None:
            self.codes: dict[str, bytes] = {}

        def load_bytecode(self, bucket: jinja2.bccache.Bucket) -> None:
            code = self.codes.get(bucket.key)
            if code is not None:
                bucket.bytecode_from_string(code)

        def dump_bytecode(self, bucket: jinja2.bccache.Bucket) -> None:
            self.codes[bucket.key] = bucket.bytecode_to_string()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(flask.Flask, "jinja_options",
                      {**flask.Flask.jinja_options, "bytecode_cache": SessionCache()})
        yield


@pytest.fixture
def loopback(monkeypatch, session_gitconfig):
    """git talks to 127.0.0.1 and localhost directly, without the user's system and global
    configuration (and so without his keychain): its global configuration is the session's."""
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(session_gitconfig))


@pytest.fixture
def close_after():
    """close_after(store) returns the store and closes it when the test ends (anything with
    close(): EventLog, CursorStore, EnrichStore, ApprovalStore, RunLog), last opened first."""
    with ExitStack() as stack:
        yield lambda store: stack.enter_context(closing(store))


@pytest.fixture(scope="session", autouse=True)
def posix_like_test_files():
    """On Windows: the files the tests write get LF, as on the other systems, and a .toml a test
    writes holds its paths with / instead of \\, which TOML reads as an escape. The tests build
    their spine.toml with f'db = "{db}"'; a user writes such a path in single quotes, and the app
    escapes it. The core writes no file with Path.write_text."""
    if sys.platform != "win32":
        yield
        return
    write_text = Path.write_text

    def posix_like(self, data, encoding=None, errors=None, newline="\n"):
        if self.suffix == ".toml":
            data = re.sub(r'"[A-Za-z]:\\(?!\\)[^"\n]*"',
                          lambda path: path[0].replace("\\", "/"), data)
        return write_text(self, data, encoding=encoding, errors=errors, newline=newline)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "write_text", posix_like)
        yield


@pytest.fixture(scope="session", autouse=True)
def no_real_colliculus():
    """No test ever asks a Colliculus installed on this machine: a run that would (spine.toml with
    [app] colliculus = true) gets an error unless the test hands in an answer."""
    from spine import colliculus

    def refuse() -> bytes:
        raise colliculus.ColliculusError("not in the tests")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(colliculus, "run_corrections", refuse)
        yield


def pytest_collection_modifyitems(items):
    """Skips on Windows the tests of what Windows has not (tests/posix_only.py)."""
    if sys.platform != "win32":
        return
    for item in items:
        name = item.nodeid.removeprefix("tests/")
        reason = POSIX_ONLY.get(name) or POSIX_ONLY.get(name.partition("[")[0])
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=reason))
