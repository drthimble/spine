import http.client
import io
import json
import re
import urllib.error
import urllib.request
import urllib.response

import pytest

from spine.wiki.forge import FORGES, ForgeError, ForgejoForge, RepositoryNotFound, read_token

WEB = "https://git.example/Karl/wiki"
API = "https://git.example/api/v1/repos/Karl/wiki"
TOKEN = "f0rge-t0ken-0123456789abcdef"


class _Transport:
    """A recording fake transport: each call is kept in `calls` and answered with the next of
    `answers`, (status, parsed json) pairs."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, body):
        self.calls.append((method, url, body))
        if not self.answers:
            raise AssertionError("_Transport: no answer left")
        return self.answers.pop(0)


def _forge(*answers, token=TOKEN):
    transport = _Transport(*answers)
    return ForgejoForge(WEB, token, transport=transport), transport


def test_edit_and_history_urls_quote_the_path():
    forge, transport = _forge()
    assert forge.edit_url("main", "chats/2026/a b.md") == f"{WEB}/_edit/main/chats/2026/a%20b.md"
    assert (forge.history_url("main", "chats/2026/a b.md")
            == f"{WEB}/commits/branch/main/chats/2026/a%20b.md")
    # Everything but "/" that a URL treats specially is quoted, umlauts as UTF-8.
    assert forge.edit_url("main", "topics/ä#?.md") == f"{WEB}/_edit/main/topics/%C3%A4%23%3F.md"
    assert forge.edit_url("spine/wiki", "index.md") == f"{WEB}/_edit/spine/wiki/index.md"
    assert transport.calls == []    # links need no API call


def test_full_name_is_web_urls_owner_and_repo():
    """What the wiki compares origin with."""
    assert _forge()[0].full_name == "Karl/wiki"
    assert ForgejoForge("http://localhost:3000/a-b/c_d.e", None).full_name == "a-b/c_d.e"


def test_api_base_from_web_url_and_bad_urls():
    assert ForgejoForge.parse_web_url(WEB) == (API, "Karl/wiki")
    assert ForgejoForge.parse_web_url("http://localhost:3000/a-b/c_d.e") == (
        "http://localhost:3000/api/v1/repos/a-b/c_d.e", "a-b/c_d.e")
    assert ForgejoForge.parse_web_url("https://[::1]:3000/Karl/..wiki")[0] == (
        "https://[::1]:3000/api/v1/repos/Karl/..wiki")
    bad = [WEB + "/", WEB + ".git", "ftp://git.example/Karl/wiki", "https://git.example/Karl",
           "https://git.example/Karl/wiki/src/branch/main", "git.example/Karl/wiki",
           "https://spine:pa55word@git.example/Karl/wiki", "https://git.example/Karl/wiki?x=1",
           "https://git.example/Karl/wi ki", "",
           # The host: a port of digits only, no backslash or other characters, IPv6 in [].
           "https://git.example:abc/Karl/wiki", "https://git.example:/Karl/wiki",
           "https://git.example:\u0663\u0660/Karl/wiki", "https://git\\example/Karl/wiki",
           "https://git.exämple/Karl/wiki", "https://git.example%2F/Karl/wiki",
           "https://::1/Karl/wiki", "https://[::1/Karl/wiki",
           # "." and ".." are no names: the API base would climb out of /repos/.
           "https://git.example/../..", "https://git.example/Karl/..",
           "https://git.example/./wiki", "https://git.example/Karl/."]
    for value in bad:
        with pytest.raises(ValueError, match=re.escape("http(s)://host/owner/repo")) as exc_info:
            ForgejoForge.parse_web_url(value)
        assert "pa55word" not in str(exc_info.value)
        with pytest.raises(ValueError):
            ForgejoForge(value, None, transport=_Transport())


def test_branch_rights_reads_protected_and_user_can_push():
    forge, transport = _forge(
        (200, {"name": "main", "protected": True, "user_can_push": False}),
        (200, {"name": "spine/wiki", "protected": False, "user_can_push": True}))
    assert forge.branch_rights("main") == (True, False)
    assert forge.branch_rights("spine/wiki") == (False, True)
    assert transport.calls == [("GET", f"{API}/branches/main", None),
                               ("GET", f"{API}/branches/spine/wiki", None)]
    # An answer without the two booleans fails loud instead of guessing.
    for answer in ({"protected": "yes", "user_can_push": True}, {"protected": True}, [], None):
        forge, _ = _forge((200, answer))
        with pytest.raises(ForgeError, match=r"^Forgejo API GET /api/v1/repos/Karl/wiki/"
                                             r"branches/main: .*protected.*user_can_push"):
            forge.branch_rights("main")


_REPO = {"empty": False, "permissions": {"admin": False, "push": True, "pull": True}}


def test_branch_rights_of_a_missing_branch():
    """The forge answers 404 for a branch that does not exist, and also for one in a repository
    the token cannot see: only once the repository is there is it a missing branch, which the
    token's user may push to as far as it may push to the repository."""
    read_only = {**_REPO, "empty": True,
                 "permissions": {"admin": False, "push": False, "pull": True}}
    forge, transport = _forge((404, {"message": "branch does not exist [name: dev]"}),
                              (200, _REPO), (404, None), (200, {**_REPO, "empty": True}),
                              (404, None), (200, read_only))
    assert forge.branch_rights("dev") == (False, True)
    assert forge.branch_rights("dev") == (False, True)
    assert forge.branch_rights("dev") == (False, False)
    assert transport.calls == [("GET", f"{API}/branches/dev", None), ("GET", API, None)] * 3
    # Any other error status is an error, not a missing branch.
    forge, transport = _forge((403, {"message": "forbidden"}))
    with pytest.raises(ForgeError, match="HTTP 403"):
        forge.branch_rights("main")
    assert len(transport.calls) == 1


def test_branch_rights_in_a_repository_the_token_cannot_see():
    forge, transport = _forge((404, {"message": "Not Found"}), (404, {"message": "Not Found"}))
    with pytest.raises(RepositoryNotFound, match=re.escape(
            "the forge shows no repository Karl/wiki to this token (HTTP 404: ")):
        forge.branch_rights("main")
    assert transport.calls == [("GET", f"{API}/branches/main", None), ("GET", API, None)]


def test_branch_rights_of_a_missing_branch_without_a_token():
    """Anonymous, a 404 cannot tell a missing branch from a repository the forge shows only to
    a user, and git pushes with the user's own credentials: (False, True), as for a missing
    branch, without asking further."""
    forge, transport = _forge((404, {"message": "Not Found"}), token=None)
    assert forge.branch_rights("main") == (False, True)
    assert transport.calls == [("GET", f"{API}/branches/main", None)]


def test_has_branch_asks_for_the_branch_by_name():
    forge, transport = _forge((200, {"name": "spine/wiki", "protected": False}),
                              (404, {"message": "branch does not exist"}))
    assert forge.has_branch("spine/wiki") is True
    assert forge.has_branch("dev") is False
    assert transport.calls == [("GET", f"{API}/branches/spine/wiki", None),
                               ("GET", f"{API}/branches/dev", None)]
    forge, _ = _forge((500, None))
    with pytest.raises(ForgeError, match=r"branches/main: HTTP 500$"):
        forge.has_branch("main")


def test_repository_reads_empty_and_the_push_permission():
    forge, transport = _forge(
        (200, _REPO), (200, {**_REPO, "empty": True,
                             "permissions": {"admin": False, "push": False, "pull": True}}))
    assert forge.repository() == (False, True)
    assert forge.repository() == (True, False)
    assert transport.calls == [("GET", API, None)] * 2
    # An answer without the two booleans fails loud instead of guessing.
    for answer in ({"empty": "no", "permissions": {"push": True}}, {"empty": False},
                   {"empty": False, "permissions": {"push": 1}},
                   {"empty": False, "permissions": None}, [], None):
        forge, _ = _forge((200, answer))
        with pytest.raises(ForgeError, match=r"^Forgejo API GET /api/v1/repos/Karl/wiki: "
                                             r".*'empty'.*'permissions.push'"):
            forge.repository()


def test_a_repository_the_forge_does_not_show():
    """Forgejo answers 404 for a repository that does not exist and for one the token may not
    see: the message says both, and how to give a token when there is none."""
    forge, _ = _forge((404, {"message": f"Not Found {TOKEN}"}))
    with pytest.raises(RepositoryNotFound) as exc_info:
        forge.repository()
    assert str(exc_info.value) == ("the forge shows no repository Karl/wiki to this token "
                                   "(HTTP 404: it does not exist, or the token has no access)")
    assert isinstance(exc_info.value, ForgeError)
    forge, _ = _forge((404, None), token=None)
    with pytest.raises(RepositoryNotFound) as exc_info:
        forge.repository()
    assert str(exc_info.value) == ("the forge shows no repository Karl/wiki without a token "
                                   "(HTTP 404: it does not exist, or it is not public; set "
                                   "token_env or token_file)")
    # Any other error status is the forge's error, as for every call.
    forge, _ = _forge((401, {"message": "token is required"}))
    with pytest.raises(ForgeError) as exc_info:
        forge.repository()
    assert not isinstance(exc_info.value, RepositoryNotFound)
    assert str(exc_info.value) == ('Forgejo API GET /api/v1/repos/Karl/wiki: HTTP 401: '
                                   '{"message": "token is required"}')


def test_branches_lists_the_names():
    forge, transport = _forge((200, [{"name": "main"}, {"name": "spine/wiki"}]), (200, []))
    assert forge.branches() == ["main", "spine/wiki"]
    assert forge.branches() == []
    assert transport.calls == [("GET", f"{API}/branches?limit=50", None)] * 2
    for answer in ({"message": "?"}, [{"name": "main"}, {"commit": {}}], [{"name": 7}], None):
        forge, _ = _forge((200, answer))
        with pytest.raises(ForgeError, match=r"^Forgejo API GET /api/v1/repos/Karl/wiki/"
                                             r"branches\?limit=50: .*list of branches"):
            forge.branches()
    forge, _ = _forge((500, None))
    with pytest.raises(ForgeError, match=r"branches\?limit=50: HTTP 500$"):
        forge.branches()


# A branch's side of a pull request in the wiki's repository, and in a fork of it.
_HERE = {"id": 7, "full_name": "Karl/wiki"}
_FORK = {"id": 9, "full_name": "Eve/wiki"}


def _side(ref, repo=_HERE):
    return {"ref": ref, "repo": repo}


def test_find_pull_matches_head_and_base():
    pulls = [
        {"head": _side("spine/wiki"), "base": _side("dev"), "html_url": f"{WEB}/pulls/1"},
        {"head": _side("feature"), "base": _side("main"), "html_url": f"{WEB}/pulls/2"},
        {"head": None, "base": _side("main"), "html_url": f"{WEB}/pulls/3"},
        {"head": _side("spine/wiki"), "base": _side("main"), "html_url": f"{WEB}/pulls/4"},
        {"head": _side("spine/wiki"), "base": _side("main"), "html_url": f"{WEB}/pulls/5"},
    ]
    forge, transport = _forge((200, pulls), (200, []))
    assert forge.find_pull("spine/wiki", "main") == f"{WEB}/pulls/4"
    assert forge.find_pull("spine/wiki", "main") is None
    assert transport.calls == [("GET", f"{API}/pulls?state=open&limit=50", None)] * 2
    # Not a list, or a match without a URL: fail loud.
    forge, _ = _forge((200, {"message": "?"}))
    with pytest.raises(ForgeError, match=r"pulls\?state=open&limit=50: .*list"):
        forge.find_pull("spine/wiki", "main")
    forge, _ = _forge((200, [{"head": _side("x"), "base": _side("main"), "html_url": None}]))
    with pytest.raises(ForgeError, match="html_url"):
        forge.find_pull("x", "main")


def test_find_pull_takes_no_pull_request_from_a_fork():
    """A fork's branch named spine/<name> is not spine's: its pull request is never reused. The
    head must lie in the base's repository: the same id, or the same full_name."""
    fork = {"head": _side("spine/wiki", _FORK), "base": _side("main"),
            "html_url": f"{WEB}/pulls/1"}
    for pulls, found in (
            ([fork], None),
            ([{**fork, "head": _side("spine/wiki", None)}], None),           # fork deleted
            ([{**fork, "head": {"ref": "spine/wiki"}}], None),                 # no repo given
            ([fork, {**fork, "head": _side("spine/wiki"), "html_url": f"{WEB}/pulls/2"}],
             f"{WEB}/pulls/2"),
            ([{**fork, "head": _side("spine/wiki", {"id": 7})}], f"{WEB}/pulls/1"),
            ([{**fork, "head": _side("spine/wiki", {"full_name": "Karl/wiki"})}],
             f"{WEB}/pulls/1")):
        forge, _ = _forge((200, pulls))
        assert forge.find_pull("spine/wiki", "main") == found, pulls


def test_open_pull_posts_and_returns_the_url():
    forge, transport = _forge((201, {"number": 7, "html_url": f"{WEB}/pulls/7"}))
    url = forge.open_pull("spine/wiki", "main", "spine: wiki update", "3 chats, 1 page")
    assert url == f"{WEB}/pulls/7"
    assert transport.calls == [("POST", f"{API}/pulls",
                                {"head": "spine/wiki", "base": "main",
                                 "title": "spine: wiki update", "body": "3 chats, 1 page"})]
    forge, _ = _forge((201, {"number": 8}))
    with pytest.raises(ForgeError, match=r"^Forgejo API POST /api/v1/repos/Karl/wiki/pulls: "
                                         r".*html_url"):
        forge.open_pull("spine/wiki", "main", "t", "b")


def test_errors_name_status_and_path_but_never_the_token():
    # The body echoes the token (a misbehaving proxy, say), spans lines and is long.
    echo = {"message": f"invalid token {TOKEN}\nsee the docs", "detail": "x" * 600}
    forge, _ = _forge((401, echo), (502, "<html>\n  <body>Bad Gateway</body>\n</html>\n"),
                      (409, None))
    with pytest.raises(ForgeError) as exc_info:
        forge.open_pull("spine/wiki", "main", "t", "b")
    message = str(exc_info.value)
    assert message.startswith("Forgejo API POST /api/v1/repos/Karl/wiki/pulls: HTTP 401: ")
    assert "invalid token" in message and "see the docs" in message
    assert TOKEN not in message and TOKEN not in repr(exc_info.value)
    assert "\n" not in message
    assert len(message.split("HTTP 401: ", 1)[1]) <= 300
    # A body that is not JSON comes as text, also on one line; no body, no excerpt.
    with pytest.raises(ForgeError) as exc_info:
        forge.find_pull("spine/wiki", "main")
    assert str(exc_info.value) == ("Forgejo API GET /api/v1/repos/Karl/wiki/pulls?state=open"
                                   "&limit=50: HTTP 502: <html> <body>Bad Gateway</body> </html>")
    with pytest.raises(ForgeError) as exc_info:
        forge.branch_rights("main")
    assert str(exc_info.value) == "Forgejo API GET /api/v1/repos/Karl/wiki/branches/main: HTTP 409"


def test_a_token_that_is_not_one_word_is_refused_without_showing_it():
    for token in (f"token {TOKEN}", f"{TOKEN}\nx", f"{TOKEN}\x00", f"{TOKEN}ä"):
        with pytest.raises(ValueError, match="printable ASCII") as exc_info:
            ForgejoForge(WEB, token, transport=_Transport())
        assert TOKEN not in str(exc_info.value)
    with pytest.raises(ValueError, match="printable ASCII"):
        ForgejoForge(WEB, "", transport=_Transport())


def test_read_token_from_env_and_file(tmp_path, monkeypatch):
    assert read_token(None, None) is None
    monkeypatch.setenv("SPINE_FORGE_TOKEN", f"  {TOKEN}\n")
    assert read_token("SPINE_FORGE_TOKEN", None) == TOKEN
    monkeypatch.setenv("SPINE_FORGE_TOKEN", " \n")
    with pytest.raises(ValueError, match=r"^token_env SPINE_FORGE_TOKEN is not set$"):
        read_token("SPINE_FORGE_TOKEN", None)
    monkeypatch.delenv("SPINE_FORGE_TOKEN")
    with pytest.raises(ValueError, match=r"^token_env SPINE_FORGE_TOKEN is not set$"):
        read_token("SPINE_FORGE_TOKEN", None)

    path = tmp_path / ".forgejo-token"
    path.write_text(f"\n {TOKEN} \n")
    assert read_token(None, str(path)) == TOKEN
    path.write_text(" \n")
    with pytest.raises(ValueError,
                       match=f"^{re.escape(f'the token file {str(path)!r} is empty')}$"):
        read_token(None, str(path))
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="^" + re.escape(
            f"the token file {str(missing)!r} cannot be read (No such file or directory)") + "$"):
        read_token(None, str(missing))
    with pytest.raises(ValueError, match="^" + re.escape(
            f"the token file {str(tmp_path)!r} cannot be read (Is a directory)") + "$"):
        read_token(None, str(tmp_path))
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ValueError, match=re.escape("cannot be read (not UTF-8 text)")):
        read_token(None, str(path))

    # More than one word (a pasted "token abc", a second line) is no token; it is not shown.
    path.write_text(f"{TOKEN}\nsecond line\n")
    with pytest.raises(ValueError, match="^" + re.escape(
            f"the token file {str(path)!r} does not hold a token")) as exc_info:
        read_token(None, str(path))
    assert TOKEN not in str(exc_info.value)
    monkeypatch.setenv("SPINE_FORGE_TOKEN", f"token {TOKEN}")
    with pytest.raises(ValueError, match=r"^token_env SPINE_FORGE_TOKEN does not hold a token"):
        read_token("SPINE_FORGE_TOKEN", None)
    with pytest.raises(ValueError, match=r"^token_env or token_file, not both$"):
        read_token("SPINE_FORGE_TOKEN", str(path))


def test_forgejo_web_url_rules_unchanged():
    """A sub-path (a GitLab subgroup) is no Forgejo repository; the message does not repeat it."""
    with pytest.raises(ValueError, match=re.escape("http(s)://host/owner/repo")) as exc_info:
        ForgejoForge.parse_web_url("https://h/g/s/p")
    assert "g/s/p" not in str(exc_info.value)


def test_error_prefix_names_the_forge():
    with pytest.raises(ForgeError) as exc_info:
        _forge((500, {"message": "internal"}))[0].repository()
    assert str(exc_info.value).startswith("Forgejo API GET /api/v1/repos/")


def test_forges_registry():
    assert FORGES == {"forgejo": ForgejoForge}


# The default transport: urllib's real opener runs (redirect handling, error processing); only
# the socket level is stubbed, so no test makes a network call.

class _BrokenBody(io.BytesIO):
    """A response body whose reading fails, as a connection timing out mid-answer."""

    def __init__(self, error):
        super().__init__()
        self._error = error

    def read(self, *args):
        raise self._error


def _stub_https(monkeypatch, *answers):
    """Each HTTPS request gets the next of `answers`: (status, body, headers), the body as bytes,
    str or JSON-able value, or an exception that reading the body raises. Returns the list of
    requests seen."""
    seen = []

    def https_open(handler, req):
        seen.append(req)
        if len(seen) > len(answers):
            raise AssertionError("_stub_https: no answer left")
        status, body, headers = answers[len(seen) - 1]
        if isinstance(body, BaseException):
            fp = _BrokenBody(body)
        elif isinstance(body, str):
            fp = io.BytesIO(body.encode("utf-8"))
        elif isinstance(body, bytes):
            fp = io.BytesIO(body)
        else:
            fp = io.BytesIO(json.dumps(body).encode("utf-8"))
        message = http.client.HTTPMessage()
        for name, value in headers.items():
            message[name] = value
        resp = urllib.response.addinfourl(fp, message, req.full_url, status)
        resp.msg = http.client.responses.get(status, "")
        return resp

    def http_open(handler, req):
        raise AssertionError("plain http in a test")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    return seen


def test_default_transport_sends_token_json_and_timeout(monkeypatch):
    seen = _stub_https(monkeypatch,
                       (201, {"html_url": f"{WEB}/pulls/9"}, {}),
                       (200, {"protected": False, "user_can_push": True}, {}))
    forge = ForgejoForge(WEB, TOKEN)
    assert forge.open_pull("spine/wiki", "main", "t", "b") == f"{WEB}/pulls/9"
    req = seen[0]
    assert req.get_method() == "POST" and req.full_url == f"{API}/pulls"
    assert req.get_header("Authorization") == f"token {TOKEN}"
    assert req.get_header("Accept") == "application/json"
    assert req.get_header("Content-type") == "application/json"
    assert json.loads(req.data) == {"head": "spine/wiki", "base": "main", "title": "t", "body": "b"}
    assert req.timeout == 15
    # Without a token there is no Authorization header; a GET has no body.
    assert ForgejoForge(WEB, None).branch_rights("main") == (False, True)
    assert not seen[1].has_header("Authorization") and seen[1].get_header("Authorization") is None
    assert seen[1].get_method() == "GET" and seen[1].data is None


def test_default_transport_refuses_redirects(monkeypatch):
    seen = _stub_https(monkeypatch,
                       (302, "", {"Location": "https://evil.example/api/v1/repos/Karl/wiki/pulls"}),
                       (201, {"html_url": "https://evil.example/pulls/1"}, {}))
    forge = ForgejoForge(WEB, TOKEN)
    with pytest.raises(ForgeError) as exc_info:
        forge.open_pull("spine/wiki", "main", "t", "b")
    assert len(seen) == 1    # the redirect target was never asked
    message = str(exc_info.value)
    assert message.startswith("Forgejo API POST /api/v1/repos/Karl/wiki/pulls: HTTP 302: ")
    assert "evil.example" in message and "not followed" in message
    assert TOKEN not in message


def test_default_transport_maps_http_errors_and_network_failures(monkeypatch):
    _stub_https(monkeypatch,
                (404, "", {}),                                  # empty body: a missing branch
                (200, _REPO, {}),                               # ... in a repository it shows
                (500, {"message": "internal"}, {}),             # JSON error body
                (503, "Service Unavailable\n", {}))             # text error body
    forge = ForgejoForge(WEB, TOKEN)
    assert forge.branch_rights("dev") == (False, True)
    with pytest.raises(ForgeError, match=r'^Forgejo API GET /api/v1/repos/Karl/wiki/branches/'
                                         r'main: HTTP 500: \{"message": "internal"\}$'):
        forge.branch_rights("main")
    with pytest.raises(ForgeError, match=r"HTTP 503: Service Unavailable$"):
        forge.find_pull("a", "main")

    # A failure below HTTP (DNS, refused, timeout) is a ForgeError too, without the token.
    for error, reason in (
            (urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")),
             "Connection refused"),
            (TimeoutError("timed out"), "timed out"),
            (http.client.RemoteDisconnected("Remote end closed connection"), "closed connection")):
        def https_open(handler, req, error=error):
            raise error
        monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
        with pytest.raises(ForgeError) as exc_info:
            forge.branch_rights("main")
        message = str(exc_info.value)
        assert message.startswith("Forgejo API GET /api/v1/repos/Karl/wiki/branches/main: ")
        assert reason in message and TOKEN not in message


def test_default_transport_maps_a_failure_while_reading_the_body(monkeypatch):
    # The body of an error status is read after urllib raised HTTPError; a failure there must
    # still be a ForgeError (Task 3 turns only ForgeError into publish_error), as for a 2xx body.
    for status in (500, 404, 200):
        for error, reason in ((TimeoutError("timed out"), "timed out"),
                              (http.client.IncompleteRead(b"par", 10), "IncompleteRead"),
                              (ConnectionResetError(54, "Connection reset by peer"), "reset")):
            _stub_https(monkeypatch, (status, error, {}))
            with pytest.raises(ForgeError) as exc_info:
                ForgejoForge(WEB, TOKEN).branch_rights("main")
            message = str(exc_info.value)
            assert message.startswith(
                "Forgejo API GET /api/v1/repos/Karl/wiki/branches/main: request failed (")
            assert reason in message and TOKEN not in message
