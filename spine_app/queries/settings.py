"""The settings page: what its forms show of one instance's spine.toml. Read raw with tomllib, so a
spine.toml the core rejects still shows what it holds (next to the core's message); only a file
that is no TOML (or cannot be read) leaves the forms empty and locked. A secret is never read:
the page learns only whether one is set."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

from spine.config import (CONNECTIONS, PAGE_RULE_KEYS, SAMPLING_KEYS,
                          ConfigError, EnrichConfig, anchor_path, home_of, load_config)
from spine.enrich.tags import EffectiveTags, read_effective_tags, stale_tags
from spine.enrich.thinking import ThinkingWay, holds_way, load_ways
from spine.errtext import os_reason
from spine.messages import Message, coded_text
from spine.normalizer import NORMALIZERS
from spine.normalizer.base import file_patterns, name_matches
from spine.wiki.forge import DEFAULT_BRANCH
from spine.wiki.language import DEFAULT_LANGUAGE, LANGUAGES_DIR, list_packs
from spine.wiki import settings as wiki_settings
from spine_app.app_table import DEFAULT_ENRICH_BATCH, app_settings_of
from spine_app.instance import Instance

# The files below secrets/ the forms write (spec §5.4); one placed there by hand counts as set.
ENRICH_KEY_NAME = "llm-api-key"
# The formats read where their tool keeps them, never copied into (spec §5.8): no upload.
READ_IN_PLACE = frozenset({"claude-code"})
# Each format of the core (NORMALIZERS) by the name the page shows: its proper name, or None for
# one named in the language of the page (format.names.<format> of the catalogs;
# spine_app.web.filters.format_name). A test keeps the formats equal to NORMALIZERS, so a new
# normalizer without a name fails the tests rather than missing from the form. The form offers
# MAIN_FORMATS in this order, the first one chosen, then OLDER_FORMATS in a group of their own
# ("Older formats", likely to go).
FORMAT_NAMES: dict[str, str | None] = {"claude-chat": None,
                                       "claude-chat-export": None,
                                       "claude-code": "Claude Code",
                                       "chatgpt": "ChatGPT",
                                       "perplexity": "Perplexity",
                                       "hermes": "Hermes",
                                       "hermes-legacy": None,
                                       "openwebui": "OpenWebUI"}
MAIN_FORMATS = ("claude-chat", "claude-code", "hermes", "openwebui")
OLDER_FORMATS = ("chatgpt", "perplexity", "hermes-legacy")
# Both names of claude.ai's format. The form offers the first; a source of the second, the
# official export's up to 2.1.0, works as ever.
CLAUDE_FORMATS = ("claude-chat", "claude-chat-export")
# The formats the form offers only once [app] unlock names their option (spine_app.app_table
# UNLOCKS); left out, they still read, and a source of one keeps its row.
FORMAT_UNLOCKS = {"hermes-legacy": "unsupported"}


def offered_formats(formats: tuple[str, ...], unlock: frozenset[str],
                    sent: str = "") -> tuple[str, ...]:
    """`formats` (MAIN_FORMATS, OLDER_FORMATS) as the form offers them: without those whose
    option (FORMAT_UNLOCKS) `unlock` does not name, but for `sent`, the format of a refused form,
    which keeps its option so the form shows what was sent."""
    return tuple(fmt for fmt in formats
                 if fmt == sent or FORMAT_UNLOCKS.get(fmt, None) in (None, *unlock))
# The token limits of [enrich] the language model's fold "Advanced" has, each with the core's
# default (an unset key is that).
TOKEN_KEYS = ("max_output_tokens", "max_input_tokens")
TOKEN_DEFAULTS = {key: getattr(EnrichConfig, key) for key in TOKEN_KEYS}
# The tag file the form "Tags" writes, in the instance's folder (spec §5.8).
TAGS_FILE = "tags.txt"
# The page counts a source's files on every load: it stops at COUNT_LIMIT files ("more than"), and
# skips the count of a recursive pattern once it has searched WALK_LIMIT folders (a mistyped
# path such as the home folder).
COUNT_LIMIT = 10000
WALK_LIMIT = 10000


def instance_folder(name: str) -> str:
    """The folder of the instance a source named `name` (its source name: [[sources]] `name`,
    else its format) of a format other than READ_IN_PLACE reads (created on saving): its files
    come by upload (or its fetch) only and are gone once a run has read them."""
    return f"knowledge/{name}"


def in_instance_folder(name: str, fmt: str, path: str) -> bool:
    """Whether the source named `name` of format `fmt` at `path` (as written in spine.toml) reads
    its folder of the instance (instance_folder), not one of a READ_IN_PLACE format: the pages
    show no folder for it, since its files are there only until the next run has read them."""
    return fmt not in READ_IN_PLACE and path == instance_folder(name)


def source_key_name(name: str) -> str:
    """The secret file of the API key of the source named `name` (a source that fetches its
    exports: [[sources]] api_key_file)."""
    return f"source-{name}-api-key"


def wiki_token_name(name: str) -> str:
    """The secret file of the forge token of the wiki connection [wikis.`name`]."""
    return f"wiki-{name}-token"


def hindsight_key_name(name: str) -> str:
    """The secret file of the key of the Hindsight connection [hindsight.`name`]."""
    return f"hindsight-{name}-key"


@dataclass(frozen=True)
class SourceForm:
    index: int              # its place among the [[sources]] entries, from 0
    path: str               # as written in spine.toml
    format: str
    name: str               # its source name: `name` as written, else its format
    resolved: Path | None   # a relative path against the config's folder, where the CLI runs;
                            # None when its ~ cannot be expanded (anchored)
    exists: bool
    files: int | None       # the files its format's files_glob finds (at most COUNT_LIMIT);
                            # None when unknown or not counted (WALK_LIMIT)
    files_more: bool        # there are more than `files` (COUNT_LIMIT) files
    upload_dir: bool        # whether `resolved` is a folder files can be added to (not one of
                            # a READ_IN_PLACE format)
    patterns: tuple[str, ...]   # the format's file_patterns; () for one the core does not know
    in_instance: bool       # in_instance_folder: the page shows no folder for it
    consumes: bool = False  # its format's `consume`: each run removes the files it read, so an
                            # empty folder is how a run leaves it; False for an unknown format
    # A source that fetches its exports: its `url` ("" without one, an upload-only source, and
    # when it holds an "@"), and whether its API key is set (_secret: by the form's file
    # source_key_name, a file or variable written by hand), `key_env` the variable.
    url: str = ""
    key_set: bool = False
    key_env: str | None = None

    @property
    def pattern(self) -> str:
        """The patterns as the page names them, one after the other; "" without one."""
        return ", ".join(self.patterns)

    def takes(self, name: str) -> bool:
        """Whether a file `name` directly in the source's folder is one of the source's."""
        return name_matches(name, self.patterns)


@dataclass(frozen=True)
class EnrichForm:
    base_url: str           # "" when absent, or when it holds a user or password
    model: str
    language: str
    tags: str               # the tag file as written in [enrich]
    key_set: bool
    key_env: str | None     # an api_key_env written by hand
    thinking_off: bool      # extra_body holds a way to turn thinking off (holds_way)
    # The sampling parameters (SAMPLING_KEYS) [enrich] sets, as written; an unset one is absent.
    sampling: dict | None = None
    # The token limits (TOKEN_KEYS: max_output_tokens, max_input_tokens) [enrich] sets, as
    # written; an unset one is absent.
    tokens: dict | None = None
    # The sampling parameters [enrich.strict] sets (the strict mode), as written.
    strict: dict | None = None


@dataclass(frozen=True)
class WikiForm:
    """A wiki sink: its [sinks.<name>], with the remote of the connection [wikis.<name>] its
    `wiki` names (web_url, forge, branch, the token): all of them empty for a local
    wiki, which names none (or one that is not there)."""
    name: str
    web_url: str            # "" when absent, or when it holds a user or password
    branch: str             # as written ("" when absent)
    language: str           # "" means [enrich] language
    repo: str
    repo_exists: bool
    key_set: bool
    key_env: str | None     # a token_env written by hand
    # With a forge: the branch it pushes to (DEFAULT_BRANCH when absent). None without a forge
    # (it publishes nowhere).
    publish_branch: str | None = None
    approval: str = "auto"
    tags: tuple[str, ...] = ()       # the tags it takes; () takes every chat
    include_untagged: bool = False
    # Its forge, the key its connection's forge names ("forgejo", "gitlab"; one the core does
    # not know as written), None without one: the app's forms edit only wikis with a forge.
    forge: str | None = None
    # Whether this instance builds its topic pages: as its working copy's _meta/wiki.toml says
    # (builds_pages with the top-level author); before that file exists as `spine wiki init`
    # writes it: pages, but not for the home wiki without a forge (the app sets it up without).
    pages: bool = True
    # Its working copy's _meta/wiki.toml (who maintains it, what it accepts, pages, agents), read
    # only; None without one (or without a working copy), and for one that cannot be read or
    # used, whose reason is `settings_error` (the core's, in English: it names the file).
    settings: wiki_settings.WikiSettings | None = None
    settings_error: str = ""
    # The top-level author is the maintainer `settings` names: the app offers to change them.
    maintains: bool = False
    # The thresholds of its topic pages (PAGE_RULE_KEYS) it sets, as written; an unset one is
    # absent.
    page_rules: dict | None = None
    home: bool = False               # home = true as written: the home wiki the app set up
    # With a `tags` filter: the tags of this wiki's own _meta/tags.txt the filter lacks.
    missing_tags: tuple[str, ...] = ()
    # The tags of `tags` in no tag list (stale_tags); () while the effective list is unknown.
    # Both () for the home wiki: its filter exists only by hand, the app never edits it.
    stale_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class HindsightForm:
    """A Hindsight sink: its [sinks.<name>], with the server of the connection
    [hindsight.<name>] its `hindsight` names (url, the key)."""
    name: str
    url: str                # the connection's; "" when absent, or when it holds a user or password
    bank: str
    content: str            # "chat" or "summary" (as written; "chat" when absent)
    approval: str
    with_author: bool
    key_set: bool
    key_env: str | None     # a token_env written by hand
    tags: tuple[str, ...] = ()       # the tags it takes; () takes every chat
    include_untagged: bool = False
    stale_tags: tuple[str, ...] = ()   # as WikiForm.stale_tags
    create_bank: bool = True           # false only as written: create_bank = false
    async_sources: tuple[str, ...] = ()   # its str entries as written; () without the key


@dataclass(frozen=True)
class SettingsView:
    # load_config's message (a CodedText holding its coded message), or that the file is no
    # TOML/UTF-8
    config_error: str | None
    app_error: str | None         # why [app] is unusable (read_app_settings): every save of a
                                  # form is refused then, unless it repairs [app]
    editable: bool                # tomllib could parse it
    sources: tuple[SourceForm, ...]
    enrich: EnrichForm | None
    tags_text: str                # the text of the form's tag file (TAGS_FILE), "" without one
    tag_count: int | None         # the tags of the effective list (tag_names); None without
                                  # one: no tag file, or the core refuses a list
    tag_names: tuple[str, ...] | None   # those tags, in the order of the merge (tag_names); None
                                        # as tag_count: the sinks' tag filter is locked then
    tags_elsewhere: str | None    # [enrich] tags as written, when it names another file (by hand)
    wiki: WikiForm | None         # the home wiki
    other_wikis: tuple[WikiForm, ...]   # the other wiki sinks, in the order of spine.toml (all
                                        # of them while the core finds no home wiki)
    hindsight: tuple[HindsightForm, ...]
    author: str                   # the top-level author, "" without one
    author_email: str             # the top-level author_email, "" without one
    batch: int
    # (sink name, its tags) per wiki whose _meta/tags.txt brings tags, in spine.toml order.
    wiki_tags: tuple[tuple[str, tuple[str, ...]], ...] = ()
    tag_warnings: tuple[Message, ...] = ()    # the core's warnings on the wikis' lists (coded)
    tag_error: Message | None = None      # why the core has no effective list (EffectiveTags
                                          # .error, coded): the own list, or the home wiki's
    own_tags_valid: bool = False          # the form's tag file alone is a valid list: a
                                          # tag_error is then the home wiki's
    # (tag, ((label, hint), ...)) per tag of the effective list that the lists describe in
    # more than one way; label None for the own list (the tag file), else the wiki's sink name
    # (which may be "own" too), in merge order.
    hint_conflicts: tuple[tuple[str, tuple[tuple[str | None, str], ...]], ...] = ()
    # The raw-file archive ([archive]): its `path` as written, None without the table ("" for a
    # path of the wrong type: the core says what is wrong); the archive is on while there is one.
    archive_path: str | None = None
    archive_size: int | None = None       # bytes below the anchored path (_folder_size); None
                                          # without the table or while the folder is not there
    # Its `ignore`, the names never archived, as written (each item as text); () without the
    # key, the table, or for a value that is no list (the core says what is wrong).
    archive_ignore: tuple[str, ...] = ()
    # The language packs that can be chosen, (id, name), and the broken ones, (id, why), each
    # sorted by id (list_packs of the own packs' folder LANGUAGES_DIR next to spine.toml); while
    # that folder is a file or cannot be read, neither: `languages_error` says why (_languages).
    languages: tuple[tuple[str, str], ...] = ()
    broken_languages: tuple[tuple[str, str], ...] = ()
    languages_error: str | None = None


def read_settings(instance: Instance) -> SettingsView:
    """What the settings page shows of `instance`. `config_error` is the core's message for a
    spine.toml it rejects, or why the file cannot be read, is no UTF-8 text or no TOML; in the
    last cases the view is empty and not `editable`. Values are taken as written, a value of
    the wrong type as absent; a URL that may hold a user or password shows as "" (the core
    refuses it, and the page must not show it): web_url, base_url and url with an "@"."""
    config_path = instance.config_path
    try:
        text = config_path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        text = ""                           # the forms start an empty spine.toml
    except UnicodeDecodeError:
        return _unreadable(coded_text(Message("config.not_utf8", {"path": config_path})),
                           config_path.parent)
    except OSError as exc:
        return _unreadable(coded_text(Message("config.unreadable",
                                              {"path": config_path, "why": os_reason(exc)})),
                           config_path.parent)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return _unreadable(coded_text(Message("config.invalid_toml",
                                              {"path": config_path, "why": exc})),
                           config_path.parent)
    app = app_settings_of(data)             # of the text read here: the file once
    config_error = None
    try:
        load_config(config_path)
    except ConfigError as exc:
        config_error = coded_text(exc.message)
    config_dir = config_path.parent
    entries = data.get("sources")
    sources = tuple(_source(i, entry, instance)
                    for i, entry in enumerate(entries if isinstance(entries, list) else ()))
    enrich = data.get("enrich")
    enrich = enrich if isinstance(enrich, dict) else None
    sinks = _named(data, "sinks")
    connections = {key: _named(data, key) for key in CONNECTIONS.values()}
    wikis = [(name, s) for name, s in sinks.items() if s.get("provider") == "wiki"]
    home = _home_wiki(wikis)
    effective = _effective_tags(wikis, config_dir)
    names = None if effective.tags is None else effective.tags.names
    archive = data.get("archive")
    archive_path = _str(archive, "path") if isinstance(archive, dict) else None
    ignore = archive.get("ignore") if isinstance(archive, dict) else None
    return SettingsView(
        config_error=config_error, app_error=app.error, editable=True, sources=sources,
        enrich=None if enrich is None else _enrich(enrich, instance),
        tags_text=_tags_text(config_dir), tag_count=None if names is None else len(names),
        tag_names=names,
        tags_elsewhere=_tags_elsewhere(enrich, config_dir),
        wiki=None if home is None else _wiki(*home, connections, instance, effective,
                                             is_home=True, author=_str(data, "author")),
        other_wikis=tuple(_wiki(*w, connections, instance, effective, is_home=False,
                                author=_str(data, "author"))
                          for w in wikis if w is not home),
        hindsight=tuple(_hindsight(name, s, connections, instance, effective)
                        for name, s in sinks.items() if s.get("provider") == "hindsight"),
        author=_str(data, "author"),
        author_email=_str(data, "author_email"),
        batch=app.enrich_batch,
        # sources[0] is the own list (any sources are), the rest the wikis' (a wiki sink may be
        # named "own" too).
        wiki_tags=tuple((s.label, s.tags.names) for s in effective.sources[1:]),
        tag_warnings=effective.warnings,
        tag_error=effective.error,
        own_tags_valid=read_effective_tags(config_dir / TAGS_FILE, []).error is None,
        hint_conflicts=_hint_conflicts(effective),
        archive_path=archive_path,
        archive_size=_folder_size(anchored(archive_path or "", config_dir)),
        archive_ignore=tuple(str(n) for n in ignore) if isinstance(ignore, list) else (),
        **_languages(config_dir))


def _unreadable(message: str, config_dir: Path) -> SettingsView:
    """The view of a spine.toml that cannot be read, is no UTF-8 text or no TOML: `message` is
    the core's and [app]'s error alike (as read_app_settings has it), the forms empty and
    locked; the language packs of `config_dir` as ever."""
    return SettingsView(config_error=message, app_error=message, editable=False, sources=(),
                        enrich=None, tags_text="", tag_count=None, tag_names=None,
                        tags_elsewhere=None, wiki=None, other_wikis=(), hindsight=(), author="",
                        author_email="", batch=DEFAULT_ENRICH_BATCH, **_languages(config_dir))


def _languages(config_dir: Path) -> dict:
    """The fields of SettingsView on the language packs, of the own packs' folder LANGUAGES_DIR
    in `config_dir` (list_packs): the packs that can be chosen (id, name) and the broken ones
    (id, why); while that folder is a file or cannot be read, none of either and
    `languages_error` the core's why (PackList.folder_error: the page names the folder)."""
    listed = list_packs(config_dir / LANGUAGES_DIR)
    return dict(languages=tuple((pack.id, pack.name) for pack in listed.packs),
                broken_languages=listed.broken, languages_error=listed.folder_error)


def _named(data: dict, key: str) -> dict[str, dict]:
    """The tables [`key`.<name>] of spine.toml as read (`data`: the sinks, the connections), by
    name in the order of the file; a value of the wrong type as absent."""
    tables = data.get(key)
    if not isinstance(tables, dict):
        return {}
    return {name: table for name, table in tables.items() if isinstance(table, dict)}


def _connection(provider: str, sink: dict, connections: dict[str, dict[str, dict]]
                ) -> tuple[str, dict]:
    """(name, table) of the connection the sink table `sink` of `provider` names by its key
    `provider` (`wiki`, `hindsight`; CONNECTIONS): ("", {}) when it names none, the table {}
    when it names one that is not there (the core refuses that)."""
    name = _str(sink, provider)
    return name, connections[CONNECTIONS[provider]].get(name, {}) if name else {}


def _str(table: dict, key: str, default: str = "") -> str:
    value = table.get(key)
    return value if isinstance(value, str) else default


def _url(table: dict, key: str) -> str:
    """A URL of `table` for the page (masked_url)."""
    return masked_url(_str(table, key))


def masked_url(value: str) -> str:
    """A URL as a page shows it or fills it in again: "" when it holds an "@" (a user or
    password, maybe)."""
    return "" if "@" in value else value


def anchored(value: str, config_dir: Path) -> Path | None:
    """A path of spine.toml (`value`, as written) as the core anchors it (anchor_path); None for
    "" and when its ~ cannot be expanded (the core refuses that value): a path that is not
    there."""
    if not value:
        return None
    try:
        return Path(anchor_path(value, config_dir))
    except ConfigError:
        return None


def non_empty_file(path: Path) -> bool:
    """Whether `path` is a file that is there and not empty."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def named_file_is_set(value: object, config_dir: Path) -> bool:
    """Whether a `…_file` value of spine.toml (`value`, as written) names a file that is there and
    not empty."""
    path = anchored(value, config_dir) if isinstance(value, str) else None
    return path is not None and non_empty_file(path)


def _secret(table: dict, key: str, form_file: str, instance: Instance) -> tuple[bool, str | None]:
    """(set, env) of the secret `key` (api_key, token) of `table`: set when `<key>_file` names a
    file that is there and not empty, when `<key>_env` names a variable (by hand), or when the
    file the form would write (secrets/`form_file`) is there and not empty."""
    env = _str(table, f"{key}_env") or None
    is_set = (env is not None
              or named_file_is_set(table.get(f"{key}_file"), instance.config_path.parent)
              or non_empty_file(instance.secrets_dir / form_file))
    return is_set, env


def _source(index: int, entry: object, instance: Instance) -> SourceForm:
    entry = entry if isinstance(entry, dict) else {}
    path, fmt = _str(entry, "path"), _str(entry, "format")
    name = _str(entry, "name") or fmt
    resolved = anchored(path, instance.config_path.parent)
    normalizer = NORMALIZERS.get(fmt)
    is_dir = _is_dir(resolved)
    files, more = None, False
    if is_dir and normalizer is not None:
        files, more = _count_files(resolved, file_patterns(normalizer))
    elif resolved is not None and os.path.isfile(resolved):
        files = 1
    key_set, key_env = _secret(entry, "api_key", source_key_name(name), instance)
    return SourceForm(index=index, path=path, format=fmt, name=name, resolved=resolved,
                      exists=resolved is not None and os.path.exists(resolved), files=files,
                      files_more=more,
                      upload_dir=is_dir and fmt not in READ_IN_PLACE,
                      patterns=file_patterns(normalizer) if normalizer else (),
                      in_instance=in_instance_folder(name, fmt, path),
                      consumes=getattr(normalizer, "consume", False),
                      url=_url(entry, "url"), key_set=key_set, key_env=key_env)


def _count_files(folder: Path, patterns: tuple[str, ...]) -> tuple[int | None, bool]:
    """(n, more): the regular files below `folder` that the format's `patterns` find, as the
    core's ingest finds them (upper and lower case as the system has them; a flat name pattern, or
    `**/<name pattern>`, which searches every folder below and follows no symlink to a folder), but
    never more than COUNT_LIMIT: (COUNT_LIMIT,
    True) when there are more. (None, False) once a recursive search has passed WALK_LIMIT
    folders, and for a pattern of another shape. Folders and entries that cannot be read are
    passed over (`spine check --sources` names them)."""
    recursive = any(pattern.startswith("**/") for pattern in patterns)
    names = [pattern.removeprefix("**/") for pattern in patterns]
    if any("/" in name for name in names):
        return None, False
    n, folders, pending = 0, 0, [folder]
    while pending:
        folders += 1
        if folders > WALK_LIMIT:
            return None, False
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if recursive and entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif any(fnmatch(entry.name, name) for name in names) and entry.is_file():
                            n += 1
                            if n > COUNT_LIMIT:
                                return COUNT_LIMIT, True
                    except OSError:
                        continue
        except OSError:
            continue
    return n, False


def _folder_size(folder: Path | None) -> int | None:
    """The bytes of the regular files below `folder`, every folder searched, no symlink followed
    (Spine writes none into the archive); None when `folder` is None or no folder (not there
    yet: the first run that archives makes it). Folders and entries that cannot be read are
    passed over: the size on the card is a hint, never a reason to fail the page."""
    if not _is_dir(folder):                 # any OSError is "no folder" here
        return None
    size, pending = 0, [folder]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return size


def _enrich(table: dict, instance: Instance) -> EnrichForm:
    key_set, key_env = _secret(table, "api_key", ENRICH_KEY_NAME, instance)
    return EnrichForm(base_url=_url(table, "base_url"), model=_str(table, "model"),
                      language=_str(table, "language", DEFAULT_LANGUAGE),
                      tags=_str(table, "tags"),
                      key_set=key_set, key_env=key_env,
                      thinking_off=_thinking_off(table, instance.config_path.parent),
                      sampling={key: table[key] for key in SAMPLING_KEYS if key in table},
                      tokens={key: table[key] for key in TOKEN_KEYS if key in table},
                      strict=_strict(table))


def _strict(table: dict) -> dict:
    """The sampling parameters of [enrich.strict] as written; {} without it (or not a table)."""
    strict = table.get("strict")
    if not isinstance(strict, dict):
        return {}
    return {key: strict[key] for key in SAMPLING_KEYS if key in strict}


def thinking_ways(enrich: dict, config_dir: Path) -> list[ThinkingWay]:
    """The ways to turn thinking off for the [enrich] table `enrich` (as written) of the
    spine.toml in `config_dir`: those of the list its `thinking_off` names, anchored as the core
    anchors it, else the shipped list. A `thinking_off` that is no path (the core refuses it)
    counts as none. Raises load_ways's ValueError on a list that cannot be read (also when its
    ~ cannot be expanded: then its argument is the core's config.no_home, a CodedText)."""
    path = enrich.get("thinking_off")
    if not isinstance(path, str) or not path.strip():
        return load_ways(None)
    try:
        return load_ways(Path(anchor_path(path, config_dir)))
    except ConfigError as exc:
        raise ValueError(coded_text(exc.message)) from None


def _thinking_off(enrich: dict, config_dir: Path) -> bool:
    """Whether extra_body of `enrich` holds one of the ways to turn thinking off (holds_way);
    False without a table there, or when the list of ways cannot be read."""
    extra_body = enrich.get("extra_body")
    if not isinstance(extra_body, dict):
        return False
    try:
        return holds_way(extra_body, thinking_ways(enrich, config_dir)) is not None
    except ValueError:
        return False


def thinking_off(config_path: Path) -> bool:
    """Whether [enrich] of the spine.toml at `config_path` turns the model's thinking off
    (_thinking_off); False when the file cannot be read."""
    try:
        enrich = tomllib.loads(config_path.read_text(encoding="utf-8")).get("enrich")
    except (OSError, ValueError):           # no UTF-8 text and no TOML are ValueErrors
        return False
    return isinstance(enrich, dict) and _thinking_off(enrich, config_path.parent)


def _tags_text(config_dir: Path) -> str:
    """The text of the form's tag file; "" without one, or when it cannot be read as UTF-8.
    It is read whether [enrich] names it or not: the tags come first when setting up."""
    try:
        return (config_dir / TAGS_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def tag_names(config_path: Path) -> tuple[str, ...] | None:
    """The tags of the effective list of the spine.toml `config_path` (_effective_tags), in the
    order of the merge: what a sink's tag filter (`tags`) may name in the forms. The wikis come
    from the raw TOML; a file that cannot be read or is no TOML names none (the own list alone).
    None without the form's tag file, or when the core refuses a list (read_effective_tags)."""
    try:
        data = tomllib.loads(config_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        data = {}
    wikis = [(name, s) for name, s in _named(data, "sinks").items()
             if s.get("provider") == "wiki"]
    effective = _effective_tags(wikis, config_path.parent)
    return None if effective.tags is None else effective.tags.names


def _effective_tags(wikis: list[tuple[str, dict]], config_dir: Path) -> EffectiveTags:
    """The core's effective tag list (read_effective_tags) for the wiki sinks `wikis` ((name,
    table as written), in spine.toml order) of the spine.toml in `config_dir`: the form's tag
    file as the own list, the working copy of each wiki that names a `repo`, anchored as the
    core anchors it (a `repo` whose ~ cannot be expanded as none: the core refuses it), the
    home wiki as _home_wiki finds it."""
    home = _home_wiki(wikis)
    repos = ((w, anchored(_str(w[1], "repo"), config_dir)) for w in wikis)
    return read_effective_tags(config_dir / TAGS_FILE,
                               [(w[0], repo, w is home)
                                for w, repo in repos if repo is not None])


def _hint_conflicts(effective: EffectiveTags
                    ) -> tuple[tuple[str, tuple[tuple[str | None, str], ...]], ...]:
    """(tag, ((label, hint), ...)) per tag of the effective list for which the merge kept more
    than one distinct hint: every (label, hint) the lists give it, in the order of the lists.
    The own list is sources[0] and labelled None (a wiki sink may be named "own")."""
    if effective.tags is None:
        return ()
    conflicts = []
    for tag, hints in zip(effective.tags.names, effective.tags.hints, strict=True):
        if len(hints) > 1:
            conflicts.append((tag, tuple(
                (None if i == 0 else source.label, hint)
                for i, source in enumerate(effective.sources)
                for hint in dict(zip(source.tags.names, source.tags.hints)).get(tag, ()))))
    return tuple(conflicts)


def _tags_elsewhere(enrich: dict | None, config_dir: Path) -> str | None:
    """[enrich] tags as written, when it names another file than the form's TAGS_FILE."""
    tags = _str(enrich or {}, "tags")
    if not tags:
        return None
    path = anchored(tags, config_dir)
    try:
        same = path is not None and path.resolve() == (config_dir / TAGS_FILE).resolve()
    except (OSError, RuntimeError, ValueError):
        same = False
    return None if same else tags


def _is_dir(path: Path | None) -> bool:
    return path is not None and os.path.isdir(path)


def _home_wiki(wikis: list[tuple[str, dict]]) -> tuple[str, dict] | None:
    """The home wiki's (name, table) as the core finds it (home_of)."""
    return home_of(wikis, lambda wiki: wiki[1].get("home") is True)


def _wiki_settings(repo: Path | None, author: str, *, local_home: bool) -> dict:
    """The WikiForm keys of the _meta/wiki.toml of the wiki whose working copy is `repo` (None:
    no path), for the top-level `author` ("" without one): `settings` and `settings_error` as
    read, `maintains`, and `pages`; `local_home`: it is the home wiki without a forge, which the app sets up without pages
    (spine_app.home_wiki)."""
    try:
        settings = None if repo is None else wiki_settings.read_settings(repo)
    except (wiki_settings.WikiSettingsError, OSError, UnicodeDecodeError) as exc:
        # The sink refuses it, and builds no pages; spine check says why as well.
        return dict(pages=False, settings_error=str(exc))
    if settings is None:
        return dict(pages=not local_home)
    return dict(settings=settings, maintains=bool(author) and settings.maintainer == author,
                pages=wiki_settings.builds_pages(settings, author or None))


def _wiki(name: str, table: dict, connections: dict[str, dict[str, dict]], instance: Instance,
          effective: EffectiveTags, *, is_home: bool, author: str) -> WikiForm:
    """The form of the wiki sink [sinks.`name`] `table`, with its connection's remote
    (_connection; `connections` by top-level key, then by name); `is_home`: it is the home wiki
    (_home_wiki), whose filter the app never edits (no missing or stale tags). The token is
    the connection's, its form file named after the connection. `author` is the top-level one
    ("" without one): whether it maintains the wiki and this instance builds its pages
    (_wiki_settings)."""
    connection_name, connection = _connection("wiki", table, connections)
    key_set, key_env = _secret(connection, "token", wiki_token_name(connection_name or name),
                               instance)
    repo = _str(table, "repo")
    language = _str(table, "language")
    branch = _str(connection, "branch")
    routing = _routing(table)
    forge = connection.get("forge") if isinstance(connection.get("forge"), str) else None
    settings = _wiki_settings(anchored(repo, instance.config_path.parent), author,
                              local_home=is_home and forge is None)
    # The core's default, as load_config's.
    publish_branch = (branch or DEFAULT_BRANCH) if forge is not None else None
    return WikiForm(name=name, web_url=_url(connection, "web_url"),
                    branch=branch,
                    language=language, repo=repo,
                    repo_exists=_is_dir(anchored(repo, instance.config_path.parent)),
                    key_set=key_set, key_env=key_env,
                    publish_branch=publish_branch,
                    approval=_str(table, "approval", "auto"), forge=forge,
                    **settings,
                    page_rules={key: table[key] for key in PAGE_RULE_KEYS if key in table},
                    home=table.get("home") is True,
                    missing_tags=() if is_home else _missing_tags(name, routing["tags"],
                                                                  effective),
                    stale_tags=() if is_home else stale_tags(routing["tags"], effective.tags),
                    **routing)


def _missing_tags(name: str, tags: tuple[str, ...], effective: EffectiveTags
                  ) -> tuple[str, ...]:
    """The tags of the wiki sink `name`'s own _meta/tags.txt (its list among the effective
    list's sources) that its `tags` filter lacks; () without a filter (it takes every tag)."""
    if not tags:
        return ()
    own = next((s.tags.names for s in effective.sources[1:] if s.label == name), ())
    return tuple(tag for tag in own if tag not in tags)


def _hindsight(name: str, table: dict, connections: dict[str, dict[str, dict]],
               instance: Instance, effective: EffectiveTags) -> HindsightForm:
    """The form of the Hindsight sink [sinks.`name`] `table`, with its connection's server
    (_connection), as _wiki."""
    connection_name, connection = _connection("hindsight", table, connections)
    key_set, key_env = _secret(connection, "token", hindsight_key_name(connection_name or name),
                               instance)
    routing = _routing(table)
    return HindsightForm(name=name, url=_url(connection, "url"), bank=_str(table, "bank"),
                         content=_str(table, "content", "chat"),
                         create_bank=table.get("create_bank") is not False,
                         async_sources=_strings(table.get("async_sources")),
                         approval=_str(table, "approval", "auto"), key_set=key_set,
                         key_env=key_env,
                         with_author=table.get("with_author") is True,
                         stale_tags=stale_tags(routing["tags"], effective.tags), **routing)


def _strings(value) -> tuple[str, ...]:
    """The str entries of a list as written, () for anything else (the core refuses it)."""
    return tuple(item for item in value if isinstance(item, str)) if isinstance(value, list) else ()


def _routing(table: dict) -> dict:
    """The keys of a [sinks.<name>] that say which chats it takes, as written: `tags` (its str
    entries) and `include_untagged` (true only as a bool)."""
    tags = table.get("tags")
    return dict(tags=tuple(tag for tag in tags if isinstance(tag, str))
                if isinstance(tags, list) else (),
                include_untagged=table.get("include_untagged") is True)
