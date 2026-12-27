"""The LLM side of topic pages (v2-wiki-team-app-design §5.5.1, §5.5.2). PageWriter folds chat files
and human and agent pages onto a page. It sends the current page (JSON), the new or changed pages
(all of them in the first call) and the next chats, oldest first and as many as fit a token
budget, and gets the whole new page back as JSON, which is validated before it counts; an invalid
answer gets one repair round. Building a page from scratch is the same fold from no page over all
its sources. Splitter asks, in one call, how the chats of a page too large group into
subtopics; its answer is checked the same way.

The prompts are configuration (files); the message layout and the response schemas are mechanics
and stay here. The repair round is spine.enrich.llm.ask_json, shared with the enrichment."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from string import Template

from spine.config import EnrichConfig
from spine.enrich.llm import ChatClient, LLMCallError, LLMTally, ask_json, strict_object
from spine.enrich.tags import TAG_SLUG
from spine.template import load_template
from spine.wiki.chatfile import one_line
from spine.wiki.language import DEFAULT_LLM_LANGUAGE
from spine.wiki.pagefile import (CITE, CONTROL, FENCE, Conflict, Dated, PageContent, Rejection,
                                 Section, Statement, is_date)
from spine.wiki.plan import PageRules
from spine.wiki.records import PageRecord
from spine.wiki.topics import ChatRecord

DEFAULT_PAGE_PROMPT = Path(__file__).parent / "prompts" / "page.md"
DEFAULT_SPLIT_PROMPT = Path(__file__).parent / "prompts" / "split.md"
# The string.Template placeholders a wiki prompt may use.
_PLACEHOLDERS = ("language",)

# A line that Markdown or pagefile's reader (any blank after the `#`s, NBSP included) could take
# for an ATX heading.
_HEADING_LINE = re.compile(r"^ {0,3}#{1,6}(?:[^\S\n]|$)", re.MULTILINE)
# A section heading as pagefile reads it back from its `## ` line: a closing run of `#` after a
# blank is not part of it.
_CLOSED = re.compile(r"(.+?)(?:\s+#+)?\s*")
# A Markdown link or image: `](` and its target. Wider than pagefile's reader (no escapes, no
# closing parenthesis needed), so nothing it would check gets through.
_LINK = re.compile(r"\]\(\s*<?([^)\s>]*)")
# The link targets a page may have: the web and mail. Files and anchors are left to the code.
_WEB = ("http://", "https://", "mailto:")
# Control characters but line ends and tabs, which prose may keep (CONTROL: all of them).
_CONTROL_IN_PROSE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# Half of a UTF-16 pair (from a `\ud83d` escape in the JSON): no UTF-8 file can hold it.
_SURROGATE = re.compile(r"[\ud800-\udfff]")
# Thalamus reads a line of 300 characters or more as no heading; one line of front matter or a
# heading stays well below that.
MAX_LINE = 200
# The prompt asks for a description of MAX_LINE characters; a model cannot count them, so one
# that is somewhat longer is valid (Thalamus shortens it in its list by itself).
MAX_DESCRIPTION = 400
# The lists that get entries with every chat, and how many each may hold. Without a limit the
# model copies a long list and appends, and the page outgrows `max_output_tokens`: the answer
# is the whole page. The page prompt names the same numbers and asks the model to merge the
# oldest entries; where it does not, validate_page_content merges them itself (_within).
MAX_ENTRIES = {"decisions": 30, "rejected": 20, "history": 20}
# How long a text of an entry that Spine merged may get (see _within).
MERGED_CHARS = 400
# How long a text of an entry that Spine merged may get (see _within).
MERGED_CHARS = 400
# What the model is told to do about a list over its limit (the repair round carries it).
_MERGE = {"decisions": "merge the oldest decisions into one entry per period with all their "
                       "sources",
          "rejected": "merge the options rejected longest ago into one entry per period with "
                      "all their sources",
          "history": "merge the oldest entries into one line per period with all their sources"}

# A source's author in the user message when it has none.
_NO_AUTHOR = "unknown"

# The keys of the answer, in schema order, and the fields of each list's entries; a conflict's
# `claims` are entries of their own (_CLAIM).
_ENTRIES = {"state": ("text", "sources"), "sections": ("heading", "text"),
            "decisions": ("date", "text", "sources"), "rejected": ("option", "reason", "sources"),
            "history": ("date", "text", "sources"), "conflicts": ("subject", "claims")}
_CLAIM = ("text", "sources")


class PageError(Exception):
    """A page could not be written or split: a call failed, the output was cut off, or the answer
    stayed invalid after the repair round. The message is the reason."""


class PageResultError(ValueError):
    """Raised on an LLM answer that is no valid page (or split); the message names the place."""


@dataclass(frozen=True)
class SourceChat:
    """A chat to fold onto a page: its ref, its record, the chat file without front matter, and
    the labels that bring it to the page."""
    ref: str
    record: ChatRecord
    body: str
    labels: tuple[str, ...]


def load_wiki_prompt(path, *, needs_language: bool) -> str:
    """Read a wiki prompt file (UTF-8) and check its string.Template placeholders: only
    `$language` (or `${language}`) is allowed, and it must be used with `needs_language` (a page
    prompt; a split prompt need not: its answer is structure, slugs and refs); `$$` is a literal
    `$`. Returns the text as written. Raises TemplateFileError (spine.template) on a `$`
    that starts no placeholder, an unknown placeholder or a missing required one; OSError and
    UnicodeDecodeError from reading the file propagate as-is."""
    return load_template(path, allowed=_PLACEHOLDERS, hint="$language",
                         required=("language",) if needs_language else (),
                         why={"language": "the model must know the language of the page"})


def page_format() -> dict:
    """The `response_format` of a page call: a strict JSON schema of PageContent. Under `strict`
    every object, nested ones included, requires all its keys and allows no others."""
    def string():
        return {"type": "string"}

    def array(items):
        return {"type": "array", "items": items}

    field = {"text": string(), "heading": string(), "date": string(), "option": string(),
             "reason": string(), "subject": string(), "sources": array(string())}
    field["claims"] = array(strict_object({name: field[name] for name in _CLAIM}))
    entries = {key: array(strict_object({name: field[name] for name in names}))
               for key, names in _ENTRIES.items()}
    schema = strict_object({"title": string(), "description": string(), "overview": string(),
                            **entries})
    return {"type": "json_schema",
            "json_schema": {"name": "wiki_page", "strict": True, "schema": schema}}


def validate_page_content(data: object, allowed: Collection[str],
                          reserved: Collection[str]) -> PageContent:
    """Check an LLM answer (parsed JSON) and return it as PageContent; unknown keys are dropped
    at every level, repeated refs in a `sources` list too. `allowed` are the refs the page may
    cite, `reserved` the headings of the page template. Raises PageResultError, naming the place
    (`state[2].sources`), on the first problem:
    - a missing key, a value of the wrong type;
    - `title`, `description` or a section heading that is empty, not one line, has a control
      character or is longer than MAX_LINE characters (`description`: MAX_DESCRIPTION); an
      entry's text that is not one line or has a control character; `overview` or a section
      text with a control character other than line end and tab;
    - a line of `overview`, a section text or an entry that starts like a heading (`## `, any
      blank after the `#`s), or a code block left open;
    - a link or image in any text whose target is not `http://`, `https://` or `mailto:`
      (a file, an anchor `#…`);
    - an empty `sources` list, a ref in it or a marker `[ref]` in any other text that is not in
      `allowed` (a chat's ref or a page's `@…`, pagefile.SOURCE_REF); any marker in `title`,
      `description`, a section heading or a conflict's `subject`;
    - a conflict with fewer than two claims (one contradicts nothing); its `subject` is
      checked like a section heading, each claim like an entry of `state`;
    - a date that is no `YYYY-MM-DD`;
    - a section heading used twice or taken by the template, compared as pagefile reads it back
      (blanks made one, a closing run of `#` dropped) and ignoring case.
    So valid content always renders into a page that pagefile.validate_page accepts. `data` is
    not changed.
    `decisions`, `rejected` or `history` with more entries than MAX_ENTRIES are put right
    instead of refused, since the model cannot be brought to merge reliably: their oldest
    entries are merged into one (_within)."""
    if not isinstance(data, dict):
        raise PageResultError("page: not a JSON object")
    check = _Check(frozenset(allowed))
    title = check.line(_get(data, "title", "title"), "title")
    description = check.line(_get(data, "description", "description"), "description",
                             MAX_DESCRIPTION)
    overview = check.prose(_get(data, "overview", "overview"), "overview")
    entries = {key: _list(_get(data, key, key), key) for key in _ENTRIES}

    def read(key: str) -> list[tuple[str, dict]]:
        return _objects(entries[key], key, _ENTRIES[key])

    def statement(at: str, e: dict) -> Statement:
        return Statement(check.item(e["text"], f"{at}.text"),
                         check.sources(e["sources"], f"{at}.sources"))

    state = tuple(statement(at, e) for at, e in read("state"))
    sections = []
    taken = {_heading_key(heading): None for heading in reserved}
    for at, e in read("sections"):
        heading = check.line(e["heading"], f"{at}.heading")
        key = _heading_key(heading)
        if key in taken:
            earlier = taken[key]
            raise PageResultError(f"{at}.heading: {heading!r} is taken by the page template"
                                  if earlier is None else
                                  f"{at}.heading: {heading!r} repeats {earlier}.heading")
        taken[key] = at
        sections.append(Section(heading, check.prose(e["text"], f"{at}.text")))

    def dated(key: str) -> tuple[Dated, ...]:
        return tuple(Dated(_date(e["date"], f"{at}.date"), check.item(e["text"], f"{at}.text"),
                           check.sources(e["sources"], f"{at}.sources"))
                     for at, e in read(key))

    decisions = _within(dated("decisions"), MAX_ENTRIES["decisions"], _merged_dated,
                        age=lambda entry: entry.date)
    rejected = tuple(Rejection(check.item(e["option"], f"{at}.option"),
                               check.item(e["reason"], f"{at}.reason"),
                               check.sources(e["sources"], f"{at}.sources"))
                     for at, e in read("rejected"))
    rejected = _within(rejected, MAX_ENTRIES["rejected"], _merged_rejected)
    history = _within(dated("history"), MAX_ENTRIES["history"], _merged_dated,
                      age=lambda entry: entry.date)
    conflicts = []
    for at, e in read("conflicts"):
        subject = check.line(e["subject"], f"{at}.subject")
        claims = _list(e["claims"], f"{at}.claims")
        if len(claims) < 2:
            raise PageResultError(f"{at}.claims: at least two claims")
        conflicts.append(Conflict(subject, tuple(
            statement(where, c) for where, c in _objects(claims, f"{at}.claims", _CLAIM))))
    return PageContent(title=title, description=description, overview=overview, state=state,
                       sections=tuple(sections), decisions=decisions, rejected=rejected,
                       history=history, conflicts=tuple(conflicts))


class PageWriter:
    """Writes topic pages through `client`. `prompt` is a prompt text as load_wiki_prompt returns
    it, filled in with `language`. A batch of chats holds at most `batch_tokens` tokens of chat
    file text, estimated at `chars_per_token` characters per token. `reserved` are the headings
    of the page template, which no section may take."""

    def __init__(self, client: ChatClient, prompt: str, *,
                 language: str = DEFAULT_LLM_LANGUAGE,
                 chars_per_token: float = EnrichConfig.chars_per_token,
                 batch_tokens: int = PageRules.batch_tokens, reserved: Collection[str] = ()):
        self._client = client
        self._system = Template(prompt).substitute(language=language)
        self._budget_chars = int(batch_tokens * chars_per_token)
        self._reserved = tuple(reserved)
        self._format = page_format()

    def fold(self, topic: str, current: PageContent | None,
             sources: Mapping[str, ChatRecord | PageRecord], chats: Sequence[SourceChat],
             tally: LLMTally, checkpoint: Callable[[PageContent, tuple[str, ...]], None], *,
             pages: Sequence[PageRecord] = ()) -> None:
        """Fold `pages` (human and agent pages, new or changed) and `chats` (oldest first) onto
        the page `topic`, whose content is `current` (None for a new page) and whose sources so
        far are `sources` (ref -> record, a chat's or a page's). All `pages` go into the first
        batch, whatever their size, ahead of its chats; the chats go in batches, in order: as
        many as fit the budget, at least one. Pages alone are one batch. The result of a batch is
        the current page of the next one, and it may cite `sources` and every page and chat of
        this fold up to its batch. After each batch `checkpoint` gets the content and the refs of
        all pages and chats folded so far; the last one gets the new page. Without chats and
        pages nothing is called. `tally` counts every call. Raises PageError when a call fails,
        the output is cut off, or a batch's answer stays invalid after the repair round; batches
        done before are left to the checkpoint."""
        on_page: dict[str, ChatRecord | PageRecord] = dict(sources)
        folded: list[str] = []
        content = current
        for batch_pages, batch_chats in self._batches(chats, pages):
            on_page_now = {**on_page, **{page.ref: page for page in batch_pages},
                           **{chat.ref: chat.record for chat in batch_chats}}
            allowed = frozenset(on_page_now)
            content = _ask(self._client, self._system,
                           _message(topic, content, on_page, batch_pages, batch_chats),
                           self._format, tally,
                           lambda data: validate_page_content(data, allowed, self._reserved),
                           "page")
            on_page = on_page_now
            folded += [page.ref for page in batch_pages] + [chat.ref for chat in batch_chats]
            checkpoint(content, tuple(folded))

    def _batches(self, chats: Sequence[SourceChat], pages: Sequence[PageRecord]
                 ) -> list[tuple[tuple[PageRecord, ...], list[SourceChat]]]:
        """The batches of a fold, (pages, chats) each: `chats` in order, packed into batches
        whose bodies have at most the budget of characters together (a chat above the budget is
        a batch of its own); `pages`, by path, all in the first batch and not counted against
        the budget. Without chats and pages there is no batch."""
        packed: list[list[SourceChat]] = []
        size = 0
        for chat in chats:
            if packed and size + len(chat.body) <= self._budget_chars:
                packed[-1].append(chat)
                size += len(chat.body)
            else:
                packed.append([chat])
                size = len(chat.body)
        first = tuple(sorted(pages, key=lambda page: page.path))
        if not first:
            return [((), batch) for batch in packed]
        if not packed:
            return [(first, [])]
        return [(first, packed[0]), *[((), batch) for batch in packed[1:]]]


class Splitter:
    """Proposes subtopics for a page grown too large, through `client`, in one call. `prompt` is
    a prompt text as load_wiki_prompt returns it, with `$language` (if it uses it) filled in
    with `language`. Each chat is shown with the first `excerpt_chars` characters of its chat
    file without front matter (surrounding whitespace removed first)."""

    def __init__(self, client: ChatClient, prompt: str, *,
                 language: str = DEFAULT_LLM_LANGUAGE,
                 excerpt_chars: int = PageRules.split_excerpt_chars):
        self._client = client
        self._system = Template(prompt).substitute(language=language)
        self._excerpt_chars = excerpt_chars
        self._format = _split_format()

    def propose(self, topic: str, content: PageContent, chats: Sequence[SourceChat],
                existing: Sequence[tuple[str, str]], tally: LLMTally) -> dict[str, tuple[str, ...]]:
        """The groups the LLM forms of `chats`, the chats of the page `topic` whose content is
        `content`: slug -> refs, in the order of the answer, each ref in at most one group (a
        group may be empty; a chat in none stays on the page). `existing` are the direct
        subtopics of `topic`, `(id, description)`, the description "" for one without a page;
        the model may reuse their slugs. Without chats there is nothing to group: {} without a
        call. `tally` counts every call. Raises PageError when the call fails, the output is cut
        off, or the answer stays invalid after the repair round (see _validate_split)."""
        if not chats:
            return {}
        allowed = frozenset(chat.ref for chat in chats)
        user = _split_message(topic, content, chats, existing, self._excerpt_chars)
        return _ask(self._client, self._system, user, self._format, tally,
                    lambda data: _validate_split(data, allowed), "split")


def _ask[T](client: ChatClient, system: str, user: str, response_format: dict, tally: LLMTally,
            validate: Callable[[object], T], what: str) -> T:
    """One call with its repair round (spine.enrich.llm.ask_json): the reply is parsed and
    `validate`d (which raises ValueError on an invalid answer). Returns what `validate` returns.
    Raises PageError when the call fails (not repeated), the output is cut off, or the answer
    stays invalid (`invalid <what> after …`, naming the repairs of this call only)."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        return ask_json(client, messages, response_format, validate, tally, what=what)
    except LLMCallError as exc:
        raise PageError(str(exc)) from exc


def _split_format() -> dict:
    """The `response_format` of a split call, strict:
    {"subtopics": [{"slug": …, "chats": [ref, …]}]}."""
    string = {"type": "string"}
    group = strict_object({"slug": string, "chats": {"type": "array", "items": string}})
    schema = strict_object({"subtopics": {"type": "array", "items": group}})
    return {"type": "json_schema",
            "json_schema": {"name": "wiki_split", "strict": True, "schema": schema}}


def _split_message(topic: str, content: PageContent, chats: Sequence[SourceChat],
                   existing: Sequence[tuple[str, str]], excerpt_chars: int) -> str:
    """The user message of a split: the topic, the page's overview, the existing subtopics by
    slug (with their description, if any) and the chats, oldest first, each with the start of
    its chat file."""
    subtopics = [f"- {topic_id.rsplit('/', 1)[-1]}"
                 + (f" · {one_line(description)}" if description.strip() else "")
                 for topic_id, description in existing]
    ordered = sorted(chats, key=lambda chat: (chat.record.chat_date, chat.record.chat_id,
                                              chat.ref))
    blocks = [f"### {chat.ref} · {chat.record.chat_date[:10]} · {one_line(chat.record.title)}\n"
              f"{chat.body.strip()[:excerpt_chars]}" for chat in ordered]
    return "\n".join([f"Topic: {topic}", "Overview of the page:",
                      content.overview.strip() or "none",
                      "Existing subtopics (slug · description):", "\n".join(subtopics) or "none",
                      "Chats of the page, oldest first "
                      "(ref · date · title, then the start of the chat file):",
                      "\n\n".join(blocks)])


def _validate_split(data: object, allowed: frozenset[str]) -> dict[str, tuple[str, ...]]:
    """Check a split answer (parsed JSON) and return its groups, slug -> refs; unknown keys are
    dropped, a ref repeated within a group too. Raises PageResultError, naming the place
    (`subtopics[1].chats`), on a missing key or a value of the wrong type, a slug that is no
    kebab-case segment or that repeats, a ref that is not in `allowed` or that is in an earlier
    group. An empty list is valid: the page is not split."""
    if not isinstance(data, dict):
        raise PageResultError("split: not a JSON object")
    groups: dict[str, tuple[str, ...]] = {}
    slug_at: dict[str, str] = {}   # slug -> where it is
    group_of: dict[str, str] = {}  # ref -> where its group is
    for i, entry in enumerate(_list(_get(data, "subtopics", "subtopics"), "subtopics")):
        at = f"subtopics[{i}]"
        if not isinstance(entry, dict):
            raise PageResultError(f"{at}: must be an object")
        slug = _get(entry, "slug", f"{at}.slug")
        if not isinstance(slug, str) or not TAG_SLUG.fullmatch(slug):
            raise PageResultError(
                f"{at}.slug: {slug!r} is not one kebab-case segment (a-z, 0-9, single -)")
        if slug in slug_at:
            raise PageResultError(f"{at}.slug: {slug!r} repeats {slug_at[slug]}.slug")
        slug_at[slug] = at
        refs = _list(_get(entry, "chats", f"{at}.chats"), f"{at}.chats")
        for ref in refs:
            if not isinstance(ref, str) or ref not in allowed:
                raise PageResultError(f"{at}.chats: {ref!r} is not a chat of this page")
            if group_of.get(ref, at) != at:
                raise PageResultError(f"{at}.chats: {ref!r} is already in {group_of[ref]}")
            group_of[ref] = at
        groups[slug] = tuple(dict.fromkeys(refs))
    return groups


def _message(topic: str, current: PageContent | None,
             on_page: Mapping[str, ChatRecord | PageRecord], pages: Sequence[PageRecord],
             chats: Sequence[SourceChat]) -> str:
    """The user message of one batch: the topic, the current page, its sources (the chats oldest
    first, then the pages by path), the batch's new or changed pages and its chats with the
    labels that bring them to the page; each source with its kind (chat, human, agent) and
    author, so the model can tell whose statements contradict."""
    page = "none" if current is None else json.dumps(asdict(current), ensure_ascii=False)
    listed_chats = sorted(((ref, record) for ref, record in on_page.items()
                           if isinstance(record, ChatRecord)),
                          key=lambda pair: (pair[1].chat_date, pair[1].chat_id, pair[0]))
    listed_pages = sorted(((ref, record) for ref, record in on_page.items()
                           if isinstance(record, PageRecord)),
                          key=lambda pair: (pair[1].path, pair[0]))
    lines = ([f"- {ref} · chat · {_author(record.author)} · {record.chat_date[:10]} · "
              f"{one_line(record.title)}" for ref, record in listed_chats]
             + [f"- {ref} · {_page_head(record)}" for ref, record in listed_pages])
    return "\n".join([f"Topic: {topic}", 'Current page (JSON, or "none" for a new page):', page,
                      "Sources already on the page (ref · kind · author · date · title):",
                      "\n".join(lines) or "none",
                      "New or changed pages (each replaces its earlier version on the page):",
                      "\n\n".join(map(_page_block, pages)) or "none",
                      "New chats, oldest first:",
                      "\n\n".join(map(_chat_block, chats)) or "none"])


def _author(author: str | None) -> str:
    return one_line(author) if author and author.strip() else _NO_AUTHOR


def _page_head(page: PageRecord) -> str:
    """A page after its ref: kind · author · updated (or none) · title."""
    return (f"{page.kind} · {_author(page.author)} · {page.updated or 'none'} · "
            f"{one_line(page.title)}")


def _page_block(page: PageRecord) -> str:
    """One new or changed page in the user message: its head line and its body (without
    leading and trailing blank lines)."""
    body = page.body.strip("\n")
    return f"### {page.ref} · {_page_head(page)}\n{body}"


def _chat_block(chat: SourceChat) -> str:
    """One new chat in the user message: its head line (with whose chat it is), its labels, its
    chat file body (without leading and trailing blank lines)."""
    labels = ", ".join(chat.labels) or "none"
    body = chat.body.strip("\n")
    return (f"### {chat.ref} · {chat.record.chat_date[:10]} · {_author(chat.record.author)} · "
            f"{one_line(chat.record.title)}\n"
            f"Labels for this topic: {labels}\n{body}")


def _within[T](entries: tuple[T, ...], limit: int, merged: Callable[[list[T]], T], *,
               age: Callable[[T], str] | None = None) -> tuple[T, ...]:
    """`entries` in at most `limit` of them: the oldest ones, as many as needed, become one
    entry, `merged(them)` (oldest first), where the first of them stood. The oldest are those
    with the smallest `age`, of two of an age the earlier one; without `age` the first ones (the
    model appends, so they are the oldest). Nothing leaves the page without a trace that way: the
    merged entry says in short what its entries said and keeps their sources, each a link to the
    chat that says it in full; and no page fails because the model did not merge."""
    surplus = len(entries) - limit
    if surplus <= 0:
        return entries
    places = range(len(entries))
    oldest = sorted(places, key=lambda at: age(entries[at])) if age else list(places)
    oldest = oldest[:surplus + 1]
    one, first = merged([entries[at] for at in oldest]), min(oldest)
    return tuple(one if at == first else entries[at] for at in places
                 if at == first or at not in oldest)


def _merged_dated(entries: list[Dated]) -> Dated:
    """One entry for `entries` (see _within): dated by the newest of them."""
    return Dated(max(entry.date for entry in entries), _joined(entry.text for entry in entries),
                 _sources(entries))


def _merged_rejected(entries: list[Rejection]) -> Rejection:
    return Rejection(_joined(entry.option for entry in entries),
                     _joined(entry.reason for entry in entries), _sources(entries))


def _sources(entries) -> tuple[str, ...]:
    return tuple(dict.fromkeys(ref for entry in entries for ref in entry.sources))


def _joined(texts) -> str:
    """`texts` as one line, "a; b; c": the first one, then whole texts while the line stays
    within MERGED_CHARS, then "…" for the rest."""
    first, *more = texts
    line = first
    for at, text in enumerate(more):
        rest = len("; …") if at + 1 < len(more) else 0
        if len(line) + len("; ") + len(text) + rest > MERGED_CHARS:
            return f"{line}; …"
        line = f"{line}; {text}"
    return line


# Brackets that may be a page's marker without its `@`; before parentheses they are a link.
_BARE = re.compile(r"\[([A-Za-z0-9_.~%/-]+)\](?!\()")


class _Check:
    """The checks of the texts of one answer; `allowed` are the refs it may cite."""

    def __init__(self, allowed: frozenset[str]):
        self._allowed = allowed

    def line(self, value, where: str, limit: int = MAX_LINE) -> str:
        """A title, description or heading: one line, not empty, at most `limit` characters,
        no source marker (render_page links none there)."""
        text = self._text(value, where, cite=False)
        if not text.strip():
            raise PageResultError(f"{where}: must not be empty")
        self._single_line(text, where)
        if len(text) > limit:
            raise PageResultError(f"{where}: too long (at most {limit} characters)")
        return text

    def item(self, value, where: str) -> str:
        """The text of a list entry: one line, no heading."""
        text = self._text(value, where)
        self._single_line(text, where)
        self._no_heading(text, where)
        return text

    def prose(self, value, where: str) -> str:
        """The overview or a section text: paragraphs, no heading, no open code block."""
        text = self._text(value, where)
        if _CONTROL_IN_PROSE.search(text):
            raise PageResultError(f"{where}: control characters are not allowed")
        self._no_heading(text, where)
        if sum(1 for line in text.split("\n") if FENCE.match(line)) % 2:
            raise PageResultError(f"{where}: a code block is not closed")
        return text

    def sources(self, value, where: str) -> tuple[str, ...]:
        """The refs of an entry's sources, each once. A source written as its marker (`[ref]`,
        as in a text: the prompt calls a source "a ref in square brackets", and models take
        that at its word) counts as the ref, and so does a page's without its `@`; anything
        else must be a ref of `allowed`."""
        refs = _list(value, where)
        if not refs:
            raise PageResultError(f"{where}: must not be empty")
        cited = []
        for ref in refs:
            marker = CITE.fullmatch(ref) if isinstance(ref, str) else None
            if marker and marker.group(1) in self._allowed:
                ref = marker.group(1)
            elif isinstance(ref, str):
                bare = _BARE.fullmatch(ref)
                ref = self._page_ref(bare.group(1) if bare else ref) or ref
            self._ref(ref, where)
            cited.append(ref)
        return tuple(dict.fromkeys(cited))

    def _text(self, value, where: str, *, cite: bool = True) -> str:
        """A string without links other than to the web or mail, whose markers all cite
        `allowed` (`cite`) or that has no marker at all. A page's marker without its `@`, which
        models drop, gets it back."""
        if not isinstance(value, str):
            raise PageResultError(f"{where}: must be a string")
        if _SURROGATE.search(value):
            raise PageResultError(f"{where}: lone surrogates are not allowed")
        # render_page turns every marker into a link of its own, so brackets around it or
        # parentheses after it cannot make a link with it.
        for target in _LINK.findall(CITE.sub(" ", value)):
            if not target.lower().startswith(_WEB):
                raise PageResultError(f"{where}: no relative links or anchors in the text "
                                      f"(cite sources with markers)")
        refs = CITE.findall(value)
        if refs and not cite:
            raise PageResultError(f"{where}: no source markers here")
        for ref in refs:
            # `corrections/x.md` may be a person's page without its `@`: put right below.
            if self._page_ref(ref) is None:
                self._ref(ref, where)
        if not cite:
            return value
        return _BARE.sub(lambda m: f"[{self._page_ref(m[1]) or m[1]}]", value)

    def _page_ref(self, path: str) -> str | None:
        """The ref of the page `path` names without the `@`, if it is one of `allowed`."""
        ref = f"@{path}"
        return ref if path not in self._allowed and ref in self._allowed else None

    def _ref(self, ref, where: str) -> None:
        if not isinstance(ref, str) or ref not in self._allowed:
            raise PageResultError(f"{where}: {ref!r} is not a source of this page")

    @staticmethod
    def _single_line(text: str, where: str) -> None:
        if "\n" in text or "\r" in text:
            raise PageResultError(f"{where}: must be one line")
        if CONTROL.search(text):
            raise PageResultError(f"{where}: control characters are not allowed")

    @staticmethod
    def _no_heading(text: str, where: str) -> None:
        if _HEADING_LINE.search(text):
            raise PageResultError(f"{where}: no headings inside the text")


def _get(obj: dict, key: str, where: str):
    if key not in obj:
        raise PageResultError(f"{where}: missing")
    return obj[key]


def _list(value, where: str) -> list:
    if not isinstance(value, list):
        raise PageResultError(f"{where}: must be a list")
    return value


def _objects(entries: list, where: str, names: Sequence[str]) -> list[tuple[str, dict]]:
    """Per entry of the list `entries` at `where`: its place (`state[2]`) and its fields
    `names` (each required); unknown keys are dropped."""
    out = []
    for i, entry in enumerate(entries):
        at = f"{where}[{i}]"
        if not isinstance(entry, dict):
            raise PageResultError(f"{at}: must be an object")
        out.append((at, {name: _get(entry, name, f"{at}.{name}") for name in names}))
    return out


def _date(value, where: str) -> str:
    if not is_date(value):
        raise PageResultError(f"{where}: {value!r} is not a date YYYY-MM-DD")
    return value


def _heading_key(heading: str) -> str:
    """A heading as compared with others: as pagefile reads it from the page (on one line,
    without a closing run of `#`), case ignored."""
    line = one_line(heading)
    match = _CLOSED.fullmatch(line)
    return (match.group(1) if match else line).casefold()
