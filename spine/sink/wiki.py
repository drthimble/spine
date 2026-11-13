"""The wiki sink (spec §5.5): a thin adapter over spine/wiki. Per delivered chat it writes the
chat file into a local git repo; at the end of every run it maps the topic labels to topics,
writes the index, `_meta/mapping.toml` and `_meta/review.md`, and commits once.

spine.sink does not import this module (spine.enrich imports spine.sink, and this module imports
spine.wiki, which imports spine.enrich): import it as `spine.sink.wiki`. From spine.enrich it
imports submodules only, never `from spine.enrich import ...`."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from spine.enrich.store import Enrichment
from spine.schema import Event
from spine.wiki.chatfile import (DEFAULT_CHAT_TEMPLATE, ChatFile, FrontMatterError,
                                 load_chat_template, read_front_matter, render_chat_file)
from spine.wiki.repo import check_repo, commit_all, write_file
from spine.wiki.report import render_index, render_review
from spine.wiki.state import read_state, utc_today
from spine.wiki.topics import Rules, render_mapping

# Topic statuses that count as topics in the commit message and finish(); the rest are
# candidates.
_PROMOTED = ("topic", "dormant")


class WikiSink:
    """Writes one chat file per chat (`render_chat` instead of one item per branch) into the git
    repo `repo` and the derived files plus one commit in `finish`. `enrichment_of(document_id)`
    gives the chat's stored enrichment (the runner delivers a chat only once it is current).
    `chat_template` is the text of a checked chat template; None means the shipped one. `today()`
    gives the date (YYYY-MM-DD) that decides dormant topics; by default the date in UTC."""
    requires = frozenset({"summary", "topics"})

    def __init__(self, repo: str | Path, *,
                 enrichment_of: Callable[[str], Enrichment | None],
                 rules: Rules = Rules(), chat_template: str | None = None,
                 today: Callable[[], str] | None = None) -> None:
        self.repo = Path(repo)
        self.namespace = str(Path(repo).resolve())
        self.rules = rules
        self._enrichment_of = enrichment_of
        self._template = (chat_template if chat_template is not None
                          else load_chat_template(DEFAULT_CHAT_TEMPLATE))
        self._today = today if today is not None else utc_today
        self._counts = _zero()

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[ChatFile]:
        """The chat file of the chat, from its stored enrichment; [] without events. `tags` are
        not used: the areas come from the enrichment. Raises RuntimeError without an enrichment
        (the runner counts the chat as failed and retries it)."""
        if not events:
            return []
        enrichment = self._enrichment_of(document_id)
        if enrichment is None:
            raise RuntimeError(f"{document_id}: no enrichment to write")
        return [render_chat_file(enrichment, events, self._template)]

    def upsert(self, item: ChatFile, *, async_: bool = False) -> None:
        """Write the chat file unless it is there for the same content. Its names (`path`, then
        the `fallbacks`) are tried in order: a file of this chat under one of them is its file,
        rewritten only when its content fingerprint differs, i.e. the chat has grown
        ("rewritten"), and else left as it is, hand edits and all ("unchanged"); a name holding
        another chat's file is skipped. Without a file of the chat, it is written under the first
        free name ("new"). A file that cannot be read is never overwritten, nor another chat's:
        RuntimeError on an unreadable name (before any later name) or when every name is taken,
        and the runner retries the chat on the next run."""
        names = (item.path, *item.fallbacks)
        free = None
        for name in names:
            file = self.repo / name
            if not file.exists():
                if free is None:
                    free = name
                continue
            try:
                front = read_front_matter(file.read_text(encoding="utf-8"))
            except (FrontMatterError, OSError, UnicodeDecodeError) as exc:
                raise RuntimeError(f"{name}: cannot read its front matter ({exc}); "
                                   f"fix or delete the file") from exc
            if front["chat_id"] != item.chat_id:
                continue
            if front["content_fingerprint"] == item.content_fp:
                self._counts["unchanged"] += 1
            else:
                write_file(file, item.text)
                self._counts["rewritten"] += 1
            return
        if free is None:
            raise RuntimeError(
                f"{item.path}: every name is taken by another chat ({', '.join(names)})")
        write_file(self.repo / free, item.text)
        self._counts["new"] += 1

    def finish(self) -> dict:
        """Once per run: check the repo, read its state (a broken topics.toml or mapping.toml
        raises here, before anything is written), write mapping.toml, README.md and review.md
        (each atomically and only when it changes), and commit the wiki paths if anything
        changed. Returns the counts of this run and of the wiki. The chat counts start again at
        0 after every finish, failed or not."""
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._today())
            model = state.model
            write_file(root / "_meta" / "mapping.toml", render_mapping(model.assignments))
            write_file(root / "README.md", render_index(model, state.chats, {}))
            write_file(root / "_meta" / "review.md",
                       render_review(model, state.chats, state.unreadable, self.rules, {}, []))
            topics = sum(1 for topic in model.topics.values() if topic.status in _PROMOTED)
            candidates = len(model.topics) - topics
            new, rewritten = self._counts["new"], self._counts["rewritten"]
            committed = commit_all(root, f"spine: {new} new, {rewritten} rewritten chats; "
                                         f"{topics} topics, {candidates} candidates")
            return {"chats_new": new, "chats_rewritten": rewritten,
                    "chats_unchanged": self._counts["unchanged"], "chats": len(state.chats),
                    "unreadable": len(state.unreadable), "topics": topics,
                    "candidates": candidates, "committed": committed}
        finally:
            self._counts = _zero()


def _zero() -> dict[str, int]:
    """The chat counts of a run, before the first upsert."""
    return {"new": 0, "rewritten": 0, "unchanged": 0}
