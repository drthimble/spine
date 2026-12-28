"""The wiki sink (v2-wiki-team-app-design §5.5): a thin adapter over spine/wiki. Per delivered chat
it writes the chat file into a local git repo; at the end of every run it maps the topic labels to
topics, runs the page step (pages.update_pages: the page of every promoted or tagged topic
folded, rebuilt or split through the LLM, or a list of links), writes the index, the year lists,
`_meta/mapping.toml`, `_meta/candidates.md`, `_meta/review.md`,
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
A wiki whose settings accept facts gets the author's facts file `_facts/<author>.json` from
every run that has the gate (spine/facts/shared.py): the facts the author shares with this wiki
now; the entries of chats this instance does not know (another instance of the author) stay. On
the instance that decides the wiki's facts (its maintainer) every run then reads all authors'
files and reconciles the basket (spine/facts/run.py): proposals for the human pages, nothing
written to the wiki.
A run that builds the pages first takes over what the user answered in Colliculus, as corrections
(`_corrections/`, spine/wiki/corrections.py).
The walkthrough is docs/wiki.md."""
from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from spine.colliculus import ColliculusError
from spine.enrich.store import Enrichment, enriched_before, is_current
from spine.errtext import os_reason
from spine.facts.candidates import candidates_of
from spine.facts.llm import FactsLLMError
from spine.facts.run import reconcile
from spine.facts.shared import (FactsFileError, FactsSetup, facts_path, file_problem,
                                own_facts, parse_facts_file, read_facts_files,
                                render_facts_file)
from spine.facts.store import Fact, FactStore
from spine.log import content_fingerprint
from spine.messages import Message, coded
from spine.schema import Event
from spine.sink.runner import Verdict
from spine.wiki.authors import file_kind
from spine.wiki.chatfile import (READ_ERRORS, ChatFile, ChatNotDeliverable, ChatNotRendered,
                                 chat_head, chat_labels, chat_paths, home_chat_file, is_theirs,
                                 keep_split_labels, not_deliverable, relabel_chats,
                                 render_chat_file, rewrite_topics, scan_chats)
from spine.wiki.corrections import (Answer, deleted_files, own_files, take_answers,
                                     untracked_files)
from spine.wiki.frontmatter import front_matter_end, parse_front_matter
from spine.wiki.git import Author, WikiRepoError
from spine.wiki.pagefile import SCHEMA_MD, render_wiki_schema
from spine.wiki.pages import ALL, PageSetup, PagesReport, update_pages
from spine.wiki.paths import PathsFileError, load_paths
from spine.wiki.plan import all_topics
from spine.wiki.publish import Publisher
from spine.wiki.repo import (check_repo, commit_all, commit_file, read_wiki_file,
                             refuse_linked, write_file)
from spine.wiki.report import (listed, render_candidates, render_folder_index,
                               render_folder_readmes, render_index, render_readme, render_review,
                               render_year_index)
from spine.wiki.settings import (SETTINGS_FILE, WikiSettingsError, builds_pages,
                                 decides_facts, read_settings)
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
    """Writes one chat file per chat (`render_chat`) into the git repo `repo` and, in `finish`,
    the pages, the derived files and one commit.
    - `enrichment_of(document_id)`: the chat's stored enrichment.
    - `chat_template`: a checked chat template; None for a wiki that renders none (a copy, a
      sink built to delete or check): render_chat then fails.
    - `today()`: the date (YYYY-MM-DD) of dormant topics and rebuilt pages; by default UTC's,
      asked once per run.
    - `pages` (pages.PageSetup): how the pages are written; None builds none (pages = false, or
      another maintainer): finish commits the chat files and publishes only, and regenerate and
      relabel are a ValueError.
    - `accepts_chats` false: render_chat gives no chat file, finish counts the chats left out
      (`chats_not_accepted`). Such a wiki holds the pages people write, in the folders they
      chose: with `pages`, finish lists it by its folders, a `README.md` in every folder and an
      INDEX.md of every page, and writes no list of links as a topic's page (_write_derived).
    - `publisher` (publish.Publisher): `pull()` before a run, every commit published, review.md
      links the forge; None: a local wiki.
    - `home`: the home wiki's working copy (None: this is it); render_chat then copies its chat
      file, and every finish first syncs the copies (_sync_from_home).
    - `author`: spine.toml's; chat files rendered here start `author: "spine:<author>"`.
      `commit_author` (git.Author; None: git's identity) authors every commit.
    - `name`: its [sinks.<name>]; `forge`: its connection's forge (None: local), the anchor rule
      of wiki-schema.toml.
    - `facts` (shared.FactsSetup; None unless `accepts` has "facts"): with the gate (use_gate)
      every run writes the author's facts file `_facts/<author>.json` first
      (_share_facts), and with the setup's `client` and `db` (this instance decides the facts)
      every finish runs the basket (_facts_step). Every commit takes the facts file along;
      `delete` takes a deleted chat's facts out of it.
    - `answers()` (colliculus.read_answers; None: nobody is asked): the user's answers to
      contradictions by the name of their wiki, asked once by every run that builds the pages
      (_take_answers)."""
    enrichment = "required"

    def __init__(self, repo: str | Path, *,
                 enrichment_of: Callable[[str], Enrichment | None],
                 pages: PageSetup | None, rules: Rules = Rules(),
                 chat_template: str | None = None, today: Callable[[], str] | None = None,
                 publisher: Publisher | None = None,
                 home: str | Path | None = None, author: str,
                 commit_author: Author | None = None, name: str = "wiki",
                 forge: str | None = None, accepts_chats: bool = True,
                 facts: FactsSetup | None = None,
                 answers: Callable[[], Mapping[str, Sequence[Answer]]] | None = None) -> None:
        self.repo = Path(repo)
        self.facts = facts
        self._answers = answers
        # The gate's verdict on a chat (use_gate); None: the facts file is not written. And
        # whether this instance knows a chat (its SSOT): the others' entries stay in the file.
        self._verdict: Callable[[str], Verdict] | None = None
        self._known: Callable[[str], bool] = lambda chat_id: True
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
        self._commit_author = commit_author
        # (edit_url, history_url) of a path on the forge's branch, as review.md links it.
        self._links = None if publisher is None else publisher.links
        # The chat files the last delete left because they are not spine's (by path): the CLI
        # names them.
        self.last_kept: tuple[str, ...] = ()
        self._reset()

    def use_gate(self, verdict: Callable[[str], Verdict],
                 known: Callable[[str], bool] = lambda chat_id: True) -> None:
        """Hand in the gate's `verdict` (Gate.verdict; wiring.gate_for calls this once the gate
        is made, after the sink) and `known`, whether this instance's SSOT knows a chat
        (EventLog.knows): the runs of this sink then write the author's facts file
        (_share_facts) from what the gate would deliver, leaving the entries of chats it does
        not know as they are."""
        self._verdict = verdict
        self._known = known

    def pull(self) -> str:
        """Bring the forge's branch in before a run (Publisher.pull): "local" without a
        publisher. The run then follows the wiki's settings as the pull left them
        (_follow_settings): the sink was built from the working copy before it."""
        if self.publisher is None:
            return "local"
        merged = self.publisher.pull()
        self._follow_settings()
        return merged

    def _follow_settings(self) -> None:
        """Switch off what the wiki's _meta/wiki.toml no longer allows this instance, read as
        the pull left it: no pages when they are off or another author is the maintainer
        (builds_pages), no chat files without `chats` in `accepts`, no facts file without
        `facts`, no basket for another maintainer (decides_facts). So a setting that turns
        something off on the forge holds for the run that pulls it, and spine writes no file
        the wiki no longer hands it. What a pull turns on starts with the next run, whose sink
        is built with it. A wiki without the file stays as built (wiring refuses it before a
        sink is built); a file that cannot be read or used is a WikiRepoError: the wiki does
        not run."""
        try:
            settings = read_settings(self.repo)
        except WikiSettingsError as exc:
            raise WikiRepoError(str(exc)) from None
        except (OSError, UnicodeDecodeError) as exc:
            raise WikiRepoError(f"{SETTINGS_FILE} cannot be read ({os_reason(exc)})") from None
        if settings is None:
            return
        if not builds_pages(settings, self._author):
            self.pages = None
        if "chats" not in settings.accepts:
            self.accepts_chats = False
        if "facts" not in settings.accepts:
            self.facts = None
        elif self.facts is not None and not decides_facts(settings, self._author):
            self.facts = replace(self.facts, client=None, db=None)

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
        (home_chat_file) as it is, hand edits and line ends included, its `author` line too, with
        the `topics` line made the labels of the stored enrichment (rewrite_topics, chat_labels:
        labels belong to each wiki). Its names are the chat's (chat_paths), not the home file's.
        Raises ChatNotRendered (a RuntimeError "<document_id>: <reason>", the reason's code kept)
        when the home wiki has no file of the chat, cannot read one under its names, or has one of
        an older state of the chat (another content fingerprint than `events`), and without an
        enrichment. ChatNotDeliverable when the home wiki's file is not spine's (a person adopted
        it, or it has no `author`): no person's text is copied under Spine's name."""
        home_text, reason = home_chat_file(self.home, document_id, events)
        if home_text is None:
            raise (ChatNotDeliverable if not_deliverable(reason) else ChatNotRendered)(
                document_id, reason)
        text = rewrite_topics(home_text, chat_labels(self._enrichment(document_id)))
        path, *fallbacks = chat_paths(document_id, min(event.ts for event in events))
        return ChatFile(path, document_id, content_fingerprint([event.id for event in events]),
                        text, tuple(fallbacks))

    def _enrichment(self, document_id: str) -> Enrichment:
        """The chat's stored enrichment; ChatNotRendered (chat.no_enrichment) without one."""
        enrichment = self.enrichment_of(document_id)
        if enrichment is None:
            raise ChatNotRendered(document_id, Message("chat.no_enrichment", {}))
        return enrichment

    def upsert(self, item: ChatFile, *, async_: bool = False, force: bool = False) -> str:
        """Write the chat file unless it is there for the same content; returns the outcome:
        - its names (`path`, then `fallbacks`) are tried in order; a name holding another chat's
          file is skipped;
        - a file a person adopted (chat_head, is_theirs: also a head trimmed without `chat_id`)
          is never written: "not spine's", named in `foreign`, counted nowhere;
        - the same content fingerprint: "unchanged", hand edits kept, unless `force`;
        - else the new text keeps the labels a split gave the old file (keep_split_labels); a
          text equal to the old one is "unchanged"; else an uncommitted hand edit is committed
          alone first (_keep_hand_edit), then the file is "rewritten";
        - without a file of the chat it is written under the first free name: "new".
        RuntimeError (the runner retries the chat next run) on an unreadable name (before any
        later name), when every name is taken, or when the keep commit fails."""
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
                head, front = chat_head(old)
            except READ_ERRORS as exc:
                raise RuntimeError(f"{name}: cannot read its front matter ({exc}); "
                                   f"fix or delete the file") from exc
            if front is None:
                if not is_theirs(head, {item.chat_id}, mine=True):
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
        without `chat_id` under one of the chat's names is the chat's: chat_head, is_theirs) is
        left, neither removed nor committed, and kept as `last_kept` (its path; the CLI names it,
        the next run's review.md too). The entries of the chat leave the author's facts file
        (_drop_facts) in the same commit; when only that file shrinks, it is committed alone. Then,
        with a forge, it publishes, also when nothing was left to remove, so a re-run publishes what
        a failed call could not; a failure there is a PublishError (a RuntimeError) "publish failed:
        …", with the chat file removed and committed."""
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
                head, front = chat_head(text)
            except READ_ERRORS:
                if named:
                    path = file.relative_to(root).as_posix()
                    raise RuntimeError(f"{path}: cannot read its front matter; fix or delete "
                                       f"it by hand, then re-run") from None
                continue
            if front is None:
                if is_theirs(head, ids, mine=named):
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
        """The end of a run, with update_pages' `force` (`()`, topic ids, or ALL): sync the copies
        (_sync_from_home, with `home`), run the facts step (_facts_step), take over the answers
        from Colliculus (_take_answers), then the page step, the derived files and one commit
        `spine: <chats>; …` that takes the facts file along, the corrections Spine wrote
        (corrections.own_files), those of them a person deleted (deleted_files) and those a split
        gave another topic (PagesReport.corrections). One by hand that a page cites and git does
        not have is a problem in review.md: its person commits it.
        Without a page setup only the chats are committed (_commit_chats). Returns the chat
        counts (_chats), the wiki's and the page step's counts and LLM calls, `committed`,
        `page_failures` ("<topic>: <reason>", coded), `foreign` (_foreign_paths), the details of
        the facts step and of the answers, then publish's or `publish_error` (a failed publish keeps the counts;
        the next run retries it)."""
        try:
            root = check_repo(self.repo)
            synced = None if self.home is None else self._sync_from_home(root)
            shared = self._facts_step(root)
            if self.pages is None:
                return self._commit_chats(root, synced, shared)
            shared |= self._take_answers(root)
            today = self._day()
            state = read_state(root, self.rules, today)
            report, state = update_pages(root, state, self.rules, self.pages, today=today,
                                         force=force, link_lists=self.accepts_chats)
            corrections = sorted({*own_files(root), *deleted_files(root), *report.corrections})
            # A page links them, so the others would get a dead link.
            report.problems = sorted([*report.problems, *(
                f"{path}: a topic page cites it, but git does not have it; commit it"
                for path in set(report.cited) & set(untracked_files(root)) - set(corrections))])
            foreign = self._foreign_paths(report)
            readmes = self._write_derived(root, state, report)
            model = state.model
            topics = sum(1 for topic in model.topics.values() if topic.promoted)
            candidates = len(model.topics) - topics
            chats, counts = self._chats(synced)
            written = report.new + report.folded + report.rebuilt
            message = (f"spine: {chats}; {written} pages written; {topics} topics, "
                       f"{candidates} candidates")
            committed = commit_all(root, message, author=self._commit_author,
                                   pages=[*self._topic_pages(root, report), *readmes],
                                   own=[*self._own_files(), *corrections])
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
        file of the author (facts_path), none for an author that cannot name one
        (file_problem). Only the author's instances write it; commit_all leaves it out while
        git does not know it."""
        return [] if file_problem(self._author) is not None else [facts_path(self._author)]

    def _take_answers(self, root: Path) -> dict:
        """Ask Colliculus (`answers`) and write a correction for each new answer about this wiki
        (corrections.take_answers): {"corrections": the number written}, {} when nobody is asked.
        An answer counts only when Colliculus read its entry from this very folder: another Spine
        may have a wiki of the same name. Those about another one, those without a folder
        (Colliculus has not looked at the wiki since its update) and those that cannot be used are
        counted in `corrections_error`.
        Only a run that builds the pages asks, so only the maintainer's: an answer without a text
        takes the entry off the page for everybody. A failure never stops the run: it is
        `corrections_error`, the reason, and the next run asks again."""
        if self._answers is None:
            return {}
        skipped: list[str] = []
        try:
            answers = self._answers().get(self.name, ())
            mine = [answer for answer in answers if _same_folder(answer.repo, root)]
            details = {"corrections": take_answers(root, mine, author=self._author,
                                                   pack=self.pages.pack, skipped=skipped)}
            problems = []
            unknown = sum(not answer.repo for answer in answers)
            if others := len(answers) - len(mine) - unknown:
                problems.append(f"{others} about another wiki of this name")
            if unknown:
                problems.append(
                    f"{unknown} waiting until Colliculus has looked at this wiki again")
            if skipped:
                more = "; …" if len(skipped) > 5 else ""
                problems.append(f"{len(skipped)} left out ({'; '.join(skipped[:5])}{more})")
            if problems:
                details["corrections_error"] = "; ".join(problems)
            return details
        except ColliculusError as exc:
            return {"corrections_error": str(exc)}
        except OSError as exc:
            return {"corrections_error": f"cannot write a correction: {os_reason(exc)}"}

    def _facts_step(self, root: Path) -> dict:
        """The facts step of a run: the author's facts file (_share_facts), then, with the
        setup's `client` and `db` (this instance decides the wiki's facts), the run over the
        basket of this sink: all authors' files (read_facts_files) reconciled (reconcile, with
        the basket opened on `db` and closed here), each of its values as `facts_<key>`. A file
        that cannot be read stops the basket for this run (decision 8: reconcile never gets a
        part of the facts, which would delete the open entries of that user): it is named in
        `facts_files` ([path, reason], each path once, a lone surrogate of a file name
        replaced, so the details print and store as UTF-8) and nothing else happens. So does a
        problem of the author's own file that _share_facts names: written anew from the young
        chats only, or not written, it may hold a part of its facts. So does an author that
        cannot name a facts file (_share_facts' `facts_error`): it has no file, and its facts
        would be missing from the basket. A failed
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
        """Write the author's facts file `_facts/<author>.json` (with `facts` and the gate; else
        {} and the file stays) from the file as it was, the chats enriched since
        `facts.oldest()` and the gate's verdict on each chat this instance knows
        (shared.own_facts: the entries of a chat it does not know, another instance's of the
        author, stay); each fact carries the user and its chat file here (`chat_path`). Written
        only when the text changes. For an author that cannot name a file (file_problem)
        nothing is written: `facts_error` is the coded wiki.facts_author. A previous file that is no
        facts file counts as empty and is a
        `facts_files` problem [path, reason]; one that cannot be read as a file (a link, a
        folder) is named and not written. A previous file that cannot be read is so rewritten
        from the local database: the entries of deferred chats come back once those chats are
        delivered, and the problem shows as `facts_files`. Returns `facts_shared` (the number of
        entries) and `facts_files` when there is a problem."""
        if self.facts is None or self._verdict is None:
            return {}
        user, verdict = self.facts.user, self._verdict
        if (why := file_problem(user)) is not None:
            refused = Message("wiki.facts_author", {"author": user, "why": why})
            return {"facts_error": coded(refused.text, refused)}
        path = facts_path(user)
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
                           lambda chat_id: verdict(chat_id).kind, facts_of, oldest,
                           known=self._known)
        write_file(file, render_facts_file(user, shared), repo=root)
        return {"facts_shared": len(shared), **({"facts_files": problems} if problems else {})}

    def _drop_facts(self, root: Path, ids: Collection[str]) -> bool:
        """Take the entries of the chats `ids` out of the author's facts file (delete); True
        when the file shrank. The file keeps its author. No file (an author that cannot name
        one has none), or one that cannot be read, is left as it is (False): the next run with
        the gate writes it anew, without the deleted chats."""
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
        readable chat file here (scan_chats: a file a human adopted is none) whose chat the home
        wiki has a readable file of (scan_chats of `home`):
        - another content fingerprint than the home file's: nothing (the chat changed, and
          delivering it takes the change over; with approval = "manual" after a new approval);
        - the target is the home file's text with this file's `topics` line (labels belong to
          each wiki: rewrite_topics), its `author` line the home file's;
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
            target = rewrite_topics(read_wiki_file(self.home, self.home / source.path),
                                    chat.labels)
            file = root / chat.path
            text = read_wiki_file(root, file)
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

    def _write_derived(self, root: Path, state: WikiState, report: PagesReport) -> list[str]:
        """mapping.toml, README.md (the entry), INDEX.md (the full index, with the pages without
        a topic), the year lists (these three in the language of the wiki's pack),
        candidates.md, review.md (with the files of people and agents the page step found:
        PagesReport), SCHEMA.md and wiki-schema.toml (render_wiki_schema, with the wiki's forge
        and its own `ignore` globs kept), from the state after the page step. A year list is
        written for every year folder (four digits) with chat files (readable or not) and
        removed, with its folder if that is empty then, for one without. A README.md in any
        other folder below chats/ is the user's.

        A wiki that takes no chats (`accepts_chats` false) is listed by its folders instead:
        README.md at the top and in every folder with a page in or below it
        (render_folder_readmes; none below chats/, where the year lists lie) and INDEX.md with
        every page by its folder (render_folder_index).

        Spine never writes over a README.md a person wrote: the one at the top stays when its
        head does not say it is Spine's (_a_persons), one in a folder when it is there and not
        among the lists Spine wrote (PagesReport.indexes). A list of Spine's whose folder has
        no page any more, or in a wiki that takes chats, is removed, with its folder if that is
        empty then. Returns the paths of the folder lists written or removed, which the commit
        takes along."""
        model = state.model
        write_file(root / "_meta" / "mapping.toml", render_mapping(model.assignments), repo=root)
        pack = self.pages.pack
        if self.accepts_chats:
            readmes = {"README.md": render_readme(self.name, model, state.chats, report.statuses,
                                                  self.rules, pack, loose=report.loose)}
            index = render_index(model, state.chats, report.statuses, self.rules, pack,
                                 loose=report.loose)
        else:
            entries = listed(report.pages, report.statuses)
            readmes = render_folder_readmes(
                self.name, [entry for entry in entries if not entry.path.startswith("chats/")],
                pack)
            index = render_folder_index(entries, pack)
        if not _a_persons(root, root / "README.md"):
            write_file(root / "README.md", readmes.pop("README.md"), repo=root)
        readmes.pop("README.md", None)
        ours = set(report.indexes)
        folder_lists = sorted(path for path in readmes
                              if path in ours or not os.path.lexists(root / path))
        for path in folder_lists:
            write_file(root / path, readmes[path], repo=root)
        for path in sorted(ours - set(readmes)):
            refuse_linked(root, root / path, name=True)    # never a file in a link's target
            (root / path).unlink()
            folder = (root / path).parent
            while folder != root:
                try:
                    folder.rmdir()
                except OSError:
                    break                     # something else lies there
                folder = folder.parent
        write_file(root / "INDEX.md", index, repo=root)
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
        return sorted({*folder_lists, *ours})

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


def _same_folder(path: str, root: Path) -> bool:
    """Whether the folder `path`, as another program names it, is `root`; no for one that is not
    there or is no path."""
    try:
        return os.path.samefile(path, root)
    except (OSError, ValueError):
        return False


def _a_persons(root: Path, file: Path) -> bool:
    """Whether the README.md `file` at the top of the working copy `root` is a person's: it has
    a head, and the head does not say `author: spine` (a head the wiki cannot read is a
    person's). Spine writes its own without a head, so a file without one is Spine's to write,
    as is a missing one; a file that cannot be read is left to write_file, which says why."""
    try:
        text = read_wiki_file(root, file)
    except (OSError, UnicodeDecodeError):
        return False
    if front_matter_end(text.split("\n")) is None:
        return False
    return file_kind(text) == "human"


def _topic_of(state: WikiState) -> Callable[[str], str]:
    """The topic of a label (as written) in `state`: its assignment in the topic model, else
    where topics.toml puts it (canonical)."""
    assignments, topics = state.model.assignments, state.topics

    def topic_of(label: str) -> str:
        key = normalize_label(label)
        found = assignments.get(key)
        return found.topic if found is not None else canonical(key, topics)

    return topic_of
