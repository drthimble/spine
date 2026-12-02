"""Forgejo (and Gitea): address http(s)://host/owner/repo, API https://host/api/v1/repos/owner/repo,
the token in `Authorization: token …`, heading anchors from the runs of word characters
(spine/wiki/anchors.slug, the rule of a wiki without a forge too)."""
from __future__ import annotations

import re
import urllib.parse

from spine.wiki.anchors import slug
from spine.wiki.forge import HOST, NAME_PART, ForgeError, RestForge, ref, same_repo

# http(s)://host/owner/repo: no credentials, no ".git", no "/" at the end, no sub-path.
_URL = re.compile(rf"(https?)://({HOST})/({NAME_PART})/({NAME_PART})")


class ForgejoForge(RestForge):
    """Forgejo (and Gitea). `web_url` is the repository's address https://host/owner/repo
    (`full_name` owner/repo); the API lives at https://host/api/v1/repos/owner/repo.
    `transport(method, url, body)` returns (status, parsed JSON) for every HTTP status and is
    injectable for tests; the default goes over urllib with a 15 s timeout, without following
    redirects, and sends `Authorization: token …` when there is a token."""

    NAME = "Forgejo"
    ANCHORS = "forgejo"
    PULL_TERM = "pull_request"
    _PUSH_FIELD = "user_can_push"
    slug = staticmethod(slug)

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, owner/repo) of a repository address http(s)://host/owner/repo.
        Anything else (a trailing "/", ".git", credentials, a sub-path, another scheme, a bad
        host or port, "." or ".." as a name) is a ValueError; the message does not repeat the
        value, which might hold credentials."""
        match = _URL.fullmatch(web_url)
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

    def view_url(self, branch: str, path: str) -> str:
        return f"{self._web}/src/branch/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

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
            if (ref(pull, "head") == head and ref(pull, "base") == base
                    and same_repo(pull)):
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
