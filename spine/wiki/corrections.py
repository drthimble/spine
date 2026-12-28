"""Corrections (`_corrections/<name>.md`): short notes that settle a contradiction on a topic page,
written by hand or taken over from Colliculus (take_answers). The page step reads each as a chat of
its `topics` (a ChatRecord) and the LLM gets it as one, without a word that it is anything else; its
date decides, not a rank. One with `dismissed: true` sets a contradiction aside without saying what
holds: it never reaches the LLM, the page step takes the entry out of the page data (set_aside).
A correction is no chat of the wiki: it promotes no topic, stands in no list and goes into no bank.
The folder starts with `_`, so neither Spine nor Thalamus takes a file in it for a person's page."""
from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import count
from pathlib import Path

from spine.enrich.schema import is_topic_id
from spine.errtext import os_reason
from spine.wiki import git
from spine.wiki.authors import chat_author
from spine.wiki.chatfile import READ_ERRORS, body_of, fingerprint, front_matter_line, one_line
from spine.wiki.frontmatter import parse_page_front_matter
from spine.wiki.language import LanguagePack
from spine.wiki.pagefile import CITE, CONTROL, SOURCE_REF, Conflict, ref_of
from spine.wiki.repo import LinkedFileError, first_link, read_wiki_file, write_file
from spine.wiki.topics import ChatRecord, normalize_label

FOLDER = "_corrections"
# The `chat_id` of a file Spine wrote: this and the id of the answer in Colliculus.
_ID_PREFIX = "colliculus:"
_ANSWER_ID = re.compile(r"q-([a-z0-9]+)")
_ANSWER_FILE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-colliculus-([a-z0-9]+)(?:-[0-9]+)?\.md")
# The date a file name may start with, for a file without `chat_date`.
_NAME_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
# A date without a time stands after that day's chats.
_END_OF_DAY = "T23:59:59"
# The moment of a file whose date cannot be read: no answer is newer.
_NEVER_OLDER = datetime.max.replace(tzinfo=UTC)
# The front matter key with an answer's own date, where that lay ahead when it was taken over.
_ANSWERED = "answered"
# Among the subjects spared for a dismissal: one of them has left the page (set_aside).
_GONE = ""
# How alike a contradiction and a dismissal are (Dismissal.likeness).
Likeness = tuple[bool, int, bool, int]


@dataclass(frozen=True)
class Dismissal:
    """A correction that only sets a contradiction aside: its path, its topic labels as written,
    the sources of the entry it names (`conflict`; may be none), its `title`, the entry's subject,
    and its date as a chat's (`chat_date`). `exact`: only an entry of the same subject counts, on
    a page that is not its own (the page step sets it)."""
    path: str
    labels: tuple[str, ...]
    refs: frozenset[str]
    title: str
    chat_date: str
    exact: bool = False

    @property
    def matter(self) -> str:
        """What it is about, to compare: its title and the sources it names."""
        return " ".join([subject_key(self.title), *(f"[{ref}]" for ref in sorted(self.refs))])

    def likeness(self, conflict: Conflict, day_of: Mapping[str, str]) -> Likeness | None:
        """How surely `conflict` is the matter it sets aside, to compare (the same subject, the
        words in common, the same sources, the sources in common); None when it is not. It is
        when its title is the subject (case and blanks ignored) and one of its sources is there
        (a page that was moved is another source), or when it names the same sources or at least
        two of them and more than half of the title's words that say something (_words) stand in
        the subject and the claims. Naming no sources, or `exact`, only the same subject counts.
        Never when the conflict has a source it does not name whose day (`day_of`: ref ->
        YYYY-MM-DD) is after its own: the matter is open again. Colliculus has the same rule (its
        contradictions.py); tests/fixtures/same-contradiction.json holds both to it."""
        refs = {ref for claim in conflict.claims for ref in claim.sources}
        same, common = subject_key(self.title) == subject_key(conflict.subject), refs & self.refs
        if self.refs and refs != self.refs and len(common) < (1 if same else 2):
            return None
        if any(day_of.get(ref, "") > self.chat_date[:10] for ref in refs - self.refs):
            return None
        said = _words(" ".join([conflict.subject, *(claim.text for claim in conflict.claims)]))
        words = {word for word in _words(self.title)
                 if len(word) >= 4 or any(char.isdigit() for char in word)}
        hits = sum(any(_alike(word, other) for other in said) for word in words)
        if not same and (self.exact or not self.refs or 2 * hits <= len(words)):
            return None
        return same, hits, refs == self.refs, len(common)


@dataclass(frozen=True)
class Corrections:
    """What scan_corrections found, each by path: `records`, the corrections the LLM gets, as
    chats; `dismissed`, those code settles; `problems` (path, reason), the files that cannot be
    used, those for a day to come, and the usable ones without an `author`; `unusable`, the paths
    of the first of these."""
    records: tuple[ChatRecord, ...] = ()
    dismissed: tuple[Dismissal, ...] = ()
    problems: tuple[tuple[str, str], ...] = ()
    unusable: tuple[str, ...] = ()


@dataclass(frozen=True)
class Answer:
    """What the user said about a contradiction in Colliculus: its `id` there, the topic page and
    the subject of the entry, the entry's sources (refs), when, what holds (`text`; None when the
    user only wants it gone), and the folder of the wiki Colliculus read the entry from (`repo`)."""
    id: str
    topic: str
    subject: str
    sources: tuple[str, ...]
    date: str
    text: str | None
    repo: str


def scan_corrections(repo: Path, today: str | None = None) -> Corrections:
    """Read the corrections of the wiki at `repo`: every `_corrections/*.md` but a `README.md`,
    by path. The front matter is read as people write it (parse_page_front_matter). Needed are a
    file name a ref can hold (pagefile.CORRECTION_REF), `topics` (a list of topic ids), a date
    (`chat_date`, else the one the file name starts with; without a time the end of that day) and
    a text; one that sets aside needs a `title` instead of the text. One dated after `today`
    (YYYY-MM-DD) waits for its day: every chat until then would be older and rebuild the page. A `chat_date`
    with a time zone is put in UTC, as the chats' are, so that they sort together. The title is
    the file name without one, the `chat_id` the path. A symbolic link is never opened; it is
    named once, by the link. A reason never names a machine path."""
    repo = Path(repo)
    records: list[ChatRecord] = []
    dismissed: list[Dismissal] = []
    problems: list[tuple[str, str]] = []
    unusable: list[str] = []
    for path, file in _files(repo):
        try:
            text = read_wiki_file(repo, file)
            found = _read(path, text)
        except LinkedFileError as exc:
            link = (first_link(repo, file) or path, str(exc))
            if link not in problems:
                problems.append(link)
            unusable.append(path)
            continue
        except (*READ_ERRORS, _Unusable) as exc:
            problems.append((path, os_reason(exc) if isinstance(exc, OSError) else str(exc)))
            unusable.append(path)
            continue
        correction, author = found
        if today is not None and correction.chat_date[:10] > today:
            problems.append((path, f"dated {correction.chat_date[:10]}; not used before that day"))
            continue
        if not author:
            problems.append((path, "no author; it counts all the same"))
        if isinstance(correction, Dismissal):
            dismissed.append(correction)
        else:
            records.append(correction)
    return Corrections(tuple(records), tuple(dismissed), tuple(problems),
                       tuple(unusable))


def set_aside(conflicts: Sequence[Conflict], dismissals: Sequence[Dismissal],
              day_of: Mapping[str, str], spared: Mapping[str, Collection[str]] | None
              ) -> tuple[tuple[Conflict, ...], dict[str, set[str]]]:
    """`conflicts` without those `dismissals` set aside, and what is to be spared from now on. The
    dismissals of one matter (Dismissal.matter) take off at most one entry together, the likeliest
    (Dismissal.likeness); of two equally likely ones none, since asking again is better than
    losing one silently. The entries that were like it too but stayed are spared: matter -> their
    subjects (subject_key), beside those of `spared`; without that the next run would take the
    next one. So they are for a dismissal of the same title that the entry gone fitted as well.
    A matter takes only an entry of exactly its title where the entry is spared, for good
    once a subject spared for it is not in `conflicts` (_GONE: the LLM may have reworded it), and
    always when `spared` is None (what was spared is not known)."""
    left = list(conflicts)
    kept = {matter: set(subjects) for matter, subjects in (spared or {}).items()}
    by_matter: dict[str, list[Dismissal]] = {}
    for found in dismissals:
        by_matter.setdefault(found.matter, []).append(found)
    named = {subject_key(conflict.subject) for conflict in conflicts}
    for matter in by_matter:
        if kept.get(matter, set()) - named:
            kept[matter].add(_GONE)

    def fits_of(matter: str) -> list[tuple[Likeness, Conflict]]:
        """The entries of `left` that `matter` may take, each with how like it is."""
        stay = kept.get(matter, set())
        fits = []
        for conflict in left:
            like = max((like for found in by_matter[matter]
                        if (like := found.likeness(conflict, day_of)) is not None), default=None)
            if like is not None and (like[0] or (
                    spared is not None and _GONE not in stay
                    and subject_key(conflict.subject) not in stay)):
                fits.append((like, conflict))
        return fits

    title_of = {matter: subject_key(found[0].title) for matter, found in by_matter.items()}
    # An entry goes to the dismissal of its name first.
    for matter in sorted(by_matter, key=lambda matter: title_of[matter] not in named):
        fits = fits_of(matter)
        best = max((like for like, _ in fits), default=None)
        if best is None or sum(like == best for like, _ in fits) > 1:
            continue
        gone = next(conflict for like, conflict in fits if like == best)
        same = [other for other in by_matter if title_of[other] == title_of[matter]
                and any(conflict is gone for _, conflict in fits_of(other))]
        left = [conflict for conflict in left if conflict is not gone]
        for other in same:
            stay = {subject_key(conflict.subject) for _, conflict in fits_of(other)}
            if stay:
                kept.setdefault(other, set()).update(stay)
    return tuple(left), kept


def subject_key(text: str) -> str:
    """A subject as two are compared: on one line, case ignored."""
    return one_line(unicodedata.normalize("NFC", text)).casefold()


def take_answers(repo: Path, answers: Iterable[Answer], *, author: str, pack: LanguagePack,
                 now: datetime | None = None, skipped: list[str] | None = None) -> int:
    """Write a correction for each of `answers` that is new, with the headings of `pack`; the
    number written. Its author is that of the chat files of `author` (chat_author): what an agent
    reports of a talk is no page a person checked. New is an answer without a file for its id, or
    one later than the latest of them (_latest): the user changed their mind. It becomes one more
    file; the earlier ones, which a person may have edited, stay as they are. Its name is
    `_corrections/<day>-colliculus-<id without "q-">.md`, with `-2`, `-3` … while that is taken.
    An answer dated after `now` (a clock that is ahead) gets `now`, its own date under `answered`.
    Nothing an answer holds reaches a path, a heading or another key of the front matter: subject
    and text are put on one line, a source that is no ref is dropped, and one with an id that is
    not `q-` and a-z, 0-9, a topic that is no topic id, a date that is none or an empty subject or
    text is left out and named in `skipped`. An OSError from writing propagates."""
    repo = Path(repo)
    now = datetime.now(UTC) if now is None else now
    valid: list[tuple[datetime, str, Answer]] = []
    for answer in answers:
        try:
            valid.append((*_checked(answer), answer))
        except _Unusable as exc:
            if skipped is not None:
                skipped.append(f"{_line(answer.id)[:40]}: {exc}")
    latest = _latest(repo)
    written = 0
    for moment, answer_id, answer in sorted(valid, key=lambda entry: entry[0]):
        if answer_id in latest and moment <= latest[answer_id]:
            continue
        latest[answer_id] = moment
        local = datetime.fromisoformat(answer.date.strip())
        ahead = moment > now
        if ahead:
            local = now.astimezone(local.tzinfo or UTC)
        day = local.date().isoformat()
        subject = _line(answer.subject)
        front = {"author": chat_author(author), "title": subject,
                 "chat_date": local.isoformat(timespec="seconds") if ahead else answer.date,
                 "topics": [answer.topic], "chat_id": f"{_ID_PREFIX}{answer.id}",
                 "conflict": [ref for ref in answer.sources if re.fullmatch(SOURCE_REF, ref)]}
        if ahead:
            front[_ANSWERED] = answer.date
        if answer.text is None:
            front["dismissed"] = True
        head = "".join(front_matter_line(key, value) + "\n" for key, value in front.items())
        heading = pack.dismissed if answer.text is None else pack.decisions
        body = (f"# {subject}\n\n{one_line(pack.correction)} · {day}\n\n## {one_line(heading)}\n\n"
                f"- {subject if answer.text is None else _line(answer.text)}\n")
        write_file(_free(repo / FOLDER, f"{day}-colliculus-{answer_id}"),
                   f"---\n{head}---\n\n{body}", repo=repo)
        written += 1
    return written


def own_files(repo: Path) -> list[str]:
    """The corrections Spine wrote (take_answers: their `chat_id` says so), by path: a run commits
    them, also those of an earlier run that ended before its commit. The others are a person's to
    commit."""
    return [path for path, front in _heads(Path(repo)) if front is not None and _is_spines(front)]


def deleted_files(repo: Path) -> list[str]:
    """The corrections Spine wrote that git tracks in the working copy `repo` but a person deleted
    there: a run commits that too. A person's own, or one staged as deleted, is theirs to
    commit."""
    gone = []
    for path in _listed(repo, "--deleted"):
        done = git.run(repo, "show", f":{path}")
        try:
            front = parse_page_front_matter(done.stdout) if done.returncode == 0 else {}
        except READ_ERRORS:
            continue
        if _is_spines(front):
            gone.append(path)
    return gone


def untracked_files(repo: Path) -> list[str]:
    """The files in `_corrections/` of the working copy `repo` git does not track."""
    return _listed(repo, "--others")


def _listed(repo: Path, which: str) -> list[str]:
    out = git.output(repo, "ls-files", "-z", which, "--", FOLDER)
    return sorted(name for name in out.split("\0") if name)


class _Unusable(Exception):
    """Why a correction cannot be used; the message is the reason."""


def _files(repo: Path) -> Iterator[tuple[str, Path]]:
    """Every `_corrections/*.md` of `repo` but a `README.md`, as (path relative to the repo, file),
    by path."""
    for file in sorted((repo / FOLDER).glob("*.md")):
        if file.name != "README.md":
            yield f"{FOLDER}/{file.name}", file


def _heads(repo: Path) -> Iterator[tuple[str, dict | None]]:
    """(path, front matter) of every correction; None for one that cannot be read."""
    for path, file in _files(repo):
        try:
            yield path, parse_page_front_matter(read_wiki_file(repo, file))
        except READ_ERRORS:
            yield path, None


def _is_spines(front: Mapping[str, object]) -> bool:
    return _string(front.get("chat_id")).startswith(_ID_PREFIX)


def _latest(repo: Path) -> dict[str, datetime]:
    """The moment of the latest file of every answer, by its id without `q-`: the id of the
    `chat_id`, whatever the file is called now, else the one in the file name; the date of the
    head (`chat_date`, or `answered` if later), else the day in the file name. A file whose date
    cannot be read lets no answer pass."""
    latest: dict[str, datetime] = {}
    for path, front in _heads(repo):
        name = path.rpartition("/")[2]
        match = _ANSWER_FILE.fullmatch(name)
        if front is not None and _is_spines(front):
            answer_id = _string(front["chat_id"]).removeprefix(_ID_PREFIX).removeprefix("q-")
        elif match is not None:
            answer_id = match.group(1)
        else:
            continue
        moment = _NEVER_OLDER
        if front is not None:
            day = _NAME_DATE.match(name)
            dates = [front[key] for key in ("chat_date", _ANSWERED) if front.get(key)]
            try:
                moment = max(map(_moment, dates or ([day.group()] if day else [])),
                             default=_NEVER_OLDER)
            except ValueError:
                pass
        latest[answer_id] = max(moment, latest.get(answer_id, moment))
    return latest


def _checked(answer: Answer) -> tuple[datetime, str]:
    """The moment of `answer` and its id without `q-`. Raises _Unusable (take_answers)."""
    match = _ANSWER_ID.fullmatch(answer.id)
    if match is None:
        raise _Unusable("not an id")
    if not is_topic_id(answer.topic):
        raise _Unusable("its topic is no topic")
    if not _line(answer.subject) or (answer.text is not None and not _line(answer.text)):
        raise _Unusable("an empty subject or text")
    try:
        return _moment(answer.date), match.group(1)
    except ValueError:
        raise _Unusable("its date is no ISO date") from None


def _free(folder: Path, name: str) -> Path:
    """The first of `<name>.md`, `<name>-2.md`, … in `folder` that is not there."""
    tries = (folder / f"{name}{'' if n == 1 else f'-{n}'}.md" for n in count(1))
    return next(file for file in tries if not os.path.lexists(file))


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
            isinstance(label, str) and is_topic_id(normalize_label(label))
            for label in labels):
        raise _Unusable("topics must be a list of topics, as in topics: [\"home/workshop\"]")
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
        if not title:
            raise _Unusable("no title: it must be the subject of the contradiction")
        return Dismissal(path, tuple(labels), frozenset(refs), title, chat_date), author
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


def _moment(written: object) -> datetime:
    """The date `written` as _when reads it, to compare; without a time zone it counts as UTC."""
    when = datetime.fromisoformat(_when(written))
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _words(text: str) -> set[str]:
    """The words of `text`, case ignored, without source markers."""
    return set(re.findall(r"[^\W_]+", subject_key(CITE.sub(" ", text))))


def _alike(a: str, b: str) -> bool:
    """Whether two words are one, or forms of one: the first five letters are the same."""
    return a == b or (len(a) >= 5 and a[:5] == b[:5])


def _line(text: str) -> str:
    """`text` on one line, without control characters and lone surrogates (no UTF-8 file can hold
    one)."""
    return one_line(CONTROL.sub(" ", text.encode("utf-8", "replace").decode("utf-8")))
