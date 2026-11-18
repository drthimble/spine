# spine/config.py
from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from spine.errtext import os_reason
from spine.normalizer import NORMALIZERS
from spine.probe import url_problem
from spine.wiki.forge import DEFAULT_BRANCH, DEFAULT_MODE, DEFAULT_PUSH_ATTEMPTS, FORGES, MODES


class ConfigError(Exception):
    """Raised on a missing or malformed spine.toml."""


# The SSOT file when spine.toml sets no `db`: below the config's folder (load_config), without a
# spine.toml below the current folder (the CLI).
DEFAULT_DB = "knowledge/spine.db"


# What a Hindsight sink sends its bank (SinkConfig.content): the chat itself ("chat") or its
# summary, the chat file of the home wiki ("summary").
CONTENTS = ("chat", "summary")
# Whether a wiki writes its pages when its [[sink]] names no maintain_pages (load_config fills it
# in).
DEFAULT_MAINTAIN_PAGES = True


@dataclass(frozen=True)
class KnowledgeEntry:
    path: str                             # as written in spine.toml
    format: str
    # What ingest and check read: `path` anchored like every path of the config (~ expanded, a
    # relative one below the config's folder).
    resolved: str


@dataclass(frozen=True)
class SinkConfig:
    name: str                             # [[sink]] identity; selects the sink via `sync --sink NAME`
    # Every [[sink]] names its provider; None only for the sink of the flags path.
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    # A secret never stands in spine.toml: hindsight and radar name where their key is.
    api_key_env: str | None = None        # the api_key's environment variable ...
    api_key_file: str | None = None       # ... or file, anchored to the config's directory
    api_key: str | None = None            # the key itself: set by spine.wiring, not load_config
    async_sources: tuple[str, ...] = ()   # source names projected async (e.g. ("claude-code",))
    timeout: float | None = None          # per-upsert HTTP timeout (s); None: the sink's default
    tags: tuple[str, ...] = ()            # [[sink]] include-filter; empty = no filter
    include_untagged: bool = False        # with a filter: also push docs that ended up untagged
    approval: str = "auto"                # "auto" | "manual" (only approved chats reach the sink)
    with_author: bool = False             # render the top-level Config.author into each document
    content: str | None = None            # hindsight: what the bank gets, of CONTENTS; None: chat
    repo: str | None = None               # wiki: the git repo, anchored to the config's directory
    chat_template: str | None = None      # wiki: chat file template, anchored like repo
    wiki_rules: dict = field(default_factory=dict)   # wiki: the thresholds given (Rules keywords)
    page_template: str | None = None      # wiki: topic page template, anchored like repo
    page_prompt: str | None = None        # wiki: the prompt that writes a page, anchored like repo
    split_prompt: str | None = None       # wiki: the prompt that splits a page, anchored like repo
    language: str | None = None           # wiki: the language of its pages; None: [enrich] language
    page_rules: dict = field(default_factory=dict)   # wiki: page thresholds (PageRules keywords)
    # The wiki's forge keys and switches (WIKI_FORGE_KEYS): None when absent, but load_config
    # gives every wiki its effective maintain_pages (DEFAULT_MAINTAIN_PAGES) and a wiki with a
    # forge its effective branch, mode and push_attempts (DEFAULT_BRANCH, DEFAULT_MODE and
    # DEFAULT_PUSH_ATTEMPTS of spine/wiki/forge.py) where its [[sink]] names none.
    forge: str | None = None              # wiki: a key of spine.wiki.forge.FORGES
    web_url: str | None = None            # wiki: the repo's address on the forge (FORGES)
    branch: str | None = None             # wiki: the forge's branch it pulls and publishes
    mode: str | None = None               # wiki: "direct_write" | "pr_only"
    token_env: str | None = None          # wiki: the forge token's environment variable ...
    token_file: str | None = None         # ... or file, anchored like repo
    maintain_pages: bool | None = None    # wiki: false = write chat files only
    home: bool | None = None              # wiki: true = the home wiki (see home_wiki)
    push_attempts: int | None = None      # wiki: pushes in all while the forge's branch moves on


@dataclass(frozen=True)
class EnrichConfig:
    base_url: str                     # OpenAI-compatible endpoint, e.g. http://host:4000/v1
    model: str
    areas: str                        # area-list file, anchored to the config file's directory
    provider: str = "openai"          # LLM adapter; checked when the client is built
    api_key_env: str | None = None    # the api_key's environment variable ...
    api_key_file: str | None = None   # ... or file, anchored like areas
    api_key: str | None = None        # the key itself: set by spine.wiring, not load_config
    language: str = "German"          # the enrichment's prose; structure stays English
    max_input_tokens: int = 100_000   # chats above this (estimated by chars_per_token) are split
    max_output_tokens: int = 8192
    timeout: float = 900.0            # per-call HTTP timeout in seconds
    extra_body: dict = field(default_factory=dict)   # merged into every request; wins
    prompt: str | None = None         # prompt file, anchored like areas; None = shipped default
    merge_prompt: str | None = None   # prompt file for merging the parts of a split chat
    chars_per_token: float = 3.0      # the token estimate: characters per token
    thinking_off: str | None = None   # the ways to turn thinking off (spine.enrich.thinking),
                                      # anchored like areas; None = the shipped list


@dataclass(frozen=True)
class ArchiveConfig:
    """The raw-file archive ([archive]): every raw file Spine reads, packed with xz below `path`.
    Its presence switches the archive on; without the table it is off."""
    path: str                         # the archive's folder, anchored to the config's directory
    level: int = 6                    # the xz preset, 0-9


@dataclass(frozen=True)
class Config:
    # The SSOT file: load_config anchors it to the config's folder (DEFAULT_DB below it when
    # spine.toml names none); a Config built without a file has DEFAULT_DB as it stands.
    db: str = DEFAULT_DB
    author: str | None = None             # this instance's author; sent only by with_author sinks
    knowledge: list[KnowledgeEntry] = field(default_factory=list)
    sinks: dict[str, SinkConfig] = field(default_factory=dict)   # by name, in declaration order
    enrich: EnrichConfig | None = None
    archive: ArchiveConfig | None = None  # None: no [archive], nothing is archived


def resolve_routing(tags: tuple[str, ...], include_untagged: bool, *,
                    has_flags: bool) -> tuple[tuple[str, ...], bool]:
    """Enforce the routing invariant of a sink (its [[sink]] with the override flags) and return
    (tags, include_untagged). Raises ConfigError on a contradiction; its message names --tags
    only when the command has the sink flags (`has_flags`). (That a tags filter names known
    areas and waits for a current enrichment is checked and wired by spine.wiring, not here.)"""
    if include_untagged and not tags:
        hint = " or --tags" if has_flags else ""
        raise ConfigError(f"include_untagged needs a tags filter (tags in [[sink]]{hint})")
    return tags, include_untagged


def home_wiki(config: Config) -> SinkConfig | None:
    """The home wiki, your own, the home of the summaries that every other wiki copies: the wiki
    sink (provider "wiki") with home = true, else the only wiki sink, else None (home_of).
    Among several wiki sinks load_config makes sure exactly one has home = true."""
    wikis = [sink for sink in config.sinks.values() if sink.provider == "wiki"]
    return home_of(wikis, lambda wiki: wiki.home is True)


T = TypeVar("T")      # a wiki sink, as home_of's caller holds it


def home_of(wikis: Sequence[T], is_home: Callable[[T], bool]) -> T | None:
    """The home wiki among the wiki sinks `wikis` (SinkConfigs, or the app's raw [[sink]]
    tables): the one `is_home` (home = true), else the only one, else None."""
    return next((wiki for wiki in wikis if is_home(wiki)), wikis[0] if len(wikis) == 1 else None)


def is_summary_sink(sink: SinkConfig) -> bool:
    """Whether `sink` is a summary sink: a Hindsight sink with content = "summary", which sends
    the home wiki's chat files instead of the transcripts."""
    return sink.provider == "hindsight" and sink.content == "summary"


# The keys each table may hold: exactly what the parser below reads. Anything else is an error, so
# a misspelled key (`aproval`, or `approval` that TOML put into a following [enrich]) can never
# silently fall back to a default.
_TOP_LEVEL_KEYS = frozenset({
    "db", "author", "knowledge", "sink", "enrich", "archive",
    "app",          # the local app's table (spine_app): the core checks it is a table, not its keys
})
_KNOWLEDGE_KEYS = frozenset({"path", "format"})
# The wiki's file keys: paths, anchored like `db`, read by the CLI.
WIKI_PATH_KEYS = ("repo", "chat_template", "page_template", "page_prompt", "split_prompt")
# The wiki's forge keys and switches, as SinkConfig fields; token_file is a path, anchored like
# repo.
WIKI_FORGE_KEYS = ("forge", "web_url", "branch", "mode", "token_env", "token_file",
                   "maintain_pages", "home", "push_attempts")
# What git refuses in a branch name (git check-ref-format --branch): control characters, space,
# ~ ^ : ? * [ and \.
_BAD_REF_CHARS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
# The characters of a wiki's name with a forge: it names the branch spine/<name>.
_FORGE_NAME = re.compile(r"[A-Za-z0-9._-]+")
# The wiki's thresholds (keywords of spine.wiki.topics.Rules), in its order. Those in
# _WIKI_POSITIVE are integers of at least 1, merge_overlap a number in (0, 1], the rest integers
# of at least 0.
_WIKI_POSITIVE = ("promote_chats", "vocabulary_chats", "merge_min_shared", "review_limit")
_WIKI_RULES = ("promote_chats", "promote_days", "dormant_days", "vocabulary_chats",
               "merge_overlap", "merge_min_shared", "review_limit")
# The thresholds of the topic pages: [[sink]] key -> keyword of spine.wiki.plan.PageRules, in its
# order. Each is an integer of at least 1.
PAGE_RULE_KEYS = {"page_batch_tokens": "batch_tokens", "split_tokens": "split_tokens",
                  "related_limit": "related_limit", "related_min_shared": "related_min_shared",
                  "split_excerpt_chars": "split_excerpt_chars"}
# The keys every [[sink]] takes, whatever its provider.
COMMON_SINK_KEYS = frozenset({"name", "provider", "tags", "include_untagged", "approval"})
# The keys each provider takes beside them. The providers are those of spine.sink.SINK_BUILDERS,
# which cannot be imported here (spine.sink loads the wiki, which loads spine.enrich.llm, which
# imports this module); tests/test_config.py holds both equal. with_author belongs to the
# providers whose builder hands the author on, async_sources to those with an async mode, content
# to Hindsight, whose bank can get the summaries instead of the transcripts. A provider with an
# api_key takes api_key_env and api_key_file, where spine.wiring reads it (the key itself never
# stands in spine.toml), and with them the flag --api-key.
SINK_PROVIDER_KEYS = {
    "hindsight": frozenset({"base_url", "bank", "api_key_env", "api_key_file", "async_sources",
                            "timeout", "with_author", "content"}),
    "radar": frozenset({"base_url", "bank", "api_key_env", "api_key_file", "timeout"}),
    "wiki": frozenset({*WIKI_PATH_KEYS, *_WIKI_RULES, *PAGE_RULE_KEYS, *WIKI_FORGE_KEYS,
                       "language", "with_author"}),
}
_SINK_KEYS = COMMON_SINK_KEYS.union(*SINK_PROVIDER_KEYS.values())
# The [enrich] keys: EnrichConfig's fields but api_key, which spine.wiring reads from api_key_env
# or api_key_file (the key itself never stands in spine.toml).
_ENRICH_KEYS = frozenset({"base_url", "model", "areas", "provider", "api_key_env", "api_key_file",
                          "language", "max_input_tokens", "max_output_tokens", "timeout",
                          "extra_body", "prompt", "merge_prompt", "chars_per_token",
                          "thinking_off"})
# The [archive] keys: ArchiveConfig's fields.
_ARCHIVE_KEYS = frozenset({"path", "level"})


def _reject_unknown_keys(table: dict, valid: frozenset, what: str) -> None:
    """Raise ConfigError naming the keys of `table` outside `valid`; `what` starts the message."""
    unknown = set(table) - valid
    if unknown:
        raise ConfigError(f"{what}: {', '.join(sorted(unknown))}; "
                          f"valid: {', '.join(sorted(valid))}")


NO_HOME = "the ~ cannot be expanded (no such user or no home folder)"


def anchor_path(value: str, config_dir: Path) -> str:
    """A path from the config: ~ expanded, an absolute one kept, a relative one put below
    `config_dir` (the folder of spine.toml). The app anchors the raw values of its forms with
    it, as load_config does. A ~ that cannot be expanded (~user of no such user, no home
    folder) is a ConfigError naming the value."""
    try:
        q = Path(value).expanduser()
    except RuntimeError:
        raise ConfigError(f"path {value!r}: {NO_HOME}") from None
    return str(q if q.is_absolute() else config_dir / q)


def _check_base_url(url: str, what: str) -> None:
    """Raise ConfigError when the base_url `url` is no address http(s)://host[:port][/path]
    without a user or password (spine.probe.url_problem: a host getaddrinfo can encode, a port
    from 0 to 65535). `what` starts the message, which names the rule and never the URL: it may
    hold credentials."""
    problem = url_problem(url)
    if problem is not None:
        raise ConfigError(f"{what} base_url {problem} (an address http(s)://host[:port][/path])")


def _str(table: dict, key: str, where: str, *, required: bool = False) -> str | None:
    """`table[key]`, a non-empty string; None when it is absent and not `required`. `where`
    starts the message (`<where> <key> must be a non-empty string`), as for every helper
    below."""
    if key not in table and not required:
        return None
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} {key} must be a non-empty string")
    return value


def _int(table: dict, key: str, where: str, *, least: int = 1) -> int | None:
    """`table[key]`, an integer of at least `least` (1: positive, 0: non-negative; a bool is no
    integer here); None when absent."""
    if key not in table:
        return None
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        kind = "positive" if least >= 1 else "non-negative"
        raise ConfigError(f"{where} {key} must be a {kind} integer")
    return value


def _number(table: dict, key: str, where: str, *, unit: str = "") -> float | None:
    """`table[key]`, a positive finite number, as a float; None when absent. `unit` ends the
    message (" (seconds)")."""
    if key not in table:
        return None
    value = table[key]
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ConfigError(f"{where} {key} must be a positive number{unit}")
    return float(value)


def _bool(table: dict, key: str, where: str) -> bool | None:
    """`table[key]`, a boolean; None when absent."""
    if key not in table:
        return None
    if not isinstance(table[key], bool):
        raise ConfigError(f"{where} {key} must be a boolean")
    return table[key]


def _choice(table: dict, key: str, where: str, choices: tuple[str, ...]) -> str | None:
    """`table[key]`, one of `choices`; None when absent."""
    if key not in table:
        return None
    if table[key] not in choices:
        raise ConfigError(f"{where} {key} must be " + " or ".join(f'"{c}"' for c in choices))
    return table[key]


def _names(table: dict, key: str, where: str, what: str) -> tuple[str, ...]:
    """`table[key]`, a list of strings, as a tuple; () when absent. `what` names the strings
    (`<where> <key> must be a list of <what>`)."""
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ConfigError(f"{where} {key} must be a list of {what}")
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
        raise ConfigError(f"{where} {env} or {file}, not both")
    return values


def _parse_wiki_rules(where: str, s: dict) -> dict:
    """The wiki thresholds the [[sink]] table `s` gives, checked, in Rules order."""
    rules = {}
    for key in _WIKI_RULES:
        if key not in s:
            continue
        if key == "merge_overlap":
            # Above 0: a merge is never suggested for two topics without a shared chat.
            v = s[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1:
                raise ConfigError(f"{where} merge_overlap must be a number above 0 and at most 1")
            rules[key] = float(v)
        else:
            rules[key] = _int(s, key, where, least=1 if key in _WIKI_POSITIVE else 0)
    return rules


def _parse_page_rules(where: str, s: dict) -> dict:
    """The page thresholds the [[sink]] table `s` gives, checked, under the keywords of
    PageRules, in its order."""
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


def _parse_forge(name: str, where: str, s: dict, config_dir: Path) -> dict:
    """The forge keys and switches (WIKI_FORGE_KEYS) the [[sink]] table `s` gives, checked; a
    relative token_file anchored to `config_dir`. Only a wiki takes them (_parse_sink has refused
    them on any other provider). Each value: home and maintain_pages are booleans, push_attempts
    an integer of at least 1, one token source. How they combine: forge and web_url go together,
    mode = "pr_only" needs forge, web_url and a token, a key that only a forge uses (branch,
    mode, token_env, token_file, push_attempts) is an error without one, and the name must name
    the branch spine/<name>. With a forge, branch, mode and push_attempts get their defaults
    where `s` names none (maintain_pages gets its own in _parse_sink). Which wiki is the home
    wiki load_config checks across the sinks."""
    def fail(message: str):
        raise ConfigError(f"{where} {message}")

    forge, web_url = s.get("forge"), s.get("web_url")
    if "forge" in s and (not isinstance(forge, str) or forge not in FORGES):
        fail(f"unknown forge {forge!r}; valid: {', '.join(sorted(FORGES))}")
    if "web_url" in s and "forge" in s:
        # The forge class checks its own addresses, and its message names its address form
        # without repeating the value (credentials); a value that is not a string is checked as
        # "". Without a forge, "forge and web_url go together".
        try:
            FORGES[forge].parse_web_url(web_url if isinstance(web_url, str) else "")
        except ValueError as exc:
            fail(str(exc))
    token = _secret_source(s, "token", where, config_dir)
    mode = _choice(s, "mode", where, MODES)
    if "branch" in s and not _is_branch_name(s["branch"]):
        fail(f"branch {s['branch']!r} is not a branch name")
    switches = {key: _bool(s, key, where) for key in ("maintain_pages", "home")}
    push_attempts = _int(s, "push_attempts", where)
    if ("forge" in s) != ("web_url" in s):
        fail("forge and web_url go together")
    if mode == "pr_only" and not ("forge" in s and token):
        fail('mode = "pr_only" needs forge, web_url and a token (token_env or token_file)')
    if "forge" not in s:
        unused = [key for key in ("branch", "mode", "token_env", "token_file", "push_attempts")
                  if key in s]
        if unused:
            fail(f"{', '.join(unused)} not used without forge and web_url")
        return {key: value for key, value in switches.items() if value is not None}
    if not (_FORGE_NAME.fullmatch(name) and _is_branch_name(f"spine/{name}")):
        fail("a wiki with a forge needs a name of letters, digits, '.', '_' and '-' (it names "
             "the branch spine/<name>)")
    given = {key: value for key, value in switches.items() if value is not None}
    return {"forge": forge, "web_url": web_url, "branch": s.get("branch", DEFAULT_BRANCH),
            "mode": mode or DEFAULT_MODE, "push_attempts": push_attempts or DEFAULT_PUSH_ATTEMPTS,
            **token, **given}


def _parse_sink(i: int, s: dict, config_dir: Path) -> SinkConfig:
    """Validate one [[sink]] table into a SinkConfig. `i` is its 1-based position (for errors
    before a name is known). In this order: a non-empty string `name`; no key outside
    _SINK_KEYS; a `provider` of SINK_PROVIDER_KEYS; no key that provider does not take (beside
    the common ones); `repo` on a wiki; `base_url` and `bank`, where given, non-empty strings,
    the base_url an address http(s)://host[:port][/path] without a user or password
    (_check_base_url);
    `api_key_env` and `api_key_file` likewise, not both (_secret_source; spine.wiring
    reads the key). base_url and bank may stay open here: a flag can give them, and the CLI
    names what is still missing when it runs. A relative path of WIKI_PATH_KEYS (`repo`, the
    templates, the prompts), `token_file` and `api_key_file` is anchored to `config_dir`
    (~ expanded, absolute kept), like the [enrich] files. A Hindsight sink's `content`, where
    given, is one of CONTENTS, kept as given; with content = "summary" it takes no
    `async_sources` (the key counts, not its value). A wiki's `language`, where given, is a
    non-empty string, kept as given (like [enrich] language). The forge keys are checked by
    _parse_forge; a wiki's maintain_pages is DEFAULT_MAINTAIN_PAGES where `s` names none."""
    name = s.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"[[sink]] #{i} needs a non-empty string `name`")
    where = f"[[sink]] {name!r}:"
    _reject_unknown_keys(s, _SINK_KEYS, f"{where} unknown key(s)")
    providers = ", ".join(sorted(SINK_PROVIDER_KEYS))
    if "provider" not in s:
        raise ConfigError(f"[[sink]] {name!r} needs a provider; valid: {providers}")
    provider = s["provider"]
    if not isinstance(provider, str) or provider not in SINK_PROVIDER_KEYS:
        raise ConfigError(f"{where} unknown provider {provider!r}; valid: {providers}")
    _reject_unknown_keys(s, COMMON_SINK_KEYS | SINK_PROVIDER_KEYS[provider],
                         f"{where} not taken by provider {provider!r}")
    if provider == "wiki" and "repo" not in s:
        raise ConfigError(f"{where} provider 'wiki' needs repo")
    base_url, bank = _str(s, "base_url", where), _str(s, "bank", where)
    if base_url is not None:
        _check_base_url(base_url, where)
    api_key_source = _secret_source(s, "api_key", where, config_dir)
    async_sources = _names(s, "async_sources", where, "source names")
    # The runner compares the source of a chat's events, which is not always the format name
    # (claude-chat-export files give source claude-chat).
    sources = sorted({normalizer.source for normalizer in NORMALIZERS.values()})
    for src in async_sources:
        if src not in sources:
            hint = (f" (a format; its chats have the source {NORMALIZERS[src].source!r})"
                    if src in NORMALIZERS else "")
            raise ConfigError(f"{where} async_sources unknown source {src!r}{hint}; "
                              f"valid: {', '.join(sources)}")
    timeout = _number(s, "timeout", where, unit=" (seconds)")
    tags = _names(s, "tags", where, "tag names")
    include_untagged = bool(_bool(s, "include_untagged", where))
    if include_untagged and not tags:
        raise ConfigError(f"{where} include_untagged needs a tags filter (tags in [[sink]])")
    approval = _choice(s, "approval", where, ("auto", "manual")) or "auto"
    with_author = bool(_bool(s, "with_author", where))
    content = _choice(s, "content", where, CONTENTS)
    if content == "summary" and "async_sources" in s:
        raise ConfigError(f'{where} async_sources is not used with content = "summary" '
                          f'(a summary is sent synchronously)')
    language = _str(s, "language", where)
    paths = {key: anchor_path(_str(s, key, where), config_dir)
             for key in WIKI_PATH_KEYS if key in s}
    wiki_rules = _parse_wiki_rules(where, s)
    page_rules = _parse_page_rules(where, s)
    forge = _parse_forge(name, where, s, config_dir)
    if provider == "wiki":
        forge.setdefault("maintain_pages", DEFAULT_MAINTAIN_PAGES)
    return SinkConfig(name=name, provider=provider, base_url=base_url, bank=bank,
                      async_sources=async_sources, timeout=timeout, tags=tags,
                      include_untagged=include_untagged, approval=approval,
                      with_author=with_author, content=content, language=language,
                      wiki_rules=wiki_rules, page_rules=page_rules, **api_key_source, **paths,
                      **forge)


def _parse_enrich(e, config_dir: Path) -> EnrichConfig:
    """Validate the [enrich] table into an EnrichConfig. Required: base_url (an address
    http(s)://host[:port][/path] without a user or password, _check_base_url), model and areas;
    a relative `areas`, `prompt`, `merge_prompt`, `thinking_off` or `api_key_file` is anchored
    to `config_dir` (~ expanded, absolute kept). `api_key_env` or `api_key_file` (not both;
    _secret_source) names where the key is. The provider name is not checked here but
    where the client is built, as for a sink; the files are not read here either, nor is the
    key (spine.wiring.llm_client reads it)."""
    if not isinstance(e, dict):
        raise ConfigError("[enrich] must be a table")
    where = "[enrich]"
    _reject_unknown_keys(e, _ENRICH_KEYS, f"{where}: unknown key(s)")
    for key in ("base_url", "model", "areas"):
        _str(e, key, where, required=True)
    for key in ("provider", "language", "prompt", "merge_prompt", "thinking_off"):
        _str(e, key, where)
    _check_base_url(e["base_url"], where)
    api_key_source = _secret_source(e, "api_key", where, config_dir)
    for key in ("max_input_tokens", "max_output_tokens"):
        _int(e, key, where)
    numbers = {key: _number(e, key, where, unit=unit)
               for key, unit in (("timeout", " (seconds)"), ("chars_per_token", ""))
               if key in e}
    if "extra_body" in e and not isinstance(e["extra_body"], dict):
        raise ConfigError(f"{where} extra_body must be a table")
    # _ENRICH_KEYS are EnrichConfig's fields (but api_key): an absent key keeps its dataclass
    # default.
    paths = {key: anchor_path(e[key], config_dir)
             for key in ("areas", "prompt", "merge_prompt", "thinking_off") if key in e}
    cfg = EnrichConfig(**(dict(e) | api_key_source | numbers | paths))
    # The split budget in characters (given or default values): 0 or inf would crash the Enricher.
    if not 1 <= cfg.max_input_tokens * cfg.chars_per_token < math.inf:
        raise ConfigError("[enrich] max_input_tokens * chars_per_token must be at least "
                          "1 character and finite")
    return cfg


def _parse_archive(a, config_dir: Path) -> ArchiveConfig:
    """Validate the [archive] table into an ArchiveConfig. Required: path, a non-empty string,
    anchored to `config_dir` like `db` (~ expanded, absolute kept); level, the xz preset, is an
    integer from 0 to 9 (default 6; a bool is no integer here). The folder is neither created nor
    checked here."""
    if not isinstance(a, dict):
        raise ConfigError("[archive] must be a table")
    _reject_unknown_keys(a, _ARCHIVE_KEYS, "[archive]: unknown key(s)")
    path = _str(a, "path", "[archive]", required=True)
    level = a.get("level", 6)
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 9:
        raise ConfigError("[archive] level must be an integer from 0 to 9")
    return ArchiveConfig(path=anchor_path(path, config_dir), level=level)


def _check_wikis(sinks: dict[str, SinkConfig]) -> None:
    """The checks across the wiki sinks (provider "wiki"), in this order. Each wiki has a repo of
    its own (compared resolved; a repo that does not resolve is the CLI's to name), and a forge
    branch of its own: two with the same web_url (as given: no forge's parse_web_url changes it)
    and the same (effective) branch would be two clones of one branch pushing competing commits
    and copying between themselves. The same forge repo on another branch is
    fine. Among several wikis exactly one has home = true; the only one is the home wiki, so
    home = false on it is an error. A summary sink (provider "hindsight" with content =
    "summary") sends the home wiki's chat files, so it needs a wiki sink. Every other wiki copies
    its chat files from the home wiki, so it has no chat_template; and what the home wiki lacks
    neither another wiki nor a summary sink can copy: when the home wiki has a tags filter, each
    of them (in declaration order) needs one within its areas, and include_untagged only if the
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
            raise ConfigError(f"[[sink]] {wiki.name!r}: same repo as {earlier.name!r}; every "
                              f"wiki needs a repo of its own")
    on_branch: dict[tuple[str, str], SinkConfig] = {}
    for wiki in wikis:
        if wiki.web_url is None:
            continue
        earlier = on_branch.setdefault((wiki.web_url, wiki.branch), wiki)
        if earlier is not wiki:
            raise ConfigError(f"[[sink]] {wiki.name!r}: same forge branch as {earlier.name!r} "
                              f"({wiki.web_url} {wiki.branch}); every wiki needs a branch of "
                              f"its own")
    homes = [wiki for wiki in wikis if wiki.home]
    if len(wikis) > 1 and not homes:
        names = ", ".join(repr(wiki.name) for wiki in wikis)
        raise ConfigError(f"wiki sinks {names}: set home = true on exactly one (your own wiki, "
                          f"the home of the summaries)")
    if len(homes) > 1:
        raise ConfigError(f"[[sink]] {homes[1].name!r}: home = true on more than one wiki sink "
                          f"(already {homes[0].name!r})")
    if len(wikis) == 1 and wikis[0].home is False:
        raise ConfigError(f"[[sink]] {wikis[0].name!r}: the only wiki sink is the home wiki; "
                          f"drop home = false")
    summaries = [sink for sink in sinks.values() if is_summary_sink(sink)]
    if not wikis:
        if summaries:
            raise ConfigError(f'[[sink]] {summaries[0].name!r}: content = "summary" needs a wiki '
                              f'sink (its summaries are the chat files of the home wiki)')
        return
    home = homes[0] if homes else wikis[0]           # the one, after the checks above
    others = [wiki for wiki in wikis if wiki is not home]
    for wiki in others:
        if wiki.chat_template is not None:
            raise ConfigError(f"[[sink]] {wiki.name!r}: chat_template belongs to the home wiki "
                              f"{home.name!r}: this wiki copies its chat files")
    if not home.tags:
        return                                       # the home wiki takes every area
    areas = ", ".join(home.tags)
    # Everything that copies from the home wiki, in declaration order.
    copiers = [sink for sink in sinks.values() if sink in others or sink in summaries]
    for sink in copiers:
        if not sink.tags:
            what = "wiki" if sink.provider == "wiki" else "sink"
            raise ConfigError(f"[[sink]] {sink.name!r}: the home wiki {home.name!r} takes only "
                              f"the areas {areas}; give this {what} a tags filter within them")
        outside = [tag for tag in sink.tags if tag not in home.tags]
        if outside:
            raise ConfigError(f"[[sink]] {sink.name!r}: areas {', '.join(outside)} not in the "
                              f"home wiki {home.name!r} (tags {areas})")
        if sink.include_untagged and not home.include_untagged:
            raise ConfigError(f"[[sink]] {sink.name!r}: include_untagged needs include_untagged "
                              f"on the home wiki {home.name!r} too")


def load_config(path) -> Config:
    """Parse + validate a spine.toml. Raises ConfigError on a missing file, one that cannot be
    read (`cannot read <path>: <why>`) or is no UTF-8 text (`<path> is not UTF-8 text`),
    malformed TOML, an unknown key in any table, a `db` that is no non-empty string, an
    incomplete [[knowledge]] entry, one whose path is no non-empty string or whose format is no
    string, an unknown format, a [[sink]] without a provider or with an unknown one, a
    [[sink]] key its provider does not take, include_untagged without tags, a wiki without
    repo, a base_url, bank, api_key_env or api_key_file that is no non-empty string, a base_url
    that is no http(s) address with a valid host and port or that holds a user or password,
    api_key_env and api_key_file together, a mistyped [[sink]] key, an async_sources name that
    is no source, a content other than "chat" or "summary", async_sources on a summary sink
    (content = "summary"), a
    summary sink without a wiki sink, a sink with content = "summary" or approval = "manual"
    sharing its provider + bank, two wiki sinks on one repo or one forge branch, several wiki
    sinks without exactly one home = true, home = false on the only wiki sink, a chat_template
    on another wiki than the home wiki, another wiki or a summary sink whose tags filter does
    not lie within the home wiki's, an incomplete or mistyped [enrich] table, an [archive] that
    is no table, lacks its path or has a level outside 0-9, or an [app] that is no table (the
    area list, the wiki repo and its files are not read here, nor the archive folder, nor any
    secret, nor the keys of [app], which belong to the local app). No CLI/IO side effects
    beyond reading the file. Empty/absent sections are legal: db, [[sink]],
    and [[knowledge]] are all optional here (the CLI decides what a given command actually
    requires). Every path is anchored to the config's folder (~ expanded, an absolute one
    kept): `db` (DEFAULT_DB when absent), a [[knowledge]] entry's `resolved`, and the paths
    of [[sink]], [enrich] and [archive]."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"{p} is not UTF-8 text") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {p}: {os_reason(exc)}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from exc
    _reject_unknown_keys(data, _TOP_LEVEL_KEYS, "unknown top-level key(s)")
    config_dir = p.resolve().parent

    # Every path of spine.toml is anchored to its folder (~ expanded, an absolute one kept),
    # so the file means the same from any current folder.
    db = data.get("db", DEFAULT_DB)
    if not isinstance(db, str) or not db.strip():
        raise ConfigError("`db` must be a non-empty string")
    db = anchor_path(db, config_dir)

    author = data.get("author")
    if author is not None:
        if not isinstance(author, str) or not author.strip():
            raise ConfigError("`author` must be a non-empty string")
        author = author.strip()

    knowledge: list[KnowledgeEntry] = []
    if not isinstance(data.get("knowledge", []), list):
        raise ConfigError("knowledge must be an array of tables ([[knowledge]])")
    for i, entry in enumerate(data.get("knowledge", []), start=1):
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ConfigError(f"[[knowledge]] #{i} needs both `path` and `format`")
        _reject_unknown_keys(entry, _KNOWLEDGE_KEYS, f"[[knowledge]] #{i}: unknown key(s)")
        path, fmt = entry["path"], entry["format"]
        if not isinstance(path, str) or not path.strip():
            raise ConfigError(f"[[knowledge]] #{i}: `path` must be a non-empty string")
        if not isinstance(fmt, str):
            raise ConfigError(f"[[knowledge]] #{i}: `format` must be a string")
        if fmt not in NORMALIZERS:
            raise ConfigError(
                f"[[knowledge]] #{i} unknown format {fmt!r}; "
                f"valid: {', '.join(sorted(NORMALIZERS))}")
        knowledge.append(KnowledgeEntry(path=path, format=fmt,
                                        resolved=anchor_path(path, config_dir)))

    # Sinks are an array of named tables: [[sink]] (... name = "...").
    sinks: dict[str, SinkConfig] = {}
    if "sink" in data:
        raw = data["sink"]
        if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
            raise ConfigError("[[sink]] must be a table (use `[[sink]]` with a `name`)")
        for i, s in enumerate(raw, start=1):
            sink = _parse_sink(i, s, config_dir)
            if sink.name in sinks:
                raise ConfigError(f"[[sink]] duplicate name {sink.name!r}")
            sinks[sink.name] = sink
    _check_wikis(sinks)
    # The sync cursor and the retry list are keyed by (provider, bank), not by sink name. Another
    # sink on the bank of a manual one would consume its approvals (an approval only puts the chat
    # on that retry list) — and, with approval = "auto", deliver every chat into the shared bank.
    # A second sink on the bank of a summary sink would find nothing left to do, and the summary
    # sink's sync would get chats its own cursor never saw. Where both reasons apply, the summary
    # one is named. Two auto chat sinks sharing a bank only get a warning at sync time.
    first_on: dict[tuple[str, str], SinkConfig] = {}
    for sink in sinks.values():
        if sink.bank is None:
            continue                                 # a bank from --bank at run time
        earlier = first_on.setdefault((sink.provider, sink.bank), sink)
        if earlier is sink:
            continue
        for key, value in (("content", "summary"), ("approval", "manual")):
            if value in (getattr(earlier, key), getattr(sink, key)):
                raise ConfigError(f'[[sink]] {sink.name!r}: same provider and bank as '
                                  f'{earlier.name!r}; a sink with {key} = "{value}" needs a bank '
                                  f'of its own')
    # A sink that renders the author needs one: fail here rather than send documents nameless.
    for sink in sinks.values():
        if sink.with_author and author is None:
            raise ConfigError(f'[[sink]] {sink.name!r}: with_author = true needs a top-level '
                              f'author = "..." in spine.toml')

    enrich = _parse_enrich(data["enrich"], config_dir) if "enrich" in data else None
    archive = _parse_archive(data["archive"], config_dir) if "archive" in data else None

    # [app] holds the local app's settings; spine_app reads and checks them, Config has no field.
    if not isinstance(data.get("app", {}), dict):
        raise ConfigError("[app] must be a table")

    return Config(db=db, author=author, knowledge=knowledge, sinks=sinks, enrich=enrich,
                  archive=archive)
