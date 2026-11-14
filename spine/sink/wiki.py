"""The wiki sink (spec §5.5): a thin adapter over spine/wiki. Per delivered chat it writes the
chat file into a local git repo; at the end of every run it maps the topic labels to topics, runs
the page step (pages.update_pages: every promoted topic's page folded, rebuilt or split through
the LLM), writes the index, the year lists, `_meta/mapping.toml`, `_meta/review.md`, `SCHEMA.md`
and `wiki-schema.toml`, and commits once. `regenerate` rebuilds pages on request, `relabel` gives
the chat files the labels of their enrichment, and `delete` removes a chat's file. With a forge
(§5.5.4), its Publisher (spine/wiki/publish.py) brings the forge's branch in before a run and
publishes every commit, pushed or as a pull request. With `maintain_pages` false the sink writes
and commits the chat files only: the pages and the derived files are another instance's. Another
wiki than the home wiki (§5.5.5, `home`) copies its chat files from the home wiki's working copy
instead of rendering them, waits for them there (HomeWikiCurrent), and at the end of every run
makes its copies equal to the home wiki's files of the same chat state."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from pathlib import Path

from spine.config import EnrichConfig
from spine.enrich.llm import ChatClient
from spine.enrich.store import Enrichment
from spine.log import EventLog, content_fingerprint
from spine.schema import Event
from spine.wiki.chatfile import (DEFAULT_CHAT_TEMPLATE, READ_ERRORS, ChatFile, chat_labels,
                                 chat_paths, find_chat_file, keep_split_labels,
                                 load_chat_template, parse_front_matter, read_front_matter,
                                 relabel_chats, render_chat_file, rewrite_topics, scan_chats,
                                 set_author)
from spine.wiki.pagefile import (DEFAULT_PAGE_TEMPLATE, SCHEMA_MD, WIKI_SCHEMA, load_page_template,
                                 template_headings)
from spine.wiki.pages import ALL, PagesReport, is_own_page, update_pages
from spine.wiki.plan import PageRules, page_topics
from spine.wiki.publish import Publisher
from spine.wiki.repo import WikiRepoError, check_repo, commit_all, write_file
from spine.wiki.report import render_index, render_review, render_year_index
from spine.wiki.state import WikiState, read_state, utc_today
from spine.wiki.synth import PageWriter, Splitter
from spine.wiki.topics import Rules, canonical, normalize_label, render_mapping

# A year folder below chats/: only there does spine write (and remove) a year list README.md.
_YEAR = re.compile(r"\d{4}")
# Whether a wiki writes its pages when its [[sink]] names no maintain_pages.
DEFAULT_MAINTAIN_PAGES = True
# The titles of the pull requests of a run and of a deletion.
_UPDATE_TITLE = "spine: wiki update"
_DELETE_TITLE = "spine: delete chat files"


class PublishError(RuntimeError):
    """Raised by WikiSink.delete when the chat file was removed and committed, and only
    publishing that failed: "publish failed: <reason>"."""


class WikiSink:
    """Writes one chat file per chat (`render_chat` instead of one item per branch) into the git
    repo `repo` and, in `finish`, the pages, the derived files and one commit. `enrichment_of(
    document_id)` gives the chat's stored enrichment (the runner delivers a chat only once it is
    current). `chat_template` is the text of a checked chat template; None means the shipped one.
    `today()` gives the date (YYYY-MM-DD) that decides dormant topics and dates rebuilt pages; by
    default the date in UTC, asked once per run.

    The pages are written through `client` (None: no LLM, and a page that needs a call fails
    with "no LLM client"), in `language`, with the thresholds `page_rules`; text is estimated at
    `chars_per_token` characters per token. `page_template`, `page_prompt` and `split_prompt` are
    checked texts (load_page_template, load_wiki_prompt); None means the shipped one. `progress`
    gets a line per page fold or rebuild and per split check.

    With a `publisher` (spine/wiki/publish.py: the wiki's forge, spec §5.5.4) `pull()` brings
    the forge's branch in before a run, every commit of `finish` and `delete` is published
    (`publish`), and the pages and review.md link the forge (Publisher.links). Without one the
    wiki is local: no fetch, no push, no forge links.

    With `maintain_pages` false another instance maintains the pages: `finish` commits the chat
    files and publishes, and touches nothing else (no topics.toml read, no page, derived file or
    LLM call); `regenerate` and `relabel` are a ValueError. `upsert` still keeps the labels a
    split gave a chat file, from the state that instance commits.

    `home` is the working copy of the home wiki (§5.5.5); None means this wiki is the home wiki.
    With it, `render_chat` copies the chat file from there instead of rendering it (the chat
    template is not used), and every finish first makes the copies equal to the home wiki's
    files (_sync_from_home). `author` (`with_author`) is set in every chat file this wiki
    writes; without it, a copy keeps the home file's `author` line as it is."""
    requires = frozenset({"summary", "topics"})

    def __init__(self, repo: str | Path, *,
                 enrichment_of: Callable[[str], Enrichment | None],
                 rules: Rules = Rules(), chat_template: str | None = None,
                 today: Callable[[], str] | None = None,
                 client: ChatClient | None = None, language: str = EnrichConfig.language,
                 chars_per_token: float = EnrichConfig.chars_per_token,
                 page_rules: PageRules = PageRules(),
                 page_template: str | None = None, page_prompt: str | None = None,
                 split_prompt: str | None = None,
                 progress: Callable[[str], None] | None = None,
                 publisher: Publisher | None = None,
                 maintain_pages: bool = DEFAULT_MAINTAIN_PAGES,
                 home: str | Path | None = None, author: str | None = None) -> None:
        self.repo = Path(repo)
        self.namespace = str(Path(repo).resolve())
        self.rules = rules
        self.page_rules = page_rules
        self.enrichment_of = enrichment_of
        self._template = (chat_template if chat_template is not None
                          else load_chat_template(DEFAULT_CHAT_TEMPLATE))
        self._page_template = (page_template if page_template is not None
                               else load_page_template(DEFAULT_PAGE_TEMPLATE))
        self._today = today if today is not None else utc_today
        self._chars_per_token = chars_per_token
        self._progress = progress
        self._writer: PageWriter | None = None
        self._splitter: Splitter | None = None
        if client is not None:
            self._writer = PageWriter(client, language=language, prompt=page_prompt,
                                      chars_per_token=chars_per_token,
                                      batch_tokens=page_rules.batch_tokens,
                                      reserved=template_headings(self._page_template))
            self._splitter = Splitter(client, prompt=split_prompt,
                                      excerpt_chars=page_rules.split_excerpt_chars,
                                      language=language)
        self.publisher = publisher
        self._maintain_pages = maintain_pages
        self.home = Path(home) if home is not None else None
        self._author = author
        # (edit_url, history_url) of a path on the forge's branch, as pages and review.md link it.
        self._links = None if publisher is None else publisher.links
        # What publish returned in the last delete ({} before one, or when it failed): the CLI
        # names a pull request of a deletion from it.
        self.last_publish: dict = {}
        self._reset()

    def pull(self) -> str:
        """Bring the forge's branch in before a run (Publisher.pull): "local" without a
        publisher."""
        return "local" if self.publisher is None else self.publisher.pull()

    def publish(self, title: str, body: str) -> dict:
        """Publish `HEAD` to the forge after a commit (Publisher.publish, with the pull
        request's `title` and `body`): {} without a publisher."""
        return {} if self.publisher is None else self.publisher.publish(title, body)

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[ChatFile]:
        """The chat file of the chat, from its stored enrichment, with the `author` line when the
        wiki has an author (set_author); [] without events. `tags` are not used: the areas come
        from the enrichment. With `home` the chat file is copied from the home wiki (_copy).
        Raises RuntimeError without an enrichment (the runner counts the chat as failed and
        retries it)."""
        if not events:
            return []
        if self.home is not None:
            return [self._copy(document_id, events)]
        item = render_chat_file(self._enrichment(document_id), events, self._template)
        if self._author is not None:
            item = replace(item, text=set_author(item.text, self._author))
        return [item]

    def _copy(self, document_id: str, events: list[Event]) -> ChatFile:
        """The chat file of the chat, copied from the home wiki: the home wiki's file of the chat
        (_home_chat_file) as it is, hand edits and line ends included, made this wiki's copy
        (_as_copy) with the labels of the stored enrichment (chat_labels: labels belong to each
        wiki). Its names are the chat's (chat_paths), not the home file's. Raises RuntimeError
        "<document_id>: <reason>" when the home wiki has no file of the chat, cannot read one
        under its names, or has one of an older state of the chat (another content fingerprint
        than `events`), and without an enrichment."""
        home_text, reason = _home_chat_file(self.home, document_id, events)
        if home_text is None:
            raise RuntimeError(f"{document_id}: {reason}")
        text = self._as_copy(home_text, chat_labels(self._enrichment(document_id)))
        path, *fallbacks = chat_paths(document_id, min(event.ts for event in events))
        return ChatFile(path, document_id, content_fingerprint([event.id for event in events]),
                        text, tuple(fallbacks))

    def _as_copy(self, text: str, labels: Sequence[str]) -> str:
        """`text`, a chat file of the home wiki, as this wiki's copy of it: its `topics` line
        made `labels` (rewrite_topics), then, if the wiki has an author, its own `author` line
        (set_author); else the home file's line stays as it is."""
        text = rewrite_topics(text, labels)
        return text if self._author is None else set_author(text, self._author)

    def _enrichment(self, document_id: str) -> Enrichment:
        """The chat's stored enrichment; RuntimeError without one."""
        enrichment = self.enrichment_of(document_id)
        if enrichment is None:
            raise RuntimeError(f"{document_id}: no enrichment to write")
        return enrichment

    def upsert(self, item: ChatFile, *, async_: bool = False) -> None:
        """Write the chat file unless it is there for the same content. Its names (`path`, then
        the `fallbacks`) are tried in order: a file of this chat under one of them is its file,
        rewritten only when its content fingerprint differs, i.e. the chat has grown
        ("rewritten"), and else left as it is, hand edits and all ("unchanged"); a name holding
        another chat's file is skipped. A rewritten file keeps the labels a split gave the old
        one (keep_split_labels; the first rewrite of a run whose labels changed reads the wiki's
        state for the topics of the labels, and a broken topics.toml fails the chat). Without a
        file of the chat, it is written under the first free name ("new"). A file that cannot be
        read is never overwritten, nor another chat's: RuntimeError on an unreadable name (before
        any later name) or when every name is taken, and the runner retries the chat on the next
        run."""
        names = (item.path, *item.fallbacks)
        free = None
        for name in names:
            file = self.repo / name
            if not file.exists():
                if free is None:
                    free = name
                continue
            try:
                front = read_front_matter(file.read_bytes().decode("utf-8"))
            except READ_ERRORS as exc:
                raise RuntimeError(f"{name}: cannot read its front matter ({exc}); "
                                   f"fix or delete the file") from exc
            if front["chat_id"] != item.chat_id:
                continue
            if front["content_fingerprint"] == item.content_fp:
                self._counts["unchanged"] += 1
            else:
                write_file(file, self._keep_splits(item.text, front["topics"]))
                self._counts["rewritten"] += 1
            return
        if free is None:
            raise RuntimeError(
                f"{item.path}: every name is taken by another chat ({', '.join(names)})")
        write_file(self.repo / free, item.text)
        self._counts["new"] += 1

    def finish(self) -> dict:
        """Once per run: check the repo, with `home` make the copies equal to the home wiki's
        files (_sync_from_home), read its state (a broken topics.toml or mapping.toml raises
        here, before anything but the copies is written), run the page step, write the derived
        files (each atomically and only when it changes), commit the wiki paths if anything
        changed, and publish (with a forge). Returns the counts of this run and of the wiki and
        what publish returned (see _finish). With maintain_pages false it checks the repo, syncs
        the copies, commits and publishes, nothing else (see _commit_chats). The per-run state
        (chat counts, the date, the topics of labels) starts again after every finish, failed or
        not."""
        return self._finish(())

    def regenerate(self, topics: Sequence[str] | None) -> dict:
        """Rebuild the pages of `topics` from all their chats (None: every generated page), then
        finish the run as `finish` does. Each topic is normalised like a label and follows
        topics.toml (canonical). Raises ValueError, before any LLM call or write, on a topic
        without a page, on one whose page is the user's own (pages.is_own_page), and with
        maintain_pages false."""
        self._require_pages()
        if topics is None:
            return self._finish(ALL)
        if isinstance(topics, str):
            raise TypeError("topics must be a sequence of topics, not one string")
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._day())
            pages = set(page_topics(state.model))
            force: list[str] = []
            for topic in topics:
                found = canonical(normalize_label(topic), state.topics)
                if found not in pages:
                    raise ValueError(f"{topic!r} has no page (only promoted topics have one)")
                if is_own_page(root, found):
                    raise ValueError(f"{topic!r} has an own page (no synthesized: true); spine "
                                     f"does not regenerate it")
                force.append(found)
        except BaseException:
            self._reset()
            raise
        return self._finish(list(dict.fromkeys(force)))

    def relabel(self) -> dict:
        """Give every chat file the labels of its current enrichment, splits kept (relabel_chats;
        only the `topics` line changes), then finish the run as `finish` does. The result has
        the counts of finish and `relabeled`, `relabel_unchanged` and `relabel_skipped`. Raises
        ValueError with maintain_pages false, before anything is read or written."""
        self._require_pages()
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._day())
            counts = relabel_chats(root, self.enrichment_of, _topic_of(state))
        except BaseException:
            self._reset()
            raise
        return {**self._finish(()), "relabeled": counts["relabeled"],
                "relabel_unchanged": counts["unchanged"], "relabel_skipped": counts["skipped"]}

    def delete(self, document_ids: list[str]) -> None:
        """Remove the chat file of a deleted chat and commit `spine: delete <n> chat file(s)`.
        `document_ids` are the chat's branch ids; the main branch carries the chat's own id, so
        every readable chat file whose `chat_id` is among them is removed. An id without a file
        counts as done. The pages are left to the next run, which rebuilds those that lose a
        source. Raises WikiRepoError for a repo that is not the top of a git work tree (spine
        delete builds the sink without the CLI's check), and RuntimeError when a file under one
        of a chat's names (chat_paths, in any year folder) cannot be read: it may be the chat's
        own. Both before anything is removed. Then, with a forge, it publishes (titled `spine:
        delete chat files`), also when nothing was left to remove, so a re-run publishes what a
        failed call could not; a failure there is a PublishError (a RuntimeError) "publish
        failed: …", with the chat file removed and committed. What publish returned is kept as
        `last_publish` ({} on any failure)."""
        self.last_publish = {}
        root = check_repo(self.repo)
        ids = set(document_ids)
        names = {name.rsplit("/", 1)[1]
                 for document_id in document_ids for name in chat_paths(document_id, "0000")}
        chats = root / "chats"
        doomed = []
        for file in sorted(chats.glob("**/*.md")):
            if file.name == "README.md":
                continue
            try:
                front = read_front_matter(file.read_bytes().decode("utf-8"))
            except READ_ERRORS:
                if file.name in names and file.parent.parent == chats:
                    path = file.relative_to(root).as_posix()
                    raise RuntimeError(f"{path}: cannot read its front matter; fix or delete "
                                       f"it by hand, then re-run") from None
                continue
            if front["chat_id"] in ids:
                doomed.append(file)
        for file in doomed:
            file.unlink()
        message = f"spine: delete {len(doomed)} chat file(s)"
        if doomed:
            commit_all(root, message)
        # Always: a call with nothing left to remove publishes what an earlier one could not.
        try:
            self.last_publish = self.publish(_DELETE_TITLE, message)
        except WikiRepoError as exc:
            raise PublishError(f"publish failed: {exc}") from None

    def _finish(self, force: Collection[str] | object) -> dict:
        """The end of a run, with update_pages' `force` (`()`, a list of topic ids, or ALL). With
        `home` it first syncs the copies (_sync_from_home), before the state is read, so the page
        step sees them. Returns the chat counts of the run (_chats), the counts of the wiki, the
        counts of the page step and its LLM calls, `committed` and `page_failures`, every failure
        as "<topic>: <reason>". Every value is an int or bool but `page_failures`, a list.
        `pages` counts the pages that exist after the run, `pages_failed` the pages that failed
        (each once). Then come the values of publish (titled `spine: wiki update`, the commit
        message as its body; none without a forge or with nothing to publish), or
        `publish_error`, the message of its WikiRepoError: a failed publish keeps the counts and
        is retried by the next run. With maintain_pages false the details are the chat counts
        of the run and `committed`, then publish's (see _commit_chats). The commit message
        starts `spine: <chats>` (_chats)."""
        try:
            root = check_repo(self.repo)
            synced = None if self.home is None else self._sync_from_home(root)
            if not self._maintain_pages:
                return self._commit_chats(root, synced)
            today = self._day()
            state = read_state(root, self.rules, today)
            report, state = update_pages(
                root, state, self.rules, self.page_rules, writer=self._writer,
                splitter=self._splitter, template=self._page_template, today=today,
                chars_per_token=self._chars_per_token, force=force, progress=self._progress,
                edit_url=self._links[0] if self._links else None)
            self._write_derived(root, state, report)
            model = state.model
            topics = sum(1 for topic in model.topics.values() if topic.promoted)
            candidates = len(model.topics) - topics
            chats, counts = self._chats(synced)
            written = report.new + report.folded + report.rebuilt
            message = (f"spine: {chats}; {written} pages written; {topics} topics, "
                       f"{candidates} candidates")
            committed = commit_all(root, message)
            tally = report.tally
            details = {**counts, "chats": len(state.chats),
                       "unreadable": len(state.unreadable), "topics": topics,
                       "candidates": candidates,
                       "pages": sum(1 for status in report.statuses.values() if status.linkable),
                       "pages_new": report.new, "pages_folded": report.folded,
                       "pages_rebuilt": report.rebuilt, "pages_deleted": report.deleted,
                       "pages_failed": len({topic for topic, _ in report.failures}),
                       "splits": report.splits, "page_calls": tally.calls,
                       "page_repairs": tally.repairs,
                       "page_input_tokens": tally.input_tokens or 0,
                       "page_output_tokens": tally.output_tokens or 0, "committed": committed,
                       "page_failures": [f"{topic}: {reason}"
                                         for topic, reason in report.failures]}
            return self._published(details, message)
        finally:
            self._reset()

    def _commit_chats(self, root: Path, synced: int | None) -> dict:
        """The end of a run with maintain_pages false, after the sync of the copies (`synced`
        written; None without `home`): commit the wiki paths (commit_all; in effect the chat
        files of the run, since the pages and derived files come in committed from the
        maintaining instance) and publish as _finish does. No state is read (no topics.toml, no
        date), nothing else written, no LLM called."""
        chats, details = self._chats(synced)
        message = f"spine: {chats}"
        details["committed"] = commit_all(root, message)
        return self._published(details, message)

    def _chats(self, synced: int | None) -> tuple[str, dict]:
        """The chat counts of the run, for the commit message ("<n> new, <n> rewritten chats";
        with `home` "<n> new, <n> rewritten, <n> synced chats") and as details (`chats_new`,
        `chats_rewritten`, `chats_unchanged`, and with `home` `chats_synced`, the copies the
        sync wrote)."""
        new, rewritten = self._counts["new"], self._counts["rewritten"]
        details = {"chats_new": new, "chats_rewritten": rewritten,
                   "chats_unchanged": self._counts["unchanged"]}
        if synced is None:
            return f"{new} new, {rewritten} rewritten chats", details
        details["chats_synced"] = synced
        return f"{new} new, {rewritten} rewritten, {synced} synced chats", details

    def _sync_from_home(self, root: Path) -> int:
        """Make this wiki's copies equal to the home wiki's chat files (§5.5.5: "always like the
        home wiki"); returns the number of files written. For every readable chat file here
        (scan_chats) whose chat the home wiki has a readable file of (scan_chats of `home`):
        - another content fingerprint than the home file's: nothing (the chat changed, and
          delivering it takes the change over; with approval = "manual" after a new approval);
        - the target is the home file's text with this file's `topics` line (labels belong to
          each wiki) and the wiki's own `author` line, if it has an author (else the home
          file's line stays as it is);
        - an `author` of this file (or none) other than the target's: nothing (another author's
          file);
        - else the file is written (write_file) when it differs from the target.
        An unreadable file on either side is skipped (each wiki's review.md names it, if that
        wiki maintains pages). It never
        creates or removes a file, reads no topics.toml or mapping.toml, and calls no LLM. Files
        are read as bytes and decoded as UTF-8, so CRLF stays."""
        home = {chat.chat_id: chat for chat in scan_chats(self.home)[0]}
        synced = 0
        for chat in scan_chats(root)[0]:
            source = home.get(chat.chat_id)
            if source is None or source.content_fp != chat.content_fp:
                continue
            target = self._as_copy((self.home / source.path).read_bytes().decode("utf-8"),
                                   chat.labels)
            file = root / chat.path
            text = file.read_bytes().decode("utf-8")
            if parse_front_matter(text).get("author") != parse_front_matter(target).get("author"):
                continue
            if text != target:
                write_file(file, target)
                synced += 1
        return synced

    def _published(self, details: dict, message: str) -> dict:
        """`details` with the values of publish (the commit `message` as its body), or
        `publish_error`. Always, also without a new commit: a run publishes what an earlier one
        could not. A failure is reported, not raised, so the counts of the run stay."""
        try:
            details.update(self.publish(_UPDATE_TITLE, message))
        except WikiRepoError as exc:
            details["publish_error"] = str(exc)
        return details

    def _require_pages(self) -> None:
        """Page work (regenerate, relabel) needs maintain_pages: a ValueError without it. The
        per-run state starts again, as after a failed finish."""
        if not self._maintain_pages:
            self._reset()
            raise ValueError("this wiki does not maintain pages (maintain_pages = false)")

    def _write_derived(self, root: Path, state: WikiState, report: PagesReport) -> None:
        """mapping.toml, the index, the year lists, review.md and the schema files, from the
        state after the page step. A year list is written for every year folder (four digits)
        with chat files (readable or not) and removed, with its folder if that is empty then,
        for one without. A README.md in any other folder below chats/ is the user's."""
        model = state.model
        write_file(root / "_meta" / "mapping.toml", render_mapping(model.assignments))
        write_file(root / "README.md", render_index(model, state.chats, report.statuses))
        paths = [chat.path for chat in state.chats] + [path for path, _ in state.unreadable]
        years = {parts[1] for parts in (path.split("/") for path in paths)
                 if len(parts) > 2 and _YEAR.fullmatch(parts[1])}
        for year in sorted(years):
            write_file(root / "chats" / year / "README.md", render_year_index(year, state.chats))
        for index in sorted((root / "chats").glob("*/README.md")):
            if _YEAR.fullmatch(index.parent.name) and index.parent.name not in years:
                index.unlink()
                try:
                    index.parent.rmdir()
                except OSError:
                    pass                      # something else lies there
        write_file(root / "_meta" / "review.md",
                   render_review(model, state.chats, state.unreadable, self.rules,
                                 report.statuses, report.problems, links=self._links))
        for name, shipped in (("SCHEMA.md", SCHEMA_MD), ("wiki-schema.toml", WIKI_SCHEMA)):
            write_file(root / name, shipped.read_bytes().decode("utf-8"))

    def _keep_splits(self, text: str, old: list[str]) -> str:
        """The rendered chat file `text` with the labels a split gave the chat's old file (whose
        labels are `old`) kept: its `topics` line made keep_split_labels(new, old). Labels that
        did not change need no topics, so the state is not read for them."""
        new = parse_front_matter(text)["topics"]
        if new == list(old):
            return text
        if self._topic_of is None:
            self._topic_of = _topic_of(read_state(self.repo, self.rules, self._day()))
        labels = keep_split_labels(new, old, self._topic_of)
        return text if labels == new else rewrite_topics(text, labels)

    def _day(self) -> str:
        """The date of this run, asked once."""
        if self._today_of_run is None:
            self._today_of_run = self._today()
        return self._today_of_run

    def _reset(self) -> None:
        """The state of a run, before the first upsert: the chat counts, the date (not asked
        yet) and the topics of labels (not read yet)."""
        self._counts = {"new": 0, "rewritten": 0, "unchanged": 0}
        self._today_of_run: str | None = None
        self._topic_of: Callable[[str], str] | None = None


class HomeWikiCurrent:
    """A precondition of another wiki (a WikiSink with `home`, §5.5.5): the home wiki at `home`
    has the chat's file for the chat as it is now. Ready exactly when the copy of render_chat
    finds it (_home_chat_file): find_chat_file finds a file of the chat under its names
    (chat_paths of its oldest event), the file can be read, and its content fingerprint is the
    chat's current one. An unreadable file is not ready, never an exception: the chat waits,
    and render_chat names the reason."""
    name = "home wiki"
    waiting = ("{n} conversation(s) wait for the home wiki (no chat file there for their current "
               "state): run `spine sync` with the home wiki first.")

    def __init__(self, log: EventLog, home: Path) -> None:
        self.log = log
        self.home = Path(home)

    def ready(self, document_id: str) -> bool:
        events = self.log.events_for_document(document_id)
        return bool(events) and _home_chat_file(self.home, document_id, events)[0] is not None


def _home_chat_file(home: Path, document_id: str,
                    events: list[Event]) -> tuple[str | None, str | None]:
    """The home wiki's (`home`) chat file of the chat as it is now (its `events`, not empty), as
    (its text, None), read by find_chat_file (bytes decoded as UTF-8, so CRLF stays); else
    (None, the reason): it cannot be read under one of the chat's names, there is none yet, or
    it is of an older state of the chat (another content fingerprint than `events`). The
    reasons are those of WikiSink._copy without the document id."""
    try:
        found = find_chat_file(home, document_id, min(event.ts for event in events))
        front = None if found is None else read_front_matter(found[1])
    except READ_ERRORS as exc:
        return None, f"the home wiki's chat file cannot be read ({exc})"
    if found is None:
        return None, "no chat file in the home wiki yet"
    if front["content_fingerprint"] != content_fingerprint([event.id for event in events]):
        return None, "the home wiki's chat file is of an older state of the chat"
    return found[1], None


def _topic_of(state: WikiState) -> Callable[[str], str]:
    """The topic of a label (as written) in `state`: its assignment in the topic model, else
    where topics.toml puts it (canonical)."""
    assignments, topics = state.model.assignments, state.topics

    def topic_of(label: str) -> str:
        key = normalize_label(label)
        found = assignments.get(key)
        return found.topic if found is not None else canonical(key, topics)

    return topic_of
