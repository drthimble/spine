"""The wiki sink (v2-wiki-team-app-design §5.5): a thin adapter over spine/wiki. Per delivered chat
it writes the chat file into a local git repo; at the end of every run it maps the topic labels to
topics, runs the page step (pages.update_pages: the page of every promoted or tagged topic
folded, rebuilt or split through the LLM, or a list of links), writes the index, the year lists, `_meta/mapping.toml`, `_meta/candidates.md`, `_meta/review.md`,
`SCHEMA.md` and `wiki-schema.toml`, and commits once. `regenerate` rebuilds pages on request,
`relabel` gives the chat files the labels of their enrichment, `rewrite` writes them anew from it,
and `delete` removes a chat's file.
With a forge (v2-wiki-team-app-design §5.5.4), its Publisher (spine/wiki/publish.py) brings the
forge's branch in before a run and publishes every commit by pushing it to that branch. Without
a page setup (the wiki's _meta/wiki.toml has pages = false, or another maintainer) the sink
writes and commits the chat files only: the pages and the derived files are another
instance's, or none's. A wiki whose settings do not accept chats writes no chat file. Another
wiki than the home wiki (v2-wiki-team-app-design §5.5.5, `home`) copies its chat files from the
home wiki's working copy instead of rendering them, waits for them there (HomeWikiCurrent), and
at the end of every run makes its copies equal to the home wiki's files of the same chat state.
Spine writes and deletes only its own files: a chat file or page that a human adopted (its
`author` names them) or whose front matter cannot be read is left as it is; a chat file is
named (`foreign`, review.md), a topic page gets a new page next to it (pages.update_pages).
A wiki whose settings accept facts gets the instance's facts file `_facts/<instance>.json` from
every run that has the gate (spine/facts/shared.py): the facts the instance shares with this wiki
now, with spine.toml's author. On the instance that decides the wiki's facts (its maintainer)
every run then reads all instances' files and reconciles the basket (spine/facts/run.py): proposals for the human pages, nothing
written to the wiki.
The walkthrough is docs/wiki.md."""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Collection, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from spine.enrich.store import Enrichment, enriched_before, is_current
from spine.errtext import os_reason
from spine.facts.candidates import candidates_of
from spine.facts.llm import FactsLLMError
from spine.facts.run import reconcile
from spine.facts.shared import (FactsFileError, FactsSetup, facts_path, own_facts,
                                parse_facts_file, read_facts_files, render_facts_file)
from spine.facts.store import Fact, FactStore
from spine.log import content_fingerprint
from spine.messages import Message, coded
from spine.schema import Event
from spine.sink.runner import Verdict
from spine.wiki.authors import owned_by_spine
from spine.wiki.chatfile import (READ_ERRORS, ChatFile, ChatNotDeliverable, ChatNotRendered,
                                 chat_labels, chat_paths, home_chat_file, keep_split_labels,
                                 not_deliverable, parse_front_matter, read_front_matter,
                                 relabel_chats, render_chat_file, rewrite_topics, scan_chats)
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.pagefile import SCHEMA_MD, render_wiki_schema
from spine.wiki.pages import ALL, PageSetup, PagesReport, update_pages
from spine.wiki.paths import PathsFileError, load_paths
from spine.wiki.plan import all_topics
from spine.wiki.publish import Publisher
from spine.wiki.repo import (check_repo, commit_all, commit_file, read_wiki_file,
                             refuse_linked, write_file)
from spine.wiki.report import (render_candidates, render_index, render_readme, render_review,
                               render_year_index)
from spine.wiki.sources import read_ignore, scan_pages, tagged
from spine.wiki.state import WikiState, read_state, utc_today
from spine.wiki.topics import ChatRecord, Rules, canonical, normalize_label, render_mapping
from spine.wiki.versions import KEEP_SUBJECT

# A year folder below chats/: only there does spine write (and remove) a year list README.md.
_YEAR = re.compile(r"\d{4}")
# Why page work (regenerate, relabel) is refused on a wiki whose pages this instance does not build.
NO_PAGES = ("this instance does not build the pages of this wiki (its _meta/wiki.toml: pages = "
            "false, or another maintainer)")


def _safe(text: str) -> str:
    """`text` with each lone surrogate (a file name's undecodable byte, surrogateescape)
    replaced by "?": it can then be printed and stored as UTF-8."""
    return text.encode("utf-8", "replace").decode("utf-8")


class PublishError(RuntimeError):
    """Raised by WikiSink.delete when the chat file was removed and committed, and only
    publishing that failed: "publish failed: <reason>"."""


class WikiSink:
    """Writes one chat file per chat (`render_chat`: one item per chat, not per branch) into the git
    repo `repo` and, in `finish`, the pages, the derived files and one commit. `enrichment_of(
    document_id)` gives the chat's stored enrichment (the runner delivers a chat only once it is
    current). `chat_template` is the text of a checked chat template (its language pack's), which
    the home wiki renders its chat files with; None for a wiki that renders none (another wiki
    copies them, a sink built to delete or check delivers nothing): render_chat then fails.
    `today()` gives the date (YYYY-MM-DD) that decides dormant topics and dates rebuilt pages; by
    default the date in UTC, asked once per run.

    `pages` is how the page step writes the pages (pages.PageSetup: the LLM, the page template,
    the wiki's language pack, the thresholds, the anchor rule, the progress line). With None
    this instance builds no pages (the wiki's _meta/wiki.toml: pages = false, or another
    maintainer): `finish` commits the chat files and publishes, and touches nothing else (no
    topics.toml read, no page, derived file or LLM call); `regenerate` and `relabel` are a
    ValueError (`rewrite` is not). `upsert` still keeps the labels a split gave a chat file, from
    the state that instance commits. Without `accepts_chats` (the settings' `accepts` lacks
    "chats") `render_chat` gives no chat file, and finish counts the chats it left out
    (`chats_not_accepted`).

    With a `publisher` (spine/wiki/publish.py: the wiki's forge, v2-wiki-team-app-design §5.5.4)
    `pull()` brings the forge's branch in before a run, every commit of `finish` and `delete` is
    published (`publish`), and review.md links the forge (Publisher.links). Without one the wiki
    is local: no fetch, no push, no forge links.

    `home` is the working copy of the home wiki (v2-wiki-team-app-design §5.5.5); None means this
    wiki is the home wiki. With it, `render_chat` copies the chat file from there instead of
    rendering it (the chat template is not used), and every finish first makes the copies equal to
    the home wiki's files (_sync_from_home). `author` is spine.toml's: every chat file this wiki
    renders starts with `author: "spine:<author>"` (render_chat_file); a copy keeps the home
    file's `author` line as it is. `commit_author` (git.Author: spine.toml's `author` and
    `author_email`) is the author of every commit it makes, the keep commit too; None leaves
    git's identity. `name` is
    the name of its [sinks.<name>]. `forge` is its connection's forge ("forgejo", "gitlab"; None
    for a local wiki): the anchor rule its wiki-schema.toml names (render_wiki_schema).

    `instance` is spine.toml's: it names this instance's facts file `_facts/<instance>.json`
    (facts_path; None without one: the instance has no facts file). `facts`
    (shared.FactsSetup; None unless the settings' `accepts` has "facts") lets every run with the
    gate (use_gate, from wiring.gate_for) write the instance's facts file first (_share_facts;
    without `instance` that is a `facts_error`); without the gate (delete, `spine check`,
    regenerate, relabel and rewrite from `spine wiki`) the file stays as it is. Every commit
    takes the instance's facts file along, and `delete` takes a deleted chat's facts out of it.
    With the setup's `client` and `db` (the instance decides the wiki's facts:
    settings.decides_facts) every finish then runs the basket over all instances' files
    (_facts_step)."""
    enrichment = "required"

    def __init__(self, repo: str | Path, *,
                 enrichment_of: Callable[[str], Enrichment | None],
                 pages: PageSetup | None, rules: Rules = Rules(),
                 chat_template: str | None = None, today: Callable[[], str] | None = None,
                 publisher: Publisher | None = None,
                 home: str | Path | None = None, author: str, instance: str | None = None,
                 commit_author: Author | None = None, name: str = "wiki",
                 forge: str | None = None, accepts_chats: bool = True,
                 facts: FactsSetup | None = None) -> None:
        self.repo = Path(repo)
        self.facts = facts
        # The gate's verdict on a chat (use_gate); None: the facts file is not written.
        self._verdict: Callable[[str], Verdict] | None = None
        self.accepts_chats = accepts_chats
        self.name = name
        self.forge = forge
        self.namespace = str(Path(repo).resolve())
        self.rules = rules
        self.enrichment_of = enrichment_of
        self.pages = pages
        self._template = chat_template
        self._today = today if today is not None else utc_today
        self.publisher = publisher
        self.home = Path(home) if home is not None else None
        self._author = author
        self._instance = instance
        self._commit_author = commit_author
        # (edit_url, history_url) of a path on the forge's branch, as review.md links it.
        self._links = None if publisher is None else publisher.links
        # The chat files the last delete left because they are not spine's (by path): the CLI
        # names them.
        self.last_kept: tuple[str, ...] = ()
        self._reset()

    def use_gate(self, verdict: Callable[[str], Verdict]) -> None:
        """Hand in the gate's `verdict` (Gate.verdict; wiring.gate_for calls this once the gate
        is made, after the sink): the runs of this sink then write the instance's facts file
        (_share_facts) from what the gate would deliver."""
        self._verdict = verdict

    def pull(self) -> str:
        """Bring the forge's branch in before a run (Publisher.pull): "local" without a
        publisher."""
        return "local" if self.publisher is None else self.publisher.pull()

    def publish(self) -> dict:
        """Publish `HEAD` to the forge after a commit (Publisher.publish): {} without a
        publisher."""
        return {} if self.publisher is None else self.publisher.publish()

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[ChatFile]:
        """The chat file of the chat, from its stored enrichment, its author the wiki's
        (render_chat_file); [] without events, and without `accepts_chats` (the chat counted as
        not accepted). `tags` are not used: the tags come
        from the enrichment. With `home` the chat file is copied from the home wiki (_copy).
        Raises RuntimeError without an enrichment (the runner counts the chat as failed and
        retries it)."""
        if not events:
            return []
        if not self.accepts_chats:
            self._not_accepted += 1
            return []
        if self.home is not None:
            return [self._copy(document_id, events)]
        if self._template is None:
            raise RuntimeError(f"{document_id}: this wiki has no chat template to render with")
        return [render_chat_file(self._enrichment(document_id), events, self._template,
                                 author=self._author)]

    def _copy(self, document_id: str, events: list[Event]) -> ChatFile:
        """The chat file of the chat, copied from the home wiki: the home wiki's file of the chat
        (home_chat_file) as it is, hand edits and line ends included, made this wiki's copy
        (_as_copy) with the labels of the stored enrichment (chat_labels: labels belong to each
        wiki). Its names are the chat's (chat_paths), not the home file's. Raises ChatNotRendered (a
        RuntimeError "<document_id>: <reason>", the reason's code kept) when the home wiki has
        no file of the chat, cannot read one under its names, or has one of an older state of
        the chat (another content fingerprint than `events`), and without an enrichment.
        ChatNotDeliverable when the home wiki's file is not spine's (a person adopted it, or it
        has no `author`): no person's text is copied under Spine's name."""
        home_text, reason = home_chat_file(self.home, document_id, events)
        if home_text is None:
            raise (ChatNotDeliverable if not_deliverable(reason) else ChatNotRendered)(
                document_id, reason)
        text = self._as_copy(home_text, chat_labels(self._enrichment(document_id)))
        path, *fallbacks = chat_paths(document_id, min(event.ts for event in events))
        return ChatFile(path, document_id, content_fingerprint([event.id for event in events]),
                        text, tuple(fallbacks))

    def _as_copy(self, text: str, labels: Sequence[str]) -> str:
        """`text`, a chat file of the home wiki, as this wiki's copy of it: its `topics` line
        made `labels` (rewrite_topics); its `author` line stays the home file's."""
        return rewrite_topics(text, labels)

    def _enrichment(self, document_id: str) -> Enrichment:
        """The chat's stored enrichment; ChatNotRendered (chat.no_enrichment) without one."""
        enrichment = self.enrichment_of(document_id)
        if enrichment is None:
            raise ChatNotRendered(document_id, Message("chat.no_enrichment", {}))
        return enrichment

    def upsert(self, item: ChatFile, *, async_: bool = False, force: bool = False) -> str:
        """Write the chat file unless it is there for the same content. Its names (`path`, then
        the `fallbacks`) are tried in order: a file of this chat under one of them is its file;
        a name holding another chat's file is skipped. Its file of the same content fingerprint
        is left as it is, hand edits and all ("unchanged"), unless `force` (rewrite: the chat
        enriched anew). Its file that is not spine's (a human adopted it: owned_by_spine) is
        never written ("not spine's"): the run names it (`foreign`) and counts it nowhere. That
        is told before the head is read as a chat file's, so a person's head without `chat_id`
        (trimmed to what they keep) under one of the names is the chat's file too (_theirs). Else,
        the chat grown or forced, the new text is built first: the labels a split gave the old
        file are kept (keep_split_labels; the first rewrite of a run whose labels changed reads
        the wiki's state for the topics of the labels, and a broken topics.toml fails the chat).
        A text equal to the old file's is not written, and nothing is committed ("unchanged";
        for a grown chat the front matter always differs). Else, before the new text is written
        ("rewritten"), a file git does not hold as it is (a hand edit not committed yet) is
        committed alone (_keep_hand_edit), so the edit stays in the history. Without a file of
        the chat, it is written under the first free name ("new"). Returns the outcome in
        quotes. A file that cannot be read is never overwritten, nor another chat's, nor one
        that cannot be committed so first: RuntimeError on an unreadable name (before any later
        name), when every name is taken or that commit fails, and the runner retries the chat
        on the next run."""
        names = (item.path, *item.fallbacks)
        free = None
        for name in names:
            file = self.repo / name
            if not file.exists():
                if free is None:
                    free = name
                continue
            try:
                old = read_wiki_file(self.repo, file)
                head = parse_front_matter(old)
                # Ownership first: a person's head need not be a chat file's (_theirs).
                front = None if not owned_by_spine(old) else read_front_matter(old)
            except READ_ERRORS as exc:
                raise RuntimeError(f"{name}: cannot read its front matter ({exc}); "
                                   f"fix or delete the file") from exc
            if front is None:
                if not _theirs(head, {item.chat_id}, mine=True):
                    continue
                self._foreign.add(name)
                return "not spine's"
            if front["chat_id"] != item.chat_id:
                continue
            if front["content_fingerprint"] == item.content_fp and not force:
                return self._counted("unchanged")
            text = self._keep_splits(item.text, front["topics"])
            if text == old:
                return self._counted("unchanged")
            self._keep_hand_edit(name)
            write_file(file, text, repo=self.repo)
            return self._counted("rewritten")
        if free is None:
            raise RuntimeError(
                f"{item.path}: every name is taken by another chat ({', '.join(names)})")
        write_file(self.repo / free, item.text, repo=self.repo)
        return self._counted("new")

    def _counted(self, outcome: str) -> str:
        """Count the chat as `outcome` ("new", "rewritten", "unchanged") and return it."""
        self._counts[outcome] += 1
        return outcome

    def _keep_hand_edit(self, name: str) -> None:
        """Before the chat file `name` (relative to the repo) is rewritten: commit it alone when
        it differs from HEAD (changed, staged or untracked: a hand edit, `spine wiki edit` whose
        commit failed, or a file of a run that did not get to its commit), `spine: keep <name>
        as it was before rewriting it`, so the rewrite never overwrites a text git does not
        hold. Nothing else staged or changed goes into that commit. A commit that fails (a wiki
        folder in another letter case too: commit_file) raises RuntimeError: the chat fails, its
        file is not rewritten, and the runner retries it."""
        try:
            commit_file(self.repo, name, KEEP_SUBJECT.format(name=name),
                        author=self._commit_author)
        except WikiRepoError as exc:
            raise RuntimeError(
                f"{name}: cannot commit it as it was before rewriting it ({exc})") from exc

    def finish(self) -> dict:
        """Once per run: check the repo, with `home` make the copies equal to the home wiki's
        files (_sync_from_home), read its state (a broken topics.toml or mapping.toml raises
        here, before anything but the copies is written), run the page step, write the derived
        files (each atomically and only when it changes), commit the wiki paths if anything
        changed, and publish (with a forge). Returns the counts of this run and of the wiki and
        what publish returned (see _finish). Without a page setup it checks the repo, syncs the
        copies, commits and publishes, nothing else (see _commit_chats). The per-run state
        (chat counts, the date, the topics of labels) starts again after every finish, failed or
        not."""
        return self._finish(())

    def regenerate(self, topics: Sequence[str] | None) -> dict:
        """Rebuild the pages of `topics` from all their chats and pages (None: every page the
        LLM writes), then finish the run as `finish` does. Each topic is normalised like a label
        and follows topics.toml (canonical); every topic with a page counts (plan.all_topics: a
        promoted one, or one a human or agent page is tagged with; a list of links has nothing
        to rebuild). Raises ValueError, before any LLM call or write, on a topic without a page,
        and without a page setup."""
        self._require_pages()
        if topics is None:
            return self._finish(ALL)
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._day())
            scan = scan_pages(root, read_ignore(root))
            pages = set(all_topics(state.model, tagged(scan.pages, state.topics)[0]))
            force: list[str] = []
            for topic in topics:
                found = canonical(normalize_label(topic), state.topics)
                if found not in pages:
                    raise ValueError(f"{topic!r} has no page (only promoted or tagged topics have one)")
                force.append(found)
        except BaseException:
            self._reset()
            raise
        return self._finish(list(dict.fromkeys(force)))

    def relabel(self) -> dict:
        """Give every chat file the labels of its current enrichment, splits kept (relabel_chats;
        only the `topics` line changes), then finish the run as `finish` does. The result has
        the counts of finish and `relabeled`, `relabel_unchanged` and `relabel_skipped`. Raises
        ValueError without a page setup, before anything is read or written."""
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

    def rewrite(self, events_of: Callable[[str], list[Event]],
                since: datetime | None = None,
                progress: Callable[[int, int, str, str], None] | None = None) -> dict:
        """Write every chat file of the wiki anew from its current enrichment, through the way a
        grown chat takes (upsert with `force`: an uncommitted hand edit committed first, splits
        kept, an equal text not written), then finish the run as `finish` does. For
        each readable chat file (scan_chats, in path order) `events_of(chat_id)` gives the
        chat's events; it must give none for a chat that is deleted or on the delete list (its
        file then stays, as sync never delivers such a chat). A file is skipped (_rewritable)
        unless its chat's enrichment is current for it (is_current with the file's content
        fingerprint, as relabel), the events are those of the file (a grown chat waits for its
        run, and for its approval) and, with `since` (a time with a time zone), the enrichment
        was made at or after it (enriched_before): a chat whose new summary failed keeps its
        file, a correction by hand included. A file that no longer lies under one of the chat's
        names (moved by hand) is skipped too, so no second file of the chat is written. A chat
        whose rendering or upsert raises RuntimeError fails alone, "<chat_id>: <reason>", and the
        others go on. A file that is not spine's is not written (upsert), and counts as skipped.
        `progress(i, n, chat_id, status)` is called after each chat, with `status`
        "rewritten", "unchanged", "skipped", "not spine's" or "failed: <reason>". The result has
        the counts of finish, `rewrite_skipped` and `rewrite_failures`. Anything else raised
        before finish starts the per-run state again, as relabel does."""
        skipped, failures = 0, []
        try:
            chats, _ = scan_chats(check_repo(self.repo))
            for i, chat in enumerate(chats, 1):
                try:
                    item = self._rewritable(chat, events_of(chat.chat_id), since)
                    status = "skipped" if item is None else self.upsert(item, force=True)
                except RuntimeError as exc:
                    failures.append(f"{chat.chat_id}: {exc}")
                    status = f"failed: {exc}"
                else:
                    if status in ("skipped", "not spine's"):
                        skipped += 1
                if progress is not None:
                    progress(i, len(chats), chat.chat_id, status)
        except BaseException:
            self._reset()
            raise
        return {**self._finish(()), "rewrite_skipped": skipped, "rewrite_failures": failures}

    def _rewritable(self, chat: ChatRecord, events: list[Event],
                    since: datetime | None) -> ChatFile | None:
        """The chat file to write anew over the file of `chat` (rewrite), or None to skip it:
        without an enrichment current for the file, without `events` or with others than the
        file's, with an enrichment made before `since`, or when the file lies under none of the
        chat's names."""
        e = self.enrichment_of(chat.chat_id)
        if not is_current(e, chat.content_fp) or not events:
            return None
        if content_fingerprint([event.id for event in events]) != chat.content_fp:
            return None
        if since is not None and enriched_before(e, since):
            return None
        items = self.render_chat(chat.chat_id, events)
        if not items:                  # the wiki accepts no chats
            return None
        (item,) = items
        return item if chat.path in (item.path, *item.fallbacks) else None

    def delete(self, document_ids: list[str]) -> None:
        """Remove the chat file of a deleted chat and commit `spine: delete <n> chat file(s)`.
        `document_ids` are the chat's branch ids; the main branch carries the chat's own id, so
        every readable chat file whose `chat_id` is among them is removed. An id without a file
        counts as done. The pages are left to the next run, which rebuilds those that lose a
        source. Raises WikiRepoError for a repo that is not the top of a git work tree (spine
        delete builds the sink without the CLI's check), and RuntimeError when a file under one
        of a chat's names (chat_paths, in any year folder) cannot be read: it may be the chat's
        own. Both before anything is removed. A file of the chat that is not spine's (a human
        adopted it; told before its head is read as a chat file's, so a head trimmed by hand
        without `chat_id` under one of the chat's names is the chat's: _theirs) is left,
        neither removed nor committed, and kept as `last_kept` (its path;
        the CLI names it, the next run's review.md too). The entries of the chat leave the
        instance's facts file (_drop_facts) in the same commit; when only that file shrinks, it is
        committed alone. Then, with a forge, it publishes, also when nothing was left to remove,
        so a re-run publishes what a failed call could not; a failure there is a PublishError (a
        RuntimeError) "publish failed: …", with the chat file removed and committed."""
        self.last_kept = ()
        root = check_repo(self.repo)
        ids = set(document_ids)
        names = {name.rsplit("/", 1)[1]
                 for document_id in document_ids for name in chat_paths(document_id, "0000")}
        chats = root / "chats"
        doomed, kept = [], []
        for file in sorted(chats.glob("**/*.md")):
            if file.name == "README.md":
                continue
            named = file.name in names and file.parent.parent == chats
            try:
                text = read_wiki_file(root, file)
                head = parse_front_matter(text)
                # Ownership first: a person's head need not be a chat file's (_theirs).
                front = None if not owned_by_spine(text) else read_front_matter(text)
            except READ_ERRORS:
                if named:
                    path = file.relative_to(root).as_posix()
                    raise RuntimeError(f"{path}: cannot read its front matter; fix or delete "
                                       f"it by hand, then re-run") from None
                continue
            if front is None:
                if _theirs(head, ids, mine=named):
                    kept.append(file.relative_to(root).as_posix())
            elif front["chat_id"] in ids:
                doomed.append(file)
        self.last_kept = tuple(kept)
        self._foreign.update(kept)
        for file in doomed:
            file.unlink()
        shrunk = self._drop_facts(root, ids)
        message = f"spine: delete {len(doomed)} chat file(s)"
        if doomed or shrunk:
            commit_all(root, message, author=self._commit_author, own=self._own_files())
        # Always: a call with nothing left to remove publishes what an earlier one could not.
        try:
            self.publish()
        except WikiRepoError as exc:
            raise PublishError(f"publish failed: {exc}") from None

    def _finish(self, force: Collection[str] | object) -> dict:
        """The end of a run, with update_pages' `force` (`()`, a list of topic ids, or ALL). With
        `home` it first syncs the copies (_sync_from_home), before the state is read, so the page
        step sees them. Returns the chat counts of the run (_chats), the counts of the wiki, the
        counts of the page step and its LLM calls, `committed` and `page_failures`, every failure
        as "<topic>: <reason>" (holding the reason's coded message, spine.messages.coded), and
        `foreign` (_foreign_paths: the files not spine's the run left). Every value
        is an int or bool but `page_failures` and `foreign`, lists.
        `pages` counts the pages that exist after the run, `pages_failed` the pages that failed
        (each once). Then come the values of publish (none without a forge or with nothing to
        publish), or
        `publish_error`, the message of its WikiRepoError: a failed publish keeps the counts and
        is retried by the next run. Without a page setup the details are the chat counts of the
        run and `committed`, then publish's (see _commit_chats). The commit message
        starts `spine: <chats>` (_chats). Before the state is read, the facts step runs
        (_facts_step: with `facts` and the gate the instance's facts file is written, and the
        commit takes it along; on the maintainer's instance the basket is reconciled); its
        details come last but publish's."""
        try:
            root = check_repo(self.repo)
            synced = None if self.home is None else self._sync_from_home(root)
            shared = self._facts_step(root)
            if self.pages is None:
                return self._commit_chats(root, synced, shared)
            today = self._day()
            state = read_state(root, self.rules, today)
            report, state = update_pages(root, state, self.rules, self.pages, today=today,
                                         force=force)
            foreign = self._foreign_paths(report)
            self._write_derived(root, state, report)
            model = state.model
            topics = sum(1 for topic in model.topics.values() if topic.promoted)
            candidates = len(model.topics) - topics
            chats, counts = self._chats(synced)
            written = report.new + report.folded + report.rebuilt
            message = (f"spine: {chats}; {written} pages written; {topics} topics, "
                       f"{candidates} candidates")
            committed = commit_all(root, message, author=self._commit_author,
                                   pages=self._topic_pages(root, report),
                                   own=self._own_files())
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
                       "page_failures": [coded(f"{topic}: {reason}", reason)
                                         for topic, reason in report.failures],
                       "foreign": foreign, **shared}
            return self._published(details)
        finally:
            self._reset()

    @staticmethod
    def _topic_pages(root: Path, report: PagesReport) -> list[str]:
        """The topic pages a run commits (commit_all leaves out each that is not spine's, so
        never an adopted page): those at the paths of _meta/paths.toml, those deleted in this
        run and the kept paths a person moved a page away from. Raises WikiRepoError, so that
        nothing is committed, when paths.toml cannot be read."""
        try:
            kept = load_paths(root).values()
        except PathsFileError as exc:
            raise WikiRepoError(f"{exc}; nothing committed") from None
        return [*kept, *report.deleted_paths, *report.moved_from]

    def _commit_chats(self, root: Path, synced: int | None, shared: dict) -> dict:
        """The end of a run without a page setup, after the sync of the copies (`synced`
        written; None without `home`) and the facts step (`shared`, the details of
        _facts_step): commit the wiki paths and the facts file (commit_all; in effect the chat
        files of the run, since the pages and derived files come in committed from the
        maintaining instance) and publish as _finish does. No state is read (no topics.toml, no
        date), nothing else written, no LLM called. `foreign` names the chat files not spine's
        that this run left (by path)."""
        chats, details = self._chats(synced)
        message = f"spine: {chats}"
        details["committed"] = commit_all(root, message, author=self._commit_author,
                                          own=self._own_files())
        details["foreign"] = sorted(self._foreign)
        details.update(shared)
        return self._published(details)

    def _own_files(self) -> list[str]:
        """Spine's own files besides the wiki paths that every commit takes along: the facts
        file of `instance` (facts_path), none without one (load_config checks the name). Only
        this instance writes it; commit_all leaves it out while git does not know it."""
        return [] if self._instance is None else [facts_path(self._instance)]

    def _facts_step(self, root: Path) -> dict:
        """The facts step of a run: the instance's facts file (_share_facts), then, with the
        setup's `client` and `db` (this instance decides the wiki's facts), the run over the
        basket of this sink: all instances' files (read_facts_files) reconciled (reconcile, with
        the basket opened on `db` and closed here), each of its values as `facts_<key>`. A file
        that cannot be read stops the basket for this run (decision 8: reconcile never gets a
        part of the facts, which would delete the open entries of that user): it is named in
        `facts_files` ([path, reason], each path once, a lone surrogate of a file name
        replaced, so the details print and store as UTF-8) and nothing else happens. So does a
        problem of the instance's own file that _share_facts names: written anew from the young
        chats only, or not written, it may hold a part of its facts. So does an instance
        without `instance` (_share_facts' `facts_error`): it has no file, and its facts would
        be missing from the basket. A failed
        routing call (FactsLLMError) is `facts_error`, its reason, and so is a basket that
        cannot be used (sqlite3.Error: the SSOT locked or broken): the
        basket stays as it is and the wiki's run goes on (pages, chat files, commit). A
        ValueError (FactStore.take: a key twice, a programming error) is not caught. Returns
        the details ({} without `facts`)."""
        details = self._share_facts(root)
        facts = self.facts
        if facts is None or facts.client is None or facts.db is None or "facts_error" in details:
            return details
        found, problems = read_facts_files(root)
        if problems or details.get("facts_files"):
            named = [[_safe(path), _safe(reason)]
                     for path, reason in [*details.get("facts_files", []), *problems]]
            details["facts_files"] = [problem for i, problem in enumerate(named)
                                      if problem[0] not in {p for p, _ in named[:i]}]
            return details
        try:
            with closing(FactStore(facts.db)) as store:
                counts = reconcile(root, self.name, found, store=store, client=facts.client,
                                   oldest=facts.oldest())
        except FactsLLMError as exc:
            return {**details, "facts_error": str(exc)}
        except sqlite3.Error as exc:            # the basket (locked, broken)
            return {**details, "facts_error": f"the facts basket in {facts.db}: {exc}"}
        return {**details, **{f"facts_{key}": value for key, value in counts.items()}}

    def _share_facts(self, root: Path) -> dict:
        """Write the instance's facts file `_facts/<instance>.json` anew, with spine.toml's
        `author` as its author (with `facts` and the gate; else {} and the file stays as it is;
        without `instance` nothing is written and the coded wiki.instance_missing is
        `facts_error`: a wiki that accepts facts needs it): the file as it was (`previous`; an unreadable one counts as empty and
        is named as a `facts_files` problem [path, reason]), the chats enriched since
        `facts.oldest()`, the gate's verdict on each of them and on each chat of the file
        (shared.own_facts): a delivered chat's facts come from its stored enrichment
        (candidates_of, with its tags, title and chat_date), each with the user and its chat
        file in this wiki (`chat_path`, from scan_chats: spine's chat files only; None
        without one). Written only when the text changes (write_file). A file that cannot be
        read as a file (a symbolic link, a folder) is not written: it is named, the run goes
        on. Returns `facts_shared`, the number of entries, and `facts_files` when there is a
        problem."""
        if self.facts is None or self._verdict is None:
            return {}
        if self._instance is None:
            missing = Message("wiki.instance_missing", {})
            return {"facts_error": coded(missing.text, missing)}
        user, verdict = self.facts.user, self._verdict
        path = facts_path(self._instance)
        file = root / path
        problems: list[list[str]] = []
        try:
            previous = parse_facts_file(read_wiki_file(root, file))
        except FileNotFoundError:
            previous = []
        except UnicodeDecodeError:
            previous, problems = [], [[path, "not UTF-8"]]
        except FactsFileError as exc:
            previous, problems = [], [[path, str(exc)]]
        except OSError as exc:
            return {"facts_files": [[path, os_reason(exc)]]}
        chat_paths_of = {chat.chat_id: chat.path for chat in scan_chats(root)[0]}

        def facts_of(chat_id: str) -> list[Fact]:
            e = self.enrichment_of(chat_id)
            if e is None:
                return []
            return [replace(fact, user=user, chat_path=chat_paths_of.get(chat_id))
                    for fact in candidates_of(e.result, document_id=chat_id,
                                              chat_date=e.chat_date, tags=e.tags,
                                              title=e.title)]

        oldest = self.facts.oldest()
        shared = own_facts(previous, self.facts.recent(oldest),
                           lambda chat_id: verdict(chat_id).kind, facts_of, oldest)
        write_file(file, render_facts_file(user, shared), repo=root)
        return {"facts_shared": len(shared), **({"facts_files": problems} if problems else {})}

    def _drop_facts(self, root: Path, ids: Collection[str]) -> bool:
        """Take the entries of the chats `ids` out of this instance's facts file (delete); True
        when the file shrank. The file keeps its author. No file (without `instance` there is
        none), or one that cannot be read, is left as it is (False): the next run with the gate
        writes it anew, without the deleted chats."""
        names = self._own_files()
        if not names:
            return False
        file = root / names[0]
        try:
            facts = parse_facts_file(read_wiki_file(root, file))
        except (OSError, UnicodeDecodeError, FactsFileError):
            return False
        kept = [fact for fact in facts if fact.document_id not in ids]
        if len(kept) == len(facts):
            return False
        # The file's author (each fact's user): it shrank, so it held one.
        return write_file(file, render_facts_file(facts[0].user, kept), repo=root)

    def _chats(self, synced: int | None) -> tuple[str, dict]:
        """The chat counts of the run, for the commit message ("<n> new, <n> rewritten chats";
        with `home` "<n> new, <n> rewritten, <n> synced chats") and as details (`chats_new`,
        `chats_rewritten`, `chats_unchanged`, without `accepts_chats` `chats_not_accepted`, the
        chats left out, and with `home` `chats_synced`, the copies the sync wrote)."""
        new, rewritten = self._counts["new"], self._counts["rewritten"]
        details = {"chats_new": new, "chats_rewritten": rewritten,
                   "chats_unchanged": self._counts["unchanged"]}
        if not self.accepts_chats:
            details["chats_not_accepted"] = self._not_accepted
        if synced is None:
            return f"{new} new, {rewritten} rewritten chats", details
        details["chats_synced"] = synced
        return f"{new} new, {rewritten} rewritten, {synced} synced chats", details

    def _sync_from_home(self, root: Path) -> int:
        """Make this wiki's copies equal to the home wiki's chat files (v2-wiki-team-app-design
        §5.5.5: "always like the home wiki"); returns the number of files written. For every
        readable chat file here (scan_chats) whose chat the home wiki has a readable file of
        (scan_chats of `home`):
        - another content fingerprint than the home file's: nothing (the chat changed, and
          delivering it takes the change over; with approval = "manual" after a new approval);
        - the target is the home file's text with this file's `topics` line (labels belong to
          each wiki), its `author` line the home file's (_as_copy);
        - a file that is not spine's (a human adopted it: owned_by_spine): nothing, the run
          names it (`foreign`);
        - an `author` of this file other than the target's: nothing (another person's chat
          file, `spine:<their name>`, or a file that is no copy);
        - else the file is written (write_file) when it differs from the target.
        An unreadable file on either side is skipped (each wiki's review.md names it, if that
        wiki builds its pages here). It never
        creates or removes a file, reads no topics.toml or mapping.toml, and calls no LLM. Files
        are read as bytes and decoded as UTF-8, so CRLF stays."""
        home = {chat.chat_id: chat for chat in scan_chats(self.home)[0]}
        synced = 0
        for chat in scan_chats(root)[0]:
            source = home.get(chat.chat_id)
            if source is None or source.content_fp != chat.content_fp:
                continue
            target = self._as_copy(read_wiki_file(self.home, self.home / source.path),
                                   chat.labels)
            file = root / chat.path
            text = read_wiki_file(root, file)
            if not owned_by_spine(text):
                self._foreign.add(chat.path)
                continue
            if parse_front_matter(text).get("author") != parse_front_matter(target).get("author"):
                continue
            if text != target:
                write_file(file, target, repo=root)
                synced += 1
        return synced

    def _published(self, details: dict) -> dict:
        """`details` with the values of publish, or `publish_error`. Always, also without a new
        commit: a run publishes what an earlier one could not. A failure is reported, not raised,
        so the counts of the run stay."""
        try:
            details.update(self.publish())
        except WikiRepoError as exc:
            details["publish_error"] = str(exc)
        return details

    def _require_pages(self) -> None:
        """Page work (regenerate, relabel) needs a page setup: a ValueError without one. The
        per-run state starts again, as after a failed finish."""
        if self.pages is None:
            self._reset()
            raise ValueError(NO_PAGES)

    def _foreign_paths(self, report: PagesReport) -> list[str]:
        """The files not spine's this run left, by path: upsert, delete, the sync of the copies
        and the split of the page step (a person adopted them, or they cannot be read). Not a
        finding of review.md: a page a person adopted is theirs (scan_chats reads no such file,
        so every chat file of the state is spine's)."""
        return sorted({*self._foreign, *report.foreign})

    def _write_derived(self, root: Path, state: WikiState, report: PagesReport) -> None:
        """mapping.toml, README.md (the entry), INDEX.md (the full index, with the pages without
        a topic), the year lists (these three in the language of the wiki's pack),
        candidates.md, review.md (with the files of people and agents the page step found:
        PagesReport), SCHEMA.md and wiki-schema.toml (render_wiki_schema, with the wiki's forge
        and its own `ignore` globs kept), from the state after the page step. A year list is
        written for every year folder (four digits) with chat files (readable or not) and
        removed, with its folder if that is empty then, for one without. A README.md in any
        other folder below chats/ is the user's."""
        model = state.model
        write_file(root / "_meta" / "mapping.toml", render_mapping(model.assignments), repo=root)
        pack = self.pages.pack
        write_file(root / "README.md",
                   render_readme(self.name, model, state.chats, report.statuses, self.rules, pack,
                                 loose=report.loose),
                   repo=root)
        write_file(root / "INDEX.md",
                   render_index(model, state.chats, report.statuses, self.rules, pack,
                                loose=report.loose), repo=root)
        paths = [chat.path for chat in state.chats] + [path for path, _ in state.unreadable]
        years = {parts[1] for parts in (path.split("/") for path in paths)
                 if len(parts) > 2 and _YEAR.fullmatch(parts[1])}
        for year in sorted(years):
            write_file(root / "chats" / year / "README.md",
                       render_year_index(year, state.chats, pack), repo=root)
        for index in sorted((root / "chats").glob("*/README.md")):
            if _YEAR.fullmatch(index.parent.name) and index.parent.name not in years:
                refuse_linked(root, index, name=True)    # never a file in a link's target
                index.unlink()
                try:
                    index.parent.rmdir()
                except OSError:
                    pass                      # something else lies there
        write_file(root / "_meta" / "candidates.md", render_candidates(model, self.rules),
                   repo=root)
        write_file(root / "_meta" / "review.md",
                   render_review(model, state.chats, state.unreadable, self.rules,
                                 report.statuses, report.problems,
                                 unreadable_pages=report.unreadable_pages, copies=report.copies,
                                 broken_links=report.broken_links,
                                 without_author=report.without_author, links=self._links),
                   repo=root)
        write_file(root / "SCHEMA.md", SCHEMA_MD.read_bytes().decode("utf-8"), repo=root)
        write_file(root / "wiki-schema.toml",
                   render_wiki_schema(self.forge, read_ignore(root)), repo=root)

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
        """The state of a run, before the first upsert: the chat counts (those not accepted
        too), the files not spine's left so far (by path), the date (not asked yet) and the
        topics of labels (not read yet)."""
        self._counts = {"new": 0, "rewritten": 0, "unchanged": 0}
        self._not_accepted = 0
        self._foreign: set[str] = set()
        self._today_of_run: str | None = None
        self._topic_of: Callable[[str], str] | None = None


def _theirs(head: dict, ids: Collection[str], *, mine: bool) -> bool:
    """Whether a file that is not spine's, its front matter `head` (parse_front_matter: a
    person's, so it need not be a chat file's), is the file of a chat of `ids`: its `chat_id`
    is one of them, or it has no string `chat_id` (a person trimmed the head) and lies under
    one of the chat's names (`mine`)."""
    chat_id = head.get("chat_id")
    return chat_id in ids if isinstance(chat_id, str) else mine


def _topic_of(state: WikiState) -> Callable[[str], str]:
    """The topic of a label (as written) in `state`: its assignment in the topic model, else
    where topics.toml puts it (canonical)."""
    assignments, topics = state.model.assignments, state.topics

    def topic_of(label: str) -> str:
        key = normalize_label(label)
        found = assignments.get(key)
        return found.topic if found is not None else canonical(key, topics)

    return topic_of
