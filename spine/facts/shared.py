"""The facts file of a user: `_facts/<name>.json` in a wiki holds the facts its user currently
shares with it, one entry per key and scope (the newest chat wins). Each instance writes only its
own user's file; the maintainer's instance reads all of them into its basket. The file knows only
sharing and age: the basket's other rules (tombstones) hold at the maintainer's."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from spine.facts.store import Fact, fact_key
from spine.wiki.authors import name_problem
from spine.wiki.repo import read_wiki_file, refuse_linked

FACTS_DIR = "_facts"
_SUFFIX = ".json"

# The fields of an entry of a facts file; `chat_id` is the fact's document_id. The user is the
# file's name, not a field.
_STRINGS = ("topic", "key", "value", "scope", "kind", "status", "origin", "chat_id", "chat_date",
            "title")
_FIELDS = frozenset((*_STRINGS, "tags", "chat_path"))


class FactsFileError(ValueError):
    """A facts file that cannot be read: not JSON, or not the format render_facts_file writes."""


def facts_path(name: str) -> str:
    """The path of the facts file of the user `name` in a wiki, `_facts/<name>.json`. Raises
    ValueError when `name` cannot be a user's name (name_problem) or a file name in `_facts/`
    (a `/`, a `\\` or a leading `.`): such a user cannot share facts."""
    reason = name_problem(name)
    if reason is None and ("/" in name or "\\" in name):
        reason = "the name has a slash or a backslash"
    if reason is None and name.startswith("."):
        reason = "the name starts with a dot"
    if reason is not None:
        raise ValueError(f"{name!r} cannot share facts in {FACTS_DIR}/<name>{_SUFFIX}: {reason}")
    return f"{FACTS_DIR}/{name}{_SUFFIX}"


def _record(fact: Fact) -> dict:
    return {"topic": fact.topic, "key": fact.key, "value": fact.value, "scope": fact.scope,
            "kind": fact.kind, "status": fact.status, "origin": fact.origin,
            "tags": list(fact.tags), "chat_id": fact.document_id, "chat_date": fact.chat_date,
            "title": fact.title, "chat_path": fact.chat_path}


def _dump(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)


def render_facts_file(facts: Sequence[Fact]) -> str:
    """The text of a facts file holding `facts` (their `user` is not written: it is the file's
    name): `{"facts": [...]}`, sorted by key and scope, indented, keys sorted, ending with a
    newline. The same facts in any order give the same text, so the file changes only when
    they do."""
    ordered = sorted(facts, key=lambda fact: (fact_key(fact), _dump(_record(fact))))
    return _dump({"facts": [_record(fact) for fact in ordered]}) + "\n"


def parse_facts_file(text: str, user: str) -> list[Fact]:
    """The facts of the facts file `text` of `user`, in the file's order, each with `user`.
    Raises FactsFileError when it is not JSON or not the format render_facts_file writes: a
    missing, unknown or mistyped field (strings; `tags` a list of strings; `chat_path` a
    string or null)."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise FactsFileError(f"not JSON: {exc}") from None
    if not isinstance(data, dict) or set(data) != {"facts"} or not isinstance(data["facts"], list):
        raise FactsFileError('not {"facts": [...]}')
    return [_fact(record, i, user) for i, record in enumerate(data["facts"])]


def _fact(record: object, i: int, user: str) -> Fact:
    if not isinstance(record, dict):
        raise FactsFileError(f"entry {i} is not an object")
    if missing := sorted(_FIELDS - set(record)):
        raise FactsFileError(f"entry {i} lacks {', '.join(missing)}")
    if unknown := sorted(set(record) - _FIELDS):
        raise FactsFileError(f"entry {i} has unknown {', '.join(unknown)}")
    wrong = [name for name in _STRINGS if not isinstance(record[name], str)]
    tags = record["tags"]
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        wrong.append("tags")
    if record["chat_path"] is not None and not isinstance(record["chat_path"], str):
        wrong.append("chat_path")
    if wrong:
        raise FactsFileError(f"entry {i} has a wrong type in {', '.join(wrong)}")
    return Fact(record["chat_id"], record["chat_date"], record["topic"], record["kind"],
                record["key"], record["value"], record["scope"], record["status"],
                record["origin"], tuple(tags), user, record["title"], record["chat_path"])


def read_facts_files(repo: Path) -> tuple[list[Fact], list[tuple[str, str]]]:
    """All facts of the facts files `_facts/*.json` in the working copy `repo` (not in
    subfolders), each with its user, the file's name without `.json`, and the files that cannot
    be read as (path, reason): a symbolic link, not UTF-8, not a facts file (FactsFileError), a
    name facts_path refuses. Without `_facts/`, ([], [])."""
    repo = Path(repo)
    folder = repo / FACTS_DIR
    if not os.path.lexists(folder):
        return [], []
    try:
        refuse_linked(repo, folder)
        paths = sorted(folder.iterdir())
    except OSError as exc:
        return [], [(FACTS_DIR, exc.strerror or str(exc))]
    facts: list[Fact] = []
    problems: list[tuple[str, str]] = []
    for path in paths:
        if not path.name.endswith(_SUFFIX) or (path.is_dir() and not path.is_symlink()):
            continue
        relative = f"{FACTS_DIR}/{path.name}"
        user = path.name.removesuffix(_SUFFIX)
        try:
            facts_path(user)
            facts.extend(parse_facts_file(read_wiki_file(repo, path), user))
        except UnicodeDecodeError:
            problems.append((relative, "not UTF-8"))
        except OSError as exc:
            problems.append((relative, exc.strerror or str(exc)))
        except ValueError as exc:           # facts_path, FactsFileError
            problems.append((relative, str(exc)))
    return facts, problems


def newest(facts: Iterable[Fact]) -> list[Fact]:
    """Per key and scope (fact_key, as the basket's take keys them) the fact with the greatest (chat_date, user,
    document_id): the newest chat wins, on the same date the greater user name, then the greater
    chat id. Sorted by key and scope."""
    best: dict[tuple[str, str], Fact] = {}
    for fact in facts:
        key = fact_key(fact)
        held = best.get(key)
        if held is None or ((fact.chat_date, fact.user, fact.document_id)
                            > (held.chat_date, held.user, held.document_id)):
            best[key] = fact
    return [best[key] for key in sorted(best)]


def own_facts(previous: Sequence[Fact], chats: Iterable[str], verdict: Callable[[str], str],
              facts_of: Callable[[str], list[Fact]], oldest: str) -> list[Fact]:
    """The facts the user currently shares, computed anew: for each of `chats` (the chats
    enriched since `oldest`) and each chat of `previous` (the file as it was), the gate's
    `verdict` kind decides: "deliver" takes its facts (`facts_of`), "deferred" keeps its
    entries of `previous` (it waits, e.g. for the home wiki), any other (excluded, unapproved,
    deleted) none. A fact whose chat_date is before `oldest` (ISO, compared as strings) leaves.
    Then the newest per key and scope (newest)."""
    kept: dict[str, list[Fact]] = {}
    for fact in previous:
        kept.setdefault(fact.document_id, []).append(fact)
    out: list[Fact] = []
    for chat in sorted(set(chats) | set(kept)):
        kind = verdict(chat)
        if kind == "deliver":
            out.extend(facts_of(chat))
        elif kind == "deferred":
            out.extend(kept.get(chat, []))
    return newest(fact for fact in out if fact.chat_date >= oldest)


@dataclass(frozen=True)
class FactsSetup:
    """What a wiki sink needs to write its user's facts file: the user's name (`author`), the
    chats enriched since a date (EnrichStore.recent), and how old a chat may be."""
    user: str
    recent: Callable[[str], list[str]]
    max_chat_age_days: int
    today: Callable[[], date] = date.today

    def oldest(self) -> str:
        """The oldest chat_date that still counts: max_chat_age_days before today, ISO."""
        return (self.today() - timedelta(days=self.max_chat_age_days)).isoformat()
