"""The page step of a wiki run (v2-wiki-team-app-design §5.5.2): every promoted topic has a page.
The chats that flow into a generated page are folded onto it, or it is rebuilt from all of them
(plan.plan_page, synth.PageWriter); a page grown too large is split once per run (synth.Splitter),
which rewrites the labels of the chats that move; the page data of a topic without a generated page
is deleted; every generated page is rendered from its data and checked before it is written.

A page of the user's own (`pages/<topic>.md` without `synthesized: true`) is never touched. A page
that fails is reported and its page file stays as it was (none, for a new one); its page data
keeps the batches done, so the next run goes on from there. The other pages go on. Every file
goes through repo.write_file, so a run without changes calls no LLM and writes nothing."""
from __future__ import annotations

import dataclasses
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from spine.enrich.llm import ChatClient, LLMTally
from spine.errtext import os_reason
from spine.messages import coded
from spine.wiki import anchors
from spine.wiki.anchors import Slug
from spine.wiki.chatfile import (READ_ERRORS, chat_file_body, parse_front_matter,
                                 read_front_matter, rewrite_topics, split_labels)
from spine.wiki.language import LanguagePack
from spine.wiki.pagefile import (Link, PageContent, PageContext, PageData, PageDataError,
                                 content_chars, data_path, dump_page_data, page_path,
                                 parse_page_data, ref_of, render_page, template_headings,
                                 validate_page)
from spine.wiki.plan import (Action, PageRules, keep_promotable, labels_into, orphans,
                             oversize_tokens, page_topics, plan_page, related, resolve_see_also,
                             split_due, wanted)
from spine.wiki.repo import read_wiki_file, refuse_linked, write_file
from spine.wiki.state import WikiState, read_state
from spine.wiki.synth import PageError, PageWriter, SourceChat, Splitter
from spine.wiki.topics import ChatRecord, Rules, canonical, normalize_label

# `force` for every generated page (`spine wiki regen --all`).
ALL = object()


@dataclass(frozen=True)
class PageSetup:
    """What the page step of a wiki works with, the same in every run: the LLM side (`writer`
    folds and rebuilds pages, `splitter` proposes splits), the checked page `template`, the
    wiki's language pack `pack` (the LLM writes in its llm_language), the thresholds
    `page_rules`, the token estimate `chars_per_token` (characters per token), the heading anchor
    rule `slug` (the forge's, Forgejo's without one) and `progress`, which gets a line per page
    fold or rebuild and per split check. Built once per sink (build); a WikiSink without one
    maintains no pages."""
    writer: PageWriter
    splitter: Splitter
    template: str
    pack: LanguagePack
    page_rules: PageRules
    chars_per_token: float
    slug: Slug = anchors.slug
    progress: Callable[[str], None] | None = None

    @classmethod
    def build(cls, client: ChatClient, *, template: str, page_prompt: str, split_prompt: str,
              pack: LanguagePack, chars_per_token: float, page_rules: PageRules,
              slug: Slug = anchors.slug,
              progress: Callable[[str], None] | None = None) -> PageSetup:
        """The setup whose writer and splitter call `client` with the checked prompts
        `page_prompt` and `split_prompt` (synth.load_wiki_prompt), in the llm_language of
        `pack`; a section of a page may not take a heading of `template` (template_headings),
        which is the pack's page template or the wiki's own."""
        writer = PageWriter(client, page_prompt, language=pack.llm_language,
                            chars_per_token=chars_per_token,
                            batch_tokens=page_rules.batch_tokens,
                            reserved=template_headings(template))
        splitter = Splitter(client, split_prompt, language=pack.llm_language,
                            excerpt_chars=page_rules.split_excerpt_chars)
        return cls(writer, splitter, template, pack, page_rules, chars_per_token, slug, progress)


@dataclass(frozen=True)
class PageStatus:
    """A page after the page step, for the index and review.md. `title` and `description` come
    from the page data, the front matter of an own page, or are the topic id and "". The page
    data's `regenerated`, `reason`, `split_on`, `split_into` and `split_checked` are None (or
    empty) for an own page and a generated one without data. `tokens` is the estimated size of
    a page larger than `split_tokens` (plan.oversize_tokens), None for any other. `behind`
    counts the chats that flow into the page but are not yet among its sources. `linkable`: the
    page file exists after the step (an own page, or a generated one written now or before), so
    it can be linked."""
    topic: str
    title: str
    description: str
    path: str
    own: bool
    regenerated: str | None
    reason: str | None
    split_on: str | None
    split_into: tuple[str, ...]
    tokens: float | None
    split_checked: int | None
    behind: int
    linkable: bool


@dataclass
class PagesReport:
    """What the page step did: the pages written new, folded and rebuilt (each page counted once,
    by what it last got), the page data of topics without a page deleted, the pages split; the
    failures `(topic, reason)` (a reason holds the coded message of a cut-off answer:
    spine.messages.coded); the problems found on the way (sorted); the status of every page
    by topic; the cost of the LLM calls."""
    new: int = 0
    folded: int = 0
    rebuilt: int = 0
    deleted: int = 0
    splits: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    statuses: dict[str, PageStatus] = field(default_factory=dict)
    tally: LLMTally = field(default_factory=LLMTally)


def update_pages(root: Path, state: WikiState, rules: Rules, setup: PageSetup, *, today: str,
                 force: Collection[str] | object = ()) -> tuple[PagesReport, WikiState]:
    """The page step on the wiki working copy `root`, whose `state` was just read, with `setup`:
    fold or rebuild every generated page (those in `force`, or all for ALL, are rebuilt), split
    the pages grown too large once, a page whose fold failed included (then plan every page
    again on the state read anew, the split pages rebuilt), delete the page data (and generated
    page) of topics without a generated page, and render every page with data from the setup's
    template (but a page whose fold failed in this run, whose page file stays as it was), its
    heading anchors checked by the setup's `slug` (validate_page). `today` (YYYY-MM-DD) dates a
    rebuild and a split. Returns the report and the state after the step (read anew after a
    split). The walkthrough is docs/wiki.md."""
    return _Step(Path(root), rules, setup, today).run(state, force)


def read_front(root: Path, path: str) -> dict | None:
    """The front matter of the file `path` (relative to the repo `root`); None without the file.
    Raises what reading (read_wiki_file: a symbolic link is refused unread) and
    parse_front_matter raise."""
    try:
        text = read_wiki_file(Path(root), Path(root) / path)
    except FileNotFoundError:
        return None
    return parse_front_matter(text)


def is_own_page(root: Path, topic: str) -> bool:
    """Whether the page of `topic` in the repo `root` is the user's own, which the page step never
    touches: `pages/<topic>.md` exists and its front matter has no `synthesized: true`, or
    cannot be read."""
    try:
        return _own(read_front(root, page_path(topic)))
    except READ_ERRORS:
        return True


def _own(front: dict | None) -> bool:
    """Whether a page with the front matter `front` (None: no page) is an own page."""
    return front is not None and front.get("synthesized") is not True


@dataclass
class _View:
    """The pages of one state of the wiki: every topic with a page, by id; the own pages with
    their front matter ({} for one that cannot be read); the generated pages; the page data that
    could be read, by topic; the topics whose data could not; the topics of all data files; the
    chats that flow into each generated page (plan.wanted)."""
    state: WikiState
    pages: list[str]
    own: dict[str, dict]
    generated: list[str]
    datas: dict[str, PageData]
    invalid: set[str]
    data_topics: set[str]
    want: dict[str, dict[str, ChatRecord]]


class _Step:
    """One run of update_pages."""

    def __init__(self, root: Path, rules: Rules, setup: PageSetup, today: str):
        self.root, self.rules, self.today = root, rules, today
        self.writer, self.splitter, self.template = setup.writer, setup.splitter, setup.template
        self.page_rules, self.chars_per_token = setup.page_rules, setup.chars_per_token
        self.progress = setup.progress or (lambda line: None)
        self.slug = setup.slug
        self.report = PagesReport()
        self.done: dict[str, str] = {}     # page -> "new", "folded" or "rebuilt"
        self.failed: set[str] = set()
        # The pages whose fold failed in this run: their data may hold only the batches done,
        # so they are not rendered.
        self.unfinished: set[str] = set()

    def run(self, state: WikiState, force) -> tuple[PagesReport, WikiState]:
        view = self._read(state)
        forced = set(view.generated) if force is ALL else set(force)
        for topic in sorted(forced - set(view.generated)):
            self.report.problems.append(f"{topic}: not regenerated, it has no generated page")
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
        report = self.report
        for kind in self.done.values():
            setattr(report, kind, getattr(report, kind) + 1)
        report.statuses = {topic: self._status(view, topic) for topic in view.pages}
        report.problems = sorted(set(report.problems))
        report.failures.sort(key=lambda failure: failure[0])
        return report, state

    # --- steps 1 and 2: the pages and their data ---

    def _read(self, state: WikiState) -> _View:
        pages = page_topics(state.model)
        own: dict[str, dict] = {}
        for topic in pages:
            path = page_path(topic)
            try:
                front = self._front(path)
            except READ_ERRORS as exc:
                self.report.problems.append(_unreadable_page(path, exc))
                own[topic] = {}
                continue
            if _own(front):
                own[topic] = front
        generated = [topic for topic in pages if topic not in own]
        datas: dict[str, PageData] = {}
        invalid: set[str] = set()
        data_topics: set[str] = set()
        base = self.root / "_meta" / "pages"
        for file in sorted(base.glob("**/*.json")):
            topic = file.relative_to(base).as_posix().removesuffix(".json")
            path = data_path(topic)
            data_topics.add(topic)
            try:
                data = parse_page_data(read_wiki_file(self.root, file), path)
                if data.topic != topic:
                    raise PageDataError(
                        f"{path}: topic: {data.topic!r} is not the topic of this file")
            except (PageDataError, OSError, UnicodeDecodeError) as exc:
                invalid.add(topic)
                if topic in generated:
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
        want = wanted(state.model, state.chats, frozenset(generated))
        return _View(state, pages, own, generated, datas, invalid, data_topics, want)

    # --- step 3: fold or rebuild ---

    def _fold_all(self, view: _View, forced_of: Callable[[str], str | None]) -> None:
        """Plan and fold every generated page that has not failed in this run. A page with a
        source whose chat file cannot be read is kept (plan_page); review.md lists the file."""
        unreadable = {ref for path, _ in view.state.unreadable if (ref := _ref(path)) is not None}
        for topic in view.generated:
            if topic in self.failed:
                continue
            forced = "invalid data" if topic in view.invalid else forced_of(topic)
            action = plan_page(topic, view.datas.get(topic), view.want[topic], forced,
                               unreadable)
            if action.kind != "keep":
                self._fold(view, action)

    def _fold(self, view: _View, action: Action) -> None:
        topic, rebuild = action.topic, action.kind == "rebuild"
        old, want = view.datas.get(topic), view.want[topic]
        split = (old.split_checked, old.split_on, old.split_into) if old else (None, None, ())
        base = {} if rebuild else dict(old.sources)

        def checkpoint(content: PageContent, folded: tuple[str, ...]) -> None:
            # A rebuild is dated by its first batch; a fold keeps the date and counts its chats.
            sources = {**base, **{ref: want[ref].body_fp for ref in folded}}
            if rebuild:
                dated = (self.today, action.reason, 0)
            else:
                dated = (old.regenerated, old.reason, old.since_regen + len(folded))
            self._save(view, PageData(topic, content, sources, *dated, *split))

        if not action.chats:
            # A page all of whose chats flow into its subpages: empty, without a call.
            checkpoint(PageContent.empty(topic), ())
        else:
            try:
                chats = [self._source(view, topic, chat) for chat in action.chats]
                self.progress(f"page {topic}: {action.kind} {action.reason}".rstrip()
                              + f" ({len(chats)} chats)")
                self.writer.fold(topic, None if rebuild else old.content,
                                 {ref: want[ref] for ref in base}, chats, self.report.tally,
                                 checkpoint)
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
        trimmed). Raises READ_ERRORS."""
        if text is None:
            text = read_wiki_file(self.root, self.root / chat.path)
        return SourceChat(ref_of(chat.path), chat, chat_file_body(text),
                          labels_into(chat, topic, view.state.model, frozenset(view.generated)))

    # --- step 4: split ---

    def _split_all(self, view: _View) -> dict[str, tuple[str, ...]]:
        """Split every page due for it; the split pages and the topics they were split into. A
        page whose fold failed in this run is judged by its page data as stored: a page grown
        beyond what one answer can hold (its fold cut off at the output limit) would otherwise
        fail on every run and never shrink. If it splits, its failure is dropped: pass 2 rebuilds
        it from the chats that stay."""
        done: dict[str, tuple[str, ...]] = {}
        for topic in view.generated:
            data, want = view.datas.get(topic), view.want[topic]
            if data is None or not split_due(
                    data, len(want), content_chars(data.content), self.chars_per_token,
                    self.page_rules, self.rules):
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
        """Ask for groups and move the chats of those that keep their own page: in each chat
        file, the labels that name the page's topic itself become `<topic>/<slug>`. A label that
        brings the chat here through a subtopic without a page stays (keep_split_labels could not
        recover a sideways move), and so does one below the topic that topics.toml makes an alias
        of it: a split the user undid. The labels are those of the file as it is now: an earlier
        split in this run may have rewritten it. Every file is read and rewritten in memory
        before any is written. The topics split into; () when nothing moves."""
        model, topics = view.state.model, view.state.topics
        texts = {ref: read_wiki_file(self.root, self.root / chat.path)
                 for ref, chat in want.items()}
        chats = [self._source(view, topic, chat, texts[ref]) for ref, chat in want.items()]
        existing = [(sub.id, self._description(view, sub.id))
                    for sub in model.topics.values() if sub.parent == topic]
        self.progress(f"page {topic}: split check ({len(chats)} chats)")
        groups = self.splitter.propose(topic, data.content, chats, existing, self.report.tally)
        current = {ref: read_front_matter(text)["topics"] for ref, text in texts.items()}

        def moves(label: str) -> bool:
            # A label an earlier split wrote has no assignment yet; it names another page's
            # subtopic.
            norm = normalize_label(label)
            found = model.assignments.get(norm)
            undone = norm.startswith(f"{topic}/") and topics.lookup(norm) == topic
            return found is not None and found.topic == topic and not undone

        moving = {ref: {label for label in labels if moves(label)}
                  for ref, labels in current.items()}
        groups = {slug: tuple(ref for ref in refs if moving[ref])
                  for slug, refs in groups.items()}
        by_id = {chat.chat_id: chat for chat in view.state.chats}

        def chats_of(target: str) -> list[ChatRecord]:
            found = model.topics.get(target)
            return [by_id[chat_id] for chat_id in found.chats] if found else []

        kept = keep_promotable(topic, groups, want, self.rules, topics,
                               frozenset(view.generated), chats_of)
        rewritten = {want[ref].path: rewrite_topics(
                         texts[ref], split_labels(current[ref], moving[ref], f"{topic}/{slug}"))
                     for slug, refs in kept.items() for ref in refs}
        for path, text in rewritten.items():
            write_file(self.root / path, text, repo=self.root)
        return tuple(canonical(f"{topic}/{slug}", view.state.topics) for slug in kept)

    # --- step 5: page data without a page ---

    def _delete_orphans(self, view: _View) -> None:
        """Delete the page data of every topic without a generated page, and its page if that
        is generated; an own page stays. A page whose front matter cannot be read may be a
        generated one broken by hand: it stays, and so does its data, for when it is fixed. The
        page goes before its data, so a page that cannot be deleted keeps the data that marks it
        for the next run."""
        for topic in orphans(view.data_topics, frozenset(view.generated)):
            path = page_path(topic)
            data, md = self.root / data_path(topic), self.root / path
            try:
                front = self._front(path)
            except READ_ERRORS as exc:
                self.report.problems.append(_unreadable_page(path, exc))
                continue
            try:
                refuse_linked(self.root, data)    # never a file in a link's target
                if front is not None and front.get("synthesized") is True:
                    md.unlink()
                data.unlink(missing_ok=True)
            except OSError as exc:
                self._fail(topic, os_reason(exc))
                continue
            _prune(data.parent, self.root / "_meta" / "pages")
            _prune(md.parent, self.root / "pages")
            view.datas.pop(topic, None)
            view.data_topics.discard(topic)
            self.report.deleted += 1

    # --- step 6: render ---

    def _render(self, view: _View) -> None:
        """Render every generated page with data whose fold did not fail in this run, and write
        it if it passes validate_page; an invalid one fails and its old page stays. A page links
        what exists after the step: files on disk and the pages rendered here."""
        rendered = {page_path(topic) for topic in view.generated
                    if topic in view.datas and topic not in self.unfinished}

        def exists(path: str) -> bool:
            return path in rendered or (self.root / path).is_file()

        headings = template_headings(self.template)
        records = {ref: chat for chat in view.state.chats
                   if (ref := _ref(chat.path)) is not None}
        for topic in view.generated:
            data = view.datas.get(topic)
            if data is None or topic in self.unfinished:
                continue
            text = render_page(data, self._context(view, topic, exists, records), self.template)
            findings = validate_page(text, headings, exists, page_path(topic), slug=self.slug)
            if findings:
                self._fail(topic, "invalid page: " + "; ".join(findings))
                continue
            try:
                write_file(self.root / page_path(topic), text, repo=self.root)
            except OSError as exc:
                self._fail(topic, os_reason(exc))

    def _context(self, view: _View, topic: str, exists: Callable[[str], bool],
                 records: Mapping[str, ChatRecord]) -> PageContext:
        """The parent, the `see_also` entries, the related topics and the subpages of `topic`,
        each linked only if it exists after the run."""
        model, topics = view.state.model, view.state.topics
        with_page = frozenset(view.pages)

        def link(other: str, note: str = "") -> Link:
            path = page_path(other)
            return Link(self._title(view, other), path if exists(path) else None, note)

        entry = topics.entries.get(topic)
        found, findings = resolve_see_also(topic, entry.see_also if entry else (), topics,
                                           with_page, exists)
        self.report.problems.extend(findings)
        see_also = tuple(Link(self._file_title(target), target) if kind == "file"
                         else link(target) for kind, target in found)
        named = {target for kind, target in found if kind == "page"}
        near = tuple(link(other, f"({shared})") for other, shared
                     in related(topic, model, with_page, self.page_rules, named))
        subpages = tuple(
            link(sub, f"{self._description(view, sub)} ({len(model.topics[sub].chats)})".strip())
            for sub in view.pages if model.topics[sub].parent == topic)
        parent = model.topics[topic].parent
        return PageContext(model.topics[topic].status,
                           link(parent) if parent else None, see_also, near,
                           subpages, records, self.slug)

    # --- helpers ---

    def _status(self, view: _View, topic: str) -> PageStatus:
        data = view.datas.get(topic) if topic in view.want else None
        tokens = (oversize_tokens(content_chars(data.content), self.chars_per_token,
                                  self.page_rules) if data else None)
        sources = data.sources if data else {}
        return PageStatus(
            topic=topic, title=self._title(view, topic),
            description=self._description(view, topic), path=page_path(topic),
            own=topic in view.own, regenerated=data.regenerated if data else None,
            reason=data.reason if data else None, split_on=data.split_on if data else None,
            split_into=data.split_into if data else (),
            tokens=tokens,
            split_checked=data.split_checked if data else None,
            behind=sum(ref not in sources for ref in view.want.get(topic, {})),
            linkable=(self.root / page_path(topic)).is_file())

    def _title(self, view: _View, topic: str) -> str:
        return self._about(view, topic, "title") or topic

    def _description(self, view: _View, topic: str) -> str:
        return self._about(view, topic, "description")

    @staticmethod
    def _about(view: _View, topic: str, key: str) -> str:
        """The title or description of a page: from its data, or the front matter of an own
        page; "" if there is none."""
        if topic in view.own:
            value = view.own[topic].get(key)
            return value if isinstance(value, str) else ""
        data = view.datas.get(topic) if topic in view.want else None
        return getattr(data.content, key) if data else ""

    def _file_title(self, path: str) -> str:
        """The title in the front matter of the file `path`, else the path."""
        try:
            title = (self._front(path) or {}).get("title")
        except READ_ERRORS:
            title = None
        return title if isinstance(title, str) and title.strip() else path

    def _front(self, path: str) -> dict | None:
        return read_front(self.root, path)

    def _save(self, view: _View, data: PageData) -> None:
        write_file(self.root / data_path(data.topic), dump_page_data(data), repo=self.root)
        view.datas[data.topic] = data
        view.invalid.discard(data.topic)
        view.data_topics.add(data.topic)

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


def _prune(folder: Path, base: Path) -> None:
    """Remove `folder` and the folders above it, up to `base` (kept), while they are empty."""
    while folder != base and base in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _unreadable_page(path: str, exc: BaseException) -> str:
    """The problem of a page whose front matter cannot be read."""
    return f"{path}: cannot read its front matter ({os_reason(exc)}); spine leaves it alone"
