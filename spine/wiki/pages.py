"""The page step of a wiki run (v2-wiki-team-app-design §5.5.2): every topic with a page gets
one (plan.all_topics: a promoted topic, or one a human or agent page is tagged with). A page
into which a chat or an agent page flows is written by the LLM: its chats and pages are folded
onto it, or it is rebuilt from all of them (plan.plan_page, synth.PageWriter); a page grown too
large is split once per run (synth.Splitter), which rewrites the labels of the chats that move.
Any other page is a list of links to its human pages, made without the LLM (render_link_page),
and the page data it had is deleted; a wiki that takes no chats has no such lists (update_pages'
`link_lists`): there the `README.md` of every folder lists its pages (report.py). Every page is
rendered and checked before it is written.

Where a page lies: Spine knows its topic pages by their front matter (`author: "spine"` and
`topic_id`, sources.scan_pages), not by their path, and keeps the path of each in
`_meta/paths.toml` (paths.locate). A new page goes next to its parent's page (plan.page_parent;
a topic without one in a folder named after its first segment), named after the topic and a
random suffix; Spine never moves it afterwards. A page a person moved is written where it lies.
A file at the kept path that is not Spine's (a person adopted it, or its front matter cannot be
read) stays as it is: the topic gets a new page next to it, its page data stays, and the adopted
file is a human page like any other (a source of the topic through its `tags`). A second Spine
file of a topic is a copy: Spine leaves it and names it (PagesReport.copies); a topic whose page
lies only in copies, none at the kept path, rests (it is neither folded nor rendered) until a
person removes or adopts one. A topic renamed in topics.toml keeps its page: the `topic_id` of
the pages and the keys of `_meta/paths.toml` follow topics.toml (canonical).

Spine writes a topic page only where no file lies or at Spine's file of the same topic, and
deletes only that file of a topic that lost its page. A page that fails is reported and its page
file stays as it was (none, for a new one); its page data keeps the batches done, so the next
run goes on from there. The other pages go on. Every file goes through repo.write_file, so a run
without changes calls no LLM and writes nothing. Corrections (spine/wiki/corrections.py) flow in
like chats, but only onto a page the LLM writes that is there without them: they make no page and
count nowhere. One that only sets a contradiction aside is done here, on every run. The links of
every human and agent page are checked (PagesReport.broken_links), never repaired."""
from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from spine.enrich.llm import ChatClient, LLMTally
from spine.errtext import os_reason
from spine.messages import coded
from spine.wiki import anchors
from spine.wiki.anchors import Slug
from spine.wiki.authors import owned_by_spine
from spine.wiki.chatfile import (READ_ERRORS, chat_file_body, read_front_matter, rewrite_topics,
                                 split_labels)
from spine.wiki.corrections import Corrections, scan_corrections, set_aside
from spine.wiki.frontmatter import (FrontMatterError, parse_front_matter,
                                    parse_page_front_matter)
from spine.wiki.language import LanguagePack
from spine.wiki.pagefile import (Link, PageContent, PageContext, PageData, PageDataError,
                                 content_chars, data_path, dump_page_data,
                                 is_correction_ref, parse_page_data, path_of, ref_of, render_link_page, render_page,
                                 template_headings, validate_page)
from spine.wiki.paths import (PATHS_FILE, Located, PathsFileError, creation_folder, load_paths,
                              locate, new_path, path_problem, render_paths)
from spine.wiki.paths import suffix as random_suffix
from spine.wiki.plan import (Action, PageRules, all_topics, keep_promotable, labels_into,
                             oversize_tokens, owner, page_form, page_parent, plan_page,
                             related, resolve_see_also, split_due, wanted)
from spine.wiki.records import PageRecord, is_page_ref
from spine.wiki.repo import read_wiki_file, refuse_linked, write_file
from spine.wiki.sources import PageScan, broken_links, read_ignore, scan_pages, tagged
from spine.wiki.state import WikiState, read_state
from spine.wiki.synth import PageError, PageWriter, SourceChat, Splitter
from spine.wiki.topics import ChatRecord, Rules, TopicsFile, canonical, normalize_label

# What set_aside spares, for the next runs: topic -> Dismissal.matter -> subjects. Only there
# once a contradiction set aside had one like it beside it.
SPARED_FILE = "_meta/set-aside.json"
# `force` for every page the LLM writes (`spine wiki regen --all`).
ALL = object()


@dataclass(frozen=True)
class PageSetup:
    """What the page step of a wiki works with, the same in every run: the LLM side (`writer`
    folds and rebuilds pages, `splitter` proposes splits), the checked page `template`, the
    wiki's language pack `pack` (the LLM writes in its llm_language; its `links` template makes
    the link lists), the thresholds `page_rules`, the token estimate `chars_per_token`
    (characters per token), the heading anchor rule `slug` (the forge's, Forgejo's without one),
    `progress`, which gets a line per page fold or rebuild and per split check, and `suffix`,
    which makes the suffix of a new page's name (paths.suffix; tests give fixed ones). Built
    once per sink (build); a WikiSink without one maintains no pages."""
    writer: PageWriter
    splitter: Splitter
    template: str
    pack: LanguagePack
    page_rules: PageRules
    chars_per_token: float
    slug: Slug = anchors.slug
    progress: Callable[[str], None] | None = None
    suffix: Callable[[], str] = random_suffix

    @classmethod
    def build(cls, client: ChatClient, *, template: str, page_prompt: str, split_prompt: str,
              pack: LanguagePack, chars_per_token: float, page_rules: PageRules,
              slug: Slug = anchors.slug,
              progress: Callable[[str], None] | None = None,
              suffix: Callable[[], str] = random_suffix) -> PageSetup:
        """The setup whose writer and splitter call `client` with the checked prompts
        `page_prompt` and `split_prompt` (synth.load_wiki_prompt), in the llm_language of
        `pack`; a section of a page may not take a heading of `template` (template_headings),
        which is the page template of the wiki's language pack."""
        writer = PageWriter(client, page_prompt, language=pack.llm_language,
                            chars_per_token=chars_per_token,
                            batch_tokens=page_rules.batch_tokens,
                            reserved=template_headings(template))
        splitter = Splitter(client, split_prompt, language=pack.llm_language,
                            excerpt_chars=page_rules.split_excerpt_chars)
        return cls(writer, splitter, template, pack, page_rules, chars_per_token, slug, progress,
                   suffix)


@dataclass(frozen=True)
class PageStatus:
    """A page after the page step, for the index and review.md. `path` is where its page lies
    (`_meta/paths.toml`; "" for a topic that rests without one). `title` and `description` come
    from the page data, or are the topic id (a link list's title: PageContent.empty) and "". The
    page data's `regenerated`, `reason`, `split_on`, `split_into` and `split_checked` are None
    (or empty) for a page without data. `tokens` is the estimated size of a page larger than
    `split_tokens` (plan.oversize_tokens), None for any other. `behind` counts the chats that
    flow into the page but are not yet among its sources. `linkable`: Spine's page file exists
    after the step (written now or before), so it can be linked. `pages` are the human and agent
    pages of its topic, by path."""
    topic: str
    title: str
    description: str
    path: str
    regenerated: str | None
    reason: str | None
    split_on: str | None
    split_into: tuple[str, ...]
    tokens: float | None
    split_checked: int | None
    behind: int
    linkable: bool
    pages: tuple[PageRecord, ...] = ()


@dataclass
class PagesReport:
    """What the page step did. Counts: pages written `new`, `folded`, `rebuilt` (each once,
    by what it last got), `deleted` (topics without a page), `splits`. `failures` are
    (topic, reason), a reason holding a coded message; `problems` (sorted) what was found on the
    way; `statuses` every page's PageStatus; `tally` the LLM calls. Each sorted: `foreign` (chat
    files not spine's a split left), `copies` (path, topic), `broken_links` (page,
    destination), `without_author`, `unreadable_pages` (path, reason), `loose` (human and agent
    pages without a valid tag), `deleted_paths` (topic pages deleted now), `moved_from` (kept
    paths a person moved a page away from), `pages` (every human and agent page, by path),
    `indexes` (the folder lists Spine wrote: PageScan.indexes), `corrections` (the paths of the
    corrections whose `topics` a split rewrote, whoever wrote them) and `cited` (the paths of
    those that are sources of a page)."""
    new: int = 0
    folded: int = 0
    rebuilt: int = 0
    deleted: int = 0
    splits: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    statuses: dict[str, PageStatus] = field(default_factory=dict)
    tally: LLMTally = field(default_factory=LLMTally)
    foreign: tuple[str, ...] = ()
    copies: tuple[tuple[str, str], ...] = ()
    broken_links: tuple[tuple[str, str], ...] = ()
    without_author: tuple[str, ...] = ()
    unreadable_pages: tuple[tuple[str, str], ...] = ()
    loose: tuple[PageRecord, ...] = ()
    deleted_paths: tuple[str, ...] = ()
    moved_from: tuple[str, ...] = ()
    pages: tuple[PageRecord, ...] = ()
    indexes: tuple[str, ...] = ()
    corrections: tuple[str, ...] = ()
    cited: tuple[str, ...] = ()


def update_pages(root: Path, state: WikiState, rules: Rules, setup: PageSetup, *, today: str,
                 force: Collection[str] | object = (),
                 link_lists: bool = True) -> tuple[PagesReport, WikiState]:
    """The page step on the wiki working copy `root`, whose `state` was just read, with `setup`:
    find every topic's page (see the module), fold or rebuild every page the LLM writes (those
    in `force`, or all for ALL, are rebuilt), split the pages grown too large once, a page whose
    fold failed included (then plan every page again on the state read anew, the split pages
    rebuilt), delete the page data and page of topics without a page and the page data of link
    lists, render every page (but one whose fold failed in this run, whose page file stays as it
    was), its heading anchors checked by the setup's `slug` (validate_page), write
    `_meta/paths.toml` and check the links of the human and agent pages. `today` (YYYY-MM-DD)
    dates a rebuild and a split. Without `link_lists` (a wiki that takes no chats) a topic whose
    page would be a list of links has no page: one it had is deleted like that of any topic
    without a page. Returns the report and the state after the step (read anew after a split).
    The walkthrough is docs/wiki-pages.md."""
    return _Step(Path(root), rules, setup, today, link_lists).run(state, force)


@dataclass
class _View:
    """The pages of one state of the wiki: every topic with a page, by id; the page data that
    could be read, by topic; the topics whose data could not (together: the topics of all data
    files); the chats that flow into each page (plan.wanted); the human and agent pages of each
    topic (ref -> record; sources.tagged); the form of each page (plan.page_form); the wiki's
    corrections and those that flow into each page the LLM writes (ref -> record)."""
    state: WikiState
    pages: list[str]
    datas: dict[str, PageData]
    invalid: set[str]
    want: dict[str, dict[str, ChatRecord]]
    tagged: Mapping[str, Mapping[str, PageRecord]]
    forms: dict[str, str]
    corrections: Corrections
    notes: dict[str, dict[str, ChatRecord]]

    def flow(self, topic: str) -> dict[str, ChatRecord]:
        """The chats and the corrections that flow into the page `topic`, by ref."""
        return {**self.want[topic], **self.notes.get(topic, {})}


class _Step:
    """One run of update_pages."""

    def __init__(self, root: Path, rules: Rules, setup: PageSetup, today: str,
                 link_lists: bool = True):
        self.root, self.rules, self.today = root, rules, today
        self.link_lists = link_lists
        self.writer, self.splitter, self.template = setup.writer, setup.splitter, setup.template
        self.links_template = setup.pack.links
        self.page_rules, self.chars_per_token = setup.page_rules, setup.chars_per_token
        self.progress = setup.progress or (lambda line: None)
        self.slug, self.suffix = setup.slug, setup.suffix
        self.report = PagesReport()
        self.done: dict[str, str] = {}     # page -> "new", "folded" or "rebuilt"
        self.failed: set[str] = set()
        # The pages whose fold failed in this run: their data may hold only the batches done,
        # so they are not rendered.
        self.unfinished: set[str] = set()
        # The chat files not spine's that a split left (by path).
        self.foreign: set[str] = set()
        # The corrections whose labels a split rewrote (by path).
        self.moved_corrections: set[str] = set()
        # What is spared from being set aside, per page (SPARED_FILE); None: it cannot be read.
        self.spared: dict[str, dict[str, set[str]]] | None = {}
        # Where the pages lie (_scan, _locate): the pages of the repo, the human and agent
        # pages of every topic, Spine's files of every topic and the paths of paths.toml (both
        # by canonical topic id), where each page is written this run, the topics that rest,
        # the copies (path, topic), the paths given out this run (casefolded).
        self.scan = PageScan({}, {}, (), ())
        self.tagged: dict[str, dict[str, PageRecord]] = {}
        self.found: dict[str, tuple[str, ...]] = {}
        self.registry: dict[str, str] = {}
        self.paths: dict[str, str] = {}
        self.paused: set[str] = set()
        self.copies: set[tuple[str, str]] = set()
        self.given: set[str] = set()
        # The topics whose path was made in this run (new, or next to an adopted page), and
        # those of them _meta/paths.toml holds already.
        self.fresh: set[str] = set()
        self.kept: set[str] = set()
        # The topics whose new path could not be kept: neither folded nor written.
        self.unkept: set[str] = set()
        # The paths of the pages written in this run, and those deleted.
        self.written: set[str] = set()
        self.deleted_paths: list[str] = []
        # The kept paths of the pages a person moved, where no file is left.
        self.moved_from: set[str] = set()

    def run(self, state: WikiState, force) -> tuple[PagesReport, WikiState]:
        self._scan(state.topics)
        view = self._read(state)
        llm = {topic for topic in view.pages if view.forms[topic] == "llm"}
        forced = llm if force is ALL else set(force)
        for topic in sorted(forced - set(view.pages)):
            self.report.problems.append(f"{topic}: not regenerated, it has no generated page")
        for topic in sorted(forced - llm & set(view.pages)):
            self.report.problems.append(
                f"{topic}: not regenerated, a list of links has nothing to rebuild")
            self.progress(f"page {topic}: a list of links, nothing to rebuild")
        # Before the LLM sees the pages; what it writes is treated before it is saved (_fold).
        self.spared = _read_spared(self.root)
        if self.spared is None:
            self.report.problems.append(
                f"{SPARED_FILE}: cannot be used; until it is repaired or deleted, only a "
                f"contradiction with exactly the subject of a note is taken off")
        self._set_aside(view)
        self._fold_all(view, lambda topic: "command" if topic in forced else None)
        split = self._split_all(view)
        if split:
            # The labels moved: plan every page again, the split ones rebuilt; `force` was done.
            state = read_state(self.root, self.rules, self.today)
            view = self._read(state)
            self._fold_all(view, lambda topic: "split" if topic in split else None)
            for topic, into in split.items():
                data = view.datas.get(topic)
                if data is not None:
                    # The chats that flow into the page now: its sources fall short of them
                    # when the rebuild failed.
                    self._save(view, dataclasses.replace(
                        data, split_checked=len(view.want.get(topic, {})), split_on=self.today,
                        split_into=into))
        self._delete_orphans(view)
        self._render(view)
        self._write_paths(view.pages)
        report = self.report
        for kind in self.done.values():
            setattr(report, kind, getattr(report, kind) + 1)
        report.statuses = {topic: self._status(view, topic) for topic in view.pages}
        report.problems = sorted(set(report.problems))
        report.failures.sort(key=lambda failure: failure[0])
        report.foreign = tuple(sorted(self.foreign))
        report.corrections = tuple(sorted(self.moved_corrections))
        report.cited = tuple(sorted({path_of(ref) for data in view.datas.values()
                                     for ref in data.sources if is_correction_ref(ref)}))
        report.copies = tuple(sorted(self.copies))
        report.broken_links = self._broken_links()
        report.without_author = self.scan.without_author
        report.unreadable_pages = self.scan.unreadable
        report.pages = tuple(page for _, page in sorted(self.scan.pages.items()))
        report.indexes = self.scan.indexes
        report.deleted_paths = tuple(sorted(self.deleted_paths))
        report.moved_from = tuple(sorted(self.moved_from))
        return report, state

    # --- step 1: where the pages lie ---

    def _scan(self, topics: TopicsFile) -> None:
        """Read the pages (scan_pages, with the wiki's `ignore`), their topics (an invalid tag or
        a `tags` that is no list is a problem; a page without a valid tag is loose), Spine's
        files and paths.toml, both by canonical topic id. Of two paths.toml keys of one topic
        the one equal to it wins, else the first by sort. A paths.toml that cannot be read is a
        problem and is written anew from the pages found."""
        self.scan = scan_pages(self.root, read_ignore(self.root))
        self.tagged, invalid = tagged(self.scan.pages, topics)
        self.report.problems += [f"{path}: tag {tag!r} is no topic path" for path, tag in invalid]
        self.report.problems += [f"{path}: tags {value!r} is no list"
                                 for path, value in self.scan.tags_no_list]
        on_topic = {ref for refs in self.tagged.values() for ref in refs}
        self.report.loose = tuple(page for _, page in sorted(self.scan.pages.items())
                                  if page.ref not in on_topic)
        found: dict[str, list[str]] = {}
        for topic_id, paths in self.scan.spine.items():
            found.setdefault(_canonical(topic_id, topics), []).extend(paths)
        self.found = {topic: tuple(sorted(paths)) for topic, paths in found.items()}
        try:
            registered = load_paths(self.root)
        except PathsFileError as exc:
            self.report.problems.append(f"{exc}; written anew from the pages found")
            registered = {}
        keys: dict[str, list[str]] = {}
        for key in sorted(registered):
            keys.setdefault(_canonical(key, topics), []).append(key)
        self.registry = {topic: registered[topic if topic in names else names[0]]
                         for topic, names in keys.items()}
        self.given = {path.casefold() for path in self.registry.values()}

    def _locate(self, topics: Collection[str]) -> None:
        """Find the page of every topic of `topics` not found yet, parents first (by the number
        of segments): at its kept path, where a person moved it, or a new path (paths.locate).
        An adopted page gets a new page next to it; a new topic one next to its parent's page
        (page_parent among `topics`); a topic whose page lies only in copies rests."""
        with_page = frozenset(topics)
        for topic in sorted(set(topics) - set(self.paths) - self.paused,
                            key=lambda topic: (topic.count("/"), topic)):
            registered, _, where = self._where(topic)
            self.copies.update((path, topic) for path in where.copies)
            if where.how == "paused":
                self.paused.add(topic)
                continue
            if (where.how == "moved" and registered is not None
                    and not os.path.lexists(self.root / registered)):
                self.moved_from.add(registered)
            path = where.path
            if where.how in ("adopted", "new"):
                self.fresh.add(topic)
            if where.how == "adopted":
                path = self._new_path(topic, creation_folder(topic, registered))
            elif where.how == "new":
                parent = page_parent(topic, with_page)
                path = self._new_path(topic, creation_folder(
                    topic, self.paths.get(parent) if parent is not None else None))
            self.paths[topic] = path
            self.given.add(path.casefold())

    def _where(self, topic: str) -> tuple[str | None, tuple[str, ...], Located]:
        """The kept path of the page of `topic` (paths.toml; None without one), the files of
        Spine's of the topic found, and where its page is (paths.locate)."""
        registered = self.registry.get(topic)
        found = self.found.get(topic, ())
        taken = (registered is not None and registered not in found
                 and os.path.lexists(self.root / registered))
        return registered, found, locate(registered, found, taken)

    def _new_path(self, topic: str, folder: str) -> str:
        """A new path for the page of `topic` in `folder`: none a file on disk or a page of this
        run has, letter case ignored (a case-insensitive file system would mix them up)."""
        def taken(path: str) -> bool:
            return path.casefold() in self.given or _exists_ignoring_case(self.root, path)
        return new_path(topic, folder, taken, self.suffix)

    def _writable(self, topic: str, path: str) -> bool:
        """Whether Spine may write the page of `topic` at `path`: no file lies there, or Spine's
        file of this topic."""
        return not os.path.lexists(self.root / path) or path in self.found.get(topic, ())

    # --- step 2: the pages and their data ---

    def _read(self, state: WikiState) -> _View:
        pages = all_topics(state.model, self.tagged)
        if not self.link_lists:
            # No chat flows into a link list, so the chats of the other pages stay theirs.
            flow = wanted(state.model, state.chats, frozenset(pages))
            pages = [topic for topic in pages
                     if self._form(topic, len(flow[topic])) == "llm"]
        self._locate(pages)
        # The paths are kept before any page or page data is written: a run that ends early
        # leaves no page Spine would not find again.
        if self._write_paths(pages):
            self.kept |= self.fresh
        else:
            for topic in sorted(self.fresh - self.kept):
                self._fail(topic, f"its path could not be kept in {PATHS_FILE}")
                self.unkept.add(topic)
        want = wanted(state.model, state.chats, frozenset(pages))
        forms = {topic: self._form(topic, len(want[topic])) for topic in pages}
        datas: dict[str, PageData] = {}
        invalid: set[str] = set()
        base = self.root / "_meta" / "pages"
        for file in sorted(base.glob("**/*.json")):
            topic = file.relative_to(base).as_posix().removesuffix(".json")
            path = data_path(topic)
            try:
                data = parse_page_data(read_wiki_file(self.root, file), path)
                if data.topic != topic:
                    raise PageDataError(
                        f"{path}: topic: {data.topic!r} is not the topic of this file")
            except (PageDataError, OSError, UnicodeDecodeError) as exc:
                invalid.add(topic)
                if forms.get(topic) == "llm":
                    message = str(exc) if isinstance(exc, PageDataError) else (
                        f"{path}: {os_reason(exc)}")
                    self.report.problems.append(f"{message}; the page is rebuilt")
                continue
            datas[topic] = data
        for chat in state.chats:
            if _ref(chat.path) is None:
                self.report.problems.append(
                    f"{chat.path}: the file name does not fit chats/<year>/<name>.md; it is "
                    f"left out of the pages")
        corrections = scan_corrections(self.root, self.today)
        self.report.problems += [f"{path}: {reason}" for path, reason in corrections.problems]
        view = _View(state, pages, datas, invalid, want, self.tagged, forms, corrections,
                     self._notes(corrections, state.topics, forms))
        self._drop_link_data(view)
        return view

    def _notes(self, corrections: Corrections, topics: TopicsFile,
               forms: Mapping[str, str]) -> dict[str, dict[str, ChatRecord]]:
        """Per page the LLM writes (`forms`), ref -> record of the corrections whose topics it
        owns (plan.owner), as a chat flows through its labels. A topic without such a page is a
        problem, also of a correction that only sets aside (one for a topic above or below a page
        does its work there: _set_aside)."""
        notes: dict[str, dict[str, ChatRecord]] = {}
        for record in corrections.records:
            for label in record.labels:
                topic = _canonical(normalize_label(label), topics)
                page = owner(topic, forms)
                if page is None:
                    self.report.problems.append(f"{record.path}: {topic} has no page")
                elif forms[page] != "llm":
                    self.report.problems.append(
                        f"{record.path}: the page of {topic} is a list of links, which takes no "
                        f"correction")
                else:
                    notes.setdefault(page, {})[ref_of(record.path)] = record
        llm = [page for page, form in forms.items() if form == "llm"]
        for found in corrections.dismissed:
            for label in found.labels:
                topic = _canonical(normalize_label(label), topics)
                if not any(_same_line(topic, page) for page in llm):
                    self.report.problems.append(f"{found.path}: {topic} has no page")
        return notes

    def _set_aside(self, view: _View) -> None:
        """Take the contradictions a person set aside out of the data of every page the LLM
        writes and save it (_aside), without a call to the LLM. A topic that rests is left."""
        for topic in view.pages:
            data = view.datas.get(topic)
            if view.forms[topic] != "llm" or data is None or topic in self.paused:
                continue
            try:
                content = self._aside(view, topic, data.content)
                if content != data.content:
                    self._save(view, dataclasses.replace(data, content=content))
            except OSError as exc:
                self._fail(topic, os_reason(exc))

    def _aside(self, view: _View, topic: str, content: PageContent) -> PageContent:
        """`content` of the page `topic` without the contradictions set aside by the dismissals
        of its topic, or of one above or below it (a split moves entries): corrections.set_aside.
        A dismissal whose topic has a page of its own takes only its very subject off another:
        an entry like it there is another matter.
        What that spares is kept in SPARED_FILE, written before the page data; what is spared on
        a page above or below counts where this one has nothing of its own. A SPARED_FILE that
        cannot be used stays as it is. An OSError from writing it propagates."""
        topics = view.state.topics
        mine = []
        for found in view.corrections.dismissed:
            about = {other for label in found.labels
                     if _same_line(topic, other := _canonical(normalize_label(label), topics))}
            if about:
                elsewhere = topic not in about and any(view.forms.get(other) == "llm"
                                                       for other in about)
                mine.append(dataclasses.replace(found, exact=elsewhere))
        if not mine:
            return content
        day_of = {ref: record.chat_date[:10]
                  for record in (*view.state.chats, *view.corrections.records)
                  if (ref := _ref(record.path)) is not None}
        day_of |= {page.ref: page.updated for page in self.scan.pages.values() if page.updated}
        if self.spared is None:
            left, _ = set_aside(content.conflicts, mine, day_of, None)
            return dataclasses.replace(content, conflicts=left)
        own = self.spared.get(topic, {})
        before = {matter: set(subjects) for matter, subjects in own.items()}
        for other, spared in self.spared.items():
            if other != topic and _same_line(topic, other):
                for matter in spared.keys() - own.keys():
                    before.setdefault(matter, set()).update(spared[matter])
        left, after = set_aside(content.conflicts, mine, day_of, before)
        if after != before:
            self.spared[topic] = after
            write_file(self.root / SPARED_FILE, json.dumps(
                {page: {matter: sorted(subjects) for matter, subjects in sorted(spared.items())}
                 for page, spared in sorted(self.spared.items())},
                ensure_ascii=False, indent=1) + "\n", repo=self.root)
        return dataclasses.replace(content, conflicts=left)

    def _form(self, topic: str, chats: int) -> str:
        """The form of the page of `topic`, into which `chats` chats flow (plan.page_form)."""
        return page_form(chats, sum(page.kind == "agent"
                                    for page in self.tagged.get(topic, {}).values()))

    def _drop_link_data(self, view: _View) -> None:
        """Delete the page data of every link list (it had chats or agent pages before): a
        chat that comes back rebuilds the page ("new"). A topic that rests keeps it."""
        for topic in view.pages:
            if (view.forms[topic] != "links" or topic in self.paused
                    or (topic not in view.datas and topic not in view.invalid)):
                continue
            file = self.root / data_path(topic)
            try:
                refuse_linked(self.root, file)    # never a file in a link's target
                file.unlink(missing_ok=True)
            except OSError as exc:
                self._fail(topic, os_reason(exc))
                continue
            _prune(file.parent, self.root / "_meta" / "pages")
            view.datas.pop(topic, None)
            view.invalid.discard(topic)

    # --- step 3: fold or rebuild ---

    def _fold_all(self, view: _View, forced_of: Callable[[str], str | None]) -> None:
        """Plan and fold every page the LLM writes that has not failed in this run and does not
        rest. A page with a source whose chat file (or correction) cannot be read is kept
        (plan_page); review.md lists the file."""
        paths = [*(path for path, _ in view.state.unreadable), *view.corrections.unusable]
        unreadable = {ref for path in paths if (ref := _ref(path)) is not None}
        for topic in view.pages:
            if topic in self.failed or topic in self.paused or view.forms[topic] != "llm":
                continue
            forced = "invalid data" if topic in view.invalid else forced_of(topic)
            action = plan_page(topic, view.datas.get(topic), view.flow(topic), forced,
                               unreadable, view.tagged.get(topic, {}))
            if action.kind != "keep":
                self._fold(view, action)

    def _fold(self, view: _View, action: Action) -> None:
        topic, rebuild = action.topic, action.kind == "rebuild"
        old, want = view.datas.get(topic), view.flow(topic)
        mine = view.tagged.get(topic, {})
        split = (old.split_checked, old.split_on, old.split_into) if old else (None, None, ())
        base = {} if rebuild else dict(old.sources)

        def record(ref: str) -> ChatRecord | PageRecord:
            # plan_page folds only onto sources it still has: every ref is a key here.
            return mine[ref] if is_page_ref(ref) else want[ref]

        def checkpoint(content: PageContent, folded: tuple[str, ...]) -> None:
            # A rebuild is dated by its first batch; a fold keeps the date and counts its
            # chats and pages. An entry a person set aside is never on disk.
            content = self._aside(view, topic, content)
            sources = {**base, **{ref: record(ref).body_fp for ref in folded}}
            if rebuild:
                dated = (self.today, action.reason, 0)
            else:
                dated = (old.regenerated, old.reason, old.since_regen + len(folded))
            self._save(view, PageData(topic, content, sources, *dated, *split))

        try:
            chats = [self._source(view, topic, chat) for chat in action.chats]
            pages = f", {len(action.pages)} pages" if action.pages else ""
            self.progress(f"page {topic}: {action.kind} {action.reason}".rstrip()
                          + f" ({len(chats)} chats{pages})")
            self.writer.fold(topic, None if rebuild else old.content,
                             {ref: record(ref) for ref in base}, chats, self.report.tally,
                             checkpoint, pages=action.pages)
        except (PageError, *READ_ERRORS) as exc:
            self._fail(topic, coded(os_reason(exc), exc))
            self.unfinished.add(topic)
            return
        self.done[topic] = ("new" if action.reason == "new" else
                            "rebuilt" if rebuild else "folded")

    def _source(self, view: _View, topic: str, chat: ChatRecord,
                text: str | None = None) -> SourceChat:
        """The chat as it goes to the LLM: the body fresh from its file (`text`, else read),
        edits and all, as every reader of a summary takes it (chat_file_body: LF line ends,
        trimmed). A correction goes the same way. Raises READ_ERRORS."""
        if text is None:
            text = read_wiki_file(self.root, self.root / chat.path)
        ref = ref_of(chat.path)
        if is_correction_ref(ref):      # its labels are not the topic model's
            labels = tuple(label for label in chat.labels if topic == owner(
                _canonical(normalize_label(label), view.state.topics), view.pages))
        else:
            labels = labels_into(chat, topic, view.state.model, frozenset(view.pages))
        return SourceChat(ref, chat, chat_file_body(text), labels)

    # --- step 4: split ---

    def _split_all(self, view: _View) -> dict[str, tuple[str, ...]]:
        """Split every page due for it; the split pages and the topics they were split into. A
        page whose fold failed in this run is judged by its page data as stored: a page grown
        beyond what one answer can hold (its fold cut off at the output limit) would otherwise
        fail on every run and never shrink. If it splits, its failure is dropped: pass 2 rebuilds
        it from the chats that stay. A link list, a page that rests and one whose new path
        could not be kept are not split."""
        done: dict[str, tuple[str, ...]] = {}
        for topic in view.pages:
            data, want = view.datas.get(topic), view.want[topic]
            if (topic in self.paused or topic in self.unkept or view.forms[topic] != "llm"
                    or data is None or not want or not split_due(
                        data, len(want), content_chars(data.content), self.chars_per_token,
                        self.page_rules, self.rules)):
                continue
            try:
                into = self._split(view, topic, data, want)
            except (PageError, *READ_ERRORS) as exc:
                self._fail(topic, coded(os_reason(exc), exc))
                continue
            if into:
                done[topic] = into
                self.report.splits += 1
                self._unfail(topic)
            else:
                self._save(view, dataclasses.replace(data, split_checked=len(want)))
        return done

    def _split(self, view: _View, topic: str, data: PageData,
               want: Mapping[str, ChatRecord]) -> tuple[str, ...]:
        """Ask for groups and move the chats of those that get a page of their own: in each chat
        file, the labels that name the page's topic itself become `<topic>/<slug>`. A label that
        brings the chat here through a subtopic without a page stays (keep_split_labels could not
        recover a sideways move), and so does one below the topic that topics.toml makes an alias
        of it: a split the user undid. The labels are those of the file as it is now: an earlier
        split in this run may have rewritten it. A chat file that is not spine's keeps its
        labels (and the page): the step names it. Human and agent pages never move. The page's
        corrections are offered with the chats and move with their group, whoever wrote them
        (_move_corrections); the chats alone decide which groups are kept. Every file is read and
        rewritten in memory before any is written. The topics split into; () when nothing
        moves."""
        model, topics = view.state.model, view.state.topics
        notes = view.notes.get(topic, {})
        texts = {ref: read_wiki_file(self.root, self.root / chat.path)
                 for ref, chat in want.items()}
        chats = [self._source(view, topic, chat, texts[ref]) for ref, chat in want.items()]
        chats += [self._source(view, topic, note) for note in notes.values()]
        existing = [(sub.id, self._description(view, sub.id))
                    for sub in model.topics.values() if sub.parent == topic]
        self.progress(f"page {topic}: split check ({len(chats)} chats)")
        proposed = self.splitter.propose(topic, data.content, chats, existing, self.report.tally)
        current = {ref: read_front_matter(text)["topics"] for ref, text in texts.items()}

        def moves(label: str) -> bool:
            # A label an earlier split wrote has no assignment yet; it names another page's
            # subtopic.
            norm = normalize_label(label)
            found = model.assignments.get(norm)
            undone = norm.startswith(f"{topic}/") and topics.lookup(norm) == topic
            return found is not None and found.topic == topic and not undone

        theirs = {ref for ref, text in texts.items() if not owned_by_spine(text)}
        self.foreign.update(want[ref].path for ref in theirs)
        moving = {ref: set() if ref in theirs else {label for label in labels if moves(label)}
                  for ref, labels in current.items()}
        groups = {slug: tuple(ref for ref in refs if ref in want and moving[ref])
                  for slug, refs in proposed.items()}
        by_id = {chat.chat_id: chat for chat in view.state.chats}

        def chats_of(target: str) -> list[ChatRecord]:
            found = model.topics.get(target)
            return [by_id[chat_id] for chat_id in found.chats] if found else []

        kept = keep_promotable(topic, groups, want, self.rules, topics,
                               frozenset(view.pages), chats_of)
        rewritten = {want[ref].path: rewrite_topics(
                         texts[ref], split_labels(current[ref], moving[ref], f"{topic}/{slug}"))
                     for slug, refs in kept.items() for ref in refs}
        moved = self._move_corrections(topic, topics, {
            notes[ref].path: slug for slug in kept for ref in proposed[slug] if ref in notes})
        for path, text in {**rewritten, **moved}.items():
            write_file(self.root / path, text, repo=self.root)
        self.moved_corrections.update(moved)
        return tuple(canonical(f"{topic}/{slug}", view.state.topics) for slug in kept)

    def _move_corrections(self, topic: str, topics: TopicsFile,
                          slugs: Mapping[str, str]) -> dict[str, str]:
        """The new text of each correction of `slugs` (path -> the group it moves with): the
        labels that name `topic` itself made `<topic>/<slug>`, as in a chat file. Only the
        `topics` line changes; a head where that line alone cannot be rewritten (a YAML list
        over several lines) stays, its correction with it on this page, and is a problem."""
        texts = {}
        for path, slug in slugs.items():
            try:
                text = read_wiki_file(self.root, self.root / path)
                front = parse_page_front_matter(text)
                old = front.get("topics")
                if not isinstance(old, list) or not all(isinstance(at, str) for at in old):
                    raise FrontMatterError("topics: must be a list of strings")
                labels = split_labels(old, {
                    label for label in old
                    if _canonical(normalize_label(label), topics) == topic
                    and not normalize_label(label).startswith(f"{topic}/")}, f"{topic}/{slug}")
                if labels == old:       # another topic brings it here
                    continue
                new = rewrite_topics(text, labels)
                if parse_page_front_matter(new) != {**front, "topics": labels}:
                    raise FrontMatterError("its topics cannot be rewritten")
            except READ_ERRORS:
                self.report.problems.append(
                    f"{path}: it belongs to {topic}/{slug} now, but its topics cannot be "
                    f"rewritten; write them on one line, topics: [\"{topic}/{slug}\"]")
                continue
            texts[path] = new
        return texts

    # --- step 5: topics without a page ---

    def _delete_orphans(self, view: _View) -> None:
        """For every topic without a page that has page data, a path in paths.toml or a file of
        Spine's: delete its page, if it lies at the kept path or where a person moved it and is
        Spine's file of this topic (an adopted one stays), then its page data, and forget its
        path. The page goes before its data, so a page that cannot be deleted keeps the data and
        the path that mark it for the next run. Spine's other files of the topic are copies."""
        topics = {*view.datas, *view.invalid, *self.registry, *self.found} - set(view.pages)
        for topic in sorted(topics):
            registered, found, where = self._where(topic)
            page = (where.path if registered is not None and where.how in ("here", "moved")
                    else None)
            self.copies.update((path, topic) for path in (
                where.copies if page is not None else found))
            data = self.root / data_path(topic)
            md = self.root / page if page is not None else None
            try:
                for path in (md, data):
                    if path is not None:
                        refuse_linked(self.root, path)    # never a file in a link's target
                if md is not None:
                    md.unlink(missing_ok=True)
                data.unlink(missing_ok=True)
            except OSError as exc:
                self._fail(topic, os_reason(exc))
                continue
            _prune(data.parent, self.root / "_meta" / "pages")
            if md is not None:
                _prune(md.parent, self.root)
                self.deleted_paths.append(page)
            if topic in view.datas or topic in view.invalid or md is not None:
                self.report.deleted += 1
            view.datas.pop(topic, None)
            view.invalid.discard(topic)
            self.registry.pop(topic, None)

    # --- step 6: render ---

    def _render(self, view: _View) -> None:
        """Render every page: a link list, or a page the LLM writes that has data and whose fold
        did not fail in this run; not a topic that rests. Write it if it passes validate_page
        and Spine may write its path (else the topic fails, "path taken"); an invalid one fails
        and its old page stays. A page links what exists after the step: files on disk and the
        pages written here; when a page fails, the others are rendered again without it."""
        todo = []
        for topic in view.pages:
            if (topic in self.unfinished or topic in self.paused or topic in self.unkept
                    or (view.forms[topic] == "llm" and topic not in view.datas)):
                continue
            if not self._writable(topic, self.paths[topic]):
                self._fail(topic, "path taken")
                continue
            todo.append(topic)
        headings = template_headings(self.template)
        link_headings = template_headings(self.links_template)
        records = {ref: chat for chat in (*view.state.chats, *view.corrections.records)
                   if (ref := _ref(chat.path)) is not None}
        while True:
            good = {self.paths[topic] for topic in todo}

            def exists(path: str) -> bool:
                return path in good or (self.root / path).is_file()

            texts: dict[str, str] = {}
            for topic in todo:
                path = self.paths[topic]
                ctx = self._context(view, topic, exists, records)
                if view.forms[topic] == "links":
                    text = render_link_page(topic, ctx, self.links_template, path=path)
                    findings = validate_page(text, link_headings, exists, path, slug=self.slug,
                                             synthesized=False)
                else:
                    text = render_page(view.datas[topic], ctx, self.template, path=path)
                    findings = validate_page(text, headings, exists, path, slug=self.slug)
                if findings:
                    self._fail(topic, "invalid page: " + "; ".join(findings))
                else:
                    texts[topic] = text
            if len(texts) == len(todo):
                break
            todo = list(texts)
        for topic, text in texts.items():
            path = self.paths[topic]
            try:
                write_file(self.root / path, text, repo=self.root)
            except OSError as exc:
                self._fail(topic, os_reason(exc))
                continue
            self.written.add(path)

    def _context(self, view: _View, topic: str, exists: Callable[[str], bool],
                 records: Mapping[str, ChatRecord]) -> PageContext:
        """The parent (page_parent), the `see_also` entries, the related topics, the subpages
        (whose parent is `topic`) and the human and agent pages of `topic`, each page linked
        only if it exists after the run. A topic only tags make (not in the model) has no
        related topics; a candidate's page is active."""
        model, topics = view.state.model, view.state.topics
        with_page = frozenset(view.pages)

        def link(other: str, note: str = "") -> Link:
            path = self.paths.get(other)
            return Link(self._title(view, other), path if path and exists(path) else None, note)

        def note(sub: str) -> str:
            found = model.topics.get(sub)
            count = f" ({len(found.chats)})" if found is not None else ""
            return f"{self._description(view, sub)}{count}".strip()

        entry = topics.entries.get(topic)
        found, findings = resolve_see_also(topic, entry.see_also if entry else (), topics,
                                           with_page, exists)
        self.report.problems.extend(findings)
        see_also = tuple(Link(self._file_title(target), target) if kind == "file"
                         else link(target) for kind, target in found)
        named = {target for kind, target in found if kind == "page"}
        near = tuple(link(other, f"({shared})") for other, shared
                     in related(topic, model, with_page, self.page_rules, named))
        subpages = tuple(link(sub, note(sub)) for sub in view.pages
                         if page_parent(sub, with_page) == topic)
        parent = page_parent(topic, with_page)
        mine = model.topics.get(topic)
        status = mine.status if mine is not None and mine.status != "candidate" else "topic"
        return PageContext(status, link(parent) if parent else None, see_also, near,
                           subpages, records, self.slug, pages=view.tagged.get(topic, {}),
                           parent_topic=parent)

    # --- step 7: paths.toml, links of the human and agent pages ---

    def _write_paths(self, pages: Collection[str]) -> bool:
        """Write `_meta/paths.toml`: the path of every page of `pages` found or made in this
        run, the kept path of a topic that rests, and of a topic without a page whose files are
        not deleted (yet); a line load_paths would refuse (path_problem) is left out and is a
        problem. Not written while it would be empty and is missing. Whether it holds
        these paths now; a file that cannot be written is a problem."""
        paths = {**self.registry,
                 **{topic: path for topic, path in self.paths.items() if topic in pages}}
        for topic, path in sorted(paths.items()):
            # Never a line load_paths refuses: from then on no run could commit.
            problem = path_problem(topic, path)
            if problem:
                self.report.problems.append(f"{PATHS_FILE}: {problem}; not kept")
                del paths[topic]
        file = self.root / PATHS_FILE
        if not paths and not os.path.lexists(file):
            return True
        try:
            write_file(file, render_paths(paths), repo=self.root)
        except OSError as exc:
            self.report.problems.append(f"{PATHS_FILE}: {os_reason(exc)}")
            return False
        return True

    def _broken_links(self) -> tuple[tuple[str, str], ...]:
        """(page, destination) of every link of a human or agent page to no file of the repo
        after the step, or out of it (sources.broken_links)."""
        def exists(path: str) -> bool:
            return (self.root / path).is_file()
        return tuple(sorted((path, target) for path, page in self.scan.pages.items()
                            for target in broken_links(page, exists)))

    # --- helpers ---

    def _status(self, view: _View, topic: str) -> PageStatus:
        data = view.datas.get(topic) if view.forms[topic] == "llm" else None
        tokens = (oversize_tokens(content_chars(data.content), self.chars_per_token,
                                  self.page_rules) if data else None)
        sources = data.sources if data else {}
        path = self.paths.get(topic) or self.registry.get(topic) or ""
        return PageStatus(
            topic=topic, title=self._title(view, topic),
            description=self._description(view, topic), path=path,
            regenerated=data.regenerated if data else None,
            reason=data.reason if data else None, split_on=data.split_on if data else None,
            split_into=data.split_into if data else (),
            tokens=tokens,
            split_checked=data.split_checked if data else None,
            behind=sum(ref not in sources for ref in view.want.get(topic, {})),
            linkable=topic not in self.paused and bool(path) and (
                path in self.written or path in self.found.get(topic, ())),
            pages=tuple(sorted(view.tagged.get(topic, {}).values(), key=lambda page: page.path)))

    def _title(self, view: _View, topic: str) -> str:
        return self._about(view, topic, "title") or topic

    def _description(self, view: _View, topic: str) -> str:
        return self._about(view, topic, "description")

    @staticmethod
    def _about(view: _View, topic: str, key: str) -> str:
        """The title or description of a page: from its data, a link list's as
        PageContent.empty makes it; "" if there is none."""
        form = view.forms.get(topic)
        if form == "links":
            return getattr(PageContent.empty(topic), key)
        data = view.datas.get(topic) if form is not None else None
        return getattr(data.content, key) if data else ""

    def _file_title(self, path: str) -> str:
        """The title in the front matter of the file `path`, else the path."""
        try:
            title = parse_front_matter(read_wiki_file(self.root, self.root / path)).get("title")
        except READ_ERRORS:
            title = None
        return title if isinstance(title, str) and title.strip() else path

    def _save(self, view: _View, data: PageData) -> None:
        write_file(self.root / data_path(data.topic), dump_page_data(data), repo=self.root)
        view.datas[data.topic] = data
        view.invalid.discard(data.topic)

    def _fail(self, topic: str, reason: str) -> None:
        if (topic, reason) not in self.report.failures:
            self.report.failures.append((topic, reason))
        self.failed.add(topic)

    def _unfail(self, topic: str) -> None:
        """Forget the failures of `topic` in this run (a split replaces its failed fold)."""
        self.report.failures = [failure for failure in self.report.failures
                                if failure[0] != topic]
        self.failed.discard(topic)
        self.unfinished.discard(topic)


def _ref(path: str) -> str | None:
    try:
        return ref_of(path)
    except ValueError:
        return None


def _canonical(topic: str, topics: TopicsFile) -> str:
    """Where the topic `topic` lives now: a topic path through topics.toml (canonical), one
    segment as it is (only tags make those)."""
    return canonical(topic, topics) if "/" in topic else topic


def _read_spared(root: Path) -> dict[str, dict[str, set[str]]] | None:
    """SPARED_FILE; empty without one, None for one that cannot be read or has another shape."""
    try:
        data = json.loads(read_wiki_file(root, root / SPARED_FILE))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or not all(
            isinstance(matters, dict) and all(
                isinstance(subjects, list) and all(isinstance(at, str) for at in subjects)
                for subjects in matters.values())
            for matters in data.values()):
        return None
    return {topic: {matter: set(subjects) for matter, subjects in matters.items()}
            for topic, matters in data.items()}


def _same_line(a: str, b: str) -> bool:
    """Whether the topics are the same or one lies above the other."""
    return a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/")


def _exists_ignoring_case(root: Path, path: str) -> bool:
    """Whether a file or folder lies at `path` (relative to `root`, with `/`), letter case
    ignored in every segment. A folder that cannot be listed hides what is in it."""
    here = [root]
    for part in path.split("/"):
        name = part.casefold()
        found = []
        for folder in here:
            try:
                entries = os.listdir(folder)
            except OSError:
                continue
            found += [folder / entry for entry in entries if entry.casefold() == name]
        if not found:
            return False
        here = found
    return True


def _prune(folder: Path, base: Path) -> None:
    """Remove `folder` and the folders above it, up to `base` (kept), while they are empty."""
    while folder != base and base in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent
