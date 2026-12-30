"""The settings of a wiki, in `_meta/wiki.toml`: who maintains it, what it accepts, whether
topic pages are built and whether agents may write."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from spine.wiki.authors import name_problem
from spine.wiki.repo import read_wiki_file, write_file

SETTINGS_FILE = "_meta/wiki.toml"
# The message of the commit of a settings file Spine wrote (`spine wiki init`, `spine wiki
# settings`).
SETTINGS_SUBJECT = "spine: wiki settings"
KEYS = frozenset({"maintainer", "accepts", "pages", "agents"})
ACCEPTS = ("chats", "facts")


class WikiSettingsError(ValueError):
    """The settings file cannot be used; the message starts with its path."""


def _fail(message: str) -> WikiSettingsError:
    return WikiSettingsError(f"{SETTINGS_FILE}: {message}")


@dataclass(frozen=True)
class WikiSettings:
    """Checked on creation, so what is read and what is written follow the same rules; raises
    WikiSettingsError for a maintainer that is no string or has a name_problem, an `accepts`
    that is no tuple of strings from ACCEPTS, or a `pages` or `agents` that is no bool."""

    maintainer: str
    accepts: tuple[str, ...] = ("chats",)
    pages: bool = True
    agents: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.maintainer, str):
            raise _fail("maintainer must be a string")
        problem = name_problem(self.maintainer)
        if problem:
            raise _fail(f"maintainer: {problem}")
        if not isinstance(self.accepts, tuple) or not all(isinstance(a, str) for a in self.accepts):
            raise _fail("accepts must be a list of strings")
        for value in self.accepts:
            if value not in ACCEPTS:
                raise _fail(f"accepts: {value!r} is not one of {', '.join(ACCEPTS)}")
        for key in ("pages", "agents"):
            if not isinstance(getattr(self, key), bool):
                raise _fail(f"{key} must be true or false")


def read_settings(repo: Path) -> WikiSettings | None:
    """The settings of the wiki in `repo`; None when the file is missing. Raises
    WikiSettingsError for invalid TOML, an unknown key, a missing `maintainer` or any value
    WikiSettings refuses; a file that is a symbolic link (or lies outside `repo`) is refused
    unread (read_wiki_file: LinkedFileError)."""
    try:
        text = read_wiki_file(Path(repo), Path(repo) / SETTINGS_FILE)
    except FileNotFoundError:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise _fail(f"invalid TOML: {error}") from error
    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise _fail(f"unknown key {', '.join(unknown)}; valid: {', '.join(sorted(KEYS))}")
    if "maintainer" not in data:
        raise _fail("maintainer is missing")
    accepts = data.get("accepts", ["chats"])
    return WikiSettings(
        data["maintainer"],
        tuple(accepts) if isinstance(accepts, list) else accepts,
        data.get("pages", True),
        data.get("agents", False),
    )


def dump_settings(settings: WikiSettings) -> str:
    """The text of the settings file for `settings`."""
    return (
        "# written by spine; change it in the app or with `spine wiki settings`\n"
        f"maintainer = {json.dumps(settings.maintainer, ensure_ascii=False)}\n"
        f"accepts = {json.dumps(list(settings.accepts))}\n"
        f"pages = {str(settings.pages).lower()}\n"
        f"agents = {str(settings.agents).lower()}\n"
    )


def write_settings(repo: Path, settings: WikiSettings) -> bool:
    """Write the settings file in `repo`; False when it already holds exactly this."""
    return write_file(Path(repo) / SETTINGS_FILE, dump_settings(settings), repo=Path(repo))


def builds_pages(settings: WikiSettings | None, author: str | None) -> bool:
    """Whether `author` builds topic pages: the wiki has settings, pages are on and `author` is
    the maintainer."""
    return settings is not None and settings.pages and settings.maintainer == author


def builds_pages_in(repo: Path, author: str | None) -> bool:
    """builds_pages for the wiki in `repo`, its settings read from there: False also before the
    wiki has a working copy or settings, and for settings that cannot be read or used (the wiki
    sink then refuses to run: spine.wiring)."""
    try:
        return builds_pages(read_settings(repo), author)
    except (WikiSettingsError, OSError, UnicodeDecodeError):
        return False


def builds_chat_pages_in(repo: Path, author: str | None) -> bool:
    """builds_pages_in for a wiki that takes chats: topic pages are made from chats, so a wiki
    that takes facts alone gets none, even with pages on."""
    try:
        settings = read_settings(repo)
    except (WikiSettingsError, OSError, UnicodeDecodeError):
        return False
    return builds_pages(settings, author) and "chats" in settings.accepts


def decides_facts(settings: WikiSettings | None, author: str | None) -> bool:
    """Whether `author` decides the facts of the wiki (runs its basket, spine/facts/run.py): the
    wiki has settings, accepts facts and `author` is the maintainer; pages on or off."""
    return settings is not None and "facts" in settings.accepts and settings.maintainer == author


def decides_facts_in(repo: Path, author: str | None) -> bool:
    """decides_facts for the wiki in `repo`, its settings read from there: False also before the
    wiki has a working copy or settings, and for settings that cannot be read or used."""
    try:
        return decides_facts(read_settings(repo), author)
    except (WikiSettingsError, OSError, UnicodeDecodeError):
        return False
