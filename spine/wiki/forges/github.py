"""GitHub (github.com and GitHub Enterprise Server): address http(s)://host/owner/repo, API
https://api.github.com/repos/owner/repo on github.com and <scheme>://host/api/v3/repos/owner/repo
on a server of one's own, the token in `Authorization: Bearer …`, and GitHub's rule of heading
anchors (github_slug).

GitHub says of a branch only whether it is protected, not whether the token's user may push to it.
So a protected branch counts as one the user cannot push to: a push it refuses goes as a pull
request (publish's fallback), and `spine check` says changes go as pull requests. An admin may
still push into it unless the protection forbids bypassing; then the push simply succeeds. The
protection's own rules (`/protection`, admin only, and on a private repository without GitHub Pro
not at all) are never read."""
from __future__ import annotations

import re
import urllib.parse

from spine.wiki.anchors import numbered
from spine.wiki.forge import HOST, NAME_PART, ForgeError, RestForge, ref, same_repo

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
    PULL_TERM = "pull_request"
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
            # GitHub redirects it to github.com, and git follows no redirect (the token would follow it).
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

    def branch_rights(self, branch: str) -> tuple[bool, bool]:
        """`protected` of GET /branches/<branch>: protected is (True, False); else the user's
        right to push to the repository (_push_right; without a token True, as for a missing
        branch: git pushes with the user's own credentials). A missing branch is not protected.
        An answer without the boolean is a ForgeError."""
        url = self._branch_url(branch)
        status, data = self._transport("GET", url, None)
        if status != 404:
            self._check("GET", url, status, data)
            protected = data.get("protected") if isinstance(data, dict) else None
            if not isinstance(protected, bool):
                raise ForgeError(f"{self._where('GET', url)}: the answer has no boolean "
                                 f"'protected'")
            if protected:
                return True, False
        return False, self._push_right() if self._token else True

    def find_pull(self, head: str, base: str) -> str | None:
        """The open pull requests from `head` (as owner:head) into `base`, filtered by GitHub and
        checked again here, and only one whose head lies in the base's repository (a fork's
        branch of the same name is not spine's). Reads one page of 100."""
        owner = self.full_name.split("/", 1)[0]
        query = urllib.parse.urlencode({"state": "open", "head": f"{owner}:{head}",
                                        "base": base, "per_page": 100})
        url = f"{self._api}/pulls?{query}"
        status, data = self._transport("GET", url, None)
        self._check("GET", url, status, data)
        if not isinstance(data, list):
            raise ForgeError(
                f"{self._where('GET', url)}: the answer is not a list of pull requests")
        for pull in data:
            if ref(pull, "head") == head and ref(pull, "base") == base and same_repo(pull):
                return self._link("GET", url, pull, "html_url")
        return None

    def open_pull(self, head: str, base: str, title: str, body: str) -> str:
        url = f"{self._api}/pulls"
        status, data = self._transport(
            "POST", url, {"head": head, "base": base, "title": title, "body": body})
        self._check("POST", url, status, data)
        return self._link("POST", url, data, "html_url")

    # -- helpers -------------------------------------------------------------------------------

    def _check(self, method: str, url: str, status: int, data: object) -> None:
        """As RestForge's, but a refusal for GitHub's rate limit (403 or 429 whose message says
        "rate limit") says so first, and without a token how few requests GitHub allows then: a
        bare 403 reads like a refused token."""
        if status in (403, 429) and "rate limit" in self._excerpt(data).lower():
            hint = " (without a token GitHub allows 60 requests an hour)" if not self._token else ""
            raise ForgeError(f"{self._where(method, url)}: HTTP {status}: rate limit exceeded{hint}: "
                             f"{self._excerpt(data)}")
        super()._check(method, url, status, data)


    def _push_right(self) -> bool:
        """`permissions.push` of GET /repos/<owner>/<repo> for the token's user; without a token
        False (an anonymous answer has no permissions). A 404 is a RepositoryNotFound; with a
        token an answer without the boolean is a ForgeError."""
        url = self._api
        status, data = self._transport("GET", url, None)
        if status == 404:
            raise self._not_found()
        self._check("GET", url, status, data)
        if not self._token:
            return False
        permissions = data.get("permissions") if isinstance(data, dict) else None
        push = permissions.get("push") if isinstance(permissions, dict) else None
        if not isinstance(push, bool):
            raise ForgeError(f"{self._where('GET', url)}: the answer has no boolean "
                             f"'permissions.push'")
        return push

    def _branch_url(self, branch: str) -> str:
        """The API URL of `branch`; "/" stays as is: GitHub takes a branch name with slashes in
        this path."""
        return f"{self._api}/branches/{urllib.parse.quote(branch)}"

    def _branches_url(self) -> str:
        return f"{self._api}/branches?per_page=100"
