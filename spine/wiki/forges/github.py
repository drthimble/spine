"""GitHub (github.com and GitHub Enterprise Server): address http(s)://host/owner/repo, API
https://api.github.com/repos/owner/repo on github.com and <scheme>://host/api/v3/repos/owner/repo
on a server of one's own, the token in `Authorization: Bearer …`, and GitHub's rule of heading
anchors (github_slug).

GitHub says of a branch only whether it is protected, not whether the token's user may push to it:
a rule without a required pull request still takes a push. So on a protected branch the right of
a user who may push to the repository is unknown (None: `spine check` warns; a rejected push says
so), except for an admin of the repository: an admin pushes into it unless the rule applies to
admins too, which only the protection's `enforce_admins` says (admin only; when that cannot be
read, unknown as well). A user without the right to push to the repository cannot push to any
branch of it. No other rule of the protection is read."""
from __future__ import annotations

import re
import urllib.parse

from spine.wiki.anchors import numbered
from spine.wiki.forge import HOST, NAME_PART, ForgeError, RestForge

# http(s)://host/owner/repo: no credentials, no ".git", no "/" at the end, no sub-path.
_URL = re.compile(rf"(https?)://({HOST})/({NAME_PART})/({NAME_PART})")


def github_slug(heading: str, seen: dict[str, int]) -> str:
    """The anchor of `heading` as GitHub makes it: lowercase, every character but word characters,
    `-` and the space removed, then every space a `-` (no run of `-` collapsed: "Fragen &
    Antworten" -> `fragen--antworten`). Today the same as gitlab.com's rule, kept apart so each
    forge can follow its own. `seen` as in anchors.slug."""
    return numbered(re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"), seen)


class GitHubForge(RestForge):
    """GitHub. `web_url` is the repository's address https://host/owner/repo (`full_name`
    owner/repo). The default transport sends `Authorization: Bearer …` when there is a token, and
    GitHub's media type and API version."""

    NAME = "GitHub"
    ANCHORS = "github"
    slug = staticmethod(github_slug)
    _EXTRA_HEADERS = (("Accept", "application/vnd.github+json"),
                      ("X-GitHub-Api-Version", "2022-11-28"))

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, owner/repo) of a repository address http(s)://host/owner/repo:
        github.com (no port) has its API on https://api.github.com and takes https only (over
        http git would send the token in clear, and the redirect fails it), any other host is a
        GitHub Enterprise Server with its API below /api/v3. Anything else is a ValueError that
        does not repeat the value, which might hold credentials."""
        match = _URL.fullmatch(web_url)
        # "." and ".." would make the API base climb out of /repos/.
        if (match is None or match.group(4).endswith(".git")
                or {match.group(3), match.group(4)} & {".", ".."}):
            raise ValueError("web_url must be the repository's address http(s)://host/owner/repo "
                             "(no credentials, no '.git', no '/' at the end)")
        scheme, host, owner, repo = match.groups()
        if host.lower() == "www.github.com":
            # GitHub redirects it to github.com, and git follows no redirect (the token would
            # follow it).
            raise ValueError("web_url must name github.com, not www.github.com")
        if host.lower() == "github.com":
            if scheme != "https":
                raise ValueError("web_url on github.com must start with https://")
            return f"https://api.github.com/repos/{owner}/{repo}", f"{owner}/{repo}"
        return f"{scheme}://{host}/api/v3/repos/{owner}/{repo}", f"{owner}/{repo}"

    @staticmethod
    def _auth_header(token: str) -> tuple[str, str]:
        return "Authorization", f"Bearer {token}"

    # -- links ---------------------------------------------------------------------------------

    def edit_url(self, branch: str, path: str) -> str:
        return f"{self._web}/edit/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    def history_url(self, branch: str, path: str) -> str:
        return f"{self._web}/commits/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    def view_url(self, branch: str, path: str) -> str:
        return f"{self._web}/blob/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

    # -- API -----------------------------------------------------------------------------------

    def repository(self) -> tuple[bool, bool]:
        """The right to push as _push_right; empty from GET /commits?per_page=1, which GitHub
        answers with 409 for a repository without a commit (the repository itself says nothing,
        and its `size` lags)."""
        push = self._push_right()
        url = f"{self._api}/commits?per_page=1"
        status, data = self._transport("GET", url, None)
        if status == 409:
            return True, push
        self._check("GET", url, status, data)
        return False, push

    def branch_rights(self, branch: str) -> tuple[bool, bool | None]:
        """`protected` of GET /branches/<branch>: protected is (True, _protected_push), with a
        token, else (True, False); an unprotected branch takes the user's right to push to the
        repository (_push_right; without a token True, as for a missing branch: git pushes with
        the user's own credentials). A missing branch is not protected. An answer without the
        boolean is a ForgeError."""
        url = self._branch_url(branch)
        status, data = self._transport("GET", url, None)
        if status != 404:
            self._check("GET", url, status, data)
            protected = data.get("protected") if isinstance(data, dict) else None
            if not isinstance(protected, bool):
                raise ForgeError(f"{self._where('GET', url)}: the answer has no boolean "
                                 f"'protected'")
            if protected:
                return True, self._protected_push(branch) if self._token else False
        return False, self._push_right() if self._token else True

    def _protected_push(self, branch: str) -> bool | None:
        """Whether the token's user may push into the protected `branch`: False without the right
        to push to the repository (`permissions.push`); an admin of the repository
        (`permissions.admin`) as its rule says for admins (GET
        /branches/<branch>/protection/enforce_admins: `enabled` false True, true False; None when
        that answer cannot be had: refused, not found, no boolean); anyone else None, as GitHub
        does not say whether the rule takes their push (one without a required pull request
        does)."""
        permissions = self._permissions()
        if permissions.get("push") is not True:
            return False
        if permissions.get("admin") is not True:
            return None
        url = f"{self._branch_url(branch)}/protection/enforce_admins"
        status, data = self._transport("GET", url, None)
        enabled = data.get("enabled") if status == 200 and isinstance(data, dict) else None
        return None if not isinstance(enabled, bool) else not enabled

    # -- helpers -------------------------------------------------------------------------------

    def _check(self, method: str, url: str, status: int, data: object) -> None:
        """As RestForge's, but a refusal for GitHub's rate limit (403 or 429 whose message says
        "rate limit") says so first, and without a token how few requests GitHub allows then: a
        bare 403 reads like a refused token."""
        if status in (403, 429) and "rate limit" in self._excerpt(data).lower():
            hint = " (without a token GitHub allows 60 requests an hour)" if not self._token else ""
            raise ForgeError(f"{self._where(method, url)}: HTTP {status}: rate limit "
                             f"exceeded{hint}: {self._excerpt(data)}")
        super()._check(method, url, status, data)


    def _push_right(self) -> bool:
        """`permissions.push` of the repository for the token's user (_permissions); without a
        token False (an anonymous answer has no permissions)."""
        return self._permissions().get("push", False)

    def _permissions(self) -> dict:
        """`permissions` of GET /repos/<owner>/<repo> for the token's user; without a token {}
        (an anonymous answer has none). A 404 is a RepositoryNotFound; with a token an answer
        without the boolean `permissions.push` is a ForgeError."""
        url = self._api
        status, data = self._transport("GET", url, None)
        if status == 404:
            raise self._not_found()
        self._check("GET", url, status, data)
        if not self._token:
            return {}
        permissions = data.get("permissions") if isinstance(data, dict) else None
        push = permissions.get("push") if isinstance(permissions, dict) else None
        if not isinstance(push, bool):
            raise ForgeError(f"{self._where('GET', url)}: the answer has no boolean "
                             f"'permissions.push'")
        return permissions

    def _branch_url(self, branch: str) -> str:
        """The API URL of `branch`; "/" stays as is: GitHub takes a branch name with slashes in
        this path."""
        return f"{self._api}/branches/{urllib.parse.quote(branch)}"

    def _branches_url(self) -> str:
        return f"{self._api}/branches?per_page=100"
