"""The LLM side of topic pages (spec §5.5.1, §5.5.2). PageWriter folds chat files onto a page. It
sends the current page (JSON) and the next chats, oldest first and as many as fit a token budget,
and gets the whole new page back as JSON, which is validated before it counts; an invalid answer
gets one repair round. Building a page from scratch is the same fold from no page over all its
sources. Splitter asks, in one call, how the chats of a page too large group into subtopics;
its answer is checked the same way.

The prompts are configuration (files); the message layout, the repair round and the response
schemas are mechanics and stay here."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from string import Template
from typing import TypeVar

from spine.enrich.llm import ChatClient, Completion
from spine.wiki.pagefile import CITE, Dated, PageContent, Rejection, Section, Statement
from spine.wiki.topics import ChatRecord

DEFAULT_PAGE_PROMPT = Path(__file__).parent / "prompts" / "page.md"
DEFAULT_SPLIT_PROMPT = Path(__file__).parent / "prompts" / "split.md"
# The placeholders a page prompt must use.
PAGE_PROMPT_REQUIRED = frozenset({"language"})
# A split prompt must use none: the answer is structure, slugs and refs.
SPLIT_PROMPT_REQUIRED: frozenset[str] = frozenset()
# The string.Template placeholders a wiki prompt may use.
_PLACEHOLDERS = frozenset({"language"})

# Per batch: the answer plus one repair round.
MAX_ATTEMPTS = 2
# The same text as the enrichment's repair round (spine.enrich.enricher), written out here so the
# wiki does not import the enricher.
REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."
LENGTH_ERROR = "output cut off (finish_reason=length); raise [enrich] max_output_tokens"

# At most one fence around the whole reply: ``` or ```json.
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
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
# A line that opens or closes a code block, as pagefile reads it.
_CODE_FENCE = re.compile(r"\s{0,3}(```|~~~)")
# A subtopic's slug: one segment of a topic path.
_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# Control characters (Unicode category Cc); prose may keep its line ends and tabs.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CONTROL_IN_PROSE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# Half of a UTF-16 pair (from a `\ud83d` escape in the JSON): no UTF-8 file can hold it.
_SURROGATE = re.compile(r"[\ud800-\udfff]")
# The proxy reads a line of 300 characters or more as no heading; one line of front matter or a
# heading stays well below that.
MAX_LINE = 200

# The keys of the answer, in schema order, and the fields of each list's entries.
_ENTRIES = {"state": ("text", "sources"), "sections": ("heading", "text"),
            "decisions": ("date", "text", "sources"), "rejected": ("option", "reason", "sources"),
            "history": ("date", "text", "sources")}


class PromptFileError(ValueError):
    """Raised on a prompt file whose placeholders are wrong (not on an unreadable file)."""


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


@dataclass
class LLMTally:
    """What the calls of the wiki have spent; counts of None are added as 0."""
    calls: int = 0
    repairs: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def count(self, reply: Completion) -> None:
        self.input_tokens += reply.input_tokens or 0
        self.output_tokens += reply.output_tokens or 0


def load_wiki_prompt(path, *, required: frozenset[str]) -> str:
    """Read a wiki prompt file (UTF-8) and check its string.Template placeholders: only
    `$language` (or `${language}`) is allowed, and it must be used if it is in `required`; `$$` is
    a literal `$`. Returns the text as written. Raises PromptFileError on a `$` that starts no
    placeholder, an unknown placeholder or a missing required one; OSError and UnicodeDecodeError
    from reading the file propagate as-is."""
    template = Template(Path(path).read_text(encoding="utf-8"))
    if not template.is_valid():
        raise PromptFileError(f"{path}: invalid placeholder (use $language; $$ for a literal $)")
    found = set(template.get_identifiers())
    unknown = sorted(f"${name}" for name in found - _PLACEHOLDERS)
    if unknown:
        names = ", ".join(unknown)
        raise PromptFileError(f"{path}: unknown placeholder(s): {names}; allowed: $language")
    if "language" in required and "language" not in found:
        raise PromptFileError(
            f"{path}: $language is missing (the model must know the language of the page)")
    return template.template


def page_format() -> dict:
    """The `response_format` of a page call: a strict JSON schema of PageContent. Under `strict`
    every object, nested ones included, requires all its keys and allows no others."""
    def string():
        return {"type": "string"}

    def array(items):
        return {"type": "array", "items": items}

    field = {"text": string(), "heading": string(), "date": string(), "option": string(),
             "reason": string(), "sources": array(string())}
    entries = {key: array(_object({name: field[name] for name in names}))
               for key, names in _ENTRIES.items()}
    schema = _object({"title": string(), "description": string(), "overview": string(),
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
      character or is longer than MAX_LINE characters; an entry's text that is not one line or
      has a control character; `overview` or a section text with a control character other than
      line end and tab;
    - a line of `overview`, a section text or an entry that starts like a heading (`## `, any
      blank after the `#`s), or a code block left open;
    - a link or image in any text whose target is not `http://`, `https://` or `mailto:`
      (a file, an anchor `#…`);
    - an empty `sources` list, a ref in it or a marker `[ref]` in any other text that is not in
      `allowed`; any marker in `title`, `description` or a section heading;
    - a date that is no `YYYY-MM-DD`;
    - a section heading used twice or taken by the template, compared as pagefile reads it back
      (blanks made one, a closing run of `#` dropped) and ignoring case.
    So valid content always renders into a page that pagefile.validate_page accepts. `data` is
    not changed."""
    if not isinstance(data, dict):
        raise PageResultError("page: not a JSON object")
    check = _Check(frozenset(allowed))
    title = check.line(_get(data, "title", "title"), "title")
    description = check.line(_get(data, "description", "description"), "description")
    overview = check.prose(_get(data, "overview", "overview"), "overview")
    entries = {key: _list(_get(data, key, key), key) for key in _ENTRIES}

    def read(key: str) -> list[tuple[str, dict]]:
        out = []
        for i, entry in enumerate(entries[key]):
            where = f"{key}[{i}]"
            if not isinstance(entry, dict):
                raise PageResultError(f"{where}: must be an object")
            out.append((where, {name: _get(entry, name, f"{where}.{name}")
                                for name in _ENTRIES[key]}))
        return out

    state = tuple(Statement(check.item(e["text"], f"{at}.text"),
                            check.sources(e["sources"], f"{at}.sources"))
                  for at, e in read("state"))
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

    decisions = dated("decisions")
    rejected = tuple(Rejection(check.item(e["option"], f"{at}.option"),
                               check.item(e["reason"], f"{at}.reason"),
                               check.sources(e["sources"], f"{at}.sources"))
                     for at, e in read("rejected"))
    history = dated("history")
    return PageContent(title=title, description=description, overview=overview, state=state,
                       sections=tuple(sections), decisions=decisions, rejected=rejected,
                       history=history)


class PageWriter:
    """Writes topic pages through `client`. `prompt` is a prompt text as load_wiki_prompt returns
    it (None: the shipped DEFAULT_PAGE_PROMPT), filled in with `language`. A batch of chats holds
    at most `batch_tokens` tokens of chat file text, estimated at `chars_per_token` characters per
    token. `reserved` are the headings of the page template, which no section may take."""

    def __init__(self, client: ChatClient, *, language: str = "German", prompt: str | None = None,
                 chars_per_token: float = 3.0, batch_tokens: int = 20000,
                 reserved: Collection[str] = ()):
        self._client = client
        if prompt is None:
            prompt = load_wiki_prompt(DEFAULT_PAGE_PROMPT, required=PAGE_PROMPT_REQUIRED)
        self._system = Template(prompt).substitute(language=language)
        self._budget_chars = int(batch_tokens * chars_per_token)
        self._reserved = tuple(reserved)
        self._format = page_format()

    def fold(self, topic: str, current: PageContent | None, sources: Mapping[str, ChatRecord],
             chats: Sequence[SourceChat], tally: LLMTally,
             checkpoint: Callable[[PageContent, tuple[str, ...]], None] | None = None
             ) -> PageContent:
        """Fold `chats` (oldest first) onto the page `topic`, whose content is `current` (None for
        a new page) and whose sources so far are `sources` (ref -> record); returns the new
        content. The chats go in batches, in order: as many as fit the budget, at least one. The
        result of a batch is the current page of the next one, and it may cite `sources` and
        every chat of this fold up to its batch. After each batch `checkpoint` (if given) gets the
        content and the refs of all chats folded so far. Without chats `current` comes back (an
        empty page for None), without a call. `tally` counts every call. Raises PageError when a
        call fails, the output is cut off, or a batch's answer stays invalid after the repair
        round; batches done before are left to the checkpoint."""
        if not chats:
            return current if current is not None else PageContent.empty(topic)
        on_page = list(sources.items())
        folded: list[str] = []
        content = current
        for batch in self._batches(chats):
            on_page_now = on_page + [(chat.ref, chat.record) for chat in batch]
            allowed = frozenset(ref for ref, _ in on_page_now)
            content = _ask(self._client, self._system, _message(topic, content, on_page, batch),
                           self._format, tally,
                           lambda data: validate_page_content(data, allowed, self._reserved),
                           "page")
            on_page = on_page_now
            folded += [chat.ref for chat in batch]
            if checkpoint is not None:
                checkpoint(content, tuple(folded))
        return content

    def _batches(self, chats: Sequence[SourceChat]) -> list[list[SourceChat]]:
        """`chats` in order, packed into batches whose bodies have at most the budget of
        characters together; a chat above the budget is a batch of its own."""
        batches: list[list[SourceChat]] = []
        size = 0
        for chat in chats:
            if batches and size + len(chat.body) <= self._budget_chars:
                batches[-1].append(chat)
                size += len(chat.body)
            else:
                batches.append([chat])
                size = len(chat.body)
        return batches

class Splitter:
    """Proposes subtopics for a page grown too large, through `client`, in one call. `prompt` is
    a prompt text as load_wiki_prompt returns it (None: the shipped DEFAULT_SPLIT_PROMPT), with
    `$language` (if it uses it) filled in with `language`. Each chat is shown with the first
    `excerpt_chars` characters of its chat file without front matter (surrounding whitespace
    removed first)."""

    def __init__(self, client: ChatClient, *, language: str = "German", prompt: str | None = None,
                 excerpt_chars: int = 600):
        self._client = client
        if prompt is None:
            prompt = load_wiki_prompt(DEFAULT_SPLIT_PROMPT, required=SPLIT_PROMPT_REQUIRED)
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


_T = TypeVar("_T")


def _ask(client: ChatClient, system: str, user: str, response_format: dict, tally: LLMTally,
         validate: Callable[[object], _T], what: str) -> _T:
    """One call with up to MAX_ATTEMPTS attempts: the reply is parsed and `validate`d (which
    raises ValueError on an invalid answer); an invalid answer gets the repair round. Returns what
    `validate` returns. Raises PageError when the call fails (not repeated), the output is cut off,
    or the answer stays invalid (`invalid <what> after …`)."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    repaired: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        tally.calls += 1
        try:
            reply = client.complete(messages, response_format)
        except Exception as exc:                 # a failed request is not repeated
            raise PageError(str(exc) or type(exc).__name__) from exc
        tally.count(reply)
        if reply.finish_reason == "length":
            raise PageError(LENGTH_ERROR)
        try:
            return validate(_parse(reply.content))
        # ValueError covers JSONDecodeError, PageResultError and an integer above the digit
        # limit; RecursionError is nesting too deep for json.loads.
        except (ValueError, RecursionError) as exc:
            error = exc
        if attempt < MAX_ATTEMPTS:
            tally.repairs += 1
            repaired.append(str(error))
            messages = [*messages, {"role": "assistant", "content": reply.content},
                        {"role": "user", "content": REPAIR.format(error=error)}]
    message = f"invalid {what} after {MAX_ATTEMPTS} attempts: {error}"
    if repaired:
        message += f" (repaired: {' | '.join(repaired)})"
    raise PageError(message)


def _split_format() -> dict:
    """The `response_format` of a split call, strict:
    {"subtopics": [{"slug": …, "chats": [ref, …]}]}."""
    string = {"type": "string"}
    group = _object({"slug": string, "chats": {"type": "array", "items": string}})
    schema = _object({"subtopics": {"type": "array", "items": group}})
    return {"type": "json_schema",
            "json_schema": {"name": "wiki_split", "strict": True, "schema": schema}}


def _split_message(topic: str, content: PageContent, chats: Sequence[SourceChat],
                   existing: Sequence[tuple[str, str]], excerpt_chars: int) -> str:
    """The user message of a split: the topic, the page's overview, the existing subtopics by
    slug (with their description, if any) and the chats, oldest first, each with the start of
    its chat file."""
    subtopics = [f"- {topic_id.rsplit('/', 1)[-1]}"
                 + (f" · {_one_line(description)}" if description.strip() else "")
                 for topic_id, description in existing]
    ordered = sorted(chats, key=lambda chat: (chat.record.chat_date, chat.record.chat_id,
                                              chat.ref))
    blocks = [f"### {chat.ref} · {chat.record.chat_date[:10]} · {_one_line(chat.record.title)}\n"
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
        if not isinstance(slug, str) or not _SLUG.fullmatch(slug):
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


def _message(topic: str, current: PageContent | None, on_page: list[tuple[str, ChatRecord]],
             batch: Sequence[SourceChat]) -> str:
    """The user message of one batch: the topic, the current page, its sources (oldest first)
    and the batch's chats with the labels that bring them to the page."""
    page = "none" if current is None else json.dumps(asdict(current), ensure_ascii=False)
    listed = sorted(on_page, key=lambda pair: (pair[1].chat_date, pair[1].chat_id, pair[0]))
    lines = [f"- {ref} · {record.chat_date[:10]} · {_one_line(record.title)}"
             for ref, record in listed]
    return "\n".join([f"Topic: {topic}", 'Current page (JSON, or "none" for a new page):', page,
                      "Sources already on the page (ref · date · title):",
                      "\n".join(lines) or "none",
                      "New chats, oldest first:", "\n\n".join(map(_chat_block, batch))])


def _chat_block(chat: SourceChat) -> str:
    """One new chat in the user message: its head line, its labels, its chat file body (without
    leading and trailing blank lines)."""
    labels = ", ".join(chat.labels) or "none"
    body = chat.body.strip("\n")
    return (f"### {chat.ref} · {chat.record.chat_date[:10]} · {_one_line(chat.record.title)}\n"
            f"Labels for this topic: {labels}\n{body}")


class _Check:
    """The checks of the texts of one answer; `allowed` are the refs it may cite."""

    def __init__(self, allowed: frozenset[str]):
        self._allowed = allowed

    def line(self, value, where: str) -> str:
        """A title, description or heading: one line, not empty, at most MAX_LINE characters,
        no source marker (render_page links none there)."""
        text = self._text(value, where, cite=False)
        if not text.strip():
            raise PageResultError(f"{where}: must not be empty")
        self._single_line(text, where)
        if len(text) > MAX_LINE:
            raise PageResultError(f"{where}: too long (at most {MAX_LINE} characters)")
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
        if sum(1 for line in text.split("\n") if _CODE_FENCE.match(line)) % 2:
            raise PageResultError(f"{where}: a code block is not closed")
        return text

    def sources(self, value, where: str) -> tuple[str, ...]:
        refs = _list(value, where)
        if not refs:
            raise PageResultError(f"{where}: must not be empty")
        for ref in refs:
            self._ref(ref, where)
        return tuple(dict.fromkeys(refs))

    def _text(self, value, where: str, *, cite: bool = True) -> str:
        """A string without links other than to the web or mail, whose markers all cite
        `allowed` (`cite`) or that has no marker at all."""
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
            self._ref(ref, where)
        return value

    def _ref(self, ref, where: str) -> None:
        if not isinstance(ref, str) or ref not in self._allowed:
            raise PageResultError(f"{where}: {ref!r} is not a source of this page")

    @staticmethod
    def _single_line(text: str, where: str) -> None:
        if "\n" in text or "\r" in text:
            raise PageResultError(f"{where}: must be one line")
        if _CONTROL.search(text):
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


def _date(value, where: str) -> str:
    if isinstance(value, str) and _DATE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise PageResultError(f"{where}: {value!r} is not a date YYYY-MM-DD")


def _heading_key(heading: str) -> str:
    """A heading as compared with others: as pagefile reads it from the page (on one line,
    without a closing run of `#`), case ignored."""
    line = " ".join(heading.split())
    match = _CLOSED.fullmatch(line)
    return (match.group(1) if match else line).casefold()


def _one_line(s: str) -> str:
    return " ".join(s.split())


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _parse(content: str) -> object:
    """The JSON of a reply: surrounding whitespace and at most one enclosing fence removed."""
    text = content.strip()
    fenced = _FENCE.fullmatch(text)
    return json.loads(fenced.group(1) if fenced else text)
