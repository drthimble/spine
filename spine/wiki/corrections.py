"""Corrections (`_corrections/<name>.md`): short notes that settle a contradiction on a topic page,
written by hand or taken over from Colliculus (take_answers). The page step reads each as a chat of
its `topics` (a ChatRecord) and the LLM gets it as one, without a word that it is anything else; its
date decides, not a rank. One with `dismissed: true` sets a contradiction aside without saying what
holds: it never reaches the LLM, the page step takes the entry out of the page data (set_aside).
A correction is no chat of the wiki: it promotes no topic, stands in no list and goes into no bank.
The folder starts with `_`, so neither Spine nor Thalamus takes a file in it for a person's page."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from spine.enrich.schema import TOPIC_PATH
from spine.errtext import os_reason
from spine.wiki.chatfile import READ_ERRORS, body_of, fingerprint, front_matter_line, one_line
from spine.wiki.frontmatter import parse_page_front_matter
from spine.wiki.language import LanguagePack
from spine.wiki.pagefile import CONTROL, SOURCE_REF, Conflict, ref_of
from spine.wiki.repo import LinkedFileError, first_link, read_wiki_file, write_file
from spine.wiki.topics import ChatRecord, normalize_label

FOLDER = "_corrections"
# The `chat_id` of a file Spine wrote: this and the id of the answer in Colliculus.
_ID_PREFIX = "colliculus:"
_ANSWER_ID = re.compile(r"q-([a-z0-9]+)")
_ANSWER_FILE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-colliculus-([a-z0-9]+)\.md")
# The date a file name may start with, for a file without `chat_date`.
_NAME_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
# A date without a time stands after that day's chats.
_END_OF_DAY = "T23:59:59"


@dataclass(frozen=True)
class Dismissal:
    """A correction that only sets a contradiction aside: its path, its topic labels as written,
    the sources of the entry it names (`conflict`; none: `title` is the entry's subject) and its
    date as a chat's (`chat_date`)."""
    path: str
    labels: tuple[str, ...]
    refs: frozenset[str]
    title: str
    chat_date: str

    def covers(self, conflict: Conflict, day_of: Mapping[str, str]) -> bool:
        """Whether it sets `conflict` aside: it names the same sources or at least two of them,
        or, naming none, its title is the subject (case and blanks ignored). Not when the
        conflict has a source it does not name whose day (`day_of`: ref -> YYYY-MM-DD) is after
        its own: then the matter is open again."""
        refs = {ref for claim in conflict.claims for ref in claim.sources}
        if self.refs:
            if refs != self.refs and len(refs & self.refs) < 2:
                return False
        elif _subject(self.title) != _subject(conflict.subject):
            return False
        return all(day_of.get(ref, "") <= self.chat_date[:10] for ref in refs - self.refs)


@dataclass(frozen=True)
class Corrections:
    """What scan_corrections found, each by path: `records`, the corrections the LLM gets, as
    chats; `dismissed`, those code settles; `problems` (path, reason), the files that cannot be
    used, and the usable ones without an `author`."""
    records: tuple[ChatRecord, ...] = ()
    dismissed: tuple[Dismissal, ...] = ()
    problems: tuple[tuple[str, str], ...] = ()

    @property
    def unusable(self) -> tuple[str, ...]:
        """The paths of the files that are there but cannot be used."""
        used = {found.path for found in (*self.records, *self.dismissed)}
        return tuple(path for path, _ in self.problems if path not in used)


@dataclass(frozen=True)
class Answer:
    """What the user said about a contradiction in Colliculus: its `id` there, the topic page and
    the subject of the entry, the entry's sources (refs), when, and what holds (`text`); None
    when the user only wants it gone."""
    id: str
    topic: str
    subject: str
    sources: tuple[str, ...]
    date: str
    text: str | None


def scan_corrections(repo: Path) -> Corrections:
    """Read the corrections of the wiki at `repo`: every `_corrections/*.md` but a `README.md`,
    by path. The front matter is read as people write it (parse_page_front_matter). Needed are a
    file name a ref can hold (pagefile.CORRECTION_NAME), `topics` (a list of topic paths), a date
    (`chat_date`, else the one the file name starts with; without a time the end of that day) and
    a text; one that sets aside needs `conflict` or `title` instead of the text. A `chat_date`
    with a time zone is put in UTC, as the chats' are, so that they sort together. The title is
    the file name without one, the `chat_id` the path. A symbolic link is never opened; it is
    named once, by the link. A reason never names a machine path."""
    repo = Path(repo)
    records: list[ChatRecord] = []
    dismissed: list[Dismissal] = []
    problems: list[tuple[str, str]] = []
    for path, file in _files(repo):
        try:
            text = read_wiki_file(repo, file)
            found = _read(path, text)
        except LinkedFileError as exc:
            link = (first_link(repo, file) or path, str(exc))
            if link not in problems:
                problems.append(link)
            continue
        except (*READ_ERRORS, _Unusable) as exc:
            problems.append((path, os_reason(exc) if isinstance(exc, OSError) else str(exc)))
            continue
        correction, author = found
        if not author:
            problems.append((path, "no author; it counts all the same"))
        if isinstance(correction, Dismissal):
            dismissed.append(correction)
        else:
            records.append(correction)
    return Corrections(tuple(records), tuple(dismissed), tuple(problems))


def set_aside(conflicts: Sequence[Conflict], dismissals: Sequence[Dismissal],
              day_of: Mapping[str, str]) -> tuple[Conflict, ...]:
    """`conflicts` without those one of `dismissals` covers (Dismissal.covers)."""
    return tuple(conflict for conflict in conflicts
                 if not any(found.covers(conflict, day_of) for found in dismissals))


def take_answers(repo: Path, answers: Iterable[Answer], *, author: str,
                 pack: LanguagePack) -> int:
    """Write a correction by `author` for each of `answers` that has no file yet, with the
    headings of `pack`; the number written. The file of an answer is
    `_corrections/<day>-colliculus-<id without "q-">.md`; one for its id under any date, or with
    its `chat_id` under any name, is never written again: it is the person's to edit. Nothing an
    answer holds reaches a path, a heading or another key of the front matter: an id that is not
    `q-` and a-z, 0-9, a topic that is no topic path, a date that is none and an empty subject or
    text leave the answer out; subject and text are put on one line, a source that is no ref is
    dropped. An OSError from writing propagates."""
    repo = Path(repo)
    taken = {match.group(1) for _, file in _files(repo)
             if (match := _ANSWER_FILE.fullmatch(file.name))}
    taken |= {answer_id for _, answer_id in _spines(repo)}
    written = 0
    for answer in answers:
        match = _ANSWER_ID.fullmatch(answer.id)
        if match is None or match.group(1) in taken or not TOPIC_PATH.fullmatch(answer.topic):
            continue
        subject = _line(answer.subject)
        text = None if answer.text is None else _line(answer.text)
        try:
            _when(answer.date)
            day = datetime.fromisoformat(answer.date).date().isoformat()
        except ValueError:
            continue
        if not subject or text == "":
            continue
        front = {"author": author, "title": subject, "chat_date": answer.date,
                 "topics": [answer.topic], "chat_id": f"{_ID_PREFIX}{answer.id}",
                 "conflict": [ref for ref in answer.sources if re.fullmatch(SOURCE_REF, ref)]}
        if text is None:
            front["dismissed"] = True
        head = "".join(front_matter_line(key, value) + "\n" for key, value in front.items())
        heading = pack.dismissed if text is None else pack.decisions
        body = (f"# {subject}\n\n{one_line(pack.correction)} · {day}\n\n"
                f"## {one_line(heading)}\n\n- {subject if text is None else text}\n")
        write_file(repo / FOLDER / f"{day}-colliculus-{match.group(1)}.md",
                   f"---\n{head}---\n\n{body}", repo=repo)
        taken.add(match.group(1))
        written += 1
    return written


def own_files(repo: Path) -> list[str]:
    """The corrections Spine wrote (take_answers: their `chat_id` says so), by path: a run commits
    them, also those of an earlier run that ended before its commit. The others are a person's to
    commit."""
    return [path for path, _ in _spines(Path(repo))]


class _Unusable(Exception):
    """Why a correction cannot be used; the message is the reason."""


def _files(repo: Path) -> Iterator[tuple[str, Path]]:
    """Every `_corrections/*.md` of `repo` but a `README.md`, as (path relative to the repo, file),
    by path."""
    for file in sorted((repo / FOLDER).glob("*.md")):
        if file.name != "README.md":
            yield f"{FOLDER}/{file.name}", file


def _spines(repo: Path) -> Iterator[tuple[str, str]]:
    """(path, the answer's id without `q-`) of every correction Spine wrote."""
    for path, file in _files(repo):
        try:
            chat_id = parse_page_front_matter(read_wiki_file(repo, file)).get("chat_id")
        except READ_ERRORS:
            continue
        if isinstance(chat_id, str) and chat_id.startswith(_ID_PREFIX):
            yield path, chat_id.removeprefix(_ID_PREFIX).removeprefix("q-")


def _read(path: str, text: str) -> tuple[ChatRecord | Dismissal, str]:
    """The correction in the file `text` at `path`, and its author ("" without one). Raises
    _Unusable, and FrontMatterError without a front matter it can read."""
    try:
        ref_of(path)
    except ValueError:
        raise _Unusable("the file name may only have letters (a-z), digits, `-`, `_` and `.`, "
                        "a letter or digit first") from None
    front = parse_page_front_matter(text)
    stem = path.rpartition("/")[2].removesuffix(".md")
    labels = front.get("topics")
    if not isinstance(labels, list) or not labels or not all(
            isinstance(label, str) and TOPIC_PATH.fullmatch(normalize_label(label))
            for label in labels):
        raise _Unusable("topics must be a list of topic paths, as in topics: [\"home/workshop\"]")
    written = front.get("chat_date")
    if written in (None, ""):
        match = _NAME_DATE.match(stem)
        if match is None:
            raise _Unusable("no date: neither chat_date nor one at the start of the file name")
        written = match.group()
    try:
        chat_date = _when(written)
    except ValueError:
        raise _Unusable(f"chat_date: {written!r} is not an ISO date") from None
    author, title, chat_id = (_string(front.get(key)) for key in ("author", "title", "chat_id"))
    body = body_of(text)
    if _dismissed(front.get("dismissed")):
        refs = front.get("conflict") or []
        if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
            raise _Unusable("conflict must be a list of sources")
        if not refs and not title:
            raise _Unusable("it sets nothing aside: neither conflict nor title")
        return Dismissal(path, tuple(labels), frozenset(refs), title or stem, chat_date), author
    if not body.strip():
        raise _Unusable("no text")
    return ChatRecord(chat_id=chat_id or path, path=path, title=title or stem,
                      chat_date=chat_date, labels=tuple(labels), body_fp=fingerprint(body),
                      author=author), author


def _dismissed(value: object) -> bool:
    """`dismissed` as people type it: true, True or yes; anything but a yes or no is refused, so
    that a note meant to set aside never goes to the LLM."""
    said = str(value).strip().casefold()
    if said in ("true", "yes"):
        return True
    if value is None or said in ("", "false", "no"):
        return False
    raise _Unusable(f"dismissed: {value!r} is neither true nor false")


def _when(written: object) -> str:
    """The date `written` as a chat's `chat_date`: a time with a zone in UTC, a date without a
    time at the end of its day. Raises ValueError on what is no ISO date."""
    if not isinstance(written, str):
        raise ValueError("not a date")
    written = written.strip()
    try:
        return date.fromisoformat(written).isoformat() + _END_OF_DAY
    except ValueError:
        when = datetime.fromisoformat(written)
    try:
        return (when if when.tzinfo is None else when.astimezone(UTC)).isoformat()
    except OverflowError:
        raise ValueError("out of range") from None


def _string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _subject(text: str) -> str:
    return one_line(text).casefold()


def _line(text: str) -> str:
    """`text` on one line, without control characters and lone surrogates (no UTF-8 file can hold
    one)."""
    return one_line(CONTROL.sub(" ", text.encode("utf-8", "replace").decode("utf-8")))
