"""The forge that hosts a wiki (v2-wiki-team-app-design §5.5.4): edit and history links, the rights
on a branch and pull requests (GitLab: merge requests). FORGES lists the known types, Forgejo and
GitLab, as in Thalamus; `forge` in a wiki connection [wikis.<name>] names the entry.
The API goes over urllib, the token only in a header, and never into a message."""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Protocol

from spine.secret import is_secret_word, read_secret
from spine.wiki.anchors import Slug, gitlab_slug, slug

TIMEOUT = 15.0
EXCERPT_CHARS = 300
# The forge branch a wiki pulls and publishes when its connection names none.
DEFAULT_BRANCH = "main"
# The ways a wiki with a forge publishes (its sink's `mode`): push to its branch, or a pull request
# from spine/<name>.
MODES = ("direct_write", "pr_only")
# How it publishes, and how often it pushes while the forge's branch moves on, when its
# sink says nothing.
DEFAULT_MODE = "direct_write"
DEFAULT_PUSH_ATTEMPTS = 3

# (method, url, JSON body or None) -> (HTTP status, the parsed JSON answer)
Transport = Callable[[str, str, dict | None], tuple[int, object]]

# http(s)://host/owner/repo: no credentials, no ".git", no "/" at the end, no sub-path. The host
# is a name or an IPv6 address in [], with an optional port of digits; the owner and repo
# characters are the ones Forgejo allows in names ([0-9], not \d, which takes any Unicode digit).
_HOST = r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_NAME = r"[A-Za-z0-9_.-]+"
_WEB_URL = re.compile(rf"(https?)://({_HOST})/({_NAME})/({_NAME})")
# GitLab: http(s)://host/group[/subgroup…]/project, the same host and characters, two parts or
# more (the whole path is the project's).
_GITLAB_URL = re.compile(rf"(https?)://({_HOST})/({_NAME}(?:/{_NAME})+)")
# The GitLab role from which a member may push to an unprotected branch (Developer).
_GITLAB_DEVELOPER = 30


class ForgeError(Exception):
    """A forge API call failed. The message names the method, the path and the HTTP status (or
    the network failure), plus the start of the answer on one line; never a header or the
    token. (RepositoryNotFound says what its HTTP 404 means instead.)"""


class RepositoryNotFound(ForgeError):
    """The forge shows no repository at web_url: it does not exist, or the token (or, without
    one, an anonymous user) may not see it. The forge cannot tell which, nor can its HTTP 404."""


class Forge(Protocol):
    """A forge hosting the wiki repo. Links point at the forge's web pages; the API methods
    raise ForgeError on any failure."""

    # The repository's path in web_url (owner/repo; GitLab: group[/subgroup…]/project), which the
    # wiki repo's origin must be.
    full_name: str
    # The forge's rule of heading anchors (spine/wiki/anchors.py), by which the wiki's pages link
    # and check their headings: a staticmethod of the class.
    slug: Slug

    def edit_url(self, branch: str, path: str) -> str:
        """The web page that edits `path` (relative to the repo) on `branch`."""
        ...

    def history_url(self, branch: str, path: str) -> str:
        """The web page with the commits that changed `path` on `branch`."""
        ...

    def repository(self) -> tuple[bool, bool]:
        """(empty, user_can_push) of the repository for the token's user: whether it has no
        commit yet, and whether the user may push to it. Best effort: the user's permission on
        the repository, not the token's scopes, which the API does not show. A repository the
        forge does not show is a RepositoryNotFound."""
        ...

    def has_branch(self, branch: str) -> bool:
        """Whether the repository has `branch`, asked for by name. Ask repository first where
        the forge answers "not found" also for a repository the token cannot see."""
        ...

    def branches(self) -> list[str]:
        """The names of the repository's branches (one page of the forge's listing)."""
        ...

    def branch_rights(self, branch: str) -> tuple[bool, bool]:
        """(protected, user_can_push) of `branch` for the token's user. A missing branch is not
        protected; with a token it is asked of the repository (repository: its RepositoryNotFound
        when the forge does not show it, else the user's right to push to it), without one it is
        (False, True): the answer is an anonymous user's, which git's own credentials may
        outdo."""
        ...

    def find_pull(self, head: str, base: str) -> str | None:
        """The web URL of an open pull request from `head` into `base`, or None."""
        ...

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        """Opens a pull request from `head` into `base` and returns its web URL."""
        ...


def clone_url(web_url: str) -> str:
    """What git clones, fetches and pushes for the wiki connection of `web_url`: the repository's
    page + ".git", the https form Forgejo and GitLab give (the shared contract with Thalamus,
    whose clone_url derives it by the same rule). One function, so every place agrees, and the
    tests' seam: they replace spine.config.clone_url to clone a local repository."""
    return f"{web_url}.git"


def token_hint(token_source: str) -> str:
    """The hint at the forge token that every message about a refused or blind token ends with:
    `check the token in <token_source>` ("token_env NAME" or "token_file PATH"), or, for ""
    (no token), `no token configured: set token_env or token_file`. Never the token."""
    if token_source:
        return f"check the token in {token_source}"
    return "no token configured: set token_env or token_file"


def read_token(token_env: str | None, token_file: str | None) -> str | None:
    """The forge token from the environment variable `token_env` or the file `token_file`,
    without surrounding whitespace; None when neither is set. A missing, empty or unreadable
    source is a ValueError naming the source, never the token (read_secret)."""
    return read_secret("token", token_env, token_file)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect, so the token never follows one to another host: the 3xx answer
    becomes an HTTPError."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


# The default HTTP handlers, with _NoRedirect in place of the redirect handler.
_OPENER = urllib.request.build_opener(_NoRedirect)


def _where_in(name: str, method: str, url: str) -> str:
    """'Forgejo API GET /api/v1/repos/o/r/...' for messages, with the forge's `name`: the URL's
    path and query, no host."""
    parts = urllib.parse.urlsplit(url)
    return f"{name} API {method} {parts.path}{'?' + parts.query if parts.query else ''}"


def _parse(raw: bytes) -> object:
    """The answer's JSON; its text when it is not JSON (an error page); None when empty."""
    text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


class _RestForge:
    """What the forge classes share: the address check of the class at construction, the token,
    and the HTTP below the API calls. A subclass sets NAME (the forge's name in a message, as in
    "Forgejo API GET /api/v1/repos/o/r: HTTP 500"), parse_web_url (its addresses: the API base
    and `full_name` of a web_url, a ValueError for any other), _auth_header (the header that
    carries the token), _PUSH_FIELD (the boolean of a branch's answer that says whether the user
    may push to it), _branch_url, _branches_url and repository; has_branch, branches and
    branch_rights are the same on both forges. `transport(method, url, body)` returns (status,
    parsed JSON) for every HTTP status and is injectable for tests; the default goes over urllib
    with a 15 s timeout, without following redirects, and sends the token in _auth_header when
    there is one. Every failure is a ForgeError that names the method, the path (no host) and
    the HTTP status (or the network failure), plus the start of the answer with the token blanked
    out."""

    NAME: str
    _PUSH_FIELD: str

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, full_name) of the repository address `web_url`; a ValueError that does
        not repeat the value (which might hold credentials) for an address of another form."""
        raise NotImplementedError

    @staticmethod
    def _auth_header(token: str) -> tuple[str, str]:
        """(name, value) of the request header that carries `token`."""
        raise NotImplementedError

    def _branch_url(self, branch: str) -> str:
        """The API URL of `branch`."""
        raise NotImplementedError

    def _branches_url(self) -> str:
        """The API URL of one page of the repository's branches, as large as the forge allows."""
        raise NotImplementedError

    def repository(self) -> tuple[bool, bool]:
        """See Forge.repository."""
        raise NotImplementedError

    def __init__(self, web_url: str, token: str | None, *,
                 transport: Transport | None = None):
        self._api, self.full_name = self.parse_web_url(web_url)
        self._web = web_url
        if token is not None and not is_secret_word(token):
            raise ValueError("the forge token is not one word of printable ASCII")
        self._token = token
        self._transport = transport or self._http

    # -- API shared by the forges --------------------------------------------------------------

    def has_branch(self, branch: str) -> bool:
        """GET the branch by name: True for 2xx, False for 404 (which the forge answers for any
        branch of a repository the token cannot see, too); any other status is a ForgeError."""
        url = self._branch_url(branch)
        status, data = self._transport("GET", url, None)
        if status == 404:
            return False
        self._check("GET", url, status, data)
        return True

    def branches(self) -> list[str]:
        """Reads one page (_branches_url: at most 50 branches on Forgejo, its default maximum per
        page; 100 on GitLab, its maximum), in the forge's order. With more, the others go unseen:
        has_branch asks for one by name."""
        url = self._branches_url()
        status, data = self._transport("GET", url, None)
        self._check("GET", url, status, data)
        names = ([branch.get("name") if isinstance(branch, dict) else None for branch in data]
                 if isinstance(data, list) else None)
        if names is None or not all(isinstance(name, str) for name in names):
            raise ForgeError(f"{self._where('GET', url)}: the answer is not a list of branches")
        return names

    def branch_rights(self, branch: str) -> tuple[bool, bool]:
        """`protected` and _PUSH_FIELD of the branch's answer; an answer without these booleans
        is a ForgeError."""
        url = self._branch_url(branch)
        status, data = self._transport("GET", url, None)
        if status == 404:
            # No such branch (yet): nothing protects it. The forge answers 404 as well when the
            # token may not see the repository: with a token the branch is missing only in a
            # repository the forge shows (else RepositoryNotFound), and the user may push to it
            # as far as to the repository (an empty one stays so until the first push).
            # Anonymous, a 404 cannot tell, and git pushes with the user's own credentials.
            if self._token:
                return False, self.repository()[1]
            return False, True
        self._check("GET", url, status, data)
        fields = data if isinstance(data, dict) else {}
        rights = (fields.get("protected"), fields.get(self._PUSH_FIELD))
        if not all(isinstance(value, bool) for value in rights):
            raise ForgeError(f"{self._where('GET', url)}: the answer has no booleans 'protected' "
                             f"and '{self._PUSH_FIELD}'")
        return rights

    # -- HTTP ----------------------------------------------------------------------------------

    def _where(self, method: str, url: str) -> str:
        """'Forgejo API GET /api/v1/repos/o/r/...' (the forge's NAME) for messages."""
        return _where_in(self.NAME, method, url)

    def _check(self, method: str, url: str, status: int, data: object) -> None:
        """ForgeError for a status outside 2xx, with the start of the answer on one line."""
        if 200 <= status < 300:
            return
        excerpt = self._excerpt(data)
        raise ForgeError(f"{self._where(method, url)}: HTTP {status}"
                         + (f": {excerpt}" if excerpt else ""))

    def _excerpt(self, data: object) -> str:
        """The answer on one line, at most EXCERPT_CHARS long; a token in it (an echoing proxy)
        is blanked out."""
        if data is None:
            return ""
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        if self._token:
            text = text.replace(self._token, "<token>")
        text = " ".join(text.split())
        return text if len(text) <= EXCERPT_CHARS else text[:EXCERPT_CHARS - 1] + "…"

    def _not_found(self) -> RepositoryNotFound:
        """The HTTP 404 of the repository itself, which a forge answers for a repository that does
        not exist and for one the token (or an anonymous user) may not see alike: says both and,
        without a token, how to give one."""
        if self._token:
            return RepositoryNotFound(
                f"the forge shows no repository {self.full_name} to this token (HTTP 404: it "
                f"does not exist, or the token has no access)")
        return RepositoryNotFound(
            f"the forge shows no repository {self.full_name} without a token (HTTP 404: it does "
            f"not exist, or it is not public; {token_hint('')})")

    def _link(self, method: str, url: str, data: object, field: str) -> str:
        """The non-empty string `field` of the answer `data` (the web URL of a pull request, say);
        its absence is a ForgeError."""
        link = data.get(field) if isinstance(data, dict) else None
        if not isinstance(link, str) or not link:
            raise ForgeError(f"{self._where(method, url)}: the answer has no {field}")
        return link

    def _http(self, method: str, url: str, body: dict | None) -> tuple[int, object]:
        """The default transport: one request, (status, parsed answer) for every HTTP status. A
        refused redirect and a failure below HTTP (DNS, refused, timeout, also while reading an
        answer or an error body) are a ForgeError."""
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self._token:
            # Unredirected: never copied onto a follow-up request (none is made anyway).
            req.add_unredirected_header(*self._auth_header(self._token))
        try:
            return _send(req, self.NAME)
        except (OSError, http.client.HTTPException) as exc:
            # URLError wraps a failure while connecting (DNS, refused, TLS); one while reading
            # (a timeout, a dropped connection) comes as is.
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            detail = str(reason) or type(reason).__name__    # e.g. a bare TimeoutError()
            raise ForgeError(f"{self._where(method, url)}: request failed ({detail})") from None


class ForgejoForge(_RestForge):
    """Forgejo (and Gitea). `web_url` is the repository's address https://host/owner/repo
    (`full_name` owner/repo); the API lives at https://host/api/v1/repos/owner/repo.
    `transport(method, url, body)` returns (status, parsed JSON) for every HTTP status and is
    injectable for tests; the default goes over urllib with a 15 s timeout, without following
    redirects, and sends `Authorization: token …` when there is a token."""

    NAME = "Forgejo"
    _PUSH_FIELD = "user_can_push"
    slug = staticmethod(slug)

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, owner/repo) of a repository address http(s)://host/owner/repo.
        Anything else (a trailing "/", ".git", credentials, a sub-path, another scheme, a bad
        host or port, "." or ".." as a name) is a ValueError; the message does not repeat the
        value, which might hold credentials."""
        match = _WEB_URL.fullmatch(web_url)
        # "." and ".." would make the API base climb out of /repos/.
        if (match is None or match.group(4).endswith(".git")
                or {match.group(3), match.group(4)} & {".", ".."}):
            raise ValueError("web_url must be the repository's address http(s)://host/owner/repo "
                             "(no credentials, no '.git', no '/' at the end)")
        scheme, host, owner, repo = match.groups()
        return f"{scheme}://{host}/api/v1/repos/{owner}/{repo}", f"{owner}/{repo}"

    @staticmethod
    def _auth_header(token: str) -> tuple[str, str]:
        return "Authorization", f"token {token}"

    # -- links ---------------------------------------------------------------------------------

    def edit_url(self, branch: str, path: str) -> str:
        return f"{self._web}/_edit/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    def history_url(self, branch: str, path: str) -> str:
        return (f"{self._web}/commits/branch/{urllib.parse.quote(branch)}/"
                f"{urllib.parse.quote(path)}")

    # -- API -----------------------------------------------------------------------------------

    def repository(self) -> tuple[bool, bool]:
        """From `empty` and `permissions.push` of GET /repos/<owner>/<repo>; an answer without
        these booleans is a ForgeError. Forgejo answers 404 for a repository that does not
        exist and for one the token may not see alike: a RepositoryNotFound that says both (and,
        without a token, how to give one)."""
        url = self._api
        status, data = self._transport("GET", url, None)
        if status == 404:
            raise self._not_found()
        self._check("GET", url, status, data)
        fields = data if isinstance(data, dict) else {}
        permissions = fields.get("permissions")
        push = permissions.get("push") if isinstance(permissions, dict) else None
        found = (fields.get("empty"), push)
        if not all(isinstance(value, bool) for value in found):
            raise ForgeError(f"{self._where('GET', url)}: the answer has no booleans 'empty' and "
                             f"'permissions.push'")
        return found

    def find_pull(self, head: str, base: str) -> str | None:
        """Only a pull request whose head lies in the base's repository: a fork's branch of the
        same name is not spine's. Reads one page: at most 50 open pull requests (Forgejo's
        default maximum per page), in the forge's default order. With more open ones, a match
        beyond them goes unseen."""
        url = f"{self._api}/pulls?state=open&limit=50"
        status, data = self._transport("GET", url, None)
        self._check("GET", url, status, data)
        if not isinstance(data, list):
            raise ForgeError(
                f"{self._where('GET', url)}: the answer is not a list of pull requests")
        for pull in data:
            if (_ref(pull, "head") == head and _ref(pull, "base") == base
                    and _same_repo(pull)):
                return self._link("GET", url, pull, "html_url")
        return None

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        url = f"{self._api}/pulls"
        status, data = self._transport(
            "POST", url, {"head": head, "base": base, "title": title, "body": body})
        self._check("POST", url, status, data)
        return self._link("POST", url, data, "html_url")

    # -- helpers -------------------------------------------------------------------------------

    def _branch_url(self, branch: str) -> str:
        """The API URL of `branch`; "/" stays as is: Forgejo takes a branch name with slashes in
        this path."""
        return f"{self._api}/branches/{urllib.parse.quote(branch)}"

    def _branches_url(self) -> str:
        return f"{self._api}/branches?limit=50"


class GitLabForge(_RestForge):
    """GitLab (gitlab.com and self-hosted). `web_url` is the project's address
    https://host/group[/subgroup…]/project (`full_name` the whole path); the API lives at
    https://host/api/v4/projects/<the path, "/" as %2F>. A pull request is a merge request. The
    default transport sends `PRIVATE-TOKEN: …` when there is a token."""

    NAME = "GitLab"
    _PUSH_FIELD = "can_push"
    slug = staticmethod(gitlab_slug)

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, the project's path) of a project address
        http(s)://host/group[/subgroup…]/project. Anything else (one part only, a trailing "/",
        ".git", credentials, another scheme, a bad host or port, ".", ".." or "-" as a part) is
        a ValueError; the message does not repeat the value, which might hold credentials."""
        match = _GITLAB_URL.fullmatch(web_url)
        # "." and ".." are no names; GitLab reserves "-" for its own pages (/-/edit/…).
        if (match is None or match.group(3).endswith(".git")
                or set(match.group(3).split("/")) & {".", "..", "-"}):
            raise ValueError("web_url must be the project's address "
                             "http(s)://host/group[/subgroup…]/project "
                             "(no credentials, no '.git', no '/' at the end)")
        scheme, host, path = match.groups()
        return (f"{scheme}://{host}/api/v4/projects/{urllib.parse.quote(path, safe='')}",
                path)

    @staticmethod
    def _auth_header(token: str) -> tuple[str, str]:
        return "PRIVATE-TOKEN", token

    # -- links ---------------------------------------------------------------------------------

    def edit_url(self, branch: str, path: str) -> str:
        return f"{self._web}/-/edit/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    def history_url(self, branch: str, path: str) -> str:
        return f"{self._web}/-/commits/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    # -- API -----------------------------------------------------------------------------------

    def repository(self) -> tuple[bool, bool]:
        """`empty_repo` of GET /projects/<path>; an answer without that boolean is a ForgeError.
        A 404 is a RepositoryNotFound as with Forgejo. The right to push, with a token: the
        user's role in the project is Developer or higher (_member_can_push); without one False,
        which no caller reads."""
        url = self._api
        status, data = self._transport("GET", url, None)
        if status == 404:
            raise self._not_found()
        self._check("GET", url, status, data)
        empty = data.get("empty_repo") if isinstance(data, dict) else None
        if not isinstance(empty, bool):
            raise ForgeError(f"{self._where('GET', url)}: the answer has no boolean 'empty_repo'")
        return empty, bool(self._token) and self._member_can_push()

    def find_pull(self, head: str, base: str) -> str | None:
        """The open merge requests from `head` into `base`, filtered by the forge and checked
        again here (source_branch, target_branch), so that a forge that ignores the filter cannot
        make another merge request count; only one from the project itself (source_project_id ==
        target_project_id): a fork's branch of the same name is not spine's. Reads one page of
        100."""
        query = urllib.parse.urlencode({"state": "opened", "source_branch": head,
                                        "target_branch": base, "per_page": 100})
        url = f"{self._api}/merge_requests?{query}"
        status, data = self._transport("GET", url, None)
        self._check("GET", url, status, data)
        if not isinstance(data, list):
            raise ForgeError(
                f"{self._where('GET', url)}: the answer is not a list of merge requests")
        for pull in data:
            if not isinstance(pull, dict):
                continue
            source = pull.get("source_project_id")
            if (pull.get("source_branch") == head and pull.get("target_branch") == base
                    and source is not None and source == pull.get("target_project_id")):
                return self._link("GET", url, pull, "web_url")
        return None

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        """`body` goes into the merge request's `description`; the answer's `web_url` returned."""
        url = f"{self._api}/merge_requests"
        status, data = self._transport(
            "POST", url,
            {"source_branch": head, "target_branch": base, "title": title, "description": body})
        self._check("POST", url, status, data)
        return self._link("POST", url, data, "web_url")

    # -- helpers -------------------------------------------------------------------------------

    def _branch_url(self, branch: str) -> str:
        """The API URL of `branch`, its name one path part ("/" as %2F)."""
        return f"{self._api}/repository/branches/{urllib.parse.quote(branch, safe='')}"

    def _branches_url(self) -> str:
        return f"{self._api}/repository/branches?{urllib.parse.urlencode({'per_page': 100})}"

    def _member_can_push(self) -> bool:
        """Whether the token's user (GET /user: its `id`) has the Developer role or higher in
        the project (GET /projects/<path>/members/all/<id>: `access_level`). members/all counts
        a membership inherited from a parent group, which the project's `permissions` does not
        show reliably. A 404 there: no member, False. An answer without the integer is a
        ForgeError."""
        user_url = f"{self._api.rsplit('/', 2)[0]}/user"    # .../api/v4/projects/<path>
        status, data = self._transport("GET", user_url, None)
        self._check("GET", user_url, status, data)
        user_id = _integer(data, "id")
        if user_id is None:
            raise ForgeError(f"{self._where('GET', user_url)}: the answer has no integer 'id'")
        url = f"{self._api}/members/all/{user_id}"
        status, data = self._transport("GET", url, None)
        if status == 404:
            return False
        self._check("GET", url, status, data)
        level = _integer(data, "access_level")
        if level is None:
            raise ForgeError(
                f"{self._where('GET', url)}: the answer has no integer 'access_level'")
        return level >= _GITLAB_DEVELOPER


def _send(req: urllib.request.Request, name: str) -> tuple[int, object]:
    """(status, parsed answer) of one request, also for an error status. A refused redirect is a
    ForgeError, its message naming the forge `name`. A failure below HTTP is raised as is, also one
    while reading an error status's body; `_http` maps them all. (Raised in an `except HTTPError`
    block of `_http` itself, the latter would escape the sibling `except` that maps them.)"""
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            return resp.status, _parse(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                target = exc.headers.get("Location") if exc.headers else None
                where = _where_in(name, req.get_method(), req.full_url)
                raise ForgeError(f"{where}: HTTP {exc.code}: a redirect to {target!r}, "
                                 f"not followed (check web_url)") from None
            return exc.code, _parse(exc.read())
        finally:
            exc.close()    # the error carries the open response body


def _ref(pull: object, side: str) -> object:
    """pull[side]["ref"] (the branch of a pull request's head or base), None when absent."""
    return _field(pull, side, "ref")


def _same_repo(pull: object) -> bool:
    """Whether the head of the pull request lies in the repository of its base: the same `id`
    or the same `full_name`. False when either is unknown (a fork that was deleted)."""
    head, base = _field(pull, "head", "repo"), _field(pull, "base", "repo")
    if not (isinstance(head, dict) and isinstance(base, dict)):
        return False
    return any(head.get(key) is not None and head.get(key) == base.get(key)
               for key in ("id", "full_name"))


def _integer(data: object, key: str) -> int | None:
    """data[key] when it is an integer (not a bool), else None."""
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _field(pull: object, side: str, key: str) -> object:
    """pull[side][key], None when absent."""
    branch = pull.get(side) if isinstance(pull, dict) else None
    return branch.get(key) if isinstance(branch, dict) else None


# A wiki connection's `forge` names the entry: Forgejo (and Gitea) or GitLab. Each entry is a
# class with a static parse_web_url, which config uses to check web_url.
FORGES: dict[str, type] = {"forgejo": ForgejoForge, "gitlab": GitLabForge}
