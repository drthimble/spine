"""GitHubForge: addresses, links, anchors and the API, on a recording transport (no network)."""

import pytest

from spine.wiki.forge import ForgeError, RepositoryNotFound
from spine.wiki.forges import FORGES
from spine.wiki.forges.github import GitHubForge, github_slug
from tests.wiki_helpers import RecordingTransport, stub_https

WEB = "https://github.com/example-user/wiki"
API = "https://api.github.com/repos/example-user/wiki"
TOKEN = "github_pat_0123456789abcdef"


def _forge(*answers, token=TOKEN):
    transport = RecordingTransport(*answers)
    return GitHubForge(WEB, token, transport=transport), transport


def test_github_is_registered():
    assert FORGES["github"] is GitHubForge
    assert (GitHubForge.NAME, GitHubForge.ANCHORS) == ("GitHub", "github")
    assert GitHubForge.slug is github_slug


@pytest.mark.parametrize(("web_url", "api", "full_name"), [
    (WEB, API, "example-user/wiki"),
    ("http://ghe.example/o/r", "http://ghe.example/api/v3/repos/o/r", "o/r"),
    ("https://ghe.example/o/r", "https://ghe.example/api/v3/repos/o/r", "o/r"),
    ("https://github.com:8443/o/r", "https://github.com:8443/api/v3/repos/o/r", "o/r"),
])
def test_github_parse_web_url(web_url, api, full_name):
    assert GitHubForge.parse_web_url(web_url) == (api, full_name)


@pytest.mark.parametrize("bad", [
    "https://github.com/o/r.git", "https://github.com/o/r/", "https://github.com/g/s/p",
    "https://u:pw@github.com/o/r", "https://github.com/o", "https://github.com/../r",
    "http://github.com/o/r", "http://GitHub.com/o/r", "https://www.github.com/o/r"])
def test_github_rejects_other_addresses(bad):
    with pytest.raises(ValueError) as exc:
        GitHubForge.parse_web_url(bad)
    assert bad not in str(exc.value) and "pw" not in str(exc.value)


def test_github_links():
    forge, transport = _forge()
    assert forge.edit_url("main", "pages/a b.md") == WEB + "/edit/main/pages/a%20b.md"
    assert forge.history_url("main", "pages/a b.md") == WEB + "/commits/main/pages/a%20b.md"
    assert forge.view_url("main", "pages/a b.md") == WEB + "/blob/main/pages/a%20b.md"
    assert transport.calls == []


def test_github_slug():
    assert github_slug("Fragen & Antworten", {}) == "fragen--antworten"
    assert github_slug("Version 3.5", {}) == "version-35"
    assert github_slug("Ein/Aus", {}) == "einaus"
    assert github_slug("Größe und Ü", {}) == "größe-und-ü"
    assert github_slug("a - b", {}) == "a---b"
    seen: dict[str, int] = {}
    assert [github_slug("A b", seen), github_slug("A b", seen)] == ["a-b", "a-b-1"]


def test_github_repository_not_empty():
    forge, transport = _forge((200, {"permissions": {"push": True, "admin": True}}),
                              (200, [{"sha": "096e5ff"}]))
    assert forge.repository() == (False, True)
    assert transport.calls == [("GET", API, None), ("GET", API + "/commits?per_page=1", None)]


def test_github_repository_empty():
    forge, _ = _forge((200, {"permissions": {"push": False}}),
                      (409, {"message": "Git Repository is empty."}))
    assert forge.repository() == (True, False)


def test_github_repository_not_found():
    forge, _ = _forge((404, {"message": "Not Found"}))
    with pytest.raises(RepositoryNotFound, match="example-user/wiki"):
        forge.repository()


def test_github_repository_without_permissions():
    forge, _ = _forge((200, {"full_name": "example-user/wiki"}))
    with pytest.raises(ForgeError, match="permissions.push"):
        forge.repository()


def test_github_commits_error_is_a_forge_error():
    forge, _ = _forge((200, {"permissions": {"push": True}}), (500, {"message": "boom"}))
    with pytest.raises(ForgeError, match=r"GitHub API GET /repos/example-user/wiki/commits\?per_page=1: "
                                         r"HTTP 500"):
        forge.repository()


def test_github_branch_rights():
    # Protected: GitHub does not say whether the rule takes a push (one without a required pull
    # request does): unknown for a user who may push to the repository, False for one who may
    # not; an admin as the rule says for admins (enforce_admins).
    forge, transport = _forge((200, {"name": "main", "protected": True}),
                              (200, {"permissions": {"push": True, "admin": False}}))
    assert forge.branch_rights("main") == (True, None)
    assert transport.calls == [("GET", API + "/branches/main", None), ("GET", API, None)]
    forge, transport = _forge((200, {"name": "main", "protected": True}),
                              (200, {"permissions": {"push": False, "admin": False}}))
    assert forge.branch_rights("main") == (True, False)
    assert len(transport.calls) == 2
    admin = (200, {"permissions": {"push": True, "admin": True}})
    for answer, can_push in (((200, {"enabled": False}), True), ((200, {"enabled": True}), False),
                             ((403, {"message": "Upgrade to GitHub Pro"}), None),
                             ((404, {"message": "Branch not protected"}), None),
                             ((200, {}), None)):
        forge, transport = _forge((200, {"protected": True}), admin, answer)
        assert forge.branch_rights("main") == (True, can_push), answer
        assert transport.calls[2] == (
            "GET", API + "/branches/main/protection/enforce_admins", None)
    forge, transport = _forge((200, {"protected": True}), token=None)
    assert forge.branch_rights("main") == (True, False)
    assert len(transport.calls) == 1                     # anonymous: nothing more to ask
    forge, transport = _forge((200, {"protected": False}), (200, {"permissions": {"push": True}}))
    assert forge.branch_rights("main") == (False, True)
    assert transport.calls[1] == ("GET", API, None) and len(transport.calls) == 2
    forge, _ = _forge((200, {"protected": False}), (200, {"permissions": {"push": False}}))
    assert forge.branch_rights("main") == (False, False)
    forge, _ = _forge((200, {"name": "main"}))
    with pytest.raises(ForgeError, match="'protected'"):
        forge.branch_rights("main")


def test_github_branch_rights_of_a_missing_branch():
    forge, _ = _forge((404, {"message": "Branch not found"}), (200, {"permissions": {"push": True}}))
    assert forge.branch_rights("dev") == (False, True)
    forge, _ = _forge((404, {"message": "Branch not found"}), (404, {"message": "Not Found"}))
    with pytest.raises(RepositoryNotFound):
        forge.branch_rights("dev")
    forge, _ = _forge((404, {"message": "Branch not found"}), token=None)
    assert forge.branch_rights("dev") == (False, True)


def test_github_branch_with_slash():
    forge, transport = _forge((200, {"protected": True}), token=None)
    forge.branch_rights("spine/wiki")
    assert transport.calls[0][1] == API + "/branches/spine/wiki"
    forge, transport = _forge((200, [{"name": "main"}, {"name": "spine/wiki"}]))
    assert forge.branches() == ["main", "spine/wiki"]
    assert transport.calls[0][1] == API + "/branches?per_page=100"


def test_github_without_token():
    forge, _ = _forge((200, {"full_name": "example-user/wiki"}), (200, [{"sha": "1"}]), token=None)
    assert forge.repository() == (False, False)
    forge, _ = _forge((200, {"protected": False}), token=None)
    assert forge.branch_rights("main") == (False, True)


def test_github_default_transport_headers(monkeypatch):
    seen = stub_https(monkeypatch, (200, [{"name": "main"}], {}))
    assert GitHubForge(WEB, TOKEN).branches() == ["main"]
    req = seen[0]
    assert req.full_url == API + "/branches?per_page=100"
    assert req.get_header("Authorization") == f"Bearer {TOKEN}"
    assert req.get_header("Accept") == "application/vnd.github+json"
    assert req.get_header("X-github-api-version") == "2022-11-28"


RATE_LIMITED = {"message": "API rate limit exceeded for 192.0.2.1. (But here's the good news: "
                           "Authenticated requests get a higher rate limit.)"}


def test_github_rate_limit_without_a_token_names_the_cause():
    forge, _ = _forge((403, RATE_LIMITED), token=None)
    with pytest.raises(ForgeError) as exc:
        forge.repository()
    message = str(exc.value)
    assert message.startswith("GitHub API GET /repos/example-user/wiki: HTTP 403: rate limit exceeded")
    assert "without a token GitHub allows 60 requests an hour" in message


@pytest.mark.parametrize("status", [403, 429])
def test_github_rate_limit_with_a_token(status):
    forge, _ = _forge((status, {"message": "You have exceeded a secondary rate limit."}))
    with pytest.raises(ForgeError) as exc:
        forge.branch_rights("main")
    message = str(exc.value)
    assert f"HTTP {status}: rate limit exceeded" in message and "60 requests" not in message
    assert TOKEN not in message


def test_github_other_403_is_unchanged():
    forge, _ = _forge((403, {"message": "Resource not accessible by personal access token"}))
    with pytest.raises(ForgeError) as exc:
        forge.repository()
    assert "rate limit" not in str(exc.value) and "Resource not accessible" in str(exc.value)
