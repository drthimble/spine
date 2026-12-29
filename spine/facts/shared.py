"""The facts file of an author: `_facts/<author>.json` in a wiki holds the facts the author
(spine.toml's `author`) currently shares with it, one entry per key and scope (the newest chat
wins). An instance writes only its author's file. An author with several instances (rare) has
the one file all the same: each instance decides on the chats it knows and leaves the entries
of the others as they are (own_facts), and a merge conflict between them merges both sides
(merge_facts_files). The maintainer's instance reads all files into its basket. The file knows
only sharing and age: the basket's other rules (tombstones) hold at the maintainer's."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from spine.facts.store import Fact, fact_key
from spine.wiki.authors import name_problem
from spine.wiki.repo import read_wiki_file, refuse_linked

FACTS_DIR = "_facts"
_SUFFIX = ".json"
MAX_NAME_BYTES = 200                 # a facts file's name (`<name>.json`) in UTF-8, at most
MAX_FILE_BYTES = 5 * 1024 * 1024     # a facts file larger than this is not read
MAX_FACTS = 10_000                   # a facts file with more entries is refused

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NOT_ON_WINDOWS = re.compile(r'[<>"|?*]')     # and the colon, which no author's name has
_SURROGATE = re.compile(r"[\ud800-\udfff]")

# The fields of an entry of a facts file; `chat_id` is the fact's document_id. The user is the
# file's `author`, one for all its entries.
_STRINGS = ("topic", "key", "value", "scope", "kind", "status", "origin", "chat_id", "chat_date",
            "title")
_FIELDS = frozenset((*_STRINGS, "tags", "chat_path"))


class FactsFileError(ValueError):
    """A facts file that cannot be read: not JSON, or not the format render_facts_file writes."""


def file_problem(name: str) -> str | None:
    """Why the author `name` cannot name a facts file `_facts/<author>.json`, or None: what
    name_problem refuses (an author's rules), a `/` or a `\\`, a character no Windows file name
    has (the file is shared with other systems), a leading `.`, a file name over MAX_NAME_BYTES
    in UTF-8."""
    reason = name_problem(name)
    if reason is None and ("/" in name or "\\" in name):
        reason = "the name has a slash or a backslash"
    if reason is None and (bad := _NOT_ON_WINDOWS.search(name)) is not None:
        reason = f"the name has a {bad.group()}, which no file name on Windows can have"
    if reason is None and name.startswith("."):
        reason = "the name starts with a dot"
    if reason is None and len(f"{name}{_SUFFIX}".encode()) > MAX_NAME_BYTES:
        reason = f"the file name is longer than {MAX_NAME_BYTES} bytes"
    return reason


def facts_path(author: str) -> str:
    """The path of the facts file of `author` in a wiki, `_facts/<author>.json`. Raises
    ValueError when the author cannot name it (file_problem)."""
    reason = file_problem(author)
    if reason is not None:
        raise ValueError(f"{author!r} cannot name a facts file "
                         f"{FACTS_DIR}/<author>{_SUFFIX}: {reason}")
    return f"{FACTS_DIR}/{author}{_SUFFIX}"


def _record(fact: Fact) -> dict:
    """The entry of `fact` in a facts file. Its chat_date is the day only, as a chat file shows
    it: the file is shared."""
    return {"topic": fact.topic, "key": fact.key, "value": fact.value, "scope": fact.scope,
            "kind": fact.kind, "status": fact.status, "origin": fact.origin,
            "tags": list(fact.tags), "chat_id": fact.document_id,
            "chat_date": fact.chat_date[:10], "title": fact.title, "chat_path": fact.chat_path}


def _is_date(text: str) -> bool:
    if not _DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _value_problem(record: dict) -> str | None:
    """Why the entry `record` (its fields of the right types) cannot be in a facts file, or
    None: an empty key or chat_id, a chat_date that is not an ISO date, a lone surrogate in a
    string (it has no UTF-8: writing the file would fail, and so would the basket)."""
    if not record["key"].strip():
        return "an empty key"
    if not record["chat_id"].strip():
        return "an empty chat_id"
    if not _is_date(record["chat_date"]):
        return "a chat_date that is not an ISO date (YYYY-MM-DD)"
    strings = [*(record[name] for name in _STRINGS), *record["tags"],
               *([] if record["chat_path"] is None else [record["chat_path"]])]
    if any(_SURROGATE.search(text) for text in strings):
        return "a lone surrogate in a string"
    return None


def _writable(fact: Fact) -> bool:
    """Whether `fact` can be in a facts file (_value_problem)."""
    return _value_problem(_record(fact)) is None


def _dump(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)


def render_facts_file(author: str, facts: Sequence[Fact]) -> str:
    """The text of a facts file of `author` holding `facts` (their `user` is not written: it is
    the file's `author`): `{"author": ..., "facts": [...]}`, the facts sorted by key and scope,
    indented, keys sorted, ending with a newline; each chat_date as the day only. The same facts in
    any order give the same text, so
    the file changes only when they do. A fact parse_facts_file would refuse (an empty key or
    chat id, no ISO date, a lone surrogate: _value_problem) is left out, so writing the text as
    UTF-8 never fails and the file always reads back; own_facts leaves such facts out before."""
    ordered = sorted(filter(_writable, facts),
                     key=lambda fact: (fact_key(fact), _dump(_record(fact))))
    return _dump({"author": author, "facts": [_record(fact) for fact in ordered]}) + "\n"


def parse_facts_file(text: str, name: str | None = None) -> list[Fact]:
    """The facts of the facts file `text`, in the file's order, each with the file's `author`
    as its user. Raises FactsFileError when it is not JSON or not the format render_facts_file
    writes: an `author` that is missing, no string or no author's name (name_problem), or not
    `name` (the name of the file `_facts/<name>.json`, when given), more than MAX_FACTS
    entries, a missing, unknown or mistyped field (strings; `tags` a list of
    strings; `chat_path` a string or null), an empty key or chat_id, a chat_date other than
    YYYY-MM-DD, a lone surrogate in a string (JSON can escape one: `\\ud800`)."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise FactsFileError(f"not JSON: {exc}") from None
    if (not isinstance(data, dict) or set(data) != {"author", "facts"}
            or not isinstance(data["facts"], list)):
        raise FactsFileError('not {"author": "...", "facts": [...]}')
    author = data["author"]
    if not isinstance(author, str):
        raise FactsFileError("the author is no string")
    if (why := name_problem(author)) is not None:
        raise FactsFileError(f"the author {author!r} is no author's name: {why}")
    if name is not None and author != name:
        raise FactsFileError(f"its author {author!r} is not the file's name")
    if len(data["facts"]) > MAX_FACTS:
        raise FactsFileError(f"more than {MAX_FACTS} facts")
    return [_fact(record, i, author) for i, record in enumerate(data["facts"])]


def _fact(record: object, i: int, user: str) -> Fact:
    if not isinstance(record, dict):
        raise FactsFileError(f"entry {i} is not an object")
    if missing := sorted(_FIELDS - set(record)):
        raise FactsFileError(f"entry {i} lacks {', '.join(missing)}")
    if unknown := sorted(set(record) - _FIELDS):
        raise FactsFileError(f"entry {i} has unknown {', '.join(map(repr, unknown))}")
    wrong = [name for name in _STRINGS if not isinstance(record[name], str)]
    tags = record["tags"]
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        wrong.append("tags")
    if record["chat_path"] is not None and not isinstance(record["chat_path"], str):
        wrong.append("chat_path")
    if wrong:
        raise FactsFileError(f"entry {i} has a wrong type in {', '.join(wrong)}")
    if reason := _value_problem(record):
        raise FactsFileError(f"entry {i} has {reason}")
    return Fact(record["chat_id"], record["chat_date"], record["topic"], record["kind"],
                record["key"], record["value"], record["scope"], record["status"],
                record["origin"], tuple(tags), user, record["title"], record["chat_path"])


def read_facts_files(repo: Path) -> tuple[list[Fact], list[tuple[str, str]]]:
    """All facts of the facts files `_facts/*.json` in the working copy `repo` (not in
    subfolders; other entries of `_facts/` are ignored), each with its user, the file's
    `author`, and the files that cannot be read as (path, reason): a symbolic link, larger than
    MAX_FILE_BYTES (not read), not UTF-8, not a facts file (FactsFileError), a name
    file_problem refuses, an `author` that is not the file's name (a file is its author's);
    files whose names differ only in letter case are one problem, both unread (on a
    case-insensitive file system they would be one file). Without `_facts/`, ([], [])."""
    repo = Path(repo)
    folder = repo / FACTS_DIR
    if not os.path.lexists(folder):
        return [], []
    try:
        refuse_linked(repo, folder)
        # By name: Windows compares paths without their letter case.
        paths = sorted(folder.iterdir(), key=lambda path: path.name)
    except OSError as exc:
        return [], [(FACTS_DIR, exc.strerror or str(exc))]
    files = [path for path in paths if path.name.endswith(_SUFFIX)
             and not (path.is_dir() and not path.is_symlink())]
    by_case: dict[str, list[Path]] = {}
    for path in files:
        by_case.setdefault(path.name.casefold(), []).append(path)
    facts: list[Fact] = []
    problems: list[tuple[str, str]] = []
    for path in files:
        relative = f"{FACTS_DIR}/{path.name}"
        author = path.name.removesuffix(_SUFFIX)
        same = by_case[path.name.casefold()]
        if len(same) > 1:
            if path is same[0]:
                others = ", ".join(f"{FACTS_DIR}/{other.name}" for other in same[1:])
                problems.append((relative, f"differs only in letter case from {others}"))
            continue
        if (why := file_problem(author)) is not None:
            problems.append((relative, why))
            continue
        try:
            refuse_linked(repo, path)
            if path.stat().st_size > MAX_FILE_BYTES:
                problems.append((relative, f"larger than {MAX_FILE_BYTES} bytes"))
                continue
            found = parse_facts_file(read_wiki_file(repo, path), author)
            facts.extend(found)
        except UnicodeDecodeError:
            problems.append((relative, "not UTF-8"))
        except OSError as exc:
            problems.append((relative, exc.strerror or str(exc)))
        except ValueError as exc:           # FactsFileError
            problems.append((relative, str(exc)))
    return facts, problems


def newest(facts: Iterable[Fact]) -> list[Fact]:
    """Per key and scope (fact_key, as the basket's take keys them) the fact with the greatest
    (chat_date, user, document_id, entry): the newest chat wins, on the same date the greater
    user name, then the greater chat id, then the greater entry as a facts file writes it
    (_record). The chat_date counts by its day only (a facts file holds the day, an enrichment
    the full time), so a tie of one day goes by user and chat id. The same chat from two
    instances of one author (the same user and chat id) gives one fact per key, whatever the
    order: the same entry once, different ones (one instance enriched the chat anew) by the
    greater entry. Sorted by key and scope."""
    best: dict[tuple[str, str], Fact] = {}
    for fact in facts:
        key = fact_key(fact)
        held = best.get(key)
        if held is None or _rank(fact) > _rank(held):
            best[key] = fact
    return [best[key] for key in sorted(best)]


def _rank(fact: Fact) -> tuple[str, str, str, str]:
    return fact.chat_date[:10], fact.user, fact.document_id, _dump(_record(fact))


def own_facts(previous: Sequence[Fact], chats: Iterable[str], verdict: Callable[[str], str],
              facts_of: Callable[[str], list[Fact]], oldest: str, *,
              known: Callable[[str], bool]) -> list[Fact]:
    """The facts the author's file holds after this instance's run: the file as it was
    (`previous`), extended and corrected by what this instance knows. For each of `chats` (the
    chats enriched here since `oldest`) and each chat of `previous` that this instance knows
    (`known`: in its SSOT, deleted ones too), the gate's `verdict` kind decides: "deliver"
    takes its facts (`facts_of`), "deferred" keeps its entries of `previous` (it waits, e.g.
    for the home wiki), any other (excluded, unapproved, deleted) none. The entries of a chat
    this instance does not know stay as they are: another instance of the author shares them
    and takes them out itself; the gate is not asked about them. Each fact's chat_date is made
    its day, as the file holds it. A fact whose chat_date is before `oldest` (ISO, compared as
    strings) leaves, whoever shares it, so does one a facts file cannot hold
    (render_facts_file). Then the newest per key and scope (newest)."""
    kept: dict[str, list[Fact]] = {}
    for fact in previous:
        kept.setdefault(fact.document_id, []).append(fact)
    recent = set(chats)
    out: list[Fact] = []
    for chat in sorted(recent | set(kept)):
        if chat not in recent and not known(chat):
            out.extend(kept[chat])              # another instance's: left as it is
            continue
        kind = verdict(chat)
        if kind == "deliver":
            out.extend(facts_of(chat))
        elif kind == "deferred":
            out.extend(kept.get(chat, []))
    days = (replace(fact, chat_date=fact.chat_date[:10]) for fact in out)
    return newest(fact for fact in days if fact.chat_date >= oldest and _writable(fact))


def merge_facts_files(ours: str, theirs: str) -> str | None:
    """The text of an author's facts file from the two sides of a merge conflict in it (two
    instances of the author wrote it at once): the facts of both, per key and scope the
    newest (newest), so nothing a side added is lost; an entry one side took out comes back
    from the other and leaves again with the next run of the instance that knows its chat.
    None when a side is no facts file or the sides have different authors."""
    try:
        mine, other = parse_facts_file(ours), parse_facts_file(theirs)
        (author,) = {json.loads(text)["author"] for text in (ours, theirs)}
    except ValueError:                      # FactsFileError, or two authors
        return None
    return render_facts_file(author, newest([*mine, *other]))


@dataclass(frozen=True)
class FactsSetup:
    """What a wiki sink needs to write its author's facts file: the user's name (`author`), the
    chats enriched since a date (EnrichStore.recent), and how old a chat may be. On the
    instance that decides the wiki's facts (decides_facts: the maintainer) also the LLM
    `client` of the run over the basket (strict mode) and `db`, the SSOT file that holds the
    basket: both set exactly there, else None."""
    user: str
    recent: Callable[[str], list[str]]
    max_chat_age_days: int
    today: Callable[[], date] = date.today
    client: object | None = None
    db: Path | None = None

    def oldest(self) -> str:
        """The oldest chat_date that still counts: max_chat_age_days before today, ISO."""
        return (self.today() - timedelta(days=self.max_chat_age_days)).isoformat()
