import re

import pytest

from spine.wiki.anchors import slug
from spine.wiki.forge import ForgeError, RepositoryNotFound
from spine.wiki.forges.forgejo import ForgejoForge
from spine.wiki.forges.gitlab import GitLabForge, gitlab_slug
from tests.wiki_helpers import RecordingTransport, stub_https

WEB = "https://gitlab.example/g/s/p"
API = "https://gitlab.example/api/v4/projects/g%2Fs%2Fp"
USER = "https://gitlab.example/api/v4/user"
TOKEN = "glpat-abc123"


def _forge(*answers, token=TOKEN):
    transport = RecordingTransport(*answers)
    return GitLabForge(WEB, token, transport=transport), transport


def _project(empty=False):
    return {"id": 42, "path_with_namespace": "g/s/p", "empty_repo": empty}


def test_gitlab_parse_web_url():
    assert GitLabForge.parse_web_url(WEB) == (API, "g/s/p")
    assert GitLabForge.parse_web_url("http://h:8080/a/b") == (
        "http://h:8080/api/v4/projects/a%2Fb", "a/b")
    assert GitLabForge.parse_web_url("https://[::1]/a.b/c_d/e-f/g")[1] == "a.b/c_d/e-f/g"
    assert GitLabForge(WEB, None, transport=RecordingTransport()).full_name == "g/s/p"
    bad = ["https://h/p", "https://h/g/-/p", "https://h/g/p.git", "https://h/g/p/",
           "https://u:pw@h/g/p", "ssh://h/g/p", "https://h/g/../p", "https://h/./p",
           "https://h/g/p/-", "https://h//p", "https://h/g/p?x=1", "https://h/g/p#a",
           "https://h/g/pä", "https://h:abc/g/p", "h/g/p", ""]
    for value in bad:
        with pytest.raises(ValueError, match=re.escape(
                "web_url must be the project's address http(s)://host/group[/subgroup…]/project "
                "(no credentials, no '.git', no '/' at the end)")) as exc_info:
            GitLabForge.parse_web_url(value)
        assert "pw" not in str(exc_info.value)
        assert value == "" or value not in str(exc_info.value)
        with pytest.raises(ValueError):
            GitLabForge(value, None, transport=RecordingTransport())


def test_gitlab_links():
    forge, transport = _forge()
    assert forge.edit_url("main", "chats/2026/a b.md") == WEB + "/-/edit/main/chats/2026/a%20b.md"
    assert forge.history_url("spine/w", "x.md") == WEB + "/-/commits/spine/w/x.md"
    assert forge.view_url("main", "a b.md") == WEB + "/-/blob/main/a%20b.md"
    assert forge.edit_url("main", "topics/ä#?.md") == WEB + "/-/edit/main/topics/%C3%A4%23%3F.md"
    assert transport.calls == []    # links need no API call


def test_each_forge_names_its_anchor_rule():
    forge, _ = _forge()
    assert forge.slug("Version 3.5", {}) == "version-35"
    assert GitLabForge.slug is gitlab_slug
    assert ForgejoForge.slug is slug


def test_gitlab_sends_private_token_header(monkeypatch):
    seen = stub_https(monkeypatch,
                      (201, {"web_url": WEB + "/-/merge_requests/3"}, {}),
                      (200, {"protected": False, "can_push": True}, {}))
    forge = GitLabForge(WEB, TOKEN)
    assert forge.open_pull("spine/w", "main", "t", "b") == WEB + "/-/merge_requests/3"
    req = seen[0]
    assert req.get_method() == "POST" and req.full_url == API + "/merge_requests"
    # Unredirected: urllib would not copy it onto a follow-up request.
    assert req.unredirected_hdrs.get("Private-token") == TOKEN
    assert "Private-token" not in req.headers
    assert not req.has_header("Authorization")
    assert req.get_header("Content-type") == "application/json"
    assert req.timeout == 15
    # Without a token neither header is sent.
    assert GitLabForge(WEB, None).branch_rights("main") == (False, True)
    assert seen[1].full_url == API + "/repository/branches/main"
    assert not seen[1].has_header("Private-token") and not seen[1].has_header("Authorization")
    assert seen[1].get_method() == "GET" and seen[1].data is None


def test_gitlab_repository_push_from_inherited_role():
    for level, push in ((30, True), (40, True), (50, True), (20, False), (10, False)):
        forge, transport = _forge((200, _project()), (200, {"id": 7, "username": "spine"}),
                                  (200, {"id": 7, "access_level": level}))
        assert forge.repository() == (False, push)
        assert transport.calls == [("GET", API, None), ("GET", USER, None),
                                   ("GET", API + "/members/all/7", None)]
    forge, _ = _forge((200, _project(empty=True)), (200, {"id": 7}),
                      (200, {"access_level": 30}))
    assert forge.repository() == (True, True)


def test_gitlab_repository_not_a_member():
    forge, transport = _forge((200, _project()), (200, {"id": 7}),
                              (404, {"message": "404 Not found"}))
    assert forge.repository() == (False, False)
    assert transport.calls[-1] == ("GET", API + "/members/all/7", None)
    # Any other status on the way is an error, not a missing right.
    for answers, path in (
            (((200, _project()), (401, {"message": "401 Unauthorized"})), "/api/v4/user"),
            (((200, _project()), (200, {"id": 7}), (500, None)),
             "/api/v4/projects/g%2Fs%2Fp/members/all/7")):
        forge, _ = _forge(*answers)
        with pytest.raises(ForgeError, match=rf"^GitLab API GET {re.escape(path)}: HTTP"):
            forge.repository()


def test_gitlab_repository_bad_user_or_member_answer():
    for user in ({"username": "spine"}, {"id": "7"}, {"id": True}, [], None):
        forge, transport = _forge((200, _project()), (200, user))
        with pytest.raises(ForgeError, match=r"^GitLab API GET /api/v4/user: .*'id'"):
            forge.repository()
        assert len(transport.calls) == 2
    for member in ({"id": 7}, {"access_level": "30"}, {"access_level": True}, None):
        forge, _ = _forge((200, _project()), (200, {"id": 7}), (200, member))
        with pytest.raises(ForgeError, match=r"^GitLab API GET /api/v4/projects/g%2Fs%2Fp/"
                                             r"members/all/7: .*'access_level'"):
            forge.repository()


def test_gitlab_repository_without_token():
    for empty in (False, True):
        forge, transport = _forge((200, _project(empty)), token=None)
        assert forge.repository() == (empty, False)
        assert transport.calls == [("GET", API, None)]


def test_gitlab_repository_not_found():
    forge, transport = _forge((404, {"message": "404 Project Not Found"}))
    with pytest.raises(RepositoryNotFound) as exc_info:
        forge.repository()
    assert str(exc_info.value) == (
        "the forge shows no repository g/s/p to this token (HTTP 404: it does not exist, or the "
        "token has no access)")
    assert transport.calls == [("GET", API, None)]
    forge, _ = _forge((404, None), token=None)
    with pytest.raises(RepositoryNotFound) as exc_info:
        forge.repository()
    assert str(exc_info.value) == (
        "the forge shows no repository g/s/p without a token (HTTP 404: it does not exist, or it "
        "is not public; no token configured: set token_env or token_file)")


def test_gitlab_repository_bad_shape():
    for answer in ({"empty_repo": "no"}, {"id": 42}, [], None):
        forge, transport = _forge((200, answer))
        with pytest.raises(ForgeError, match=r"^GitLab API GET /api/v4/projects/g%2Fs%2Fp: "
                                             r".*'empty_repo'"):
            forge.repository()
        assert len(transport.calls) == 1


def test_gitlab_has_branch():
    forge, transport = _forge((200, {"name": "main"}), (404, {"message": "404 Branch Not Found"}),
                              (500, {"message": "internal"}))
    assert forge.has_branch("main") is True
    assert forge.has_branch("dev") is False
    with pytest.raises(ForgeError, match=r"^GitLab API GET /api/v4/projects/g%2Fs%2Fp/repository/"
                                         r"branches/x: HTTP 500"):
        forge.has_branch("x")
    assert [call[1] for call in transport.calls] == [
        API + "/repository/branches/main", API + "/repository/branches/dev",
        API + "/repository/branches/x"]


def test_gitlab_branch_with_slash_is_encoded():
    forge, transport = _forge((200, {"name": "spine/w"}), (200, {"name": "a b"}))
    assert forge.has_branch("spine/w")
    assert forge.has_branch("a b")
    assert transport.calls == [("GET", API + "/repository/branches/spine%2Fw", None),
                               ("GET", API + "/repository/branches/a%20b", None)]


def test_gitlab_branches():
    forge, transport = _forge((200, [{"name": "main"}, {"name": "spine/w"}]))
    assert forge.branches() == ["main", "spine/w"]
    assert transport.calls == [("GET", API + "/repository/branches?per_page=100", None)]
    for answer in ({"name": "main"}, [{"name": 1}], ["main"], None):
        forge, _ = _forge((200, answer))
        with pytest.raises(ForgeError, match="not a list of branches"):
            forge.branches()


def test_gitlab_branch_rights():
    forge, transport = _forge((200, {"name": "main", "protected": True, "can_push": False}),
                              (200, {"name": "spine/w", "protected": False, "can_push": True}))
    assert forge.branch_rights("main") == (True, False)
    assert forge.branch_rights("spine/w") == (False, True)
    assert [call[1] for call in transport.calls] == [
        API + "/repository/branches/main", API + "/repository/branches/spine%2Fw"]
    for answer in ({"protected": True}, {"protected": "yes", "can_push": True},
                   {"protected": True, "user_can_push": True}, [], None):
        forge, _ = _forge((200, answer))
        with pytest.raises(ForgeError, match=r"^GitLab API GET .*: .*'protected'.*'can_push'"):
            forge.branch_rights("main")
    # A missing branch: with a token, the right to push to the repository (asked of it).
    for level, push in ((30, True), (20, False)):
        forge, transport = _forge((404, {"message": "404 Branch Not Found"}), (200, _project()),
                                  (200, {"id": 7}), (200, {"access_level": level}))
        assert forge.branch_rights("dev") == (False, push)
        assert [call[1] for call in transport.calls] == [
            API + "/repository/branches/dev", API, USER, API + "/members/all/7"]
    forge, _ = _forge((404, None), (404, None))
    with pytest.raises(RepositoryNotFound):
        forge.branch_rights("dev")
    # Without a token, a 404 cannot tell: (False, True), and nothing else is asked.
    forge, transport = _forge((404, None), token=None)
    assert forge.branch_rights("dev") == (False, True)
    assert len(transport.calls) == 1


def test_gitlab_find_pull_encodes_branches():
    url = (API + "/merge_requests?state=opened&source_branch=spine%2Fw&target_branch=main"
           "&per_page=100")
    branches = {"source_branch": "spine/w", "target_branch": "main"}
    fork = {"source_project_id": 99, "target_project_id": 42, **branches,
            "web_url": WEB + "/-/merge_requests/1"}
    own = {"source_project_id": 42, "target_project_id": 42, **branches,
           "web_url": WEB + "/-/merge_requests/2"}
    forge, transport = _forge((200, [fork, own]), (200, [fork]), (200, []),
                              (200, [{"target_project_id": 42, **branches, "web_url": "x"}]))
    assert forge.find_pull("spine/w", "main") == WEB + "/-/merge_requests/2"
    assert forge.find_pull("spine/w", "main") is None
    assert forge.find_pull("spine/w", "main") is None
    assert forge.find_pull("spine/w", "main") is None    # no source project: not ours
    assert transport.calls == [("GET", url, None)] * 4
    forge, _ = _forge((200, {"message": "x"}))
    with pytest.raises(ForgeError, match="not a list of merge requests"):
        forge.find_pull("spine/w", "main")
    forge, _ = _forge((200, [{**own, "web_url": None}]))
    with pytest.raises(ForgeError, match="web_url"):
        forge.find_pull("spine/w", "main")


def test_gitlab_find_pull_checks_the_branches():
    # A server that ignores the filter cannot make a merge request of other branches count.
    other = {"source_project_id": 42, "target_project_id": 42, "source_branch": "feature",
             "target_branch": "main", "web_url": WEB + "/-/merge_requests/1"}
    own = {"source_project_id": 42, "target_project_id": 42, "source_branch": "spine/w",
           "target_branch": "main", "web_url": WEB + "/-/merge_requests/2"}
    other_base = {**own, "target_branch": "dev", "web_url": WEB + "/-/merge_requests/3"}
    forge, _ = _forge((200, [other, own]), (200, [other]), (200, [other_base]))
    assert forge.find_pull("spine/w", "main") == WEB + "/-/merge_requests/2"
    assert forge.find_pull("spine/w", "main") is None
    assert forge.find_pull("spine/w", "main") is None


def test_gitlab_open_pull():
    forge, transport = _forge((201, {"iid": 3, "web_url": WEB + "/-/merge_requests/3"}))
    assert forge.open_pull("spine/w", "main", "t", "b") == WEB + "/-/merge_requests/3"
    assert transport.calls == [("POST", API + "/merge_requests",
                                {"source_branch": "spine/w", "target_branch": "main",
                                 "title": "t", "description": "b"})]
    forge, _ = _forge((201, {"iid": 3}))
    with pytest.raises(ForgeError, match=r"^GitLab API POST /api/v4/projects/g%2Fs%2Fp/"
                                         r"merge_requests: the answer has no web_url$"):
        forge.open_pull("spine/w", "main", "t", "b")
    forge, _ = _forge((409, {"message": ["Another open merge request already exists"]}))
    with pytest.raises(ForgeError, match="HTTP 409: .*Another open merge request"):
        forge.open_pull("spine/w", "main", "t", "b")


def test_gitlab_errors_never_show_the_token():
    forge, _ = _forge((401, {"message": f"401 Unauthorized: {TOKEN}"}))
    with pytest.raises(ForgeError) as exc_info:
        forge.repository()
    message = str(exc_info.value)
    assert message.startswith("GitLab API GET /api/v4/projects/g%2Fs%2Fp")
    assert "HTTP 401" in message and "<token>" in message and TOKEN not in message
    assert "gitlab.example" not in message


def test_gitlab_redirect_is_refused(monkeypatch):
    seen = stub_https(monkeypatch,
                      (301, "", {"Location": "https://gitlab.example/api/v4/projects/g%2Fnew"}),
                      (200, _project(), {}))
    with pytest.raises(ForgeError) as exc_info:
        GitLabForge(WEB, TOKEN).repository()
    assert len(seen) == 1    # the redirect target was never asked
    message = str(exc_info.value)
    assert message.startswith("GitLab API GET /api/v4/projects/g%2Fs%2Fp: HTTP 301: ")
    assert "not followed (check web_url)" in message and TOKEN not in message
