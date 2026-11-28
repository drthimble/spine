"""`spine wiki init`'s clone of a wiki's forge repository (spec §6.4), against a local bare repo
as the forge: the branch, an existing folder, a failure that leaves nothing behind, and the
token, which reaches git only in its environment."""
import base64
import os
from pathlib import Path

import pytest

from spine.wiki.forge import ForgejoForge
from spine.wiki.git import WikiRepoError
from spine.wiki.init import init_wiki, missing_branch_message
from spine.wiki.remote import check_origin
from tests.helpers import needs_git
from tests.wiki_helpers import Server, answer_with, git, init_repo, unauthorized

pytestmark = needs_git

WEB_URL = "https://forge.test/owner/wiki"
TOKEN = "sekret-123"
BASIC = base64.b64encode(f"spine:{TOKEN}".encode()).decode("ascii")
# The forge of WEB_URL (its token goes to init_wiki on its own).
FORGE = ForgejoForge(WEB_URL, None)


@pytest.fixture
def forge(tmp_path):
    """The forge's repository owner/wiki: an empty bare repo (default branch main) at
    <tmp>/forge/owner/wiki.git, what clone_url gives for its connection (as `str(forge)`)."""
    bare = tmp_path / "forge" / "owner" / "wiki.git"
    git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(bare))
    return bare


def _push(tmp_path, bare, branch: str, text: str = "hello\n") -> str:
    """A commit with README.md (`text`) pushed to `branch` of `bare`; its id."""
    web = tmp_path / "web"
    if not web.exists():
        init_repo(web)
        git(web, "remote", "add", "origin", str(bare))
    git(web, "checkout", "-q", "-B", branch)
    (web / "README.md").write_text(text, encoding="utf-8")
    git(web, "add", "-A")
    git(web, "commit", "-q", "-m", f"on {branch}")
    git(web, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    return git(web, "rev-parse", "HEAD").stdout.strip()


def _leftovers(repo) -> list:
    return sorted(repo.parent.glob(f".{repo.name}.init-*"))


@pytest.mark.parametrize("url", ["https://forge.test/owner/wiki.git",
                                 "https://gitlab.com/g/s/p.git"])
def test_an_origin_set_to_the_clone_url_passes_check_origin(tmp_path, url):
    """An origin that is exactly the clone URL passes (nothing is cloned here)."""
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", url)
    check_origin(repo, url)


@pytest.mark.parametrize("origin", ["https://forge.test/owner/wiki",
                                    "https://forge.test/Owner/wiki.git",
                                    "git@forge.test:owner/wiki.git",
                                    "https://other.test/owner/wiki.git"])
def test_check_origin_takes_the_clone_url_exactly(tmp_path, origin):
    """No form of the clone URL counts as the same: the same URL without .git, another case, ssh
    for https (an old clone), another host. The message names the clone URL, not origin."""
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", origin)
    with pytest.raises(WikiRepoError) as exc:
        check_origin(repo, "https://forge.test/owner/wiki.git")
    assert str(exc.value) == (f"wiki repo {repo}: origin is not https://forge.test/owner/wiki.git, "
                              f"the clone URL of its wiki connection; clone it (spine wiki init)")


def test_init_clones_an_empty_project_onto_the_branch(tmp_path, forge):
    """An empty project: the clone's HEAD is pointed at the branch (no commit yet), its origin
    is the clone URL, core.autocrlf is false; missing parent folders are made and
    no temp folder is left."""
    repo = tmp_path / "home" / "you" / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "main", None) == "cloned"
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    check_origin(repo, str(forge))
    assert git(repo, "config", "--local", "core.autocrlf").stdout.strip() == "false"
    assert _leftovers(repo) == []


def test_init_clones_an_empty_project_onto_another_branch(tmp_path, forge):
    """The branch of the connection, not the forge's default (main)."""
    repo = tmp_path / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "wiki", None) == "cloned"
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/wiki"


def test_init_clones_into_a_relative_repo_below_the_current_folder(tmp_path, forge, monkeypatch):
    """A relative repo is taken against the current folder: the clone lands there, once (not in
    <parent>/<parent>/...), and no temp folder is left."""
    monkeypatch.chdir(tmp_path)
    assert init_wiki(Path("home") / "wiki", str(forge), FORGE, "main", None) == "cloned"
    repo = tmp_path / "home" / "wiki"
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert not (tmp_path / "home" / "home").exists()
    assert _leftovers(repo) == []


def test_init_clones_a_project_with_commits(tmp_path, forge):
    """A project with a commit on main: the work tree has it, on main."""
    commit = _push(tmp_path, forge, "main")
    repo = tmp_path / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "main", None) == "cloned"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == commit
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert (repo / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert git(repo, "status", "--porcelain").stdout == ""
    assert git(repo, "config", "--local", "core.autocrlf").stdout.strip() == "false"


def test_init_checks_out_the_branch_beside_the_default(tmp_path, forge):
    """The branch is not the forge's default one: the clone is put on it."""
    _push(tmp_path, forge, "main", "main\n")
    commit = _push(tmp_path, forge, "wiki", "wiki\n")
    repo = tmp_path / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "wiki", None) == "cloned"
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/wiki"
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == commit
    assert (repo / "README.md").read_text(encoding="utf-8") == "wiki\n"
    assert git(repo, "status", "--porcelain").stdout == ""


def test_init_refuses_a_missing_branch_naming_the_branches(tmp_path, forge):
    """Commits on main, team and spine/wiki but no branch testinstall: the message names the
    clone's branches (sorted, without origin/HEAD, which points at main) and the ways out;
    nothing is left behind."""
    for branch in ("main", "team", "spine/wiki"):
        _push(tmp_path, forge, branch, f"{branch}\n")
    repo = tmp_path / "wiki"
    with pytest.raises(WikiRepoError) as exc:
        init_wiki(repo, str(forge), FORGE, "testinstall", None)
    assert str(exc.value) == (
        "the repository has commits but no branch 'testinstall' (its branches: main, "
        "spine/wiki, team); set branch to one of them, create 'testinstall' in the forge, or "
        "use an empty repository")
    assert not repo.exists() and _leftovers(repo) == []


def test_missing_branch_message_shows_ten_branches_then_an_ellipsis():
    """Sorted; ten names in full, an eleventh and more only as "…"."""
    tail = "; set branch to one of them, create 'wiki' in the forge, or use an empty repository"
    ten = [f"b{n:02}" for n in range(10, 0, -1)]
    assert missing_branch_message("wiki", ten) == (
        "the repository has commits but no branch 'wiki' (its branches: b01, b02, b03, b04, "
        "b05, b06, b07, b08, b09, b10)" + tail)
    assert missing_branch_message("wiki", ten + ["b11", "b00"]) == (
        "the repository has commits but no branch 'wiki' (its branches: b00, b01, b02, b03, "
        "b04, b05, b06, b07, b08, b09, …)" + tail)


def test_missing_branch_message_without_branches():
    """No branch at all (the commits only under tags): no empty list, and no advice to pick one
    of them."""
    assert missing_branch_message("wiki", []) == (
        "the repository has commits but no branch 'wiki'; create 'wiki' in the forge, or use an "
        "empty repository")


def test_failed_clone_leaves_nothing_behind(tmp_path, forge):
    """A clone that fails (the source does not exist) leaves neither the repo nor a temp folder;
    the next call with the right source clones."""
    repo = tmp_path / "wiki"
    with pytest.raises(WikiRepoError) as exc:
        init_wiki(repo, str(tmp_path / "nowhere.git"), FORGE, "main", None)
    assert str(exc.value).startswith("git clone failed: ")
    assert not repo.exists() and _leftovers(repo) == []
    assert init_wiki(repo, str(forge), FORGE, "main", None) == "cloned"


_REFUSED = ("the forge refused access to owner/wiki: the token is invalid or lacks read and write "
            "access to this repository")
_ANONYMOUS = "the forge refused anonymous access to owner/wiki"
_NO_REPOSITORY = ("the forge shows no repository owner/wiki: it does not exist, or the token "
                  "cannot see it")
_IN_ENV = "(check the token in token_env SPINE_TOKEN)"
_NO_TOKEN = "(no token configured: set token_env or token_file)"


@pytest.mark.parametrize("status, body, token, source, expected, git_line", [
    # 401: git may not ask for a login, with a token or without.
    (401, "", TOKEN, "token_env SPINE_TOKEN", f"{_REFUSED} {_IN_ENV}", "could not read Username"),
    (401, "", None, "", f"{_ANONYMOUS} {_NO_TOKEN}", "could not read Username"),
    # 403 as Forgejo sent it to a token that cannot see the repository.
    (403, "Forbidden", TOKEN, "token_file /etc/spine/token",
     f"{_REFUSED} (check the token in token_file /etc/spine/token)", "error: 403"),
    (404, "Not found.", TOKEN, "token_env SPINE_TOKEN", f"{_NO_REPOSITORY} {_IN_ENV}",
     "not found"),
    (404, "", None, "", f"{_NO_REPOSITORY} {_NO_TOKEN}", "not found"),
])
def test_a_clone_the_forge_refuses_says_why(tmp_path, status, body, token, source, expected,
                                            git_line):
    """The forge refusing the token (401, 403) or showing no repository (404): the message says
    so for owner/wiki, names the token's source (or that none is configured), and ends with
    git's last line alone (`; git: fatal: …`, no `remote:` line before it); nothing is left
    behind."""
    server = Server(answer_with(status, body))
    try:
        repo = tmp_path / "wiki"
        with pytest.raises(WikiRepoError) as exc:
            init_wiki(repo, f"http://127.0.0.1:{server.port}/owner/wiki", FORGE, "main", token,
                      token_source=source)
    finally:
        server.close()
    message = str(exc.value)
    prefix = f"{expected}; git: fatal: "
    assert message.startswith(prefix)
    assert git_line in message[len(prefix):]
    assert "\n" not in message and "remote:" not in message
    assert not repo.exists() and _leftovers(repo) == []


def test_present_clone_is_left_alone(tmp_path, forge):
    """A second call finds the clone: "present", and nothing changes."""
    _push(tmp_path, forge, "main")
    repo = tmp_path / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "main", None) == "cloned"
    head = git(repo, "rev-parse", "HEAD").stdout
    config = (repo / ".git" / "config").read_bytes()
    _push(tmp_path, forge, "main", "newer\n")
    assert init_wiki(repo, str(forge), FORGE, "main", None) == "present"
    assert git(repo, "rev-parse", "HEAD").stdout == head
    assert (repo / ".git" / "config").read_bytes() == config


def test_a_clone_by_another_url_of_the_same_repository_is_refused(tmp_path):
    """Only the clone URL counts, exactly, as check_origin decides: a clone by the forge's ssh URL
    (an old one) is refused, untouched."""
    repo = init_repo(tmp_path / "wiki")
    git(repo, "remote", "add", "origin", "git@forge.test:owner/wiki.git")
    with pytest.raises(WikiRepoError) as exc:
        init_wiki(repo, "https://forge.test/owner/wiki.git", FORGE, "main", None)
    assert str(exc.value) == (f"wiki repo {repo} exists but is not a clone of owner/wiki (its "
                              f"origin must be https://forge.test/owner/wiki.git)")
    assert git(repo, "remote", "get-url", "origin").stdout.strip() == (
        "git@forge.test:owner/wiki.git")


@pytest.mark.parametrize("kind", ["empty folder", "other clone", "no origin", "inside a repo",
                                  "a file"])
def test_foreign_folder_is_refused(tmp_path, forge, kind):
    """`repo` exists but is no clone of owner/wiki: an empty folder, a clone of another
    repository, a work tree without origin, a folder inside another repo's work tree, a file.
    WikiRepoError, and the folder stays as it was."""
    repo = tmp_path / "wiki"
    if kind == "empty folder":
        repo.mkdir()
    elif kind == "other clone":
        init_repo(repo)
        git(repo, "remote", "add", "origin", "https://forge.test/owner/other.git")
    elif kind == "no origin":
        init_repo(repo)
    elif kind == "inside a repo":
        outer = init_repo(tmp_path / "outer")
        git(outer, "remote", "add", "origin", str(forge))
        repo = outer / "wiki"
        repo.mkdir()
    else:
        repo.write_text("not a folder\n", encoding="utf-8")
    before = sorted(str(path) for path in tmp_path.rglob("*"))
    with pytest.raises(WikiRepoError) as exc:
        init_wiki(repo, str(forge), FORGE, "main", None)
    assert str(exc.value) == (f"wiki repo {repo} exists but is not a clone of owner/wiki (its "
                              f"origin must be {forge})")
    assert sorted(str(path) for path in tmp_path.rglob("*")) == before


def test_token_never_lands_in_config_or_messages(tmp_path, forge):
    """The token reaches git only in its environment: after a clone with it (the local source
    ignores the header) neither .git/config nor `git remote -v` holds it, in any form. A clone
    over http that the forge refuses sent it as a Basic header, and the WikiRepoError (git's
    last line in it too) holds neither the token nor the header."""
    repo = tmp_path / "wiki"
    assert init_wiki(repo, str(forge), FORGE, "main", TOKEN) == "cloned"
    for text in ((repo / ".git" / "config").read_text(encoding="utf-8"),
                 git(repo, "remote", "-v").stdout):
        assert TOKEN not in text and BASIC not in text

    server = Server(unauthorized)
    try:
        other = tmp_path / "other"
        with pytest.raises(WikiRepoError) as exc:
            init_wiki(other, f"http://127.0.0.1:{server.port}/owner/wiki", FORGE, "main", TOKEN,
                      token_source="token_env SPINE_TOKEN")
    finally:
        server.close()
    assert any(auth == f"Basic {BASIC}" for _, _, auth in server.seen)
    message = str(exc.value)
    assert message.startswith(f"{_REFUSED} {_IN_ENV}; git: ")
    assert TOKEN not in message and BASIC not in message
    assert not other.exists() and _leftovers(other) == []


# --- a wiki without a forge: git init ------------------------------------------------------------

def test_init_local_wiki_creates_repo(tmp_path):
    """A missing repo is made a git repository (missing parent folders made), core.autocrlf
    false as in a clone: "created"."""
    from spine.wiki.init import init_local_wiki
    repo = tmp_path / "wikis" / "home"
    assert init_local_wiki(repo) == "created"
    top = git(repo, "rev-parse", "--show-toplevel").stdout.strip()
    assert Path(top).resolve() == repo.resolve()
    assert git(repo, "config", "--local", "core.autocrlf").stdout.strip() == "false"


def test_init_local_wiki_present(tmp_path):
    """A repo that is the top of a git work tree already is left as it is: "present"."""
    from spine.wiki.init import init_local_wiki
    repo = init_repo(tmp_path / "home")
    (repo / "note.md").write_text("mine\n", encoding="utf-8")
    assert init_local_wiki(repo) == "present"
    assert (repo / "note.md").read_text(encoding="utf-8") == "mine\n"
    assert git(repo, "config", "--local", "--get", "core.autocrlf", check=False).stdout == ""


def _no_identity(monkeypatch, tmp_path, global_config: str = "") -> None:
    """git without the user's configuration: none of the system, `global_config` (text) as the
    global one with user.useConfigOnly, so git refuses to guess an identity from the user and
    host names (as on a host without a domain), and no identity from the environment."""
    for name in ("EMAIL", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
                 "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (tmp_path / "gitconfig").write_text("[user]\n\tuseConfigOnly = true\n" + global_config,
                                        encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))


def _local_identity(repo) -> tuple[str, str]:
    return tuple(git(repo, "config", "--local", "--get", key, check=False).stdout.strip()
                 for key in ("user.name", "user.email"))


def test_init_local_wiki_sets_an_identity_git_cannot_find(tmp_path, monkeypatch):
    """Where git finds no identity, the new repo gets a local one, so its commits work; the
    global configuration is not touched."""
    from spine.wiki.init import init_local_wiki
    _no_identity(monkeypatch, tmp_path)
    assert git(tmp_path, "var", "GIT_COMMITTER_IDENT", check=False).returncode != 0
    repo = tmp_path / "wikis" / "home"
    assert init_local_wiki(repo) == "created"
    assert _local_identity(repo) == ("spine", "spine@localhost")
    (repo / "a.md").write_text("a\n", encoding="utf-8")
    git(repo, "add", "a.md")
    git(repo, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "first")
    assert git(repo, "log", "--format=%an <%ae>").stdout == "spine <spine@localhost>\n"


def test_init_local_wiki_keeps_an_identity_git_finds(tmp_path, monkeypatch):
    from spine.wiki.init import init_local_wiki
    _no_identity(monkeypatch, tmp_path, "[user]\n\tname = Ada\n\temail = ada@example.invalid\n")
    repo = tmp_path / "home"
    assert init_local_wiki(repo) == "created"
    assert _local_identity(repo) == ("", "")


def test_init_local_wiki_present_gets_no_identity(tmp_path, monkeypatch):
    from spine.wiki.init import init_local_wiki
    repo = tmp_path / "home"
    git(tmp_path, "init", "-q", str(repo))
    _no_identity(monkeypatch, tmp_path)
    assert init_local_wiki(repo) == "present"
    assert _local_identity(repo) == ("", "")


@pytest.mark.parametrize("kind", ["folder", "file", "inside"])
def test_init_local_wiki_refuses_plain_folder(tmp_path, kind):
    """Anything else at repo (a plain folder, a file, a folder inside another work tree) is
    refused, untouched."""
    from spine.wiki.init import init_local_wiki
    if kind == "folder":
        repo = tmp_path / "home"
        repo.mkdir()
    elif kind == "file":
        repo = tmp_path / "home"
        repo.write_text("x\n", encoding="utf-8")
    else:
        repo = init_repo(tmp_path / "outer") / "home"
        repo.mkdir()
    with pytest.raises(WikiRepoError) as exc:
        init_local_wiki(repo)
    assert str(exc.value) == f"wiki repo {repo} exists but is not a git repository"
    assert not (repo / ".git").exists()
