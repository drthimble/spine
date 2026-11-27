from __future__ import annotations

from spine.branches import enumerate_branches
from spine.request import post_json
from spine.schema import Event


class RadarSink:
    """News-radar intake provider (~/PycharmProjects/radar, `radar mcp`). The radar proposes new
    questions from the user's own turns, so this sink renders a branch itself: render_chat => per
    branch, its role "user" events minus attachments; upsert => POST them to <base_url>/intake.
    The radar skips an id it already stores (id = the Event's content hash), so re-sending a
    grown conversation, or turns shared between branches, is harmless. 400/401/500 raise
    (urllib's HTTPError), so the runner records the document and retries it next sync."""

    def __init__(self, base_url: str, bank: str, api_key: str | None = None,
                 timeout: float = 120.0) -> None:
        self._url = f"{base_url.rstrip('/')}/intake"
        self.namespace = bank           # names the sync cursor only; the radar has no banks
        self._api_key = api_key
        self._timeout = timeout

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[list[dict]]:
        """Per branch, its user turns. Only his own words: an attachment (claude-chat,
        claude-code) is a role "user" event too."""
        return [[{"id": e.id, "role": "user", "content": e.content, "ts": e.ts}
                 for e in branch.turns if e.role == "user" and not e.meta.get("attachment")]
                for branch in enumerate_branches(events)]

    def upsert(self, turns: list[dict], *, async_: bool = False) -> None:
        if not turns:
            return
        post_json(self._url, {"turns": turns}, api_key=self._api_key, timeout=self._timeout)
