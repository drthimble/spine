"""GitLab (gitlab.com and self-hosted): address http(s)://host/group[/subgroup…]/project, API
https://host/api/v4/projects/<the path, "/" as %2F>, the token in `PRIVATE-TOKEN`, a pull request
is a merge request, and GitLab's rule of heading anchors (gitlab_slug)."""
from __future__ import annotations

import re
import urllib.parse

from spine.wiki.anchors import numbered
from spine.wiki.forge import HOST, NAME_PART, ForgeError, RestForge, integer

# http(s)://host/group[/subgroup…]/project, the same host and characters as Forgejo's, two parts or
# more (the whole path is the project's).
_URL = re.compile(rf"(https?)://({HOST})/({NAME_PART}(?:/{NAME_PART})+)")
# The GitLab role from which a member may push to an unprotected branch (Developer).
_DEVELOPER = 30


def gitlab_slug(heading: str, seen: dict[str, int]) -> str:
    """The anchor of `heading` as GitLab makes it, the rule of a wiki on GitLab: lowercase, every
    character but word characters, `-` and the space removed, then every space a `-` (no run of
    `-` collapsed: "Fragen & Antworten" -> `fragen--antworten`), as gitlab.com does (checked
    2026-11); an older self-hosted GitLab may join runs of `-` into one, so a contents-line link
    to a heading with `&` or " - " may then jump nowhere. `seen` as in anchors.slug."""
    return numbered(re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-"), seen)


class GitLabForge(RestForge):
    """GitLab (gitlab.com and self-hosted). `web_url` is the project's address
    https://host/group[/subgroup…]/project (`full_name` the whole path); the API lives at
    https://host/api/v4/projects/<the path, "/" as %2F>. A pull request is a merge request. The
    default transport sends `PRIVATE-TOKEN: …` when there is a token."""

    NAME = "GitLab"
    ANCHORS = "gitlab"
    PULL_TERM = "merge_request"
    _PUSH_FIELD = "can_push"
    slug = staticmethod(gitlab_slug)

    @staticmethod
    def parse_web_url(web_url: str) -> tuple[str, str]:
        """(the API base, the project's path) of a project address
        http(s)://host/group[/subgroup…]/project. Anything else (one part only, a trailing "/",
        ".git", credentials, another scheme, a bad host or port, ".", ".." or "-" as a part) is
        a ValueError; the message does not repeat the value, which might hold credentials."""
        match = _URL.fullmatch(web_url)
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

    def view_url(self, branch: str, path: str) -> str:
        return f"{self._web}/-/blob/{urllib.parse.quote(branch)}/{urllib.parse.quote(path)}"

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
        user_id = integer(data, "id")
        if user_id is None:
            raise ForgeError(f"{self._where('GET', user_url)}: the answer has no integer 'id'")
        url = f"{self._api}/members/all/{user_id}"
        status, data = self._transport("GET", url, None)
        if status == 404:
            return False
        self._check("GET", url, status, data)
        level = integer(data, "access_level")
        if level is None:
            raise ForgeError(
                f"{self._where('GET', url)}: the answer has no integer 'access_level'")
        return level >= _DEVELOPER
