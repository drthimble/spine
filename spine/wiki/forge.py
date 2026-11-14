"""The forge that hosts a wiki (spec §5.5.4): edit and history links, the rights on a branch and
pull requests. FORGES lists the known types, as in the knowledge-proxy; `[[sink]] forge` names
the entry. The API goes over urllib, the token only in a header, and never into a message."""
from __future__ import annotations

import http.client
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Protocol

TIMEOUT = 15.0
EXCERPT_CHARS = 300
# The forge branch a wiki pulls and publishes when its [[sink]] names none.
DEFAULT_BRANCH = "main"
# The ways a wiki with a forge publishes (`[[sink]] mode`): push to its branch, or a pull request
# from spine/<name>.
MODES = ("direct_write", "pr_only")

# (method, url, JSON body or None) -> (HTTP status, the parsed JSON answer)
Transport = Callable[[str, str, dict | None], tuple[int, object]]

# http(s)://host/owner/repo: no credentials, no ".git", no "/" at the end, no sub-path. The host
# is a name or an IPv6 address in [], with an optional port of digits; the owner and repo
# characters are the ones Forgejo allows in names ([0-9], not \d, which takes any Unicode digit).
_HOST = r"(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]+)?"
_NAME = r"[A-Za-z0-9_.-]+"
_WEB_URL = re.compile(rf"(https?)://({_HOST})/({_NAME})/({_NAME})")


class ForgeError(Exception):
    """A forge API call failed. The message names the method, the path and the HTTP status (or
    the network failure), plus the start of the answer on one line; never a header or the
    token."""


class Forge(Protocol):
    """A forge hosting the wiki repo. Links point at the forge's web pages; the API methods
    raise ForgeError on any failure."""

    # The repository as owner/repo (web_url's), which the wiki repo's origin must be.
    full_name: str

    def edit_url(self, branch: str, path: str) -> str:
        """The web page that edits `path` (relative to the repo) on `branch`."""
        ...

    def history_url(self, branch: str, path: str) -> str:
        """The web page with the commits that changed `path` on `branch`."""
        ...

    def branch_rights(self, branch: str) -> tuple[bool, bool]:
        """(protected, user_can_push) of `branch` for the token's user; a missing branch is
        (False, True)."""
        ...

    def find_pull(self, head: str, base: str) -> str | None:
        """The web URL of an open pull request from `head` into `base`, or None."""
        ...

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        """Opens a pull request from `head` into `base` and returns its web URL."""
        ...


def parse_web_url(web_url: str) -> tuple[str, str]:
    """(the API base, web_url) of a repository address http(s)://host/owner/repo. Anything else
    (a trailing "/", ".git", credentials, a sub-path, another scheme, a bad host or port, "." or
    ".." as a name) is a ValueError; the message does not repeat the value, which might hold
    credentials."""
    match = _WEB_URL.fullmatch(web_url)
    # "." and ".." would make the API base climb out of /repos/.
    if (match is None or match.group(4).endswith(".git")
            or {match.group(3), match.group(4)} & {".", ".."}):
        raise ValueError("web_url must be the repository's address http(s)://host/owner/repo "
                         "(no credentials, no '.git', no '/' at the end)")
    scheme, host, owner, repo = match.groups()
    return f"{scheme}://{host}/api/v1/repos/{owner}/{repo}", web_url


def _is_token(token: str) -> bool:
    """One word of printable ASCII. Anything else would break the Authorization header, and
    http.client would then quote the header value, token included, in its error."""
    return bool(token) and token.isascii() and token.isprintable() and " " not in token


def read_token(token_env: str | None, token_file: str | None) -> str | None:
    """The forge token from the environment variable `token_env` or the file `token_file`,
    without surrounding whitespace; None when neither is set. A missing, empty or unreadable
    source is a ValueError naming the source, never the token."""
    if token_env is not None and token_file is not None:
        raise ValueError("token_env or token_file, not both")
    if token_env is not None:
        token = os.environ.get(token_env, "").strip()
        if not token:
            raise ValueError(f"token_env {token_env} is not set")
        source = f"token_env {token_env}"
    elif token_file is not None:
        try:
            with open(token_file, encoding="utf-8") as fh:
                token = fh.read().strip()
        except UnicodeDecodeError:
            raise ValueError(
                f"the token file {token_file!r} cannot be read (not UTF-8 text)") from None
        except OSError as exc:
            raise ValueError(f"the token file {token_file!r} cannot be read "
                             f"({exc.strerror or type(exc).__name__})") from None
        if not token:
            raise ValueError(f"the token file {token_file!r} is empty")
        source = f"the token file {token_file!r}"
    else:
        return None
    if not _is_token(token):
        raise ValueError(f"{source} does not hold a token (one word of printable ASCII)")
    return token


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect, so the token never follows one to another host: the 3xx answer
    becomes an HTTPError."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


# The default HTTP handlers, with _NoRedirect in place of the redirect handler.
_OPENER = urllib.request.build_opener(_NoRedirect)


def _where(method: str, url: str) -> str:
    """'Forgejo API GET /api/v1/repos/o/r/...' for messages: the URL's path and query, no host."""
    parts = urllib.parse.urlsplit(url)
    return f"Forgejo API {method} {parts.path}{'?' + parts.query if parts.query else ''}"


def _parse(raw: bytes) -> object:
    """The answer's JSON; its text when it is not JSON (an error page); None when empty."""
    text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


class ForgejoForge:
    """Forgejo (and Gitea). `web_url` is the repository's address https://host/owner/repo
    (`full_name` owner/repo); the API lives at https://host/api/v1/repos/owner/repo.
    `transport(method, url, body)` returns (status, parsed JSON) for every HTTP status and is
    injectable for tests; the default goes over urllib with a 15 s timeout, without following
    redirects, and sends `Authorization: token …` when there is a token."""

    def __init__(self, web_url: str, token: str | None, *,
                 transport: Transport | None = None):
        self._api, self._web = parse_web_url(web_url)
        self.full_name = "/".join(web_url.rsplit("/", 2)[1:])
        if token is not None and not _is_token(token):
            raise ValueError("the forge token is not one word of printable ASCII")
        self._token = token
        self._transport = transport or self._http

    # -- links ---------------------------------------------------------------------------------

    def edit_url(self, branch: str, path: str) -> str:
        return f"{self._web}/_edit/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    def history_url(self, branch: str, path: str) -> str:
        return (f"{self._web}/commits/branch/{urllib.parse.quote(branch)}/"
                f"{urllib.parse.quote(path)}")

    # -- API -----------------------------------------------------------------------------------

    def branch_rights(self, branch: str) -> tuple[bool, bool]:
        # "/" stays as is: Forgejo takes a branch name with slashes in this path.
        url = f"{self._api}/branches/{urllib.parse.quote(branch)}"
        status, data = self._transport("GET", url, None)
        if status == 404:
            return False, True    # no such branch (yet): nothing protects it
        self._check("GET", url, status, data)
        fields = data if isinstance(data, dict) else {}
        rights = (fields.get("protected"), fields.get("user_can_push"))
        if not all(isinstance(value, bool) for value in rights):
            raise ForgeError(f"{_where('GET', url)}: the answer has no booleans 'protected' "
                             f"and 'user_can_push'")
        return rights

    def find_pull(self, head: str, base: str) -> str | None:
        """Only a pull request whose head lies in the base's repository: a fork's branch of the
        same name is not spine's. Reads one page: at most 50 open pull requests (Forgejo's
        default maximum per page), in the forge's default order. With more open ones, a match
        beyond them goes unseen."""
        url = f"{self._api}/pulls?state=open&limit=50"
        status, data = self._transport("GET", url, None)
        self._check("GET", url, status, data)
        if not isinstance(data, list):
            raise ForgeError(f"{_where('GET', url)}: the answer is not a list of pull requests")
        for pull in data:
            if (_ref(pull, "head") == head and _ref(pull, "base") == base
                    and _same_repo(pull)):
                return self._html_url("GET", url, pull)
        return None

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        url = f"{self._api}/pulls"
        status, data = self._transport(
            "POST", url, {"head": head, "base": base, "title": title, "body": body})
        self._check("POST", url, status, data)
        return self._html_url("POST", url, data)

    # -- helpers -------------------------------------------------------------------------------

    def _check(self, method: str, url: str, status: int, data: object) -> None:
        """ForgeError for a status outside 2xx, with the start of the answer on one line."""
        if 200 <= status < 300:
            return
        excerpt = self._excerpt(data)
        raise ForgeError(f"{_where(method, url)}: HTTP {status}"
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

    @staticmethod
    def _html_url(method: str, url: str, data: object) -> str:
        html_url = data.get("html_url") if isinstance(data, dict) else None
        if not isinstance(html_url, str) or not html_url:
            raise ForgeError(f"{_where(method, url)}: the answer has no html_url")
        return html_url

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
            req.add_unredirected_header("Authorization", f"token {self._token}")
        try:
            return _send(req)
        except (OSError, http.client.HTTPException) as exc:
            # URLError wraps a failure while connecting (DNS, refused, TLS); one while reading
            # (a timeout, a dropped connection) comes as is.
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            detail = str(reason) or type(reason).__name__    # e.g. a bare TimeoutError()
            raise ForgeError(f"{_where(method, url)}: request failed ({detail})") from None


def _send(req: urllib.request.Request) -> tuple[int, object]:
    """(status, parsed answer) of one request, also for an error status. A refused redirect is a
    ForgeError. A failure below HTTP is raised as is, also one while reading an error status's
    body; `_http` maps them all. (Raised in an `except HTTPError` block of `_http` itself, the
    latter would escape the sibling `except` that maps them.)"""
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp:
            return resp.status, _parse(resp.read())
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                target = exc.headers.get("Location") if exc.headers else None
                where = _where(req.get_method(), req.full_url)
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


def _field(pull: object, side: str, key: str) -> object:
    """pull[side][key], None when absent."""
    branch = pull.get(side) if isinstance(pull, dict) else None
    return branch.get(key) if isinstance(branch, dict) else None


# `[[sink]] forge` names the entry; GitLab follows with project 2.
FORGES: dict[str, Callable[..., Forge]] = {"forgejo": ForgejoForge}
