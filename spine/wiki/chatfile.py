"""Chat files of the wiki: `chats/<year>/<source>-<8 chars>.md`, one per chat (12 characters or
the whole id when another chat holds the name; v2-wiki-team-app-design §5.5, §5.5.3). The code
writes the front matter, one `key: <JSON>` line per key (valid YAML); the body comes from a template
file. Reading the front matter back is tolerant of YAML-style hand edits; for a chat file it checks
what the topic model relies on, so a broken file is reported, never half read. Splitting a page
changes the labels of its chats: only the `topics` line is rewritten (rewrite_topics, split_labels),
and a chat file written anew or relabeled from its enrichment (relabel_chats) keeps the labels a
split gave it (keep_split_labels). A chat file's first front matter line is its author,
`spine:<name>` (authors.chat_author), the user whose chat it is. Another wiki copies the chat file
of the home wiki (home_chat_file), author line included, with the labels of the enrichment
(chat_labels); a summary sink sends its body (chat_file_body), and a page keeps the fingerprint of
the body of each source (fingerprint of body_of). `spine wiki edit` replaces the body of a home wiki's
chat file (replace_body). A chat file holds no hard facts: they go to the instance's
`_facts/<instance>.json` of every wiki whose _meta/wiki.toml has facts in its accepts."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from string import Template
from typing import Any

from spine.enrich.schema import TOPIC_PATH
from spine.enrich.store import Enrichment, is_current
from spine.errtext import os_reason
from spine.log import content_fingerprint
from spine.messages import CodedError, CodedText, Message, coded_text
from spine.schema import Event
from spine.template import load_template
from spine.wiki.repo import LinkedFileError, first_link, read_wiki_file, write_file
from spine.wiki.topics import ChatRecord, normalize_label

# The placeholders of a chat template, in the order of the shipped ones; $summary is required.
_PLACEHOLDERS = ("title", "source", "chat_date", "summary", "decisions", "state_changes",
                 "rejected", "open_questions")
# The keys a chat file must have; those besides `topics` (and `title` and `author`, if present)
# are strings. Whose a file is decides spine.wiki.authors: scan_chats leaves one without a chat
# author (a human page).
_REQUIRED = ("chat_id", "chat_date", "content_fingerprint", "topics")
_STRINGS = ("chat_id", "chat_date", "content_fingerprint", "title", "author")
# What a chat file or page shows for nothing: an empty list or struck-through field, an empty
# related line, an unknown date.
NONE = "—"


class FrontMatterError(ValueError):
    """Raised on a file without a front matter or a chat file with one the wiki cannot use; the
    message names the line, key or label."""


# What reading a chat, page or data file can raise.
READ_ERRORS = (FrontMatterError, OSError, UnicodeDecodeError)


@dataclass(frozen=True)
class ChatFile:
    """A rendered chat file: its path relative to the repo (with `/`), the chat, the content
    fingerprint it was made from, its whole text, and the longer names it takes when another
    chat's file lies under `path` (see chat_paths)."""
    path: str
    chat_id: str
    content_fp: str
    text: str
    fallbacks: tuple[str, ...] = ()


def load_chat_template(path) -> str:
    """Read a chat template (UTF-8) and check its string.Template placeholders: `$title`,
    `$source`, `$chat_date`, `$summary`, `$decisions`, `$state_changes`, `$rejected`
    and `$open_questions` (or `${title}` ...) are allowed, `$summary` must be used;
    `$$` is a literal `$`; braces need no escaping. Returns the text as written, placeholders not
    yet filled in. Raises TemplateFileError (spine.template) on a `$` that starts no placeholder,
    an unknown placeholder or a missing `$summary`; OSError and UnicodeDecodeError from reading
    the file propagate as-is."""
    return load_template(path, allowed=_PLACEHOLDERS, required=("summary",),
                         hint="$summary, $title, …")


def chat_paths(document_id: str, first_ts: str) -> tuple[str, ...]:
    """The names of the chat file of `document_id` (`source:rest`), relative to the repo, in the
    order they are tried: the year of `first_ts` (the chat's oldest event, so the path stays when
    the chat grows), the source and the first 8 characters of the rest, then 12, then the whole
    rest; a short rest gives each name once."""
    source, sep, rest = document_id.partition(":")
    if not sep:
        raise ValueError(f"{document_id!r} is not a document id source:id")
    names = (f"chats/{first_ts[:4]}/{source}-{part}.md" for part in (rest[:8], rest[:12], rest))
    return tuple(dict.fromkeys(names))


# What a YAML reader (PyYAML, so Thalamus) refuses raw in a front matter and json.dumps leaves
# raw: DEL and the C1 controls (NEL, which YAML takes, along with them).
_YAML_UNSAFE = re.compile("[\x7f-\x9f]")


def front_matter_line(key: str, value) -> str:
    """The front matter line `key: <value as JSON>`, non-ASCII kept, with DEL and the C1
    controls escaped as \\u00XX: JSON reads them back the same, and a YAML reader takes the
    line (raw, PyYAML refuses the whole front matter)."""
    text = json.dumps(value, ensure_ascii=False)
    return f"{key}: {_YAML_UNSAFE.sub(lambda m: f'\\u{ord(m[0]):04x}', text)}"


def render_chat_file(e: Enrichment, events: list[Event], template: str, *,
                     author: str) -> ChatFile:
    """The chat file of `e` and the chat's (non-empty) `events`: the front matter, a blank line,
    then `template` (a checked chat template text) filled in. The front matter starts with
    `author: "spine:<author>"` (chat_author; `author` is spine.toml's, the user whose chat it
    is). The topics are the enrichment's raw labels, the primary ones first; `updated` is the
    date of the chat's last message (the date of `chat_date`), as Thalamus reads a page's age.
    `$title` is on one line (whitespace runs made one space; the front matter keeps the title as
    it is); `$chat_date` is the date only;
    every list becomes one line per entry (whitespace runs in its fields made one space; no topic
    prefix for a record whose topic is ""; an empty struck-through field is `—`), or `—` when it
    is empty. The enrichment's hard facts are not in the file."""
    # Imported here: authors imports this module.
    from spine.wiki.authors import chat_author
    result = e.result
    source = events[0].source
    front = {"author": chat_author(author), "chat_id": e.document_id, "source": source,
             "title": e.title, "chat_date": e.chat_date, "updated": e.chat_date[:10],
             "content_fingerprint": e.content_fp, "tags": list(e.tags), "topics": chat_labels(e)}
    head = "".join(front_matter_line(key, value) + "\n" for key, value in front.items())
    body = Template(template).substitute(
        title=one_line(e.title), source=source, chat_date=e.chat_date[:10],
        summary=result["summary"],
        decisions=_lines(result["decisions"], _decision),
        state_changes=_lines(result["state_changes"], _state_change),
        rejected=_lines(result["rejected"], _rejected),
        open_questions=_lines(result["open_questions"], lambda question: f"- {question}"))
    path, *fallbacks = chat_paths(e.document_id, min(event.ts for event in events))
    return ChatFile(path, e.document_id, e.content_fp, f"---\n{head}---\n\n{body}",
                    tuple(fallbacks))


def parse_front_matter(text: str) -> dict:
    """The front matter of a file: the `key: value` lines between a first line `---` and the next
    line `---` (blank lines and `#` comments skipped). A value is read as JSON; failing that,
    `[a, b]` is a list of the unquoted items and anything else the text as a string, so
    YAML-style hand edits stay readable. No key is required. Raises FrontMatterError on no front
    matter or a line that is no `key: value` (naming the line)."""
    return _parse_front(text, block_lists=False)


def parse_page_front_matter(text: str) -> dict:
    """The front matter of a person's or an agent's page: parse_front_matter, and a key with no
    value followed directly by YAML list lines (`- item`, any indentation) is the list of those
    items, as strings (a quoted item read as JSON); blank and comment lines among them are
    skipped and a comment after an item (` # …`) is dropped. How people type `tags`. Spine's own files
    never use it: chat files and topic pages are read by parse_front_matter. A multi-line
    scalar (`description: >`) is still refused, naming its first line."""
    return _parse_front(text, block_lists=True)


# A line of a YAML block list: any indentation, `-`, a blank, the item.
_BLOCK_ITEM = re.compile(r"[ \t]*- (.*?)\s*")


# A comment at the end of a line: a blank, `#` and the rest, as YAML reads it.
_INLINE_COMMENT = re.compile(r"\s+#.*")


def _block_item(written: str) -> str:
    """The item of a block list line, as a string: a quoted item read as JSON, else as written
    (`5` too); a comment after it (` # …`) is dropped."""
    if written.startswith('"'):
        try:
            item, at = json.JSONDecoder().raw_decode(written)
        except ValueError:
            item, at = None, 0
        rest = written[at:].strip()
        if isinstance(item, str) and (not rest or rest.startswith("#")):
            return item
    return _INLINE_COMMENT.sub("", written)


def _parse_front(text: str, *, block_lists: bool) -> dict:
    lines, end = _front_matter(text)
    front: dict = {}
    number = 1
    while number < end:
        line = lines[number]
        number += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep or not key.strip():
            raise FrontMatterError(f"line {number}: {line.strip()!r} is not key: value")
        items = []
        if block_lists and not value.strip():
            while number < end:
                following = lines[number]
                if following.strip() and not following.lstrip().startswith("#"):
                    match = _BLOCK_ITEM.fullmatch(following)
                    if match is None:
                        break
                    items.append(_block_item(match.group(1)))
                number += 1
        front[key.strip()] = items if items else _value(value.strip())
    return front


def rewrite_topics(text: str, labels: Sequence[str]) -> str:
    """`text` (a file with front matter) with its `topics` line made
    `topics: <labels as JSON>`; every other byte stays, line ends (CRLF too), YAML-style lines and
    the body included. Read the file with `read_bytes().decode()`: `read_text` turns CRLF into
    LF. A front matter with more than one `topics` line (parse_front_matter reads the last) has
    each rewritten. Raises FrontMatterError on what parse_front_matter refuses or a front matter
    without a `topics` line."""
    if "topics" not in parse_front_matter(text):
        raise FrontMatterError("topics: missing")
    return _set_key(text, "topics", list(labels))


def find_chat_file(repo: Path, document_id: str, first_ts: str) -> tuple[str, str] | None:
    """The chat file of `document_id` in the wiki at `repo`: of the chat's names (chat_paths of
    `first_ts`, the chat's oldest event), in their order, the first file whose front matter has
    `chat_id` `document_id`, as (its path relative to the repo with `/`, its text); None without
    one. A file is read as bytes and decoded as UTF-8, so CRLF stays. A file that is not spine's
    (authors.owned_by_spine: a person adopted it) is told before its head is read as a chat
    file's: it is the chat's when its `chat_id` is `document_id` or it has no string `chat_id`
    (a head trimmed by hand). A file under one of the names that cannot be read (a symbolic
    link too, refused unread: read_wiki_file) raises one of READ_ERRORS before a later name is
    tried: it may be the chat's own (as in WikiSink.upsert)."""
    # Imported here: authors imports this module.
    from spine.wiki.authors import owned_by_spine
    for name in chat_paths(document_id, first_ts):
        file = Path(repo) / name
        if not file.exists():
            continue
        text = read_wiki_file(Path(repo), file)
        chat_id = parse_front_matter(text).get("chat_id")
        if not owned_by_spine(text):
            if chat_id == document_id or not isinstance(chat_id, str):
                return name, text
        elif read_front_matter(text)["chat_id"] == document_id:
            return name, text
    return None


def home_chat_file(home: Path, document_id: str,
                   events: list[Event]) -> tuple[str | None, str | None]:
    """The home wiki's (`home`) chat file of the chat as it is now (its `events`, not empty), as
    (its text, None), read by find_chat_file (bytes decoded as UTF-8, so CRLF stays); else
    (None, the reason): it cannot be read under one of the chat's names, there is none yet, it
    is not spine's (a person adopted it, or it has no `author`: authors.owned_by_spine), or it
    is of an older state of the chat (another content fingerprint than `events`). Read by every
    sink that takes the home wiki's chat files: another wiki (WikiSink._copy) and a summary sink
    (HindsightSummarySink.render_chat), which raise ChatNotRendered with it, ChatNotDeliverable
    for a file not spine's (not_deliverable). The reason is a CodedText of chat_file.unreadable,
    .missing, .not_spines or .stale."""
    from spine.wiki.authors import owned_by_spine
    try:
        found = find_chat_file(home, document_id, min(event.ts for event in events))
        if found is None:
            return None, coded_text(Message("chat_file.missing", {}))
        if not owned_by_spine(found[1]):
            return None, coded_text(Message(NOT_SPINES, {"path": found[0]}))
        front = read_front_matter(found[1])
    except READ_ERRORS as exc:
        return None, coded_text(Message("chat_file.unreadable", {"why": exc}))
    if front["content_fingerprint"] != content_fingerprint([event.id for event in events]):
        return None, coded_text(Message("chat_file.stale", {}))
    return found[1], None


# home_chat_file's reason for a home wiki's chat file that is not spine's: never passed on.
NOT_SPINES = "chat_file.not_spines"


def not_deliverable(reason: CodedText | None) -> bool:
    """Whether home_chat_file's `reason` says the chat is never passed on from the home wiki
    (NOT_SPINES: its file there is a person's), as opposed to not yet."""
    return reason is not None and any(m.code == NOT_SPINES for m in reason.messages)


class ChatNotRendered(CodedError, RuntimeError):
    """Why a wiki or summary sink cannot render a chat yet: no enrichment (chat.no_enrichment,
    WikiSink), or no file of the chat as it is now in the home wiki (home_chat_file's reason;
    WikiSink._copy, HindsightSummarySink.render_chat). str() is "<document_id>: <reason>",
    `message` the reason's code, so the runner keeps it (messages_of) and the app gets it."""

    def __init__(self, document_id: str, reason: Message | CodedText) -> None:
        (self.message,) = (reason,) if isinstance(reason, Message) else reason.messages
        RuntimeError.__init__(self, f"{document_id}: {self.message.text}")


class ChatNotDeliverable(ChatNotRendered):
    """The home wiki's chat file of a chat is not spine's (NOT_SPINES: a person adopted it, or
    it has no `author`): another wiki and a summary sink never take it, as Spine passes on no
    person's text under its own name. The runner names the chat once (SyncSummary.skipped)
    instead of retrying it; it comes back only when the chat changes."""


def chat_file_body(text: str) -> str:
    """The body of a chat file `text`: everything after the line `---` that closes its front
    matter, CRLF made LF, trimmed at both ends, ending in exactly one `\\n`. What a summary sink
    sends (HindsightSummarySink): the front matter (chat id, fingerprint, labels) would be noise
    to the bank's extraction. Raises FrontMatterError without a front matter."""
    _front_matter(text)
    return _normal(body_of(text))


def body_of(text: str) -> str:
    """`text` without its front matter (closed as front_matter_end reads it), as written; the
    whole text without one."""
    lines = text.split("\n")
    end = front_matter_end(lines)
    return text if end is None else "\n".join(lines[end + 1:])


def fingerprint(body: str) -> str:
    """The SHA-256 (hex) of a file's `body` (body_of) with LF line ends, trimmed, ending in one
    `\\n`, so the front matter and CRLF do not count. A page keeps it per source
    (PageData.sources), so a changed summary or page (corrected by hand, or written anew for a
    grown chat) rebuilds the page, and other labels or an author line do not."""
    return hashlib.sha256(_normal(body).encode("utf-8")).hexdigest()


def _normal(body: str) -> str:
    return body.replace("\r\n", "\n").strip() + "\n"


class EmptyBody(CodedError, ValueError):
    """A body of whitespace only, which replace_body refuses: the coded wiki.edit.empty_body."""

    def __init__(self) -> None:
        super().__init__("wiki.edit.empty_body")


def replace_body(text: str, body: str) -> str:
    """`text` (a chat file) with its body, everything after the line `---` that closes its front
    matter, made `body`: CRLF made LF, trimmed at both ends, then given the line ends of the
    opening `---` line (CRLF or LF), after one blank line (as render_chat_file writes it), ending
    in exactly one line end. The front matter stays byte for byte. What `spine wiki edit` writes
    into the home wiki: a summary corrected by hand. Raises FrontMatterError without a front
    matter, EmptyBody (a ValueError, "empty body") on a body of whitespace only."""
    lines, end = _front_matter(text)
    body = body.replace("\r\n", "\n").strip()
    if not body:
        raise EmptyBody()
    eol = "\r\n" if lines[0].endswith("\r") else "\n"
    return "\n".join(lines[:end + 1]) + "\n" + eol + body.replace("\n", eol) + eol


def split_labels(labels: Sequence[str], replaced: Collection[str], new: str) -> list[str]:
    """`labels` with those in `replaced` gone and `new` in the place of the first of them, each
    label once (the first time it occurs). Without a label in `replaced` there is no place for
    `new`: the labels stay."""
    out: list[str] = []
    for label in labels:
        label = new if label in replaced else label
        if label not in out:
            out.append(label)
    return out


def keep_split_labels(new: Sequence[str], old: Sequence[str],
                      topic_of: Callable[[str], str]) -> list[str]:
    """The labels `new` (from the enrichment) with the splits of `old` (the chat file's labels)
    kept, decided per topic of `new`, the deepest first ("below" means `topic_of(o)` starts with
    the topic + "/"):
    - a topic the file has stays: no split moved it;
    - else it takes the nearest label of `old` below it (fewest segments, then by topic, then
      the first in `old`) that no other topic took and whose topic no new label has: its split
      label;
    - else, if a topic of `new` below it stayed or took a label, it follows the nearest of them:
      a split put it there (a split may reuse an existing subtopic, so the labels merged);
    - else it keeps its labels.
    Every new label of a topic that took or followed a label becomes that label, as written in
    `old`. The result keeps the order of `new`, each label once. So the splits that moved a chat
    (split_labels) survive its chat file being written anew from the enrichment."""
    new_topics = [topic_of(label) for label in new]
    old_topics = [topic_of(label) for label in old]
    in_file, given = set(old_topics), set(new_topics)
    moved: dict[str, str] = {}      # topic -> the label of `old` its new labels become
    anchors: dict[str, str] = {}    # topic -> its label, for a topic that stayed or took one
    taken: set[int] = set()
    # Deepest first: a subtopic takes its own split label before its parent looks below it.
    for topic in sorted(given, key=lambda t: (-t.count("/"), t)):
        if topic in in_file:
            anchors[topic] = new[new_topics.index(topic)]
            continue
        below = f"{topic}/"
        free = [i for i, t in enumerate(old_topics)
                if i not in taken and t not in given and t.startswith(below)]
        if free:
            # By topic before position: the order of `old` is this function's own output, so
            # a tie broken by it could flip on every relabel.
            best = min(free, key=lambda i: (old_topics[i].count("/"), old_topics[i], i))
            taken.add(best)
            moved[topic] = anchors[topic] = old[best]
            continue
        deeper = [t for t in anchors if t.startswith(below)]
        if deeper:
            moved[topic] = anchors[topic] = anchors[min(deeper, key=lambda t: t.count("/"))]
    return list(dict.fromkeys(moved.get(topic, label) for label, topic in zip(new, new_topics)))


def relabel_chats(root: Path, enrichment_of: Callable[[str], Enrichment | None],
                  topic_of: Callable[[str], str]) -> dict[str, int]:
    """Give every readable chat file of the wiki at `root` (scan_chats) the labels of its stored
    enrichment `enrichment_of(chat_id)`, the primary ones first, with the splits of the file kept
    (keep_split_labels; `topic_of` maps a label to its topic). A file whose enrichment is not
    current for it (is_current: missing, made from other content than the file's `content_fp`,
    or by another ENRICH_VERSION) is skipped; scan_chats reads no file a human adopted. Only the
    `topics` line is rewritten (rewrite_topics), only when the labels differ, and every other
    byte stays, CRLF included. Returns the counts `relabeled`, `unchanged` and `skipped`."""
    root = Path(root)
    counts = {"relabeled": 0, "unchanged": 0, "skipped": 0}
    chats, _ = scan_chats(root)
    for chat in chats:
        e = enrichment_of(chat.chat_id)
        if not is_current(e, chat.content_fp):
            counts["skipped"] += 1
            continue
        labels = keep_split_labels(chat_labels(e), chat.labels, topic_of)
        if labels == list(chat.labels):
            counts["unchanged"] += 1
            continue
        file = root / chat.path
        write_file(file, rewrite_topics(read_wiki_file(root, file), labels), repo=root)
        counts["relabeled"] += 1
    return counts


def read_front_matter(text: str) -> dict:
    """The front matter of a chat file, read by parse_front_matter and checked. Raises
    FrontMatterError, naming the line, key or label, on what parse_front_matter refuses, a
    missing `chat_id`, `chat_date`, `content_fingerprint` or `topics`, one of these (or `title`
    or `author`) that is no string, a `chat_date` whose first 10 characters are no ISO date (the
    topic model counts days between chat dates), `topics` that is no list of strings, or a label
    that does not normalise to a topic path."""
    front = parse_front_matter(text)
    for key in _REQUIRED:
        if key not in front:
            raise FrontMatterError(f"{key}: missing")
    for key in _STRINGS:
        if key in front and not isinstance(front[key], str):
            raise FrontMatterError(f"{key}: must be a string")
    try:
        date.fromisoformat(front["chat_date"][:10])
    except ValueError:
        raise FrontMatterError("chat_date: not an ISO date") from None
    topics = front["topics"]
    if not isinstance(topics, list) or not all(isinstance(label, str) for label in topics):
        raise FrontMatterError("topics: must be a list of strings")
    for label in topics:
        if not TOPIC_PATH.fullmatch(normalize_label(label)):
            raise FrontMatterError(
                f"topics: {label!r} is not a topic path tag/topic[/subtopic]")
    return front


def scan_chats(repo: Path) -> tuple[list[ChatRecord], list[tuple[str, str]]]:
    """Every chat file `chats/**/*.md` of `repo` (a `README.md` there is none), sorted by path:
    the records of the readable ones and `(path, reason)` for the others (FrontMatterError,
    OSError, UnicodeDecodeError); none of these stops the scan. A chat_id makes one record, from
    the first readable file in path order; every later file with it is unreadable as a
    duplicate. Paths are relative to `repo`, with `/`; a reason never names a machine path.
    Every label of a record normalises to a topic path (read_front_matter checks it); labels are
    kept as written, a missing title is "". `body_fp` is the fingerprint of its body. A file
    that is a symbolic link, lies in a linked folder or outside `repo` is never opened
    (read_wiki_file); it is unreadable under the path of the first link (first_link), once per
    link, so a linked `chats` never shows the names in its target. A linked folder below
    `chats` is not entered at all (`**` follows no link). A file is read as every chat file is
    (read_wiki_file: bytes decoded as UTF-8, so CRLF stays). A file whose front matter can be
    read as a person's page's (parse_page_front_matter) and whose `author` is no chat file's
    (authors.kind_of: a person adopted it, or it has none) is a human page, whatever is left of
    its head: neither a record nor unreadable. A record's `author` is the file's, trimmed."""
    # Imported here: authors imports this module.
    from spine.wiki.authors import kind_of
    repo = Path(repo)
    records: list[ChatRecord] = []
    unreadable: list[tuple[str, str]] = []
    first: dict[str, str] = {}  # chat_id -> the path of its record
    linked: set[str] = set()     # the links reported (refuse_linked)
    for file in sorted(repo.glob("chats/**/*.md")):
        if file.name == "README.md":
            continue
        path = file.relative_to(repo).as_posix()
        try:
            text = read_wiki_file(repo, file)
            if kind_of(parse_page_front_matter(text).get("author")) != "chat":
                continue
            front = read_front_matter(text)
        except LinkedFileError as exc:
            # Named by the link, once: a linked folder must not list its target's file names.
            link = first_link(repo, file) or path
            if link not in linked:
                linked.add(link)
                unreadable.append((link, str(exc)))
            continue
        except OSError as exc:
            # strerror alone: the path is already in the tuple, and no machine path goes into
            # review.md.
            unreadable.append((path, os_reason(exc)))
            continue
        except (FrontMatterError, UnicodeDecodeError) as exc:
            unreadable.append((path, str(exc)))
            continue
        chat_id = front["chat_id"]
        if chat_id in first:
            unreadable.append((path, f"duplicate chat_id of {first[chat_id]}"))
            continue
        first[chat_id] = path
        records.append(ChatRecord(chat_id=chat_id, path=path,
                                  title=front.get("title", ""), chat_date=front["chat_date"],
                                  labels=tuple(front["topics"]),
                                  content_fp=front["content_fingerprint"],
                                  body_fp=fingerprint(body_of(text)),
                                  author=front["author"].strip()))
    return records, unreadable


def chat_labels(e: Enrichment) -> list[str]:
    """The raw topic labels of `e`, the primary ones first: the `topics` of its chat file, as
    render_chat_file writes them."""
    topics = e.result["topics"]
    return ([t["raw"] for t in topics if t["role"] == "primary"]
            + [t["raw"] for t in topics if t["role"] != "primary"])


def one_line(s: str) -> str:
    """`s` with every whitespace run, newlines included, made one space."""
    return " ".join(s.split())


def struck(text: str) -> str:
    """`text` on one line (one_line), struck through; NONE when that is empty (`~~~~` would open
    a code fence)."""
    text = one_line(text)
    return f"~~{text}~~" if text else NONE


def front_matter_end(lines: list[str]) -> int | None:
    """The index of the line `---` that closes the front matter of a file split into `lines` (at
    `\\n`, so `\\r` stays on them): the first line `---` after the first one, if the first one is
    `---` (blanks at their end ignored); else None."""
    if lines[0].rstrip() != "---":
        return None
    return next((i for i, line in enumerate(lines) if i and line.rstrip() == "---"), None)


def _set_key(text: str, key: str, value) -> str:
    """`text` with each front matter line of `key` made `key: <value as JSON>` (its line end
    kept). Every other byte stays. Raises FrontMatterError without a front matter."""
    line = front_matter_line(key, value)
    lines, end = _front_matter(text)
    for i in range(1, end):
        # A comment's key starts with `#`, so it is never `key`.
        name, sep, _ = lines[i].partition(":")
        if sep and name.strip() == key:
            lines[i] = line + ("\r" if lines[i].endswith("\r") else "")
    return "\n".join(lines)


def _front_matter(text: str) -> tuple[list[str], int]:
    """The lines of `text` (split at `\\n`, so `\\r` stays on them) and the index of the line `---`
    that closes its front matter. Raises FrontMatterError without a front matter."""
    lines = text.split("\n")
    end = front_matter_end(lines)
    if end is None:
        raise FrontMatterError("no front matter (a line --- at the top, closed by another ---)")
    return lines, end


def _value(written: str):
    try:
        return json.loads(written)
    except ValueError:
        pass
    if written.startswith("[") and written.endswith("]"):
        inner = written[1:-1].strip()
        return [item.strip() for item in inner.split(",")] if inner else []
    return written


def _lines(items: list, line: Callable[[Any], str]) -> str:
    """One line per item, `—` without items. Every whitespace run in a field, newlines included,
    becomes one space first, so an item stays one bullet."""
    return "\n".join(line(_one_line_fields(item)) for item in items) or NONE


def _one_line_fields(item):
    """`item` with one_line applied to it, if it is a string, or to each of its values, if it is
    a dict (recursively); anything else as it is."""
    if isinstance(item, dict):
        return {key: _one_line_fields(value) for key, value in item.items()}
    return one_line(item) if isinstance(item, str) else item


def _bullet(topic: str, rest: str) -> str:
    """A list line; a record of a chat without topics (topic "") has no topic prefix."""
    return f"- `{topic}` {rest}" if topic else f"- {rest}"


def _decision(d: dict) -> str:
    supersedes = f" (~~{d['supersedes']}~~)" if d["supersedes"] else ""
    return _bullet(d["topic"], f"{d['text']}{supersedes}")


def _state_change(s: dict) -> str:
    return _bullet(s["topic"], f"{struck(s['before'])} → {s['after']}")


def _rejected(r: dict) -> str:
    return _bullet(r["topic"], f"{struck(r['option'])}: {r['reason']}")
