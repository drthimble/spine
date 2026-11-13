# spine/config.py
from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from spine.normalizer import NORMALIZERS


class ConfigError(Exception):
    """Raised on a missing or malformed spine.toml."""


@dataclass(frozen=True)
class KnowledgeEntry:
    path: str
    format: str


@dataclass(frozen=True)
class SinkConfig:
    name: str                             # [[sink]] identity; selects the sink via `sync --sink NAME`
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None
    async_sources: tuple[str, ...] = ()   # source names projected async (e.g. ("claude-code",))
    timeout: float | None = None          # per-upsert HTTP timeout in seconds (default 120)
    tags: tuple[str, ...] = ()            # [[sink]] include-filter; empty = no filter
    include_untagged: bool = False        # with a filter: also push docs that ended up untagged
    approval: str = "auto"                # "auto" | "manual" (only approved chats reach the sink)
    with_author: bool = False             # render the top-level Config.author into each document
    repo: str | None = None               # wiki: the git repo, anchored to the config's directory
    chat_template: str | None = None      # wiki: chat file template, anchored like repo
    wiki_rules: dict = field(default_factory=dict)   # wiki: the thresholds given (Rules keywords)
    page_template: str | None = None      # wiki: topic page template, anchored like repo
    page_prompt: str | None = None        # wiki: the prompt that writes a page, anchored like repo
    split_prompt: str | None = None       # wiki: the prompt that splits a page, anchored like repo
    page_rules: dict = field(default_factory=dict)   # wiki: page thresholds (PageRules keywords)


@dataclass(frozen=True)
class EnrichConfig:
    base_url: str                     # OpenAI-compatible endpoint, e.g. http://host:4000/v1
    model: str
    areas: str                        # area-list file, anchored to the config file's directory
    provider: str = "openai"          # LLM adapter; checked when the client is built
    api_key: str | None = None
    language: str = "German"          # language of all prose; structure stays English
    max_input_tokens: int = 100_000   # chats above this (estimated by chars_per_token) are split
    max_output_tokens: int = 8192
    timeout: float = 900.0            # per-call HTTP timeout in seconds
    extra_body: dict = field(default_factory=dict)   # merged into every request; wins
    prompt: str | None = None         # prompt file, anchored like areas; None = shipped default
    merge_prompt: str | None = None   # prompt file for merging the parts of a split chat
    chars_per_token: float = 3.0      # the token estimate: characters per token


@dataclass(frozen=True)
class Config:
    db: str | None = None
    author: str | None = None             # this instance's author; sent only by with_author sinks
    knowledge: list[KnowledgeEntry] = field(default_factory=list)
    sinks: dict[str, SinkConfig] = field(default_factory=dict)   # by name, in declaration order
    enrich: EnrichConfig | None = None


def resolve_routing(tags: tuple[str, ...],
                    include_untagged: bool) -> tuple[tuple[str, ...], bool]:
    """Enforce the [[sink]] routing invariant and return (tags, include_untagged). Raises
    ConfigError on a contradiction. (That a tags filter names known areas and waits for a current
    enrichment is checked and wired by the CLI, not here.)"""
    if include_untagged and not tags:
        raise ConfigError("[[sink]] include_untagged = true needs a non-empty `tags` filter")
    return tags, include_untagged


# The keys each table may hold: exactly what the parser below reads. Anything else is an error, so
# a misspelled key (`aproval`, or `approval` that TOML put into a following [enrich]) can never
# silently fall back to a default.
_TOP_LEVEL_KEYS = frozenset({"db", "author", "knowledge", "sink", "enrich"})
_KNOWLEDGE_KEYS = frozenset({"path", "format"})
_SINK_KEYS = frozenset({"name", "provider", "base_url", "bank", "api_key", "async_sources",
                        "timeout", "tags", "include_untagged", "approval", "with_author",
                        "repo", "chat_template", "promote_chats", "promote_days", "dormant_days",
                        "vocabulary_chats", "merge_overlap", "merge_min_shared",
                        "review_limit", "page_template", "page_prompt", "split_prompt",
                        "page_batch_tokens", "split_tokens", "related_limit",
                        "related_min_shared", "split_excerpt_chars"})
# The wiki's file keys: paths, anchored like `db`, read by the CLI.
WIKI_PATH_KEYS = ("repo", "chat_template", "page_template", "page_prompt", "split_prompt")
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
_ENRICH_KEYS = frozenset({"base_url", "model", "areas", "provider", "api_key", "language",
                          "max_input_tokens", "max_output_tokens", "timeout", "extra_body",
                          "prompt", "merge_prompt", "chars_per_token"})


def _reject_unknown_keys(table: dict, valid: frozenset, what: str) -> None:
    """Raise ConfigError naming the keys of `table` outside `valid`; `what` starts the message."""
    unknown = set(table) - valid
    if unknown:
        raise ConfigError(f"{what}: {', '.join(sorted(unknown))}; "
                          f"valid: {', '.join(sorted(valid))}")


def _anchor(value: str, config_dir: Path) -> str:
    """A path from the config: ~ expanded, an absolute one kept, a relative one put below
    `config_dir`."""
    q = Path(value).expanduser()
    return str(q if q.is_absolute() else config_dir / q)


def _parse_wiki_rules(name: str, s: dict) -> dict:
    """The wiki thresholds the [[sink]] table `s` gives, checked, in Rules order."""
    rules = {}
    for key in _WIKI_RULES:
        if key not in s:
            continue
        v = s[key]
        if key == "merge_overlap":
            # Above 0: a merge is never suggested for two topics without a shared chat.
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v <= 1:
                raise ConfigError(
                    f"[[sink]] {name!r}: merge_overlap must be a number above 0 and at most 1")
            v = float(v)
        else:
            positive = key in _WIKI_POSITIVE
            if isinstance(v, bool) or not isinstance(v, int) or v < (1 if positive else 0):
                kind = "positive" if positive else "non-negative"
                raise ConfigError(f"[[sink]] {name!r}: {key} must be a {kind} integer")
        rules[key] = v
    return rules


def _parse_page_rules(name: str, s: dict) -> dict:
    """The page thresholds the [[sink]] table `s` gives, checked, under the keywords of
    PageRules, in its order."""
    rules = {}
    for key, keyword in PAGE_RULE_KEYS.items():
        if key in s:
            v = s[key]
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:
                raise ConfigError(f"[[sink]] {name!r}: {key} must be a positive integer")
            rules[keyword] = v
    return rules


def _parse_sink(i: int, s: dict, config_dir: Path) -> SinkConfig:
    """Validate one [[sink]] table into a SinkConfig. `i` is its 1-based position (for errors
    before a name is known). Required: a non-empty string `name`. Everything else is optional
    here — the CLI resolves provider/base_url/bank (from flags or this table) when it runs, and
    checks which keys the provider takes. A relative path of WIKI_PATH_KEYS (`repo`, the
    templates, the prompts) is anchored to `config_dir` (~ expanded, absolute kept), like the
    [enrich] files."""
    name = s.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError(f"[[sink]] #{i} needs a non-empty string `name`")
    if "require_tags" in s:
        raise ConfigError(f"[[sink]] {name!r}: require_tags was removed — a tags filter always "
                          f"waits for a current enrichment; delete the key")
    _reject_unknown_keys(s, _SINK_KEYS, f"[[sink]] {name!r}: unknown key(s)")
    async_sources = s.get("async_sources", [])
    if not isinstance(async_sources, list) or not all(isinstance(x, str) for x in async_sources):
        raise ConfigError(f"[[sink]] {name!r}: async_sources must be a list of source names")
    for src in async_sources:
        if src not in NORMALIZERS:
            raise ConfigError(
                f"[[sink]] {name!r}: async_sources unknown source {src!r}; "
                f"valid: {', '.join(sorted(NORMALIZERS))}")
    timeout = s.get("timeout")
    if timeout is not None and (isinstance(timeout, bool)
                                or not isinstance(timeout, (int, float)) or timeout <= 0):
        raise ConfigError(f"[[sink]] {name!r}: timeout must be a positive number (seconds)")
    tags = s.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(x, str) for x in tags):
        raise ConfigError(f"[[sink]] {name!r}: tags must be a list of tag names")
    include_untagged = s.get("include_untagged", False)
    if not isinstance(include_untagged, bool):
        raise ConfigError(f"[[sink]] {name!r}: include_untagged must be a boolean")
    approval = s.get("approval", "auto")
    if approval not in ("auto", "manual"):
        raise ConfigError(f'[[sink]] {name!r}: approval must be "auto" or "manual"')
    with_author = s.get("with_author", False)
    if not isinstance(with_author, bool):
        raise ConfigError(f"[[sink]] {name!r}: with_author must be a boolean")
    paths = {}
    for key in WIKI_PATH_KEYS:
        if key in s:
            v = s[key]
            if not isinstance(v, str) or not v.strip():
                raise ConfigError(f"[[sink]] {name!r}: {key} must be a non-empty string")
            paths[key] = _anchor(v, config_dir)
    wiki_rules = _parse_wiki_rules(name, s)
    page_rules = _parse_page_rules(name, s)
    if s.get("provider") == "wiki" and approval == "manual":
        raise ConfigError(f'[[sink]] {name!r}: approval = "manual" for a wiki comes with team '
                          f'wikis (project 2)')
    return SinkConfig(name=name, provider=s.get("provider"), base_url=s.get("base_url"),
                      bank=s.get("bank"), api_key=s.get("api_key"),
                      async_sources=tuple(async_sources),
                      timeout=float(timeout) if timeout is not None else None,
                      tags=tuple(tags), include_untagged=include_untagged,
                      approval=approval, with_author=with_author,
                      wiki_rules=wiki_rules, page_rules=page_rules, **paths)


def _parse_enrich(e, config_dir: Path) -> EnrichConfig:
    """Validate the [enrich] table into an EnrichConfig. Required: base_url, model and areas;
    a relative `areas`, `prompt` or `merge_prompt` is anchored to `config_dir` (~ expanded,
    absolute kept). The provider name is not checked here but where the client is built, as for
    a sink; the files are not read here either."""
    if not isinstance(e, dict):
        raise ConfigError("[enrich] must be a table")
    _reject_unknown_keys(e, _ENRICH_KEYS, "[enrich]: unknown key(s)")
    required = ("base_url", "model", "areas")
    for key in required + ("provider", "language", "prompt", "merge_prompt"):
        v = e.get(key)
        if (key in required or key in e) and (not isinstance(v, str) or not v.strip()):
            raise ConfigError(f"[enrich] {key} must be a non-empty string")
    if "api_key" in e and not isinstance(e["api_key"], str):
        raise ConfigError("[enrich] api_key must be a string")
    for key in ("max_input_tokens", "max_output_tokens"):
        v = e.get(key)
        if key in e and (isinstance(v, bool) or not isinstance(v, int) or v <= 0):
            raise ConfigError(f"[enrich] {key} must be a positive integer")
    tt = e.get("timeout")
    if "timeout" in e and (isinstance(tt, bool) or not isinstance(tt, (int, float)) or tt <= 0):
        raise ConfigError("[enrich] timeout must be a positive number (seconds)")
    if "extra_body" in e and not isinstance(e["extra_body"], dict):
        raise ConfigError("[enrich] extra_body must be a table")
    cpt = e.get("chars_per_token")
    if "chars_per_token" in e and (isinstance(cpt, bool) or not isinstance(cpt, (int, float))
                                   or not math.isfinite(cpt) or cpt <= 0):
        raise ConfigError("[enrich] chars_per_token must be a positive number")
    # _ENRICH_KEYS are exactly EnrichConfig's fields: an absent key keeps its dataclass default.
    values = dict(e)
    for key in ("areas", "prompt", "merge_prompt"):
        if key in e:
            values[key] = _anchor(e[key], config_dir)
    for key in ("timeout", "chars_per_token"):
        if key in e:
            values[key] = float(e[key])
    cfg = EnrichConfig(**values)
    # The split budget in characters (given or default values): 0 or inf would crash the Enricher.
    if not 1 <= cfg.max_input_tokens * cfg.chars_per_token < math.inf:
        raise ConfigError("[enrich] max_input_tokens * chars_per_token must be at least "
                          "1 character and finite")
    return cfg


def load_config(path) -> Config:
    """Parse + validate a spine.toml. Raises ConfigError on a missing file, malformed TOML,
    an unknown key in any table, an incomplete [[knowledge]] entry, an unknown format, a
    mistyped [[sink]] key, a sink with approval = "manual" sharing its provider + bank, a wiki
    sink with approval = "manual" or a second one, or an incomplete or mistyped [enrich] table
    (the area list, the wiki repo and its files are not read here). No CLI/IO side effects beyond
    reading the file. Empty/absent sections are legal: db, [[sink]], and [[knowledge]] are all
    optional here (the CLI decides what a given command actually requires)."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from exc
    _reject_unknown_keys(data, _TOP_LEVEL_KEYS, "unknown top-level key(s)")

    db = data.get("db")
    if db is not None:
        if not isinstance(db, str):
            raise ConfigError("`db` must be a string")
        # The SSOT is state that belongs next to its config: resolve a relative `db`
        # against the config file's directory (~ expanded, absolute kept) so spine.toml
        # is cwd-independent. ([[knowledge]] paths stay as-given — see spine.toml.example.)
        db = _anchor(db, p.resolve().parent)

    author = data.get("author")
    if author is not None:
        if not isinstance(author, str) or not author.strip():
            raise ConfigError("`author` must be a non-empty string")
        author = author.strip()

    knowledge: list[KnowledgeEntry] = []
    for i, entry in enumerate(data.get("knowledge", []), start=1):
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ConfigError(f"[[knowledge]] #{i} needs both `path` and `format`")
        _reject_unknown_keys(entry, _KNOWLEDGE_KEYS, f"[[knowledge]] #{i}: unknown key(s)")
        fmt = entry["format"]
        if fmt not in NORMALIZERS:
            raise ConfigError(
                f"[[knowledge]] #{i} unknown format {fmt!r}; "
                f"valid: {', '.join(sorted(NORMALIZERS))}")
        knowledge.append(KnowledgeEntry(path=entry["path"], format=fmt))

    # Sinks are an array of named tables: [[sink]] (... name = "..."). A single bare [sink]
    # table is no longer accepted — tomllib parses it as a dict, so catch that and point the
    # user at the new shape rather than letting a cryptic type error escape.
    sinks: dict[str, SinkConfig] = {}
    if "sink" in data:
        raw = data["sink"]
        if isinstance(raw, dict):
            raise ConfigError(
                "[sink] is now [[sink]]: declare one or more [[sink]] tables, each with a "
                "`name` (e.g. `[[sink]]` then `name = \"main\"`); a bare [sink] is unsupported")
        if not isinstance(raw, list) or not all(isinstance(x, dict) for x in raw):
            raise ConfigError("[[sink]] must be a table (use `[[sink]]` with a `name`)")
        for i, s in enumerate(raw, start=1):
            sink = _parse_sink(i, s, p.resolve().parent)
            if sink.name in sinks:
                raise ConfigError(f"[[sink]] duplicate name {sink.name!r}")
            sinks[sink.name] = sink
    # One wiki: it gives the enrichment its vocabulary (spine.cli._enrich_setup).
    wikis = [sink.name for sink in sinks.values() if sink.provider == "wiki"]
    if len(wikis) > 1:
        raise ConfigError(f"[[sink]] {wikis[1]!r}: only one wiki sink until team wikis "
                          f"(project 2); already {wikis[0]!r}")
    # The sync cursor and the retry list are keyed by (provider, bank), not by sink name. Another
    # sink on the bank of a manual one would consume its approvals (an approval only puts the chat
    # on that retry list) — and, with approval = "auto", deliver every chat into the shared bank.
    # Two auto sinks sharing a bank only get a warning at sync time.
    first_on: dict[tuple[str, str], SinkConfig] = {}
    for sink in sinks.values():
        if not (isinstance(sink.provider, str) and sink.provider
                and isinstance(sink.bank, str) and sink.bank):
            continue                                 # resolved from flags at run time
        earlier = first_on.setdefault((sink.provider, sink.bank), sink)
        if earlier is not sink and "manual" in (earlier.approval, sink.approval):
            raise ConfigError(f'[[sink]] {sink.name!r}: same provider and bank as '
                              f'{earlier.name!r}; a sink with approval = "manual" needs a bank '
                              f'of its own')
    # A sink that renders the author needs one: fail here rather than send documents nameless.
    for sink in sinks.values():
        if sink.with_author and author is None:
            raise ConfigError(f'[[sink]] {sink.name!r}: with_author = true needs a top-level '
                              f'author = "..." in spine.toml')

    enrich = _parse_enrich(data["enrich"], p.resolve().parent) if "enrich" in data else None

    return Config(db=db, author=author, knowledge=knowledge, sinks=sinks, enrich=enrich)
