"""The settings of a wiki, in `_meta/wiki.toml`: who maintains it, what it accepts, whether
topic pages are built and whether agents may write."""

from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

from spine.wiki.authors import name_problem
from spine.wiki.repo import write_file

SETTINGS_FILE = "_meta/wiki.toml"
ACCEPTS = ("chats", "facts")


class WikiSettingsError(ValueError):
    """The settings file cannot be used; the message starts with its path."""


@dataclass(frozen=True)
class WikiSettings:
    maintainer: str
    accepts: tuple[str, ...] = ("chats",)
    pages: bool = True
    agents: bool = False


def _fail(message: str) -> WikiSettingsError:
    return WikiSettingsError(f"{SETTINGS_FILE}: {message}")


def read_settings(repo: Path) -> WikiSettings | None:
    """The settings of the wiki in `repo`; None when the file is missing. Raises
    WikiSettingsError for invalid TOML, an unknown key, a missing or unusable `maintainer`, an
    `accepts` value outside ACCEPTS or a value of the wrong type."""
    path = Path(repo) / SETTINGS_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise _fail(f"invalid TOML: {error}") from error
    unknown = sorted(set(data) - {"maintainer", "accepts", "pages", "agents"})
    if unknown:
        raise _fail(f"unknown key {', '.join(unknown)}")
    if "maintainer" not in data:
        raise _fail("maintainer is missing")
    maintainer = data["maintainer"]
    if not isinstance(maintainer, str):
        raise _fail("maintainer must be a string")
    problem = name_problem(maintainer)
    if problem:
        raise _fail(f"maintainer: {problem}")
    accepts = data.get("accepts", ["chats"])
    if not isinstance(accepts, list) or not all(isinstance(a, str) for a in accepts):
        raise _fail("accepts must be a list of strings")
    for value in accepts:
        if value not in ACCEPTS:
            raise _fail(f"accepts: {value!r} is not one of {', '.join(ACCEPTS)}")
    flags = {}
    for key, default in (("pages", True), ("agents", False)):
        flags[key] = data.get(key, default)
        if not isinstance(flags[key], bool):
            raise _fail(f"{key} must be true or false")
    return WikiSettings(maintainer, tuple(accepts), flags["pages"], flags["agents"])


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
