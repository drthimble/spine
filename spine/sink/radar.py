from __future__ import annotations

import urllib.error
import urllib.request

from spine.branches import Branch
from spine.request import bearer_request


class RadarSink:
    """News-radar intake provider (~/PycharmProjects/radar, `radar mcp`). The radar proposes new
    questions from the user's own turns, so this sink renders a branch itself: render => the
    branch's role "user" events minus attachments; upsert => POST them to <base_url>/intake.
    The radar skips an id it already stores (id = the Event's content hash), so re-sending a
    grown conversation, or turns shared between branches, is harmless. 400/401/500 raise
    (urllib's HTTPError), so the runner records the document and retries it next sync."""

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0) -> None:
        self._url = f"{base_url.rstrip('/')}/intake"
        self.namespace = bank           # names the sync cursor only; the radar has no banks
        self._api_key = api_key
        self._timeout = timeout

    def render(self, branch: Branch, tags: tuple[str, ...] = ()) -> list[dict]:
        # Only his own words: an attachment (claude-chat, claude-code) is a role "user" event too.
        return [{"id": e.id, "role": "user", "content": e.content, "ts": e.ts}
                for e in branch.turns if e.role == "user" and not e.meta.get("attachment")]

    def upsert(self, turns: list[dict], *, async_: bool = False) -> None:
        if not turns:
            return
        req = bearer_request(self._url, "POST", api_key=self._api_key,
                             payload={"turns": turns})
        # urllib raises HTTPError for any status outside 2xx that it does not follow. It goes on
        # to the runner as it is (which records only its code and reason), its open response
        # body closed first.
        try:
            with urllib.request.urlopen(req, timeout=self._timeout):
                pass
        except urllib.error.HTTPError as exc:
            exc.close()
            raise
