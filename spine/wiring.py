# spine/wiring.py
"""How the commands get their sinks from spine.toml and the flags: select the [[sink]]s a command
targets (select_sinks, wiki_sink, page_wiki), resolve one with the override flags
(ResolvedSink), prepare a wiki (its repo, forge, templates, prompts and LLM client), build it
(prepared_sink_for to deliver; sink_for with only the repo and forge, to delete or check) and
gate it (gate_for: the preconditions and the Gate; runner_for adds the SinkRunner); pull before
writing, the area list, the LLM client of [enrich] (llm_client, for _prepare_wiki and
spine.cli), and the flags `sync` and `run` share (add_sink_flags, SinkFlags). build_sink and
build_llm_client are the test seams: tests patch them on this module, so they are called by
their global name here, and spine.cli (which this module never imports) reaches
build_llm_client only through `wiring.llm_client`."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from functools import partial
from pathlib import Path

from spine.approvals import ApprovalGate, ApprovalStore
from spine.config import (COMMON_SINK_KEYS, DEFAULT_MAINTAIN_PAGES, SINK_PROVIDER_KEYS, Config,
                          ConfigError, EnrichConfig, SinkConfig, home_wiki, is_summary_sink,
                          resolve_routing)
from spine.enrich import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, ENRICHMENT_PARTS, LLM_PROVIDERS,
                          MERGE_PROMPT_REQUIRED, PROMPT_REQUIRED, WIKI_AREAS_FILE, AreaList,
                          AreaListError, AreaSource, ChatClient, EffectiveAreas, EnrichStore,
                          load_areas, load_prompt, merge_area_lists)
from spine.errtext import os_reason
from spine.log import EventLog
from spine.probe import url_problem
from spine.secret import read_secret
from spine.sink import (DELETING_PROVIDERS, SINK_BUILDERS, CursorStore, Gate, ResolvedSink,
                        SinkRunner)
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent, Precondition
from spine.template import TemplateFileError
from spine.wiki.anchors import slug
from spine.wiki.chatfile import DEFAULT_CHAT_TEMPLATE, load_chat_template
from spine.wiki.forge import FORGES, Forge, read_token
from spine.wiki.git import WikiRepoError
from spine.wiki.pagefile import DEFAULT_PAGE_TEMPLATE, load_page_template, page_template_findings
from spine.wiki.pages import PageSetup
from spine.wiki.plan import PageRules
from spine.wiki.repo import check_repo, refuse_linked
from spine.wiki.synth import (DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT, PAGE_PROMPT_REQUIRED,
                              SPLIT_PROMPT_REQUIRED, load_wiki_prompt)

@dataclass(frozen=True)
class SinkFlags:
    """The sink flags of `sync`/`run` (add_sink_flags), as parsed: --provider and the override
    flags, None (False for --include-untagged) where not given. Read from args by each command
    step that takes them (sink_flags)."""
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None
    timeout: float | None = None
    tags: tuple[str, ...] | None = None
    include_untagged: bool = False


def sink_flags(args) -> SinkFlags | None:
    """The SinkFlags of a command's args; None for a command without these flags (delete, the
    approval commands, wiki)."""
    if not hasattr(args, "bank"):
        return None
    values = {field.name: getattr(args, field.name) for field in fields(SinkFlags)}
    if values["tags"] is not None:
        values["tags"] = tuple(values["tags"])         # argparse appends to a list
    return SinkFlags(**values)


def add_sink_flags(parser: argparse.ArgumentParser) -> None:
    """The flags `sync` and `run` both take: --sink, --provider (every provider but the wiki,
    which needs its repo from a [[sink]]), the override flags (SinkFlags), --replay."""
    parser.add_argument("--sink", default=None, metavar="NAME",
                        help="target just this [[sink]] (default: fan out to every defined sink)")
    parser.add_argument("--provider", default=None, choices=sorted(set(SINK_BUILDERS) - {"wiki"}))
    parser.add_argument("--bank", default=None)
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--timeout", type=float, default=None,
                        help="per-upsert HTTP timeout (s)")
    parser.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    parser.add_argument("--tags", action="append", default=None, metavar="AREA",
                        help="push only conversations in this area of the [enrich] area list "
                             "(repeatable; waits until their enrichment is current; needs "
                             "[enrich])")
    parser.add_argument("--include-untagged", action="store_true",
                        help="with --tags: also push conversations that ended up without areas")


# Field/routing flags that override ONE sink's config, by SinkFlags field. Ambiguous in fan-out
# (they can't apply to every sink at once), so they require --sink when more than one [[sink]]
# is defined. (--provider is none of them: it names the provider of the sync from flags alone.)
_SINK_OVERRIDE_FLAGS = {
    "base_url": "--base-url", "bank": "--bank", "api_key": "--api-key", "timeout": "--timeout",
    "tags": "--tags", "include_untagged": "--include-untagged",
}
_SINK_BOOL_FLAGS = {"include_untagged"}   # store_true (default False); rest default None


def _flag_given(name: str, value) -> bool:
    """True iff this override flag was actually passed (not left at its argparse default).
    Tested by identity, not truthiness, so a falsey-but-given value still counts (e.g.
    `--timeout 0` is 0.0 == False, which an `in (None, False)` check would wrongly ignore)."""
    return value is True if name in _SINK_BOOL_FLAGS else value is not None


def select_sinks(cfg: Config | None, flags: SinkFlags | None, name: str | None,
                 cmd: str) -> tuple[list[SinkConfig], str | None]:
    """select_named_sinks for a command whose --sink names at most one sink (`name`)."""
    return select_named_sinks(cfg, flags, None if name is None else [name], cmd)


def select_named_sinks(cfg: Config | None, flags: SinkFlags | None, names: Sequence[str] | None,
                       cmd: str) -> tuple[list[SinkConfig], str | None]:
    """Decide which sink(s) this invocation targets: (sinks, None), or ([], the error message,
    not yet printed; the caller prints and records it). `names` are the --sink values (None: not
    given; only `spine delete` repeats --sink); `flags` is None for a command without the sink
    flags (as if none were given; no message suggests them); `cmd` prefixes the messages (`run`
    checks its selection as `run` before it reads anything in, and its sync selects again as
    `sync`).
    With [[sink]] config: --provider, which names the provider of the sync from flags alone, is
    an error, even when it repeats a configured one (every [[sink]] names its own; checked
    first); --sink NAME picks that sink (several: those, in spine.toml's order; the first
    unknown one is an error), else fan out to all; the override flags require --sink when
    >1 sink is defined (they can't sensibly apply to all at once). With no [[sink]] config:
    synthesize a single sink from flags (the no-config 'small usage' path)."""
    has_flags = flags is not None
    flags = SinkFlags() if flags is None else flags
    cfg_sinks = list(cfg.sinks.values()) if (cfg is not None and cfg.sinks) else []
    if not cfg_sinks:
        if names:
            hint = ", or drop --sink and pass sink flags" if has_flags else ""
            return [], (f"{cmd}: --sink {names[0]!r} given but no [[sink]] is defined (add a "
                        f"[[sink]] to spine.toml{hint})")
        return [SinkConfig(name="(flags)")], None     # everything comes from flags

    if flags.provider is not None:
        return [], (f"{cmd}: --provider applies only without a [[sink]] in spine.toml (every "
                    f"[[sink]] names its provider)")
    if names:
        unknown = [n for n in names if n not in cfg.sinks]
        if unknown:
            return [], (f"{cmd}: unknown --sink {unknown[0]!r}; defined: "
                        f"{', '.join(s.name for s in cfg_sinks)}")
        return [s for s in cfg_sinks if s.name in names], None

    if len(cfg_sinks) > 1:
        used = [label for key, label in _SINK_OVERRIDE_FLAGS.items()
                if _flag_given(key, getattr(flags, key))]
        if used:
            return [], (f"{cmd}: {', '.join(used)} require --sink NAME when multiple sinks are "
                        f"defined ({len(cfg_sinks)}: {', '.join(s.name for s in cfg_sinks)})")
    return cfg_sinks, None


def wiki_sink(cfg: Config | None, name: str | None) -> tuple[SinkConfig | None, str | None]:
    """The wiki [[sink]] of `spine wiki`: the one named by --sink (`name`: any wiki, the home
    wiki or another), else the home wiki (home_wiki: with several wikis the one with
    home = true); or the error message (not yet printed)."""
    wikis = [s for s in cfg.sinks.values() if s.provider == "wiki"] if cfg is not None else []
    if not wikis:
        return None, "wiki: no [[sink]] with provider 'wiki' in spine.toml"
    if name is None:
        return home_wiki(cfg), None
    chosen = [s for s in wikis if s.name == name]
    if not chosen:
        return None, (f"wiki: --sink {name!r} is no wiki sink; wiki sinks: "
                      f"{', '.join(s.name for s in wikis)}")
    return chosen[0], None


def page_wiki(cfg: Config | None, name: str | None) -> tuple[SinkConfig | None, str | None]:
    """The wiki [[sink]] of `spine wiki regen` and `relabel`: the one named by --sink (`name`,
    as wiki_sink takes it), else the one wiki that maintains pages (maintains_pages); or the
    error message (not yet printed): none, or several (named in spine.toml's order)."""
    wikis = [s for s in cfg.sinks.values() if s.provider == "wiki"] if cfg is not None else []
    if name is not None or not wikis:
        return wiki_sink(cfg, name)
    pages = [s for s in wikis if maintains_pages(s)]
    if not pages:
        return None, "wiki: no wiki maintains pages (maintain_pages = false on every wiki)"
    if len(pages) > 1:
        return None, (f"wiki: several wikis maintain pages "
                      f"({', '.join(s.name for s in pages)}); name one with --sink")
    return pages[0], None


def untouched_deleting_sinks(cfg: Config, touched: set[str]) -> list[str]:
    """The configured sinks outside `touched` (a --sink run) that could have deleted the chat,
    in spine.toml's order: known by their provider (DELETING_PROVIDERS), none is built."""
    return [name for name, sink_cfg in cfg.sinks.items()
            if name not in touched and sink_cfg.provider in DELETING_PROVIDERS]


def _resolve(cfg: Config | None, sink: SinkConfig,
             flags: SinkFlags | None) -> tuple[ResolvedSink | None, str | None]:
    """Resolve ONE sink: (its ResolvedSink, None), or (None, the error message, not yet printed;
    the caller prints and records it). Its config is the [[sink]] with the override flags given
    (precedence flag > this sink's config): base_url, bank, api_key, timeout and the routing
    (tags, include_untagged; the invariant checked by resolve_routing). The api_key is --api-key
    when given, else read from the sink's api_key_env or api_key_file (read_secret; the file is
    not read when the flag is given). A value neither gives stays None, so the sink's
    constructor holds its default. The provider is the sink's own (spine.toml has checked its
    keys for it); only the sink of the flags path takes it from --provider. The author is the
    top-level `author` for a `with_author` sink, else None; the home is the home wiki's [[sink]]
    (home_wiki; as configured, unchecked: prepared_sink_for checks it) for a sink that takes the
    home wiki's chat files — another wiki than the home wiki (v2-wiki-team-app-design §5.5.5)
    and a summary sink (provider "hindsight", content = "summary") — else (the home wiki
    itself, any other sink, the flags path) None. `flags` is None for a command without the
    sink flags: as if none were given. An error, `sink '<name>': …`: a value the provider
    needs is unresolved (any but a wiki: provider/base_url/bank; the message names their flags
    only where the command has them), an override flag is given that the provider does not take
    (--base-url, --bank, --api-key or --timeout at a wiki; --api-key goes with api_key_file), a
    --base-url that spine.toml would refuse (spine.probe.url_problem; the message names the rule,
    never the URL), the
    routing invariant is violated (its message names --tags only where the command has it), or
    the api_key's source is missing, empty or unreadable (the message names the source, never
    the key). In fan-out the override flags are gated out (select_sinks), so none is given."""
    name = sink.name
    has_flags = flags is not None
    flags = SinkFlags() if flags is None else flags
    provider = sink.provider if sink.provider is not None else flags.provider
    # The override flags given, by SinkConfig field.
    given = {key: getattr(flags, key) for key in _SINK_OVERRIDE_FLAGS
             if _flag_given(key, getattr(flags, key))}
    if provider != "wiki":
        missing = [(key, flag) for key, flag, value in (
            ("provider", "--provider", provider),
            ("base_url", "--base-url", given.get("base_url", sink.base_url)),
            ("bank", "--bank", given.get("bank", sink.bank))) if value is None]
        if missing:
            hint = f" or pass {', '.join(flag for _, flag in missing)}" if has_flags else ""
            return None, (f"sink {name!r}: missing {', '.join(key for key, _ in missing)} "
                          f"(set in [[sink]]{hint})")
    # A field flag the provider does not take; every provider takes the common keys (routing).
    # --api-key replaces the key that api_key_env or api_key_file names: a provider takes it
    # along with them.
    takes = COMMON_SINK_KEYS | SINK_PROVIDER_KEYS[provider]
    refused = [_SINK_OVERRIDE_FLAGS[key] for key in given
               if ("api_key_file" if key == "api_key" else key) not in takes]
    if refused:
        return None, f"sink {name!r}: provider {provider!r} does not take {', '.join(refused)}"
    problem = url_problem(given["base_url"]) if "base_url" in given else None
    if problem is not None:
        # As load_config checks a base_url in spine.toml: the rule, never the URL.
        return None, (f"sink {name!r}: --base-url {problem} (an address "
                      f"http(s)://host[:port][/path])")
    try:
        tags, include_untagged = resolve_routing(
            given.get("tags", sink.tags), given.get("include_untagged", sink.include_untagged),
            has_flags=has_flags)
    except ConfigError as exc:
        return None, f"sink {name!r}: {exc}"
    if "api_key" not in given:
        try:
            given["api_key"] = read_secret("api_key", sink.api_key_env, sink.api_key_file)
        except ValueError as exc:
            return None, f"sink {name!r}: {exc}"
    config = replace(sink, **(given | {"provider": provider, "tags": tags,
                                       "include_untagged": include_untagged}))
    # with_author stands only on a [[sink]] of spine.toml, so cfg is set when it is true.
    author = cfg.author if config.with_author else None
    takes_home = provider == "wiki" or is_summary_sink(config)
    home = home_wiki(cfg) if cfg is not None and takes_home else None
    if home is not None and home.name == name:
        home = None                                    # the home wiki itself
    return ResolvedSink(config, author=author, home=home), None


def check_home(resolved: ResolvedSink) -> str | None:
    """The home wiki's repo of a sink that takes the home wiki's chat files (`resolved.home`:
    another wiki, a summary sink): the error message (not yet printed) when check_repo refuses
    it, `sink '<name>': the home wiki '<home>': <reason>`; else (also without a home) None."""
    home = resolved.home
    if home is None:
        return None
    try:
        check_repo(home.repo)
    except WikiRepoError as exc:
        return f"sink {resolved.config.name!r}: the home wiki {home.name!r}: {exc}"
    return None


def _prepare_wiki_forge(resolved: ResolvedSink) -> tuple[dict | None, str | None]:
    """The part of _prepare_wiki that `spine delete` runs as well: the repo must be the top of a
    git work tree (never a folder inside another repo, where its commit would land;
    check_repo: a missing repo is `wiki repo <repo> does not exist (run spine wiki init)`); with
    a forge, its token is read and the forge built (wiki_forge: a missing, empty or
    unreadable source names itself, never the token).
    Returns (the Publisher's keywords, None): {} without a forge, else the forge, the token and
    its source (`forge`, `token`, `token_source`); or (None, the error message, not yet
    printed).
    Deleting never reads the home wiki, so its repo is not checked here (check_home is for a
    sink prepared whole). No template, prompt or LLM, nothing on the network."""
    c = resolved.config
    try:
        check_repo(c.repo)
    except WikiRepoError as exc:
        return None, f"sink {c.name!r}: {exc}"
    if c.forge is None:
        return {}, None
    try:
        forge, token = wiki_forge(c)
    except ValueError as exc:
        return None, f"sink {c.name!r}: {exc}"
    return {"forge": forge, "token": token, "token_source": token_source(c)}, None


def wiki_forge(sink: SinkConfig) -> tuple[Forge, str | None]:
    """(the forge, its token) of the wiki [[sink]] `sink`, which has a forge: the token read
    from token_env or token_file (None without either) and the forge built
    (FORGES[forge](web_url, token)); nothing on the network. A source that is missing, empty or
    unreadable, or a token or web_url the forge refuses, is a ValueError that names the source,
    never the token."""
    token = read_token(sink.token_env, sink.token_file)
    return FORGES[sink.forge](sink.web_url, token), token


def token_source(sink: SinkConfig) -> str:
    """How messages name the forge token of the wiki `sink`: "token_env NAME" or
    "token_file PATH"; "" when it sets neither. Never the token."""
    if sink.token_env is not None:
        return f"token_env {sink.token_env}"
    if sink.token_file is not None:
        return f"token_file {sink.token_file}"
    return ""


def maintains_pages(sink: SinkConfig) -> bool:
    """Whether a wiki [[sink]] writes its pages: its maintain_pages, else
    DEFAULT_MAINTAIN_PAGES."""
    return sink.maintain_pages if sink.maintain_pages is not None else DEFAULT_MAINTAIN_PAGES


def _prepare_wiki(resolved: ResolvedSink, enrich: EnrichConfig | None,
                  enrich_store: EnrichStore) -> tuple[dict | None, str | None]:
    """Check a resolved wiki sink before it is built and return (the keywords its builder takes
    besides the resolved sink, None), or (None, the error message, not yet printed): the repo
    and the forge as _prepare_wiki_forge checks them (its keywords, which build the Publisher;
    every other one is a WikiSink keyword); for another wiki than the home wiki, the home
    wiki's repo (it copies its chat files from there: a repo check_repo refuses is
    `sink '<name>': the home wiki '<home>': <reason>`); for the home wiki, the chat template
    (`chat_template`; another wiki renders none) and, with maintain_pages (maintains_pages),
    the page template, the page prompt and the split prompt (each configured or shipped)
    readable and valid, the page template also in the structure of the page it renders
    (page_template_findings, on an empty page, with the anchor rule of the wiki's forge,
    Forgejo's without one); the chat files come from the stored enrichments (`enrichment_of`).
    With maintain_pages and [enrich] (`enrich`), its provider must be known (llm_client), and
    `pages` is the PageSetup the page step writes with: through its LLM, in the wiki's
    `language`, else in `[enrich] language` (the one place that chooses), with its token
    estimate, the [[sink]]'s page_rules and the forge's anchor rule, printing a progress line
    per page fold or rebuild and per split check. Without [enrich] the wiki gets no page setup:
    it cannot deliver anyway (preconditions_for refuses a sink that needs the enrichment),
    and without maintain_pages the page template, the prompts, the LLM and the language are left
    alone (another instance writes the pages)."""
    prepared, error = _prepare_wiki_forge(resolved)
    if error is not None:
        return None, error
    c, home = resolved.config, resolved.home
    name = c.name
    maintain_pages = maintains_pages(c)
    files = []
    if home is not None:
        error = check_home(resolved)
        if error is not None:
            return None, error
    else:
        files.append(("chat template", c.chat_template, DEFAULT_CHAT_TEMPLATE,
                      load_chat_template, "chat_template"))
    if maintain_pages:
        files += [
            ("page template", c.page_template, DEFAULT_PAGE_TEMPLATE, load_page_template,
             "page_template"),
            ("page prompt", c.page_prompt, DEFAULT_PAGE_PROMPT,
             partial(load_wiki_prompt, required=PAGE_PROMPT_REQUIRED), "page_prompt"),
            ("split prompt", c.split_prompt, DEFAULT_SPLIT_PROMPT,
             partial(load_wiki_prompt, required=SPLIT_PROMPT_REQUIRED), "split_prompt")]
    texts = {}
    for what, path, shipped, load, keyword in files:
        path = path or str(shipped)
        try:
            texts[keyword] = load(path)
        except (OSError, UnicodeDecodeError) as exc:
            return None, f"sink {name!r}: the {what} {path!r} cannot be read ({os_reason(exc)})"
        except TemplateFileError as exc:
            return None, f"sink {name!r}: the {what} is invalid: {exc}"
    prepared["enrichment_of"] = enrich_store.get
    if "chat_template" in texts:
        prepared["chat_template"] = texts["chat_template"]
    if not maintain_pages:
        return prepared, None
    # The anchors as the wiki's forge makes them; Forgejo's rule without a forge.
    forge = prepared.get("forge")
    anchor_rule = slug if forge is None else forge.slug
    findings = page_template_findings(texts["page_template"], slug=anchor_rule)
    if findings:
        path = c.page_template or str(DEFAULT_PAGE_TEMPLATE)
        return None, (f"sink {name!r}: the page template is invalid: {path}: "
                      f"{'; '.join(findings)}")
    if enrich is not None:
        client, error = llm_client(enrich)
        if error is not None:
            return None, f"sink {name!r}: {error}"
        prepared["pages"] = PageSetup.build(
            client, template=texts["page_template"], page_prompt=texts["page_prompt"],
            split_prompt=texts["split_prompt"],
            language=c.language if c.language is not None else enrich.language,
            chars_per_token=enrich.chars_per_token, page_rules=PageRules(**c.page_rules),
            slug=anchor_rule, progress=print)
    return prepared, None


def build_sink(resolved: ResolvedSink, prepared: dict):
    """The sink of a resolved [[sink]]. `prepared` holds the keywords _prepare_wiki (for `spine
    delete` _prepare_wiki_forge) returned for a wiki, else it is {}. Tests patch this."""
    return SINK_BUILDERS[resolved.config.provider](resolved, prepared)


def build_llm_client(cfg: EnrichConfig) -> ChatClient:
    """The LLM client of `[enrich] provider` (which llm_client has checked). Tests patch this."""
    return LLM_PROVIDERS[cfg.provider](cfg)


def keyed_enrich(enrich: EnrichConfig) -> tuple[EnrichConfig | None, str | None]:
    """`enrich` with its api_key read from api_key_env or api_key_file by read_secret (None
    without either), as build_llm_client takes it; or the error message without the caller's
    prefix (not yet printed) when `[enrich] provider` is unknown or the key's source is missing,
    empty or unreadable (the message names the source, never the key)."""
    if enrich.provider not in LLM_PROVIDERS:
        return None, (f"unknown LLM provider {enrich.provider!r}; "
                      f"valid: {', '.join(sorted(LLM_PROVIDERS))}")
    try:
        key = read_secret("api_key", enrich.api_key_env, enrich.api_key_file)
    except ValueError as exc:
        return None, str(exc)
    return replace(enrich, api_key=key), None


def llm_client(enrich: EnrichConfig) -> tuple[ChatClient | None, str | None]:
    """The LLM client of [enrich] (build_llm_client, handed keyed_enrich's `enrich`), or
    keyed_enrich's error message: _prepare_wiki puts `sink '<name>': ` before it,
    cli._enrich_setup `<cmd>: `."""
    keyed, error = keyed_enrich(enrich)
    if error is not None:
        return None, error
    return build_llm_client(keyed), None


def sink_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None
             ) -> tuple[ResolvedSink | None, object | None, str | None]:
    """Resolve ONE sink (_resolve) and build it with only what deleting and checking need:
    (resolved, the built sink, None), or (None, None, the error message) — not yet printed or
    recorded; the caller does that. A wiki gets only its repo and forge checked
    (_prepare_wiki_forge): `spine delete` writes no chat file and reads no home wiki, `spine
    check` checks the home wiki's repo itself. Such a sink can delete, never deliver: a sink
    that delivers comes from prepared_sink_for."""
    resolved, error = _resolve(cfg, sink, flags)
    if error is not None:
        return None, None, error
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared, error = _prepare_wiki_forge(resolved)
        if error is not None:
            return None, None, error
    return resolved, build_sink(resolved, prepared), None


def prepared_sink_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None, *,
                      enrich_store: EnrichStore
                      ) -> tuple[ResolvedSink | None, object | None, str | None]:
    """Resolve ONE sink (_resolve), prepare it whole and build it, as everything that writes
    chats into it needs it (sync, the approval commands, `spine wiki`): (resolved, the built
    sink, None), or (None, None, the error message) — not yet printed or recorded; the caller
    does that. A wiki is prepared by _prepare_wiki (its chat files come from `enrich_store`), a
    summary sink gets the home wiki's repo checked (check_home: it sends the chat files from
    there)."""
    resolved, error = _resolve(cfg, sink, flags)
    if error is not None:
        return None, None, error
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared, error = _prepare_wiki(resolved, cfg.enrich if cfg is not None else None,
                                        enrich_store)
    elif resolved.home is not None:
        error = check_home(resolved)                  # a summary sink
    if error is not None:
        return None, None, error
    return resolved, build_sink(resolved, prepared), None


def pull(name: str, sink) -> str | None:
    """Before anything writes into the sink `name`: its optional `pull` hook (WikiSink: bring
    its forge's branch in; without a forge it does nothing); a sink without one has nothing to
    pull. Returns the error message (not yet printed) when the pull fails — a merge conflict, a
    forge out of reach, a refused token — else None."""
    hook = getattr(sink, "pull", None)
    if hook is None:
        return None
    try:
        hook()
    except WikiRepoError as exc:
        return f"sink {name!r}: {exc}"
    return None


def area_list(cfg: Config | None) -> EffectiveAreas:
    """The effective area list of `cfg` (read_effective_areas): its [enrich] area list merged
    with the _meta/areas.txt of every wiki [[sink]] in the order of spine.toml, the home wiki's
    (home_wiki) a must; EffectiveAreas(None, None, (), ()) without a config or without [enrich].
    Its error is not yet printed: every sink with a tags filter reports it as its own error, the
    others still run."""
    if cfg is None or cfg.enrich is None:
        return EffectiveAreas(None, None, (), ())
    home = home_wiki(cfg)
    return read_effective_areas(Path(cfg.enrich.areas),
                                [(sink.name, Path(sink.repo), sink is home)
                                 for sink in cfg.sinks.values() if sink.provider == "wiki"])


def read_effective_areas(own: Path, wikis: Sequence[tuple[str, Path, bool]]) -> EffectiveAreas:
    """The effective area list: the own list (`own`, required) merged with the _meta/areas.txt
    of every wiki in `wikis` ((sink name, working copy, is the home wiki), in spine.toml order),
    each as its last run left it. Takes paths, not a Config, so the app can call it on a
    spine.toml that load_config rejects. A working copy without the file contributes nothing; a
    missing working copy is a warning (home wiki too). An own list, or a home wiki's file, that
    cannot be read or is invalid is the error; a side wiki's is a warning and the wiki is left
    out (v2-wiki-team-app-design §5.5.5: a colleague's typo must not stop every instance). A wiki's
    file that is a symbolic link (or sits in one) or lies outside its working copy counts as
    unreadable and is never opened (refuse_linked). No message is printed yet."""
    try:
        own_areas = load_areas(own)
    except (OSError, UnicodeDecodeError) as exc:
        return EffectiveAreas(None, f"the [enrich] area list {str(own)!r} cannot be read "
                                    f"({os_reason(exc)})", (), ())
    except AreaListError as exc:
        return EffectiveAreas(None, f"the [enrich] area list is invalid: {exc}", (), ())
    sources, warnings = [AreaSource("own", own_areas)], []
    for name, repo, is_home in wikis:
        if not Path(repo).is_dir():
            warnings.append(f"sink {name!r}: no working copy (run spine wiki init); its areas "
                            "are left out")
            continue
        path = Path(repo) / WIKI_AREAS_FILE
        try:
            refuse_linked(Path(repo), path)      # unread: no content in any message
            areas = load_areas(path, allow_empty=True)
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError) as exc:
            problem = (f"sink {name!r}: its area list {WIKI_AREAS_FILE} cannot be read "
                       f"({os_reason(exc)})")
        except AreaListError as exc:
            problem = f"sink {name!r}: its area list {WIKI_AREAS_FILE} is invalid: {exc}"
        else:
            if areas.names:
                sources.append(AreaSource(name, areas))
            continue
        if is_home:
            return EffectiveAreas(None, problem, tuple(warnings), ())
        warnings.append(f"{problem}; its areas are left out")
    return EffectiveAreas(merge_area_lists(s.areas for s in sources), None, tuple(warnings),
                          tuple(sources))


def enrich_prompts(enrich: EnrichConfig) -> tuple[tuple[str, str] | None, str | None]:
    """The prompt and the merge prompt of [enrich] (`enrich`; each configured or shipped), read
    and checked, as ((prompt, merge prompt), None); or (None, the error message without the
    caller's prefix, not yet printed) for the first that cannot be read or is invalid."""
    prompts = []
    for path, required in ((enrich.prompt or str(DEFAULT_PROMPT), PROMPT_REQUIRED),
                           (enrich.merge_prompt or str(DEFAULT_MERGE_PROMPT),
                            MERGE_PROMPT_REQUIRED)):
        try:
            prompts.append(load_prompt(path, required=required))
        except (OSError, UnicodeDecodeError) as exc:
            return None, f"the [enrich] prompt {path!r} cannot be read ({os_reason(exc)})"
        except TemplateFileError as exc:
            return None, f"the [enrich] prompt is invalid: {exc}"
    return (prompts[0], prompts[1]), None


def stale_tags(tags: Sequence[str], areas: AreaList | None) -> tuple[str, ...]:
    """The areas of a tags filter (`tags`) that stand in no area list (`areas`, the effective
    list), in the order of `tags`; () without a list. Such a filter is a warning, not an error:
    the sink filters as written (the old area still takes the chats whose enrichment carries
    it), so a team that removes an area from its list stops no member's sink."""
    if areas is None:
        return ()
    return tuple(tag for tag in tags if tag not in areas.names)


def stale_tags_warning(name: str, stale: Sequence[str]) -> str:
    """The warning (not yet printed) for the sink `name` whose tags filter names the areas
    `stale` (stale_tags)."""
    return f"sink {name!r}: tags filter names area(s) in no area list: {', '.join(stale)}"


def preconditions_for(resolved: ResolvedSink, sink, log: EventLog, enrich_store: EnrichStore,
                      enrich: EnrichConfig | None, *,
                      area_error: str | None) -> tuple[list[Precondition], str | None]:
    """The preconditions the Gate checks for this (built) sink, or an error message (not yet
    printed). Needed = the sink type's `requires`, plus "areas" when a tags filter is set; used =
    its `uses`. Available are the ENRICHMENT_PARTS when [enrich] (`enrich`) is configured, else
    nothing. A needed part that is not available is a config error (without [enrich]: the
    non-LLM mode). A tags filter needs the effective area list readable and valid; that it
    names areas in no list is only a warning (stale_tags), the caller's to print. A needed or
    used, available part makes the sink wait for a current enrichment (a sink that only uses it
    waits too, so a chat is not sent without and right after with it). Without [enrich], a sink
    that only uses areas pushes at once. `area_error` comes from the function area_list."""
    name, tags = resolved.config.name, resolved.config.tags
    needed = set(getattr(sink, "requires", frozenset()))
    if tags:
        needed.add("areas")
    used = set(getattr(sink, "uses", frozenset()))
    available = ENRICHMENT_PARTS if enrich is not None else frozenset()
    missing = needed - available
    if missing:
        if enrich is None:
            return [], (f"sink {name!r}: needs {', '.join(sorted(missing))} from the enrichment "
                        f"but no [enrich] is configured (non-LLM mode)")
        return [], (f"sink {name!r}: needs {', '.join(sorted(missing))}, which the enrichment "
                    f"does not provide")
    if tags and area_error is not None:
        return [], f"sink {name!r}: {area_error}"
    if (needed | used) & available:
        return [EnrichmentCurrent(log, enrich_store)], None
    return [], None


def gate_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None, *,
             log: EventLog, enrich_store: EnrichStore, approval_store: ApprovalStore,
             area_error: str | None) -> tuple[ResolvedSink | None, object | None, Gate | None,
                                               str | None]:
    """Resolve and build (prepared_sink_for) ONE sink and make its Gate: (resolved, the built
    sink, the gate, None), or (None, None, None, the error message) — not yet printed or
    recorded; the caller does that. The gate's values come from resolved.config: its approvals
    by the [[sink]] name, and only a sink with approval = "manual" gets an ApprovalGate. With
    [enrich], a delivery carries the chat's areas as its tags; without it (the non-LLM mode)
    none, even where an enrichment is stored. `area_error` comes from the function area_list,
    read once per command. A sink that takes the home wiki's chat files (a built sink with a
    `home`: another wiki than the home wiki, a summary sink) delivers a chat only once the home
    wiki has its file for the chat as it is now: its gate gets HomeWikiCurrent as a delivery
    precondition, checked past the tags filter. spine.approval_view gates with this alone:
    nothing is written."""
    resolved, built, error = prepared_sink_for(cfg, sink, flags, enrich_store=enrich_store)
    if error is not None:
        return None, None, None, error
    enrich = cfg.enrich if cfg is not None else None
    preconditions, error = preconditions_for(resolved, built, log, enrich_store, enrich,
                                             area_error=area_error)
    if error is not None:
        return None, None, None, error
    c = resolved.config
    home = getattr(built, "home", None)
    approvals = ApprovalGate(log, approval_store, c.name) if c.approval == "manual" else None
    gate = Gate(log, preconditions=preconditions,
                areas_of=enrich_store.areas if enrich is not None else None,
                tags_filter=c.tags, include_untagged=c.include_untagged,
                delivery_preconditions=[HomeWikiCurrent(log, home)] if home is not None else [],
                approvals=approvals)
    return resolved, built, gate, None


def runner_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None, *,
               log: EventLog, cursor: CursorStore, enrich_store: EnrichStore,
               approval_store: ApprovalStore, area_error: str | None,
               progress=None) -> tuple[ResolvedSink | None, SinkRunner | None, str | None]:
    """The SinkRunner of ONE sink, its sink and Gate from gate_for: (resolved, runner, None),
    or (None, None, the error message) — not yet printed or recorded; the caller does that. Its
    cursor and retry list are keyed by the provider (and the sink's namespace); the chats of
    the sink's async_sources go last, submitted asynchronously."""
    resolved, built, gate, error = gate_for(cfg, sink, flags, log=log, enrich_store=enrich_store,
                                            approval_store=approval_store,
                                            area_error=area_error)
    if error is not None:
        return None, None, error
    c = resolved.config
    return resolved, SinkRunner(log, cursor, built, provider=c.provider, gate=gate,
                                progress=progress, async_sources=set(c.async_sources)), None
