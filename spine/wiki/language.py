"""Language packs of the wiki: a folder `<id>/` with the seven files PACK_FILES. `pack.toml`
names the language (for people and for the LLM) and holds the words the lists use, the date format
and the singular and plural of each count; `chat.md` and `page.md` are the chat and page templates,
`links.md` the template of a topic page that only lists its human pages (a link list), `readme.md`,
`index.md` and `year.md` the templates of README.md, INDEX.md and a year's list of chats. The packs
`de` and `en` ship in `lang/`; own packs lie in a folder `languages/` next to the
configuration, and one replaces the shipped pack of its id, even when it is broken. A pack is
checked whole when it is read: a broken one is never half used.

This module imports the chat and page template checks only when it reads a pack: spine.config
imports it, and spine.wiki.chatfile imports spine.config (through spine.enrich)."""
from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from string import Formatter
from types import MappingProxyType

from spine.errtext import os_reason
from spine.schema import iso_day
from spine.template import TemplateFileError, load_template

DEFAULT_LANGUAGE = "de"
# The llm_language of the pack DEFAULT_LANGUAGE: the default of the classes that prompt the LLM
# (spine.enrich.enricher.Enricher, spine.wiki.synth.PageWriter and Splitter), which take the
# language as the LLM reads it, not the id.
DEFAULT_LLM_LANGUAGE = "German"
# The folder of the own packs, next to the configuration.
LANGUAGES_DIR = "languages"
SHIPPED_LANGUAGES = Path(__file__).parent / "lang"
PACK_FILES = ("pack.toml", "chat.md", "page.md", "links.md", "readme.md", "index.md", "year.md")

# The placeholders of the list templates, in the order of the shipped ones, and the required ones.
README_PLACEHOLDERS = ("wiki", "latest", "chats", "pages", "years", "recent", "tags")
README_REQUIRED = ("tags",)
INDEX_PLACEHOLDERS = ("latest", "chats", "topics", "pages", "tree", "loose", "vocabulary_chats",
                      "candidates", "fewer_count", "fewer")
INDEX_REQUIRED = ("tree",)
YEAR_PLACEHOLDERS = ("year", "list")
YEAR_REQUIRED = ("list",)

# A pack's id: its folder's name.
_ID = re.compile(r"[a-z][a-z0-9-]*")
# The keys of pack.toml that are texts, and the kinds of counts under [count].
_TEXTS = ("name", "llm_language", "date", "none", "dormant")
_KINDS = ("chats", "topics", "pages")
# Optional since they came later: an own pack without them takes them from the shipped pack of its
# id, else from the English one (_fallback). `page_from` has the field {date}; `years` names the
# chats' year lists in README.md; `correction`, `decisions` and `dismissed` are the headings of a
# correction Spine writes (corrections.take_answers). `all_pages` is the title of INDEX.md and `as_of` ({date}) its
# date, `wiki_pages` the count of its pages, in a wiki that takes no chats (report.py).
_OPTIONAL_TEXTS = ("page_from", "years", "all_pages", "as_of", "correction", "decisions",
                   "dismissed")
_OPTIONAL_KINDS = ("missing", "checked", "agent_pages", "wiki_pages")
_FALLBACK_PACK = "en"
_FORMS = ("one", "other")


class PackError(ValueError):
    """Raised on a language pack that cannot be used; `pack_id` is the id asked for."""

    def __init__(self, pack_id: str, message: str):
        super().__init__(message)
        self.pack_id = pack_id


class UnknownPack(PackError):
    """No pack has the id; `valid` are the ids of the packs that can be used."""

    def __init__(self, pack_id: str, valid: tuple[str, ...]):
        super().__init__(pack_id, f"no language pack '{pack_id}'; available: {', '.join(valid)}")
        self.valid = valid


class BrokenPack(PackError):
    """The pack's folder `folder` exists, but the pack is broken; `why` names the file and what
    is wrong with it."""

    def __init__(self, pack_id: str, folder: Path, why: str):
        super().__init__(pack_id, f"language pack '{pack_id}' ({folder}): {why}")
        self.folder = folder
        self.why = why


@dataclass(frozen=True)
class LanguagePack:
    """A checked language pack: its id, its name, the language the LLM writes in, its folder,
    the texts of its six templates (placeholders not yet filled in), the date format (`{day}`,
    `{month}`, `{year}`), the words for nothing, for a dormant topic, for a page's last rebuild
    and for the chats' year lists, and per kind of count (chats, topics, pages, missing chats,
    checked pages, agent pages, the pages of a wiki that takes no chats) its singular and plural
    (`{count}`); `all_pages` and `as_of` (`{date}`) are the title and the date of INDEX.md in
    such a wiki; `correction`, `decisions` and `dismissed` the headings of a correction. Its hash leaves the counts out
    (a mapping has none); equal packs still hash alike."""
    id: str
    name: str
    llm_language: str
    folder: Path
    chat: str
    page: str
    links: str
    readme: str
    index: str
    year: str
    date_pattern: str
    none: str
    dormant: str
    page_from: str
    years: str
    counts: Mapping[str, tuple[str, str]] = field(hash=False)
    all_pages: str = "All pages"
    as_of: str = "As of {date}"
    correction: str = "Correction"
    decisions: str = "Decisions"
    dismissed: str = "Not pursued further"

    def date(self, iso: str) -> str:
        """The day of `iso` in the pack's format: its first ten characters as date.fromisoformat
        reads them (`2026-05-15`, `20260515`, …; iso_day), as a chat file's chat_date is checked; day and
        month with two digits, the year with four."""
        day = iso_day(iso)
        return self.date_pattern.format(day=f"{day.day:02}", month=f"{day.month:02}",
                                        year=f"{day.year:04}")

    def page_date(self, iso: str) -> str:
        """The date of a page's last rebuild, `iso`, in the words of `page_from`."""
        return self.page_from.format(date=self.date(iso))

    def count(self, kind: str, n: int) -> str:
        """`n` things of `kind` (chats, topics, pages, missing, checked, agent_pages,
        wiki_pages): the singular at exactly 1, else the plural."""
        one, other = self.counts[kind]
        return (one if n == 1 else other).format(count=n)


@dataclass(frozen=True)
class PackList:
    """The packs that can be used and the broken ones (id, why), each sorted by id; and why the
    folder of the own packs is broken (a file, or it cannot be read), else None."""
    packs: tuple[LanguagePack, ...]
    broken: tuple[tuple[str, str], ...]
    folder_error: str | None = None


def is_pack_id(text: str) -> bool:
    """Whether `text` can be a pack's id (its folder's name): a-z first, then a-z, 0-9 and -."""
    return _ID.fullmatch(text) is not None


def list_packs(own: str | Path | None) -> PackList:
    """The shipped packs and those in the folder `own` (none when `own` is None or missing),
    each read and checked. An own pack replaces the shipped one of its id. Only folders count,
    no hidden ones (`.…`); a folder whose name is no id is broken. When `own` is a file or cannot
    be read, no pack can be used: no pack, no broken one, `folder_error` says why."""
    try:
        folders = _folders(own)
    except _Broken as exc:
        return PackList((), (), folder_error=str(exc))
    packs, broken = [], []
    for pack_id, folder in sorted(folders.items()):
        try:
            packs.append(_read(pack_id, folder))
        except BrokenPack as exc:
            broken.append((pack_id, exc.why))
    return PackList(tuple(packs), tuple(broken))


def find_pack(pack_id: str, own: str | Path | None) -> LanguagePack:
    """The pack `pack_id`, from `own` (as in list_packs) or shipped. Raises UnknownPack when
    there is no such folder, BrokenPack when the pack is broken or `own` is a file or cannot be
    read."""
    try:
        folder = _folders(own).get(pack_id)
    except _Broken as exc:
        raise BrokenPack(pack_id, Path(own), str(exc)) from None
    if folder is None:
        raise UnknownPack(pack_id, tuple(pack.id for pack in list_packs(own).packs))
    return _read(pack_id, folder)


def _folders(own: str | Path | None) -> dict[str, Path]:
    """Folder name -> folder of every pack: the shipped ones, then those in `own`. Raises
    _Broken when `own` exists but is no folder, or cannot be read (an OSError, its reason): its
    packs are never left out quietly."""
    folders = _pack_folders(SHIPPED_LANGUAGES)
    if own is not None:
        try:
            if Path(own).exists() and not Path(own).is_dir():
                raise _Broken(f"{own} is a file, not a folder of language packs")
            folders.update(_pack_folders(Path(own)))
        except OSError as exc:
            raise _Broken(f"{own}: {os_reason(exc)}") from exc
    return folders


def _pack_folders(base: Path) -> dict[str, Path]:
    """Folder name -> folder of the packs in `base` (none when it is no folder): its folders,
    no hidden ones (`.…`)."""
    if not base.is_dir():
        return {}
    return {entry.name: entry for entry in base.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")}


def _read(pack_id: str, folder: Path) -> LanguagePack:
    """The pack in `folder`, checked whole; raises BrokenPack with the first thing wrong."""
    try:
        return _check(pack_id, folder)
    except _Broken as exc:
        raise BrokenPack(pack_id, folder, str(exc)) from exc.__cause__


class _Broken(Exception):
    """Why a pack is broken (within _check) or why no own pack can be used (_folders)."""


def _check(pack_id: str, folder: Path) -> LanguagePack:
    # Imported here, not at the top: see the module's docstring.
    from spine.wiki.chatfile import load_chat_template
    from spine.wiki.pagefile import (links_template_findings, load_links_template,
                                     load_page_template, page_template_findings)

    if not is_pack_id(pack_id):
        raise _Broken("the folder's name is not a language id (a-z first, then a-z, 0-9 and -)")
    for name in PACK_FILES:
        if not (folder / name).is_file():
            raise _Broken(f"{name} is missing")
    texts, counts = _pack_toml(folder / "pack.toml")
    if any(key not in texts for key in _OPTIONAL_TEXTS) or any(
            kind not in counts for kind in _OPTIONAL_KINDS):
        shipped_texts, shipped_counts = _pack_toml(_fallback(pack_id) / "pack.toml")
        texts = {**shipped_texts, **texts}
        counts = {**shipped_counts, **counts}

    def template(name, load):
        try:
            return load(folder / name)
        except TemplateFileError as exc:
            raise _Broken(str(exc)) from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise _Broken(f"{name}: {os_reason(exc)}") from exc

    def listing(allowed, required):
        return lambda path: load_template(path, allowed=allowed, required=required,
                                          hint=f"${required[0]}, …")

    chat = template("chat.md", load_chat_template)
    page = template("page.md", load_page_template)
    findings = page_template_findings(page)
    if findings:
        raise _Broken(f"page.md: {'; '.join(findings)}")
    links = template("links.md", load_links_template)
    findings = links_template_findings(links)
    if findings:
        raise _Broken(f"links.md: {'; '.join(findings)}")
    return LanguagePack(
        id=pack_id, name=texts["name"], llm_language=texts["llm_language"], folder=folder,
        chat=chat, page=page, links=links,
        readme=template("readme.md", listing(README_PLACEHOLDERS, README_REQUIRED)),
        index=template("index.md", listing(INDEX_PLACEHOLDERS, INDEX_REQUIRED)),
        year=template("year.md", listing(YEAR_PLACEHOLDERS, YEAR_REQUIRED)),
        date_pattern=texts["date"], none=texts["none"], dormant=texts["dormant"],
        page_from=texts["page_from"], years=texts["years"], counts=MappingProxyType(counts),
        all_pages=texts["all_pages"], as_of=texts["as_of"], correction=texts["correction"],
        decisions=texts["decisions"], dismissed=texts["dismissed"])


def _fallback(pack_id: str) -> Path:
    """The shipped pack whose words an own pack without the optional ones takes: the one of its
    id, else the English one."""
    shipped = SHIPPED_LANGUAGES / pack_id
    return shipped if (shipped / "pack.toml").is_file() else SHIPPED_LANGUAGES / _FALLBACK_PACK


def _pack_toml(path: Path) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """The texts and the counts of `path` (a pack.toml), checked: exactly the keys _TEXTS and
    `count`, every text non-empty, the date with each of `{day}`, `{month}`, `{year}` once and no
    other field, `count` with exactly the kinds _KINDS, each with exactly `one` and `other`,
    non-empty texts with `{count}` and no other field."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise _Broken(f"pack.toml: {os_reason(exc)}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise _Broken(f"pack.toml: {exc}") from exc
    _keys(data, (*_TEXTS, "count"), "", optional=_OPTIONAL_TEXTS)
    texts = {key: _text(data[key], key) for key in (*_TEXTS, *_OPTIONAL_TEXTS) if key in data}
    for key in ("page_from", "as_of"):
        if key in texts and _fields(texts[key]) != ["date"]:
            raise _Broken(f"pack.toml: {key} must use {{date}} once and no other field")
    if sorted(_fields(texts["date"]) or ()) != ["day", "month", "year"]:
        raise _Broken("pack.toml: date must use {day}, {month} and {year} once each "
                      "and no other field")
    counts = data["count"]
    if not isinstance(counts, dict):
        raise _Broken("pack.toml: count must be a table")
    _keys(counts, _KINDS, "count.", optional=_OPTIONAL_KINDS)
    result = {}
    for kind in (*_KINDS, *(kind for kind in _OPTIONAL_KINDS if kind in counts)):
        forms = counts[kind]
        if not isinstance(forms, dict):
            raise _Broken(f"pack.toml: count.{kind} must be a table")
        _keys(forms, _FORMS, f"count.{kind}.")
        for form in _FORMS:
            key = f"count.{kind}.{form}"
            fields = _fields(_text(forms[form], key))
            if not fields or set(fields) != {"count"}:
                raise _Broken(f"pack.toml: {key} must use {{count}} and no other field")
        result[kind] = (forms["one"], forms["other"])
    return texts, result


def _keys(table: dict, keys: tuple[str, ...], prefix: str,
          optional: tuple[str, ...] = ()) -> None:
    """Raise _Broken unless `table` has exactly `keys`, and of `optional` any (their names in
    messages after `prefix`)."""
    unknown = sorted(set(table) - set(keys) - set(optional))
    if unknown:
        raise _Broken(f"pack.toml: unknown key(s): {', '.join(prefix + key for key in unknown)}")
    for key in keys:
        if key not in table:
            raise _Broken(f"pack.toml: {prefix}{key} is missing")


def _text(value, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise _Broken(f"pack.toml: {key} must be a non-empty string")
    return value


def _fields(pattern: str) -> list[str] | None:
    """The fields of the format string `pattern` in order, or None when it is no format string
    or a field has a conversion (`!r`) or a format spec (`:>3`)."""
    try:
        parsed = list(Formatter().parse(pattern))
    except ValueError:
        return None
    fields = []
    for _, name, spec, conversion in parsed:
        if name is not None:
            if spec or conversion:
                return None
            fields.append(name)
    return fields
