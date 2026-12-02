"""The forge that hosts a wiki (v2-wiki-team-app-design §5.5.4): edit and history links, the rights
on a branch and pull requests (GitLab: merge requests). What the forges share lives here: their
protocol, errors, the token and the HTTP below the API (RestForge). Each forge has a file of its
own in spine/wiki/forges/, whose FORGES lists the known types, as in Thalamus; `forge` in a wiki
connection [wikis.<name>] names the entry. The API goes over urllib, the token only in a header,
and never into a message."""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Protocol

from spine.secret import is_secret_word, read_secret
from spine.wiki.anchors import Slug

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

# The parts of a forge's web_url (spine/wiki/forges/): the host is a name or an IPv6 address in [],
# with an optional port of digits; a name has the characters the forges allow ([0-9], not \d,
# which takes any Unicode digit).
HOST = r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
NAME_PART = r"[A-Za-z0-9_.-]+"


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

    def view_url(self, branch: str, path: str) -> str:
        """The web page that shows `path` as it is on `branch`."""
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


class RestForge:
    """What the forge classes share: the address check of the class at construction, the token,
    and the HTTP below the API calls. A subclass sets NAME (the forge's name in a message, as in
    "Forgejo API GET /api/v1/repos/o/r: HTTP 500"), parse_web_url (its addresses: the API base
    and `full_name` of a web_url, a ValueError for any other), _auth_header (the header that
    carries the token), _branch_url, _branches_url and repository, and either _PUSH_FIELD (the
    boolean of a branch's answer that says whether the user may push to it: Forgejo, GitLab) or a
    branch_rights of its own (GitHub, whose branch answer has no such field); _EXTRA_HEADERS adds
    request headers of the forge's own (GitHub). has_branch and branches are the same on every
    forge, and so is branch_rights where the forge sets _PUSH_FIELD. `transport(method, url, body)` returns (status,
    parsed JSON) for every HTTP status and is injectable for tests; the default goes over urllib
    with a 15 s timeout, without following redirects, and sends the token in _auth_header when
    there is one. Every failure is a ForgeError that names the method, the path (no host) and
    the HTTP status (or the network failure), plus the start of the answer with the token blanked
    out."""

    NAME: str           # the forge's name on the pages and in messages
    ANCHORS: str        # the name of its anchor rule in wiki-schema.toml (Thalamus reads it)
    PULL_TERM: str      # what it calls a pull request: "pull_request" or "merge_request"
    _PUSH_FIELD: str    # Forgejo, GitLab; GitHub has its own branch_rights instead
    # Request headers of every API call besides the token's, (name, value) pairs.
    _EXTRA_HEADERS: tuple[tuple[str, str], ...] = ()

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
        page; 100 on GitLab and on GitHub, their maximum), in the forge's order. With more, the others go unseen:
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
        for name, value in self._EXTRA_HEADERS:    # a forge's own, which may replace Accept
            req.add_header(name, value)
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


def ref(pull: object, side: str) -> object:
    """pull[side]["ref"] (the branch of a pull request's head or base), None when absent."""
    return field(pull, side, "ref")


def same_repo(pull: object) -> bool:
    """Whether the head of the pull request lies in the repository of its base: the same `id`
    or the same `full_name`. False when either is unknown (a fork that was deleted)."""
    head, base = field(pull, "head", "repo"), field(pull, "base", "repo")
    if not (isinstance(head, dict) and isinstance(base, dict)):
        return False
    return any(head.get(key) is not None and head.get(key) == base.get(key)
               for key in ("id", "full_name"))


def integer(data: object, key: str) -> int | None:
    """data[key] when it is an integer (not a bool), else None."""
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def field(pull: object, side: str, key: str) -> object:
    """pull[side][key], None when absent."""
    branch = pull.get(side) if isinstance(pull, dict) else None
    return branch.get(key) if isinstance(branch, dict) else None
