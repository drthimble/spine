from __future__ import annotations

import json
import urllib.request

from spine.sink.branches import Branch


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
        body = json.dumps({"turns": turns}).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self._api_key:
            req.add_header("Authorization", f"Bearer {self._api_key}")
        with urllib.request.urlopen(req, timeout=self._timeout) as resp:
            if resp.status >= 300:
                raise RuntimeError(f"intake failed: HTTP {resp.status}")
