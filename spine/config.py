# spine/config.py
from __future__ import annotations

import math
import re
import tomllib
import urllib.parse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from spine.errtext import os_reason
from spine.messages import CodedError
from spine.normalizer import NORMALIZERS
from spine.probe import url_problem
from spine.wiki.forge import DEFAULT_BRANCH, DEFAULT_MODE, DEFAULT_PUSH_ATTEMPTS, MODES, clone_url
from spine.wiki.forges import FORGES
from spine.wiki.language import (DEFAULT_LANGUAGE, LANGUAGES_DIR, BrokenPack, UnknownPack,
                                 find_pack)


class ConfigError(CodedError):
    """Raised on a missing or malformed spine.toml: a coded message (`config.*` of
    spine.messages.CODES) with its parameters, whose str() is its English text."""


# The SSOT file when spine.toml sets no `db`: below the config's folder (load_config), without a
# spine.toml below the current folder (the CLI).
DEFAULT_DB = "knowledge/spine.db"


# What a Hindsight sink sends its bank (SinkConfig.content): the chat itself ("chat") or its
# summary, the chat file of the home wiki ("summary").
CONTENTS = ("chat", "summary")
# config.not_a_choice names two choices (_choice): each choice of a sink's key has two.
assert len(CONTENTS) == len(MODES) == 2, "config.not_a_choice names two choices"
# The sources of the chats' events (a normalizer's `source`), sorted: what a Hindsight sink's
# async_sources may name. Not always the format name: claude-chat-export files give claude-chat.
EVENT_SOURCES = tuple(sorted({normalizer.source for normalizer in NORMALIZERS.values()}))
# Whether a wiki writes its pages when its [sinks.<name>] names no maintain_pages (load_config
# fills it in).
DEFAULT_MAINTAIN_PAGES = True
# How old a chat may be (days from its chat_date to today) for its facts to reach a facts sink's
# inbox when its [sinks.<name>] names no max_chat_age_days (load_config fills it in).
DEFAULT_MAX_CHAT_AGE_DAYS = 30


@dataclass(frozen=True)
class SourceEntry:
    path: str                             # as written in spine.toml
    format: str
    # What ingest and check read: `path` anchored like every path of the config (~ expanded, a
    # relative one below the config's folder).
    resolved: str
    # The source name: its `name`, else its format; unique over all sources (SOURCE_NAME). Not
    # the source of its events (the normalizer's), which sinks and routing compare.
    name: str
    # Where a source that fetches its exports reads them from (the instance's base URL; None: an
    # upload-only source), where its key is (never the key itself; a file anchored like `path`)
    # and the fetch's timeout in seconds (None: the fetch's default); spine.ingest.FetchSettings.
    url: str | None = None
    api_key_env: str | None = None
    api_key_file: str | None = None
    timeout: float | None = None


@dataclass(frozen=True)
class SinkConfig:
    name: str                             # its [sinks.<name>]; selects it via `sync --sink NAME`
    provider: str                         # a key of SINK_PROVIDER_KEYS
    base_url: str | None = None
    bank: str | None = None
    connection: str | None = None         # wiki, facts, hindsight: the connection its `wiki` or
                                          # `hindsight` names (CONNECTIONS); None for a wiki
                                          # without one
    # A secret never stands in spine.toml: hindsight and radar name where their key is.
    api_key_env: str | None = None        # the api_key's environment variable ...
    api_key_file: str | None = None       # ... or file, anchored to the config's directory
    api_key: str | None = None            # the key itself: set by spine.wiring, not load_config
    async_sources: tuple[str, ...] = ()   # source names projected async (e.g. ("claude-code",))
    timeout: float | None = None          # per-upsert HTTP timeout (s); None: the sink's default
    tags: tuple[str, ...] = ()            # the sink's include-filter; empty = no filter
    include_untagged: bool = False        # with a filter: also push docs that ended up untagged
    approval: str = "auto"                # "auto" | "manual" (only approved chats reach the sink)
    with_author: bool = False             # render the top-level Config.author into each document
    content: str | None = None            # hindsight: what the bank gets, of CONTENTS; None: chat
    create_bank: bool = True              # hindsight: false = a sync never creates a missing bank
    repo: str | None = None               # wiki, facts: the git repo (a facts sink's: its clone of
                                          # the facts wiki), anchored to the config's directory
    wiki_rules: dict = field(default_factory=dict)   # wiki: the thresholds given (Rules keywords)
    page_prompt: str | None = None        # wiki: the prompt that writes a page, anchored like repo
    split_prompt: str | None = None       # wiki: the prompt that splits a page, anchored like repo
    language: str | None = None           # wiki: its language pack's id; None: wiki_language
    page_rules: dict = field(default_factory=dict)   # wiki: page thresholds (PageRules keywords)
    # The wiki's remote, from the connection [wikis.<name>] its `wiki` names (None for a local
    # wiki), and its switches (WIKI_FORGE_KEYS): None when absent, but load_config gives every
    # wiki its effective maintain_pages (DEFAULT_MAINTAIN_PAGES) and a wiki with a connection its
    # effective branch, mode and push_attempts (DEFAULT_BRANCH, DEFAULT_MODE and
    # DEFAULT_PUSH_ATTEMPTS of spine/wiki/forge.py) where neither table names them.
    forge: str | None = None              # wiki: a key of spine.wiki.forges.FORGES
    web_url: str | None = None            # wiki: the repo's page on the forge (FORGES)
    clone_url: str | None = None          # wiki: clone_url(web_url); origin must be exactly it
    branch: str | None = None             # wiki: the forge's branch it pulls and publishes
    mode: str | None = None               # wiki: "direct_write" | "pr_only"
    token_env: str | None = None          # wiki: the forge token's environment variable ...
    token_file: str | None = None         # ... or file, anchored to the config's directory
    maintain_pages: bool | None = None    # wiki: false = write chat files only
    home: bool | None = None              # wiki: true = the home wiki (see home_wiki)
    push_attempts: int | None = None      # wiki: pushes in all while the forge's branch moves on
    # facts: the oldest chat (in days before today) whose facts go into the inbox, and the age at
    # which an entry leaves it; load_config gives every facts sink DEFAULT_MAX_CHAT_AGE_DAYS
    # where its table names none. A facts sink takes forge, web_url, clone_url, branch and its
    # token's source from its connection as a wiki does; mode and push_attempts stay None.
    max_chat_age_days: int | None = None


# The sampling parameters of [enrich] (EnrichConfig), each sent top-level in every request of
# the language model only when set: an unset one is the server's default (vLLM: the model's
# generation_config.json). Per key its range (_sampling): low, high, whether low itself is
# allowed; top_k is a whole number from 0 (0: every token). top_k, min_p and repetition_penalty
# are no fields of OpenAI's API; vLLM takes them top-level, other servers may refuse them.
SAMPLING_RANGES = {
    "temperature": (0.0, 2.0, True),
    "top_p": (0.0, 1.0, False),
    "min_p": (0.0, 1.0, True),
    "presence_penalty": (-2.0, 2.0, True),
    "repetition_penalty": (0.0, 2.0, False),
}
SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "presence_penalty",
                 "repetition_penalty")
# The LLM's modes: "standard", the sampling of [enrich] (the enrichment, the topic pages), and
# "strict", that of [enrich.strict] (the facts sink: exact text, no penalty on repeating it).
# STRICT_SAMPLING holds where [enrich.strict] sets nothing: a low temperature, not 0 (some models,
# Qwen among them, loop with greedy decoding), no penalties.
LLM_MODES = ("standard", "strict")
STRICT_SAMPLING = {"temperature": 0.2}


@dataclass(frozen=True)
class EnrichConfig:
    base_url: str                     # OpenAI-compatible endpoint, e.g. http://host:4000/v1
    model: str
    tags: str                         # tag-list file, anchored to the config file's directory
    api_key_env: str | None = None    # the api_key's environment variable ...
    api_key_file: str | None = None   # ... or file, anchored like tags
    api_key: str | None = None        # the key itself: set by spine.wiring, not load_config
    language: str = DEFAULT_LANGUAGE  # the id of the language pack of the enrichment's prose;
                                      # structure stays English
    max_input_tokens: int = 100_000   # chats above this (estimated by chars_per_token) are split
    max_output_tokens: int = 8192
    timeout: float = 900.0            # per-call HTTP timeout in seconds
    extra_body: dict = field(default_factory=dict)   # merged into every request; wins
    prompt: str | None = None         # prompt file, anchored like tags; None = shipped default
    merge_prompt: str | None = None   # prompt file for merging the parts of a split chat
    chars_per_token: float = 3.0      # the token estimate: characters per token
    thinking_off: str | None = None   # the ways to turn thinking off (spine.enrich.thinking),
                                      # anchored like tags; None = the shipped list
    # SAMPLING_KEYS: None = not sent, the server's default; extra_body wins over them.
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    min_p: float | None = None
    presence_penalty: float | None = None
    repetition_penalty: float | None = None
    # [enrich.strict]: the sampling parameters it sets (SAMPLING_KEYS), {} without it.
    strict: dict = field(default_factory=dict)

    @property
    def sampling(self) -> dict:
        """The sampling parameters that are set, in the order of SAMPLING_KEYS."""
        return {key: getattr(self, key) for key in SAMPLING_KEYS
                if getattr(self, key) is not None}

    def in_mode(self, mode: str) -> EnrichConfig:
        """This config for the LLM mode `mode` (LLM_MODES): "standard" itself, "strict" with the
        sampling of [enrich.strict] over STRICT_SAMPLING in place of [enrich]'s (nothing of it
        inherited); everything else (address, model, key, extra_body) the same."""
        if mode == "standard":
            return self
        if mode != "strict":
            raise ValueError(f"unknown LLM mode {mode!r}")
        sampling = STRICT_SAMPLING | self.strict
        return replace(self, **{key: sampling.get(key) for key in SAMPLING_KEYS})


@dataclass(frozen=True)
class ArchiveConfig:
    """The raw-file archive ([archive]): every raw file Spine reads, packed with xz below `path`.
    Its presence switches the archive on; without the table it is off."""
    path: str                         # the archive's folder, anchored to the config's directory
    level: int = 6                    # the xz preset, 0-9
    # Glob patterns of file or folder names a folder read in place never archives (.DS_Store);
    # none by default: spine.toml.example and the app write the usual junk in.
    ignore: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    # The SSOT file: load_config anchors it to the config's folder (DEFAULT_DB below it when
    # spine.toml names none); a Config built without a file has DEFAULT_DB as it stands.
    db: str = DEFAULT_DB
    # This instance's author: the name in `author: "spine:<author>"` of a wiki's chat files (a
    # wiki or facts sink needs one) and the author name of every commit spine makes in a wiki;
    # sent by with_author sinks. author_email: the email of those commits (else git's own).
    author: str | None = None
    author_email: str | None = None
    sources: list[SourceEntry] = field(default_factory=list)
    sinks: dict[str, SinkConfig] = field(default_factory=dict)   # by name, in declaration order
    # The connections [wikis.<name>] and [hindsight.<name>] by name, as checked (a relative
    # token_file anchored), whether a sink names them or not: Thalamus may read one no
    # sink uses. Each sink holds the values of the one it names.
    wikis: dict[str, dict] = field(default_factory=dict)
    hindsight: dict[str, dict] = field(default_factory=dict)
    enrich: EnrichConfig | None = None
    archive: ArchiveConfig | None = None  # None: no [archive], nothing is archived
    # The folder of the own language packs (LANGUAGES_DIR next to spine.toml; config_from_text
    # sets it); a Config built without a file has None: the shipped packs only.
    languages: str | None = None


def summary_language(enrich: EnrichConfig | None) -> str:
    """The id of the language pack of the summaries: [enrich] language (`enrich`), else
    DEFAULT_LANGUAGE."""
    return enrich.language if enrich is not None else DEFAULT_LANGUAGE


def wiki_language(wiki: SinkConfig, enrich: EnrichConfig | None) -> str:
    """The id of the language pack of the wiki sink `wiki`: its `language`, else that of the
    summaries (summary_language)."""
    if wiki.language is not None:
        return wiki.language
    return summary_language(enrich)


def chosen_languages(config: Config) -> dict[str, str]:
    """The ids of the language packs `config` chooses, each once, mapped to where it is chosen
    first as a message starts (`[enrich]:`, `[sinks.<name>]:`): [enrich] language (with
    [enrich]), then each wiki sink's (wiki_language, also where its table names none) in
    declaration order."""
    chosen = {}
    if config.enrich is not None:
        chosen[config.enrich.language] = "[enrich]:"
    for sink in config.sinks.values():
        if sink.provider == "wiki":
            chosen.setdefault(wiki_language(sink, config.enrich), f"[sinks.{sink.name}]:")
    return chosen


def home_wiki(config: Config) -> SinkConfig | None:
    """The home wiki, your own, the home of the summaries that every other wiki copies: the wiki
    sink (provider "wiki") with home = true, else the only wiki sink, else None (home_of).
    Among several wiki sinks load_config makes sure exactly one has home = true."""
    wikis = [sink for sink in config.sinks.values() if sink.provider == "wiki"]
    return home_of(wikis, lambda wiki: wiki.home is True)


# T: a wiki sink, as home_of's caller holds it
def home_of[T](wikis: Sequence[T], is_home: Callable[[T], bool]) -> T | None:
    """The home wiki among the wiki sinks `wikis` (SinkConfigs, or the app's raw [sinks.<name>]
    tables): the one `is_home` (home = true), else the only one, else None."""
    return next((wiki for wiki in wikis if is_home(wiki)), wikis[0] if len(wikis) == 1 else None)


def _git_ident(value: str) -> bool:
    """Whether `value` may be a commit's author name or email: not empty, no control character
    (a line break; a NUL cannot even reach its environment), no `<` or `>` (git drops them from
    either, or refuses a name of nothing else). Git may still trim a few characters at the ends
    (quotes, a lone `.`); those are left to it."""
    return bool(value) and not any(c in "<>" or ord(c) < 32 or ord(c) == 127 for c in value)


def is_summary_sink(sink: SinkConfig) -> bool:
    """Whether `sink` is a summary sink: a Hindsight sink with content = "summary", which sends
    the home wiki's chat files instead of the transcripts."""
    return sink.provider == "hindsight" and sink.content == "summary"


def cursor_namespace(sink: SinkConfig) -> str:
    """The namespace the sync cursor and the retry list of `sink` are kept by, beside its
    provider (spine.sink.cursor): a Hindsight sink's connection and bank, `<connection>/<bank>`
    (a bank of the same name on another server is another bank; the Hindsight API takes the
    bare bank), a radar's bank, a wiki's or a facts sink's repo resolved. Never the sink's
    name."""
    if sink.provider == "hindsight":
        return f"{sink.connection}/{sink.bank}"
    if sink.provider in ("wiki", "facts"):
        return str(Path(sink.repo).resolve())
    return sink.bank


def bank_of(sink: SinkConfig) -> tuple[str, ...]:
    """The bank `sink` writes into, (provider, ...where), for the checks across sinks (load_config
    and sync's warning): a Hindsight sink's server address (_server_address of its connection's
    url: two connections to one server share its banks) and bank, a radar's bank, which only
    names its cursor, a wiki's or a facts sink's repo resolved. Two sinks that share a cursor
    (cursor_namespace) always share this bank."""
    if sink.provider == "hindsight":
        return (sink.provider, _server_address(sink.base_url), sink.bank)
    if sink.provider in ("wiki", "facts"):
        return (sink.provider, str(Path(sink.repo).resolve()))
    return (sink.provider, sink.bank)


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _server_address(url: str) -> str:
    """`url` (a checked address http(s)://host[:port][/path]) spelled one way: scheme and host
    lowercase, without its scheme's default port and a trailing slash; the path keeps its case.
    A host name and its IP address stay two addresses."""
    parts = urllib.parse.urlsplit(url)
    scheme, host, port = parts.scheme.lower(), parts.hostname or "", parts.port
    if ":" in host:
        host = f"[{host}]"                           # an IPv6 address
    if port is not None and port != _DEFAULT_PORTS.get(scheme):
        host += f":{port}"
    return f"{scheme}://{host}{parts.path.rstrip('/')}"


# The keys each table may hold: exactly what the parser below reads. Anything else is an error, so
# a misspelled key (`aproval`, or `approval` that TOML put into a following [enrich]) can never
# silently fall back to a default.
_TOP_LEVEL_KEYS = frozenset({
    "db", "author", "author_email", "sources", "sinks", "wikis", "hindsight", "enrich",
    "archive",
    "app",          # the local app's table (spine_app): the core checks it is a table, not its keys
})
# The [[sources]] keys of a source that fetches its exports (a format whose normalizer has
# `fetch`), in the order config.source_fetch_needs_url looks for one given without `url`.
_FETCH_KEYS = ("url", "api_key_env", "api_key_file", "timeout")
_SOURCE_KEYS = frozenset({"path", "format", "name", *_FETCH_KEYS})
# A source name ([[sources]] `name`): NAME plus "-", since the default name is the format and the
# formats have hyphens (claude-chat-export).
SOURCE_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
# The name of a sink or a connection, the key of its table: the rule Thalamus shares,
# which takes a name unchanged as a source's name and its tools' prefix. The app checks it too.
NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
# The top-level keys of named tables ([<key>.<name>]), with what config.bad_name calls a name of
# each: the connections first, then the sinks that name them.
_NAMED_TABLES = {"wikis": "wiki", "hindsight": "hindsight", "sinks": "sink"}
# The connections: where a wiki or a Hindsight server is, in the form Thalamus reads
# too. A wiki sink names its [wikis.<name>] with `wiki`, a Hindsight sink its [hindsight.<name>]
# with `hindsight` (the provider's name is the key: CONNECTIONS maps it to its top-level key), a
# facts sink the [wikis.<name>] of its facts wiki with `wiki` (CONNECTION_KEY).
# description is Thalamus'; Spine checks it is text and leaves it alone.
WIKI_CONNECTION_KEYS = frozenset({"web_url", "forge", "branch", "token_env", "token_file",
                                  "description"})
HINDSIGHT_CONNECTION_KEYS = frozenset({"url", "token_env", "token_file"})
CONNECTIONS = {"wiki": "wikis", "hindsight": "hindsight"}
# The key that names a sink's connection, by provider: a facts sink names a wiki connection.
CONNECTION_KEY = {"wiki": "wiki", "hindsight": "hindsight", "facts": "wiki"}
# The wiki's file keys: paths, anchored like `db`, read by the CLI.
WIKI_PATH_KEYS = ("repo", "page_prompt", "split_prompt")
# The wiki's connection and switches: `wiki` names its [wikis.<name>]; the rest are SinkConfig
# fields.
WIKI_FORGE_KEYS = ("wiki", "mode", "maintain_pages", "home", "push_attempts")
# What git refuses in a branch name (git check-ref-format --branch): control characters, space,
# ~ ^ : ? * [ and \.
_BAD_REF_CHARS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
# The wiki's thresholds (keywords of spine.wiki.topics.Rules), in its order. Those in
# _WIKI_POSITIVE are integers of at least 1, merge_overlap a number in (0, 1], the rest integers
# of at least 0.
_WIKI_POSITIVE = ("promote_chats", "vocabulary_chats", "merge_min_shared", "review_limit",
                  "recent_limit")
_WIKI_RULES = ("promote_chats", "promote_days", "dormant_days", "vocabulary_chats",
               "merge_overlap", "merge_min_shared", "review_limit", "recent_limit")
# The thresholds of the topic pages: sink key -> keyword of spine.wiki.plan.PageRules, in its
# order. Each is an integer of at least 1.
PAGE_RULE_KEYS = {"page_batch_tokens": "batch_tokens", "split_tokens": "split_tokens",
                  "related_limit": "related_limit", "related_min_shared": "related_min_shared",
                  "split_excerpt_chars": "split_excerpt_chars"}
# The wiki's keys that only its pages use (the page step, README.md and review.md): a wiki with
# maintain_pages = false refuses them (config.page_keys_unused). Its language and the topic
# thresholds still count: the enrichment's language and vocabulary.
PAGE_ONLY_KEYS = ("page_prompt", "split_prompt", *PAGE_RULE_KEYS,
                  "review_limit", "recent_limit")
# The keys every [sinks.<name>] takes, whatever its provider (its name is the table's key).
COMMON_SINK_KEYS = frozenset({"provider", "tags", "include_untagged", "approval"})
# The keys each provider takes beside them. The providers are those of spine.sink.SINK_BUILDERS,
# which cannot be imported here (spine.sink loads the wiki, which loads spine.enrich.llm, which
# imports this module); tests/test_config.py holds both equal. with_author belongs to the
# providers whose builder hands the author on when asked (a wiki's chat files always carry it, so
# with_author there is config.with_author_wiki), async_sources to those with an async mode,
# content to Hindsight, whose bank can get the summaries instead of the transcripts. Wiki and
# Hindsight take their remote from a connection (CONNECTIONS), the radar keeps its own: base_url,
# and api_key_env or api_key_file, where spine.wiring reads its key (the key itself never stands
# in spine.toml). A facts sink takes the connection of its facts wiki (`wiki`, which needs a token),
# its clone (`repo`) and the age limit of its chats; it always pushes directly (no mode, no
# push_attempts).
SINK_PROVIDER_KEYS = {
    "hindsight": frozenset({"hindsight", "bank", "async_sources", "timeout", "with_author",
                            "content", "create_bank"}),
    "radar": frozenset({"base_url", "bank", "api_key_env", "api_key_file", "timeout"}),
    "wiki": frozenset({*WIKI_PATH_KEYS, *_WIKI_RULES, *PAGE_RULE_KEYS, *WIKI_FORGE_KEYS,
                       "language"}),
    "facts": frozenset({"wiki", "repo", "max_chat_age_days"}),
}
_SINK_KEYS = COMMON_SINK_KEYS.union(*SINK_PROVIDER_KEYS.values())
# What a sink of a provider must give: nothing supplies it at run time.
_SINK_NEEDS = {"hindsight": ("hindsight", "bank"), "radar": ("base_url", "bank"),
               "facts": ("wiki", "repo")}
# The [enrich] keys: EnrichConfig's fields but api_key, which spine.wiring reads from api_key_env
# or api_key_file (the key itself never stands in spine.toml).
_ENRICH_KEYS = frozenset({"base_url", "model", "tags", "api_key_env", "api_key_file",
                          "language", "max_input_tokens", "max_output_tokens", "timeout",
                          "extra_body", "prompt", "merge_prompt", "chars_per_token",
                          "thinking_off", "strict", *SAMPLING_KEYS})
# The [archive] keys: ArchiveConfig's fields.
_ARCHIVE_KEYS = frozenset({"path", "level", "ignore"})


def _reject_unknown_keys(table: dict, valid: frozenset, code: str, **params: str) -> None:
    """Raise ConfigError `code` with `params` naming the keys of `table` outside `valid` (`keys`)
    and `valid`."""
    unknown = set(table) - valid
    if unknown:
        raise ConfigError(code, **params, keys=", ".join(sorted(unknown)),
                          valid=", ".join(sorted(valid)))


# Why a path's ~ cannot be expanded (config.no_home ends with it; the app's start says it too).
NO_HOME = "the ~ cannot be expanded (no such user or no home folder)"


def anchor_path(value: str, config_dir: Path) -> str:
    """A path from the config: ~ expanded, an absolute one kept, a relative one put below
    `config_dir` (the folder of spine.toml). The app anchors the raw values of its forms with
    it, as load_config does. A ~ that cannot be expanded (~user of no such user, no home
    folder) is a ConfigError naming the value."""
    try:
        q = Path(value).expanduser()
    except RuntimeError:
        raise ConfigError("config.no_home", value=value) from None
    return str(q if q.is_absolute() else config_dir / q)


def _check_base_url(url: str, where: str, key: str = "base_url") -> None:
    """Raise ConfigError when the `key` (base_url, or a Hindsight connection's url) `url` is no
    address http(s)://host[:port][/path] without a user or password (spine.probe.url_problem: a
    host getaddrinfo can encode, a port from 0 to 65535). `where` starts the message, which
    names the rule and never the URL: it may hold credentials."""
    problem = url_problem(url)
    if problem is not None:
        raise ConfigError("config.base_url", where=where, key=key, problem=problem)


def _str(table: dict, key: str, where: str, *, required: bool = False) -> str | None:
    """`table[key]`, a non-empty string; None when it is absent and not `required`. `where`
    starts the message (`<where> <key> must be a non-empty string`), as for every helper
    below."""
    if key not in table and not required:
        return None
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError("config.not_a_string", where=where, key=key)
    return value


def _int(table: dict, key: str, where: str, *, least: int = 1) -> int | None:
    """`table[key]`, an integer of at least `least` (1: positive, 0: non-negative; a bool is no
    integer here); None when absent."""
    if key not in table:
        return None
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        raise ConfigError("config.not_positive_integer" if least >= 1
                          else "config.not_non_negative_integer", where=where, key=key)
    return value


def _number(table: dict, key: str, where: str, *, seconds: bool = False) -> float | None:
    """`table[key]`, a positive finite number, as a float; None when absent. With `seconds` the
    message names the unit."""
    if key not in table:
        return None
    value = table[key]
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ConfigError("config.not_positive_seconds" if seconds
                          else "config.not_positive_number", where=where, key=key)
    return float(value)


def _sampling(table: dict, where: str) -> dict:
    """The sampling parameters (SAMPLING_KEYS) `table` sets: top_k a whole number from 0, every
    other one a number in its range of SAMPLING_RANGES, as a float."""
    values = {}
    for key in SAMPLING_KEYS:
        if key not in table:
            continue
        if key == "top_k":
            values[key] = _int(table, key, where, least=0)
            continue
        low, high, low_allowed = SAMPLING_RANGES[key]
        value = table[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not low <= value <= high
                or (value == low and not low_allowed)):
            raise ConfigError("config.number_from_to" if low_allowed else "config.number_above_to",
                              where=where, key=key, low=_plain(low), high=_plain(high))
        values[key] = float(value)
    return values


def _plain(number: float) -> str:
    """`number` as a message names it: 2.0 as 2, 0.5 as 0.5."""
    return f"{number:g}"


def _bool(table: dict, key: str, where: str) -> bool | None:
    """`table[key]`, a boolean; None when absent."""
    if key not in table:
        return None
    if not isinstance(table[key], bool):
        raise ConfigError("config.not_a_boolean", where=where, key=key)
    return table[key]


def _choice(table: dict, key: str, where: str, choices: tuple[str, str]) -> str | None:
    """`table[key]`, one of the two `choices`; None when absent."""
    if key not in table:
        return None
    if table[key] not in choices:
        first, second = choices
        raise ConfigError("config.not_a_choice", where=where, key=key, first=first,
                          second=second)
    return table[key]


def _names(table: dict, key: str, where: str, code: str) -> tuple[str, ...]:
    """`table[key]`, a list of strings, as a tuple; () when absent. `code` is the ConfigError of
    any other value, which names the strings (`<where> <key> must be a list of tag names`)."""
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ConfigError(code, where=where, key=key)
    return tuple(value)


def _secret_source(table: dict, kind: str, where: str, config_dir: Path) -> dict:
    """Where the secret `kind` ("api_key", "token") of a table is: `<kind>_env` and
    `<kind>_file` as given, each a non-empty string, not both; a relative file anchored to
    `config_dir`. The secret itself is read by spine.wiring, not here."""
    env, file = f"{kind}_env", f"{kind}_file"
    values = {}
    if env in table:
        values[env] = _str(table, env, where)
    if file in table:
        values[file] = anchor_path(_str(table, file, where), config_dir)
    if len(values) == 2:
        raise ConfigError("config.two_secret_sources", where=where, env=env, file=file)
    return values


def _parse_fetch(entry: dict, fmt: str, number: int, config_dir: Path) -> dict:
    """The fetch settings of the [[sources]] entry #`number` of format `fmt`, as SourceEntry
    keywords (none without `url`: an upload-only source): `url`, checked like a base_url, the
    api_key's source (_secret_source: api_key_env or api_key_file, which `url` needs) and a
    positive `timeout`. A fetch key on a format whose normalizer has no `fetch`
    (config.source_no_fetch), and a key or timeout without `url`, are ConfigErrors."""
    given = [key for key in _FETCH_KEYS if key in entry]
    if not given:
        return {}
    where = f"[[sources]] #{number}:"
    if not hasattr(NORMALIZERS[fmt], "fetch"):
        raise ConfigError("config.source_no_fetch", number=number, format=fmt,
                          formats=", ".join(sorted(f for f, normalizer in NORMALIZERS.items()
                                                   if hasattr(normalizer, "fetch"))))
    url = _str(entry, "url", where)
    if url is not None:
        _check_base_url(url, where, "url")
    secret = _secret_source(entry, "api_key", where, config_dir)
    timeout = _number(entry, "timeout", where, seconds=True)
    if url is None:
        raise ConfigError("config.source_fetch_needs_url", number=number, key=given[0])
    if not secret:
        raise ConfigError("config.source_url_needs_key", number=number)
    return {"url": url, **secret, "timeout": timeout}


def _parse_wiki_rules(where: str, s: dict) -> dict:
    """The wiki thresholds the sink table `s` gives, checked, in Rules order."""
    rules = {}
    for key in _WIKI_RULES:
        if key not in s:
            continue
        if key == "merge_overlap":
            # Above 0: a merge is never suggested for two topics without a shared chat.
            v = s[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1:
                raise ConfigError("config.merge_overlap", where=where)
            rules[key] = float(v)
        else:
            rules[key] = _int(s, key, where, least=1 if key in _WIKI_POSITIVE else 0)
    return rules


def _parse_page_rules(where: str, s: dict) -> dict:
    """The page thresholds the sink table `s` gives, checked, under the keywords of PageRules,
    in its order."""
    return {keyword: _int(s, key, where) for key, keyword in PAGE_RULE_KEYS.items() if key in s}


def _is_branch_name(value: object) -> bool:
    """Whether git takes `value` as a branch name (the rules of git check-ref-format --branch):
    no component that is empty or starts with "." or ends with ".lock", no "..", "@{" or
    character of _BAD_REF_CHARS, no "." at the end, no "-" at the start, not "@" or "HEAD"."""
    if (not isinstance(value, str) or value in ("", "@", "HEAD") or value.startswith("-")
            or value.endswith(".") or ".." in value or "@{" in value
            or _BAD_REF_CHARS.search(value)):
        return False
    return all(part and not part.startswith(".") and not part.endswith(".lock")
               for part in value.split("/"))


def _named_tables(data: dict, key: str) -> dict[str, dict]:
    """The tables [<key>.<name>] of spine.toml (`data`), by name in the order of the file; {}
    without `key`. A value of `key` that is no table of tables is config.sinks_not_tables, a
    name outside NAME config.bad_name (with what _NAMED_TABLES calls a name of `key`)."""
    tables = data.get(key, {})
    if not isinstance(tables, dict) or not all(isinstance(t, dict) for t in tables.values()):
        raise ConfigError("config.sinks_not_tables", key=key)
    for name in tables:
        if not NAME.fullmatch(name):
            raise ConfigError("config.bad_name", kind=_NAMED_TABLES[key], name=name)
    return tables


def _parse_wiki_connection(name: str, t: dict, config_dir: Path) -> dict:
    """Validate the connection [wikis.<name>] `t` into the keys it gives, checked: no key outside
    WIKI_CONNECTION_KEYS (config.connection_keys); web_url, a non-empty string; forge, given
    and a key of FORGES, whose parse_web_url takes the web_url; branch, where given, a branch
    name; description, where given, a non-empty string; token_env or token_file, not both
    (_secret_source: a relative token_file anchored to `config_dir`). web_url is the
    connection's one address: git clones clone_url(web_url) (_parse_forge); branch gets its
    default in the sink (_parse_forge)."""
    where = f"[wikis.{name}]:"

    def fail(code: str, **params: str):
        raise ConfigError(code, where=where, **params)

    _reject_unknown_keys(t, WIKI_CONNECTION_KEYS, "config.connection_keys", where=where)
    web_url = _str(t, "web_url", where, required=True)
    forge = t.get("forge")
    if forge is None:
        fail("config.forge_missing", valid=", ".join(sorted(FORGES)))
    if not isinstance(forge, str) or forge not in FORGES:
        fail("config.unknown_forge", forge=repr(forge), valid=", ".join(sorted(FORGES)))
    # The forge class checks its own addresses, and its message names its address form without
    # repeating the value (credentials).
    try:
        FORGES[forge].parse_web_url(web_url)
    except ValueError as exc:
        fail("config.web_url", why=str(exc))
    if "branch" in t and not _is_branch_name(t["branch"]):
        fail("config.not_a_branch", branch=repr(t["branch"]))
    _str(t, "description", where)
    return dict(t) | _secret_source(t, "token", where, config_dir)


def _parse_hindsight_connection(name: str, t: dict, config_dir: Path) -> dict:
    """Validate the connection [hindsight.<name>] `t` into the keys it gives, checked: no key
    outside HINDSIGHT_CONNECTION_KEYS (config.connection_keys); url, the server's address
    http(s)://host[:port][/path] without a user or password (_check_base_url); token_env or
    token_file, not both (_secret_source: a relative token_file anchored to `config_dir`)."""
    where = f"[hindsight.{name}]:"
    _reject_unknown_keys(t, HINDSIGHT_CONNECTION_KEYS, "config.connection_keys", where=where)
    _check_base_url(_str(t, "url", where, required=True), where, key="url")
    return dict(t) | _secret_source(t, "token", where, config_dir)


def _parse_forge(where: str, s: dict, connection: dict | None) -> dict:
    """The wiki's remote and switches as SinkConfig fields: those of its `connection` (the
    checked [wikis.<name>] its `wiki` names; None for a local wiki) and the switches the sink
    table `s` gives, checked. Only a wiki takes them (_parse_sink has refused them on any other
    provider). Each value: home and maintain_pages are booleans, push_attempts an integer of at
    least 1, mode one of MODES. How they combine: mode = "pr_only" needs a connection with a
    token, mode and push_attempts are errors without a connection. With one, branch, mode and
    push_attempts get their defaults where neither table names them (maintain_pages gets its
    own in _parse_sink). Which wiki is the home wiki load_config checks across the sinks."""
    def fail(code: str, **params: str):
        raise ConfigError(code, where=where, **params)

    mode = _choice(s, "mode", where, MODES)
    switches = {key: _bool(s, key, where) for key in ("maintain_pages", "home")}
    given = {key: value for key, value in switches.items() if value is not None}
    push_attempts = _int(s, "push_attempts", where)
    token = {key: connection[key] for key in ("token_env", "token_file")
             if connection is not None and key in connection}
    if mode == "pr_only" and not token:
        fail("config.pr_only")
    if connection is None:
        unused = [key for key in ("mode", "push_attempts") if key in s]
        if unused:
            fail("config.forge_keys_unused", keys=", ".join(unused))
        return given
    return {"forge": connection["forge"], "web_url": connection["web_url"],
            "clone_url": clone_url(connection["web_url"]),
            "branch": connection.get("branch", DEFAULT_BRANCH), "mode": mode or DEFAULT_MODE,
            "push_attempts": push_attempts or DEFAULT_PUSH_ATTEMPTS, **token, **given}


def _parse_facts(where: str, s: dict, connection: dict, approval: str) -> dict:
    """A facts sink's remote and age limit as SinkConfig fields: forge, web_url, clone_url, branch
    (its default where the connection names none) and the token's source of its `connection`
    (the checked [wikis.<name>] its `wiki` names; _parse_sink has made sure it names one), and
    max_chat_age_days, an integer of at least 1 (DEFAULT_MAX_CHAT_AGE_DAYS where `s` names
    none). Spine pushes the facts you confirm directly, so the connection needs a token
    (config.facts_needs_token); you confirm each proposal yourself, so `approval` = "manual" is
    refused (config.facts_manual)."""
    if approval == "manual":
        raise ConfigError("config.facts_manual", where=where)
    token = {key: connection[key] for key in ("token_env", "token_file") if key in connection}
    if not token:
        raise ConfigError("config.facts_needs_token", where=where)
    age = _int(s, "max_chat_age_days", where)
    return {"forge": connection["forge"], "web_url": connection["web_url"],
            "clone_url": clone_url(connection["web_url"]),
            "branch": connection.get("branch", DEFAULT_BRANCH), **token,
            "max_chat_age_days": age or DEFAULT_MAX_CHAT_AGE_DAYS}


def _parse_sink(name: str, s: dict, config_dir: Path, connections: dict[str, dict]) -> SinkConfig:
    """Validate the table [sinks.<name>] `s` into a SinkConfig (`name` passed NAME in
    _named_tables). In this order: no key outside _SINK_KEYS; a `provider` of
    SINK_PROVIDER_KEYS; no `with_author` on a wiki (config.with_author_wiki); no key that
    provider does not take (beside the common ones); `repo` on a wiki; `base_url`, `bank` and
    the connection's name (`wiki`, `hindsight`), where given, non-empty strings, those of
    _SINK_NEEDS given (nothing gives them at run time). The connection's name (CONNECTION_KEY:
    a facts sink names a wiki connection) is looked up in
    `connections` (the checked connections by top-level key of CONNECTIONS, then by name): one
    that is none is config.unknown_connection; the sink keeps the name as `connection`. A
    Hindsight sink takes its connection's url as base_url and its token_env/token_file as
    api_key_env/api_key_file; a radar's base_url is an address
    http(s)://host[:port][/path] without a user or password (_check_base_url) and its
    api_key_env and api_key_file non-empty strings, not both (_secret_source; spine.wiring reads
    the key). A relative path of WIKI_PATH_KEYS (`repo`, the prompts) and
    `api_key_file` is anchored to `config_dir` (~ expanded, absolute kept), like the [enrich]
    files. A Hindsight sink's `content`, where given, is one of CONTENTS, kept as given; its
    `create_bank`, where given, a boolean (default true). A wiki's
    `language`, where given, is a non-empty string, kept as given (like [enrich] language;
    load_config checks the pack). A wiki's connection and switches are checked by _parse_forge;
    its maintain_pages is DEFAULT_MAINTAIN_PAGES where `s` names none. A wiki whose
    maintain_pages is false takes no key of PAGE_ONLY_KEYS (config.page_keys_unused). A facts
    sink's connection, approval and max_chat_age_days are checked by _parse_facts."""
    where = f"[sinks.{name}]:"
    _reject_unknown_keys(s, _SINK_KEYS, "config.unknown_keys", where=where)
    providers = ", ".join(sorted(SINK_PROVIDER_KEYS))
    if "provider" not in s:
        raise ConfigError("config.sink_without_provider", name=name, valid=providers)
    provider = s["provider"]
    if not isinstance(provider, str) or provider not in SINK_PROVIDER_KEYS:
        raise ConfigError("config.unknown_provider", where=where, provider=repr(provider),
                          valid=providers)
    if provider == "wiki" and "with_author" in s:
        raise ConfigError("config.with_author_wiki", where=where)
    _reject_unknown_keys(s, COMMON_SINK_KEYS | SINK_PROVIDER_KEYS[provider],
                         "config.keys_not_taken", where=where, provider=provider)
    if provider == "wiki" and "repo" not in s:
        raise ConfigError("config.wiki_without_repo", where=where)
    given = {key: _str(s, key, where) for key in ("base_url", "bank", "wiki", "hindsight")}
    missing = [key for key in _SINK_NEEDS.get(provider, ()) if key not in s]
    if missing:
        raise ConfigError("config.sink_without_keys", where=where, provider=provider,
                          keys=", ".join(missing))
    connection, conn_key = None, CONNECTION_KEY.get(provider)
    if conn_key is not None and given[conn_key] is not None:
        connection = connections[CONNECTIONS[conn_key]].get(given[conn_key])
        if connection is None:
            raise ConfigError("config.unknown_connection", sink=name, kind=conn_key,
                              connection=given[conn_key])
    base_url, api_key_source = given["base_url"], {}
    if provider == "hindsight":
        base_url = connection["url"]
        api_key_source = {f"api_key_{kind}": connection[f"token_{kind}"]
                          for kind in ("env", "file") if f"token_{kind}" in connection}
    elif provider == "radar":
        _check_base_url(base_url, where)
        api_key_source = _secret_source(s, "api_key", where, config_dir)
    async_sources = _names(s, "async_sources", where, "config.not_event_sources")
    # The runner compares the source of a chat's events (EVENT_SOURCES), not the format name.
    for src in async_sources:
        if src in NORMALIZERS and src not in EVENT_SOURCES:
            raise ConfigError("config.format_not_source", where=where, source=src,
                              chat_source=NORMALIZERS[src].source, valid=", ".join(EVENT_SOURCES))
        if src not in EVENT_SOURCES:
            raise ConfigError("config.unknown_source", where=where, source=src,
                              valid=", ".join(EVENT_SOURCES))
    timeout = _number(s, "timeout", where, seconds=True)
    tags = _names(s, "tags", where, "config.not_tag_names")
    include_untagged = bool(_bool(s, "include_untagged", where))
    if include_untagged and not tags:
        raise ConfigError("config.untagged_without_tags", where=where)
    approval = _choice(s, "approval", where, ("auto", "manual")) or "auto"
    with_author = bool(_bool(s, "with_author", where))
    content = _choice(s, "content", where, CONTENTS)
    create_bank = _bool(s, "create_bank", where) is not False
    language = _str(s, "language", where)
    paths = {key: anchor_path(_str(s, key, where), config_dir)
             for key in WIKI_PATH_KEYS if key in s}
    wiki_rules = _parse_wiki_rules(where, s)
    page_rules = _parse_page_rules(where, s)
    forge = _parse_forge(where, s, connection) if provider == "wiki" else {}
    if provider == "facts":
        forge = _parse_facts(where, s, connection, approval)
    if provider == "wiki":
        forge.setdefault("maintain_pages", DEFAULT_MAINTAIN_PAGES)
        unused = [key for key in PAGE_ONLY_KEYS if key in s]
        if unused and not forge["maintain_pages"]:
            raise ConfigError("config.page_keys_unused", where=where, keys=", ".join(unused))
    return SinkConfig(name=name, provider=provider, base_url=base_url, bank=given["bank"],
                      connection=given[conn_key] if conn_key is not None else None,
                      async_sources=async_sources, timeout=timeout, tags=tags,
                      include_untagged=include_untagged, approval=approval,
                      with_author=with_author, content=content, create_bank=create_bank,
                      language=language,
                      wiki_rules=wiki_rules, page_rules=page_rules, **api_key_source, **paths,
                      **forge)


def _parse_enrich(e, config_dir: Path) -> EnrichConfig:
    """Validate the [enrich] table into an EnrichConfig. Required: base_url (an address
    http(s)://host[:port][/path] without a user or password, _check_base_url), model and tags;
    a relative `tags`, `prompt`, `merge_prompt`, `thinking_off` or `api_key_file` is anchored
    to `config_dir` (~ expanded, absolute kept). `api_key_env` or `api_key_file` (not both;
    _secret_source) names where the key is. The files are not read here, nor is the key
    (spine.wiring.llm_client reads it), nor the language pack (load_config checks it).
    `strict`, the table [enrich.strict], holds sampling parameters only (EnrichConfig.in_mode)."""
    if not isinstance(e, dict):
        raise ConfigError("config.enrich_not_table")
    where = "[enrich]"
    _reject_unknown_keys(e, _ENRICH_KEYS, "config.unknown_keys", where=f"{where}:")
    for key in ("base_url", "model", "tags"):
        _str(e, key, where, required=True)
    for key in ("language", "prompt", "merge_prompt", "thinking_off"):
        _str(e, key, where)
    _check_base_url(e["base_url"], where)
    api_key_source = _secret_source(e, "api_key", where, config_dir)
    for key in ("max_input_tokens", "max_output_tokens"):
        _int(e, key, where)
    numbers = {key: _number(e, key, where, seconds=seconds)
               for key, seconds in (("timeout", True), ("chars_per_token", False))
               if key in e}
    if "extra_body" in e and not isinstance(e["extra_body"], dict):
        raise ConfigError("config.extra_body_not_table")
    sampling = _sampling(e, where)
    strict = e.get("strict", {})
    if not isinstance(strict, dict):
        raise ConfigError("config.enrich_strict_not_table")
    _reject_unknown_keys(strict, frozenset(SAMPLING_KEYS), "config.unknown_keys",
                         where="[enrich.strict]:")
    sampling["strict"] = _sampling(strict, "[enrich.strict]")
    # _ENRICH_KEYS are EnrichConfig's fields (but api_key): an absent key keeps its dataclass
    # default.
    paths = {key: anchor_path(e[key], config_dir)
             for key in ("tags", "prompt", "merge_prompt", "thinking_off") if key in e}
    cfg = EnrichConfig(**(dict(e) | api_key_source | numbers | paths | sampling))
    # The split budget in characters (given or default values): 0 or inf would crash the Enricher.
    if not 1 <= cfg.max_input_tokens * cfg.chars_per_token < math.inf:
        raise ConfigError("config.split_budget")
    return cfg


def _parse_archive(a, config_dir: Path) -> ArchiveConfig:
    """Validate the [archive] table into an ArchiveConfig. Required: path, a non-empty string,
    anchored to `config_dir` like `db` (~ expanded, absolute kept); level, the xz preset, is an
    integer from 0 to 9 (default 6; a bool is no integer here); ignore, a list of names (glob
    patterns, each a non-empty string without / or \\: a name, never a path; default none). The
    folder is neither created nor checked here."""
    if not isinstance(a, dict):
        raise ConfigError("config.archive_not_table")
    _reject_unknown_keys(a, _ARCHIVE_KEYS, "config.unknown_keys", where="[archive]:")
    path = _str(a, "path", "[archive]", required=True)
    level = a.get("level", 6)
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 9:
        raise ConfigError("config.archive_level")
    ignore = a.get("ignore", [])
    if not isinstance(ignore, list) or not all(isinstance(p, str) for p in ignore):
        raise ConfigError("config.archive_ignore")
    for pattern in ignore:
        if not pattern.strip() or "/" in pattern or "\\" in pattern:
            raise ConfigError("config.archive_ignore_entry", entry=pattern)
    return ArchiveConfig(path=anchor_path(path, config_dir), level=level, ignore=tuple(ignore))


def _check_wikis(sinks: dict[str, SinkConfig]) -> None:
    """The checks across the wiki sinks (provider "wiki"), in this order. Each wiki has a repo of
    its own (compared resolved; a repo that does not resolve is the CLI's to name), and a forge
    branch of its own: two with the same web_url (as given: no forge's parse_web_url changes it)
    and the same (effective) branch would be two clones of one branch pushing competing commits
    and copying between themselves. The same forge repo on another branch is
    fine. Among several wikis exactly one has home = true; the only one is the home wiki, so
    home = false on it is an error. A summary sink (provider "hindsight" with content =
    "summary") sends the home wiki's chat files, so it needs a wiki sink. Every other wiki copies
    its chat files from the home wiki, and what the home wiki lacks neither another wiki nor a
    summary sink can copy: when the home wiki has a tags filter, each
    of them (in declaration order) needs one within its tags, and include_untagged only if the
    home wiki has that too (the messages say "this wiki" or "this sink"). Raises ConfigError on
    the first violation."""
    wikis = [sink for sink in sinks.values() if sink.provider == "wiki"]
    # The sync cursor and the retry list live in the SSOT, keyed by the repo's path: two wikis
    # on one repo would share them.
    on_repo: dict[Path, SinkConfig] = {}
    for wiki in wikis:
        try:
            resolved = Path(wiki.repo).resolve()
        except (OSError, RuntimeError, ValueError):   # a NUL, a symlink loop: the CLI names it
            continue
        earlier = on_repo.setdefault(resolved, wiki)
        if earlier is not wiki:
            raise ConfigError("config.same_repo", name=wiki.name, other=earlier.name)
    on_branch: dict[tuple[str, str], SinkConfig] = {}
    for wiki in wikis:
        if wiki.web_url is None:
            continue
        earlier = on_branch.setdefault((wiki.web_url, wiki.branch), wiki)
        if earlier is not wiki:
            raise ConfigError("config.same_branch", name=wiki.name, other=earlier.name,
                              web_url=wiki.web_url, branch=wiki.branch)
    homes = [wiki for wiki in wikis if wiki.home]
    if len(wikis) > 1 and not homes:
        names = ", ".join(repr(wiki.name) for wiki in wikis)
        raise ConfigError("config.no_home_wiki", names=names)
    if len(homes) > 1:
        raise ConfigError("config.two_homes", name=homes[1].name, other=homes[0].name)
    if len(wikis) == 1 and wikis[0].home is False:
        raise ConfigError("config.only_wiki_not_home", name=wikis[0].name)
    summaries = [sink for sink in sinks.values() if is_summary_sink(sink)]
    if not wikis:
        if summaries:
            raise ConfigError("config.summary_without_wiki", name=summaries[0].name)
        return
    home = homes[0] if homes else wikis[0]           # the one, after the checks above
    others = [wiki for wiki in wikis if wiki is not home]
    if not home.tags:
        return                                       # the home wiki takes every tag
    tags = ", ".join(home.tags)
    # Everything that copies from the home wiki, in declaration order.
    copiers = [sink for sink in sinks.values() if sink in others or sink in summaries]
    for sink in copiers:
        if not sink.tags:
            raise ConfigError("config.wiki_without_tags" if sink.provider == "wiki"
                              else "config.sink_without_tags", name=sink.name, home=home.name,
                              tags=tags)
        outside = [tag for tag in sink.tags if tag not in home.tags]
        if outside:
            raise ConfigError("config.tags_not_home", name=sink.name, home=home.name,
                              outside=", ".join(outside), tags=tags)
        if sink.include_untagged and not home.include_untagged:
            raise ConfigError("config.untagged_not_home", name=sink.name, home=home.name)


def load_config(path) -> Config:
    """Read, parse + validate a spine.toml (config_from_text). Raises ConfigError on a missing
    file, one that cannot be read (`cannot read <path>: <why>`) or is no UTF-8 text (`<path> is
    not UTF-8 text`),
    malformed TOML, an unknown key in any table, a `db` that is no non-empty string, an
    incomplete [[sources]] entry, one whose path is no non-empty string or whose format is no
    string, an unknown format, a source name outside SOURCE_NAME or taken twice, fetch keys
    (_parse_fetch) on a format that fetches nothing or with a url that is no http(s) address
    without a user or password, an api_key or timeout without url, a url without
    api_key_env or api_key_file, a `sinks`, `wikis` or `hindsight` that is no table of tables or
    names a table outside NAME, a connection [wikis.<name>] without web_url or a
    known forge, with a web_url its forge refuses, a branch that is no branch name or a
    description that is no text, a connection [hindsight.<name>] whose url is no http(s)
    address with a valid host and port or holds a user or password, token_env and token_file
    together, a [sinks.<name>] without a provider or with an unknown one, a sink key its
    provider does not take, include_untagged without tags, a wiki without repo, a Hindsight
    sink without its connection (`hindsight`) and bank, a radar without base_url and bank, a
    `wiki` or `hindsight` that names no connection, a radar base_url that is no such address,
    a radar's api_key_env and api_key_file together, a mistyped sink key, an async_sources name
    that is no source, a content other than "chat" or "summary", a summary sink without a wiki
    sink, a sink with content =
    "summary" or approval = "manual" sharing its provider + bank, two wiki sinks on one repo or
    one forge branch, several wiki sinks without exactly one home = true, home = false on the
    only wiki sink, a facts sink without `wiki` and `repo`, on a connection without a token, with
    approval = "manual", a max_chat_age_days that is no positive integer or without [enrich],
    another wiki or a
    summary sink whose tags filter does not lie within the home wiki's, an incomplete or
    mistyped [enrich] table, an [archive] that is no table, lacks its path or has a level
    outside 0-9, or an [app] that is no table (the tag list, the wiki repo and its files are
    not read here, nor the archive folder, nor any secret, nor the keys of [app], which belong
    to the local app). A connection no sink names is fine (Thalamus may read it).
    Then the language packs it chooses (chosen_languages: [enrich] language, then each wiki's,
    also the one a wiki gets without `language`) are read from the own ones (Config.languages)
    or the shipped ones: one that is none is config.unknown_language naming those that can be
    used, a broken one config.invalid_language with why. No CLI/IO side effects beyond reading
    the file and the chosen packs. Empty/absent sections are legal: db, the sinks, the
    connections and [[sources]] are all optional here (the CLI decides what a given command
    actually requires). Every path is anchored to the config's folder (~ expanded, an absolute
    one kept): `db` (DEFAULT_DB when absent), a [[sources]] entry's `resolved`, and the
    paths of the sinks, the connections, [enrich] and [archive]."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError("config.not_found", path=p)
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ConfigError("config.not_utf8", path=p) from None
    except OSError as exc:
        raise ConfigError("config.unreadable", path=p, why=os_reason(exc)) from exc
    cfg = config_from_text(text, p)
    for pack_id, where in chosen_languages(cfg).items():
        try:
            find_pack(pack_id, cfg.languages)
        except UnknownPack as exc:
            raise ConfigError("config.unknown_language", where=where, language=pack_id,
                              valid=", ".join(exc.valid)) from exc
        except BrokenPack as exc:
            raise ConfigError("config.invalid_language", where=where, language=pack_id,
                              why=exc.why) from exc
    return cfg


def config_from_text(text: str, path) -> Config:
    """The Config of the spine.toml `text`, checked as load_config checks it, as if it stood at
    `path`: every path is anchored to `path.resolve().parent`, whether `path` exists or not (a
    restore checks the backup's spine.toml where it is going to stand), and a message names
    `path`; `languages`, the folder of the own language packs, is LANGUAGES_DIR there. Reads no
    file: neither does it check that the language packs it chooses exist or can be used
    (load_config does)."""
    p = Path(path)
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError("config.invalid_toml", path=p, why=exc) from exc
    _reject_unknown_keys(data, _TOP_LEVEL_KEYS, "config.unknown_top_keys")
    config_dir = p.resolve().parent

    # Every path of spine.toml is anchored to its folder (~ expanded, an absolute one kept),
    # so the file means the same from any current folder.
    db = data.get("db", DEFAULT_DB)
    if not isinstance(db, str) or not db.strip():
        raise ConfigError("config.db_not_string")
    db = anchor_path(db, config_dir)

    author = data.get("author")
    if author is not None:
        if not isinstance(author, str) or not author.strip():
            raise ConfigError("config.author_not_string")
        author = author.strip()
        if not _git_ident(author):
            raise ConfigError("config.author_ident")
    author_email = data.get("author_email")
    if author_email is not None:
        if not isinstance(author_email, str) or not _git_ident(author_email.strip()):
            raise ConfigError("config.author_email_invalid")
        author_email = author_email.strip()

    sources: list[SourceEntry] = []
    numbers: dict[str, int] = {}                 # source name -> the number of its entry
    if not isinstance(data.get("sources", []), list):
        raise ConfigError("config.sources_not_array")
    for i, entry in enumerate(data.get("sources", []), start=1):
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ConfigError("config.sources_incomplete", number=i)
        _reject_unknown_keys(entry, _SOURCE_KEYS, "config.unknown_keys",
                             where=f"[[sources]] #{i}:")
        path, fmt = entry["path"], entry["format"]
        if not isinstance(path, str) or not path.strip():
            raise ConfigError("config.sources_path", number=i)
        if not isinstance(fmt, str):
            raise ConfigError("config.sources_format", number=i)
        if fmt not in NORMALIZERS:
            raise ConfigError("config.unknown_format", number=i, format=fmt,
                              valid=", ".join(sorted(NORMALIZERS)))
        name = entry.get("name", fmt)
        if not isinstance(name, str) or not SOURCE_NAME.fullmatch(name):
            raise ConfigError("config.source_name", number=i, name=name)
        if name in numbers:
            raise ConfigError("config.source_name_taken", number=i, name=name,
                              other=numbers[name])
        numbers[name] = i
        sources.append(SourceEntry(path=path, format=fmt,
                                   resolved=anchor_path(path, config_dir), name=name,
                                   **_parse_fetch(entry, fmt, i, config_dir)))

    # Named tables, [<key>.<name>]: first the connections, then the sinks that name them (TOML
    # refuses a name twice in one key).
    connections = {
        "wikis": {name: _parse_wiki_connection(name, t, config_dir)
                  for name, t in _named_tables(data, "wikis").items()},
        "hindsight": {name: _parse_hindsight_connection(name, t, config_dir)
                      for name, t in _named_tables(data, "hindsight").items()},
    }
    sinks = {name: _parse_sink(name, s, config_dir, connections)
             for name, s in _named_tables(data, "sinks").items()}
    _check_wikis(sinks)
    # The sync cursor and the retry list are keyed by provider and cursor_namespace, not by sink
    # name, so two sinks on one bank (bank_of) may share them. Another sink on the bank of a
    # manual one would consume its approvals (an approval only puts the chat on that retry list)
    # — and, with approval = "auto", deliver every chat into the shared bank. A second sink on
    # the bank of a summary sink would find nothing left to do, and the summary sink's sync would
    # get chats its own cursor never saw. Where both reasons apply, the summary one is named. Two
    # auto chat sinks on one bank only get a warning at sync time. A wiki has no bank;
    # _check_wikis gives each one a repo of its own.
    first_on: dict[tuple[str, ...], SinkConfig] = {}
    for sink in sinks.values():
        if sink.provider == "wiki":
            continue
        earlier = first_on.setdefault(bank_of(sink), sink)
        if earlier is sink:
            continue
        for key, value, code in (("content", "summary", "config.summary_bank_shared"),
                                 ("approval", "manual", "config.manual_bank_shared")):
            if value in (getattr(earlier, key), getattr(sink, key)):
                raise ConfigError(code, name=sink.name, other=earlier.name)
    # A sink that renders the author needs one: fail here rather than send documents nameless.
    for sink in sinks.values():
        if sink.with_author and author is None:
            raise ConfigError("config.author_needed", name=sink.name)
    # A wiki's chat files carry `author: "spine:<author>"` and a facts sink commits as the author:
    # both need one that names chat files. Imported here: spine.wiki.authors loads the chat files'
    # module, which loads spine.enrich, which imports this module.
    from spine.wiki.authors import name_problem
    named = next((sink for sink in sinks.values() if sink.provider in ("wiki", "facts")), None)
    if named is not None:
        if author is None:
            raise ConfigError("config.author_missing", name=named.name, provider=named.provider)
        if (why := name_problem(author)) is not None:
            raise ConfigError("config.author_invalid", author=author, why=why)

    enrich = _parse_enrich(data["enrich"], config_dir) if "enrich" in data else None
    # A facts sink reads its facts from the enrichment: without [enrich] it could never deliver.
    for sink in sinks.values():
        if sink.provider == "facts" and enrich is None:
            raise ConfigError("config.facts_needs_enrich", name=sink.name)
    archive = _parse_archive(data["archive"], config_dir) if "archive" in data else None

    # [app] holds the local app's settings; spine_app reads and checks them, Config has no field.
    if not isinstance(data.get("app", {}), dict):
        raise ConfigError("config.app_not_table")

    return Config(db=db, author=author, author_email=author_email, sources=sources,
                  sinks=sinks, wikis=connections["wikis"], hindsight=connections["hindsight"],
                  enrich=enrich, archive=archive,
                  languages=anchor_path(LANGUAGES_DIR, config_dir))
