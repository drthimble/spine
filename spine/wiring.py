# spine/wiring.py
"""How the commands get their sinks from spine.toml: select the [[sink]]s a command targets
(select_sinks, wiki_sink, page_wiki), resolve one (ResolvedSink: its api_key, author and home
wiki), prepare a wiki (its repo, forge, templates, prompts and LLM client), build it
(prepared_sink_for to deliver; sink_for with only the repo and forge, to delete or check) and
gate it (gate_for: the preconditions and the Gate; runner_for adds the SinkRunner); pull before
writing, the LLM client of [enrich] (llm_client, for _prepare_wiki and spine.cli), the
previous summary a chat's enrichment gets (previous_summary), and the flags `sync` and `run`
share (add_sync_flags). build_sink and build_llm_client are the test seams: tests patch them on
this module, so they are called by their global name here, and spine.cli (which this module
never imports) reaches build_llm_client only through `wiring.llm_client`."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

from spine.approvals import ApprovalGate, ApprovalStore
from spine.config import (Config, EnrichConfig, SinkConfig, home_wiki, is_summary_sink,
                          wiki_language)
from spine.enrich import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, ENRICHMENT_PARTS, LLM_PROVIDERS,
                          MERGE_PROMPT_REQUIRED, PROMPT_REQUIRED, ChatClient, EnrichStore,
                          load_prompt)
from spine.enrich.enricher import EnrichError
from spine.enrich.runner import PreviousFn
from spine.errtext import os_reason
from spine.log import EventLog
from spine.messages import CodedError, Message, coded
from spine.schema import Event
from spine.secret import read_secret
from spine.sink import (DELETING_PROVIDERS, SINK_BUILDERS, CursorStore, Gate, ResolvedSink,
                        SinkRunner)
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent, Precondition
from spine.template import TemplateFileError
from spine.wiki.anchors import slug
from spine.wiki.chatfile import READ_ERRORS, chat_file_body, find_chat_file, load_chat_template
from spine.wiki.forge import FORGES, Forge, read_token
from spine.wiki.git import WikiRepoError, author_of
from spine.wiki.language import LanguagePack, PackError, find_pack
from spine.wiki.pagefile import load_page_template, page_template_findings
from spine.wiki.pages import PageSetup
from spine.wiki.plan import PageRules
from spine.wiki.repo import MissingWorkingCopy, check_repo
from spine.wiki.synth import (DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT, PAGE_PROMPT_REQUIRED,
                              SPLIT_PROMPT_REQUIRED, load_wiki_prompt)


def add_sync_flags(parser: argparse.ArgumentParser) -> None:
    """The flags `sync` and `run` both take: --sink and --replay."""
    parser.add_argument("--sink", default=None, metavar="NAME",
                        help="target just this [[sink]] (default: fan out to every defined sink)")
    parser.add_argument("--replay", action="store_true", help="rebuild from offset 0")


def select_sinks(cfg: Config | None, name: str | None,
                 cmd: str) -> tuple[list[SinkConfig], str | None]:
    """select_named_sinks for a command whose --sink names at most one sink (`name`)."""
    return select_named_sinks(cfg, None if name is None else [name], cmd)


def select_named_sinks(cfg: Config | None, names: Sequence[str] | None,
                       cmd: str) -> tuple[list[SinkConfig], str | None]:
    """Decide which [[sink]]s this invocation targets: (sinks, None), or ([], the error message,
    not yet printed; the caller prints and records it). `names` are the --sink values (None: not
    given; only `spine delete` repeats --sink): those sinks, in spine.toml's order (the first
    unknown one is an error), else every sink. Without a [[sink]] in spine.toml it is an error,
    --sink or not. `cmd` prefixes the messages (`run` checks its selection as `run` before it
    reads anything in, and its sync selects again as `sync`)."""
    cfg_sinks = list(cfg.sinks.values()) if (cfg is not None and cfg.sinks) else []
    if not cfg_sinks:
        return [], f"{cmd}: no [[sink]] is defined; add one to spine.toml (or pass --config)"
    if names:
        unknown = [n for n in names if n not in cfg.sinks]
        if unknown:
            return [], (f"{cmd}: unknown --sink {unknown[0]!r}; defined: "
                        f"{', '.join(s.name for s in cfg_sinks)}")
        return [s for s in cfg_sinks if s.name in names], None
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
    as wiki_sink takes it), else the one wiki that maintains pages (maintain_pages); or the
    error message (not yet printed): none, or several (named in spine.toml's order)."""
    wikis = [s for s in cfg.sinks.values() if s.provider == "wiki"] if cfg is not None else []
    if name is not None or not wikis:
        return wiki_sink(cfg, name)
    pages = [s for s in wikis if s.maintain_pages]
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


def _resolve(cfg: Config, sink: SinkConfig) -> tuple[ResolvedSink | None, str | None]:
    """Resolve ONE [[sink]] of `cfg`: (its ResolvedSink, None), or (None, the error message, not
    yet printed; the caller prints and records it). Its config is the [[sink]] as spine.toml
    gives it (load_config has checked its keys for its provider), with the api_key read from
    its api_key_env or api_key_file (read_secret; None without either, so the sink's
    constructor holds its default). The author is the top-level `author` for a `with_author`
    sink, else None; the commit author is `author` and `author_email` (git.author_of) for a
    wiki, else None; the home is the home wiki's [[sink]] (home_wiki; as configured, unchecked:
    prepared_sink_for checks it) for a sink that takes the home wiki's chat files — another
    wiki than the home wiki (v2-wiki-team-app-design §5.5.5) and a summary sink (provider
    "hindsight", content = "summary") — else (the home wiki itself, any other sink) None. The
    error, `sink '<name>': …`: the api_key's source is missing, empty or unreadable (the
    message names the source, never the key)."""
    name = sink.name
    try:
        api_key = read_secret("api_key", sink.api_key_env, sink.api_key_file)
    except ValueError as exc:
        return None, f"sink {name!r}: {exc}"
    config = replace(sink, api_key=api_key)
    author = cfg.author if config.with_author else None
    commit_author = (author_of(cfg.author, cfg.author_email) if config.provider == "wiki"
                     else None)
    takes_home = config.provider == "wiki" or is_summary_sink(config)
    home = home_wiki(cfg) if takes_home else None
    if home is not None and home.name == name:
        home = None                                    # the home wiki itself
    return ResolvedSink(config, author=author, commit_author=commit_author, home=home), None


def check_home(resolved: ResolvedSink) -> str | None:
    """The home wiki's repo of a sink that takes the home wiki's chat files (`resolved.home`:
    another wiki, a summary sink): the error message (not yet printed) when check_repo refuses
    it, `sink '<name>': the home wiki '<home>': <reason>`, holding a code of its own after the
    sink's place (sink.home.no_working_copy for a missing repo, else sink.home.unusable with
    check_repo's reason), so the app says which home wiki; else (also without a home) None."""
    home = resolved.home
    if home is None:
        return None
    try:
        check_repo(home.repo)
    except MissingWorkingCopy:
        refused = Message("sink.home.no_working_copy", {"home": home.name, "path": home.repo})
    except WikiRepoError as exc:
        refused = Message("sink.home.unusable", {"home": home.name, "why": exc})
    else:
        return None
    return coded(f"sink {resolved.config.name!r}: {refused.text}", refused)


def _prepare_wiki_forge(resolved: ResolvedSink) -> tuple[dict | None, str | None]:
    """The part of _prepare_wiki that `spine delete` runs as well: the repo must be the top of a
    git work tree (never a folder inside another repo, where its commit would land;
    check_repo: a missing repo is `wiki repo <repo> does not exist (run spine wiki init)`, its
    coded message held by the error: spine.messages.coded); with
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
        return None, coded(f"sink {c.name!r}: {exc}", exc)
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


def _prepare_wiki(resolved: ResolvedSink, enrich: EnrichConfig | None, enrich_store: EnrichStore,
                  languages: str | None) -> tuple[dict | None, str | None]:
    """Check a resolved wiki sink before it is built and return (the keywords its builder takes
    besides the resolved sink, None), or (None, the error message, not yet printed): the repo
    and the forge as _prepare_wiki_forge checks them (its keywords, which build the Publisher;
    every other one is a WikiSink keyword); for another wiki than the home wiki, the home
    wiki's repo (it copies its chat files from there: a repo check_repo refuses is
    `sink '<name>': the home wiki '<home>': <reason>`); for the home wiki, the chat template
    (another wiki renders none): its own `chat_template`, else the chat template of the pack of
    [enrich] language, as the chat files hold the summary (without [enrich] none: the wiki
    cannot deliver, see below). With maintain_pages, the wiki's pack (wiki_language: its
    `language`, else the summaries' language), the page template (its own `page_template`, else the
    pack's), the page prompt and the split prompt (each configured or shipped) readable and
    valid, the page template also in the structure of the page it renders
    (page_template_findings, on an empty page, with the anchor rule of the wiki's forge,
    Forgejo's without one). Packs are found among the own ones in `languages`
    (Config.languages) or the shipped ones; one that is none or broken is
    `sink '<name>': <why>`. The chat files come from the stored enrichments (`enrichment_of`).
    With maintain_pages and [enrich] (`enrich`), its provider must be known (llm_client), and
    `pages` is the PageSetup the page step writes with: through its LLM, with the wiki's pack
    (the LLM writes in its llm_language), with its token estimate, the [[sink]]'s page_rules
    and the forge's anchor rule, printing a progress line per page fold or rebuild and per split
    check. Without [enrich] the wiki gets no page setup: it cannot deliver anyway
    (preconditions_for refuses a sink that needs the enrichment), and without maintain_pages
    the page template, the prompts, the LLM and the wiki's pack are left alone (another instance
    writes the pages)."""
    prepared, error = _prepare_wiki_forge(resolved)
    if error is not None:
        return None, error
    c, home = resolved.config, resolved.home
    name = c.name
    maintain_pages = c.maintain_pages

    def pack_of(pack_id: str) -> tuple[LanguagePack | None, str | None]:
        """The language pack `pack_id`, or (None, why it cannot be used, the sink named)."""
        try:
            return find_pack(pack_id, languages), None
        except PackError as exc:
            return None, f"sink {name!r}: {exc}"

    # (what, path, load, keyword) of each file to read; `texts` gets what each keyword holds.
    files, texts = [], {}
    if home is not None:
        error = check_home(resolved)
        if error is not None:
            return None, error
    elif c.chat_template is not None:
        files.append(("chat template", c.chat_template, load_chat_template, "chat_template"))
    elif enrich is not None:
        chat_pack, error = pack_of(enrich.language)
        if error is not None:
            return None, error
        texts["chat_template"] = chat_pack.chat
    if maintain_pages:
        pack, error = pack_of(wiki_language(c, enrich))
        if error is not None:
            return None, error
        if c.page_template is not None:
            files.append(("page template", c.page_template, load_page_template,
                          "page_template"))
        else:
            texts["page_template"] = pack.page
        files += [
            ("page prompt", c.page_prompt or str(DEFAULT_PAGE_PROMPT),
             partial(load_wiki_prompt, required=PAGE_PROMPT_REQUIRED), "page_prompt"),
            ("split prompt", c.split_prompt or str(DEFAULT_SPLIT_PROMPT),
             partial(load_wiki_prompt, required=SPLIT_PROMPT_REQUIRED), "split_prompt")]
    for what, path, load, keyword in files:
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
        path = c.page_template or str(pack.folder / "page.md")
        return None, (f"sink {name!r}: the page template is invalid: {path}: "
                      f"{'; '.join(findings)}")
    if enrich is not None:
        client, error = llm_client(enrich)
        if error is not None:
            return None, f"sink {name!r}: {error}"
        prepared["pages"] = PageSetup.build(
            client, template=texts["page_template"], page_prompt=texts["page_prompt"],
            split_prompt=texts["split_prompt"], pack=pack,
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


def sink_for(cfg: Config,
             sink: SinkConfig) -> tuple[ResolvedSink | None, object | None, str | None]:
    """Resolve ONE sink (_resolve) and build it with only what deleting and checking need:
    (resolved, the built sink, None), or (None, None, the error message) — not yet printed or
    recorded; the caller does that. A wiki gets only its repo and forge checked
    (_prepare_wiki_forge): `spine delete` writes no chat file and reads no home wiki, `spine
    check` checks the home wiki's repo itself. Such a sink can delete, never deliver: a sink
    that delivers comes from prepared_sink_for."""
    resolved, error = _resolve(cfg, sink)
    if error is not None:
        return None, None, error
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared, error = _prepare_wiki_forge(resolved)
        if error is not None:
            return None, None, error
    return resolved, build_sink(resolved, prepared), None


def prepared_sink_for(cfg: Config, sink: SinkConfig, *, enrich_store: EnrichStore
                      ) -> tuple[ResolvedSink | None, object | None, str | None]:
    """Resolve ONE sink (_resolve), prepare it whole and build it, as everything that writes
    chats into it needs it (sync, the approval commands, `spine wiki`): (resolved, the built
    sink, None), or (None, None, the error message) — not yet printed or recorded; the caller
    does that. A wiki is prepared by _prepare_wiki (its chat files come from `enrich_store`), a
    summary sink gets the home wiki's repo checked (check_home: it sends the chat files from
    there)."""
    resolved, error = _resolve(cfg, sink)
    if error is not None:
        return None, None, error
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared, error = _prepare_wiki(resolved, cfg.enrich, enrich_store, cfg.languages)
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


def previous_summary(home_repo: Path | None, store: EnrichStore) -> PreviousFn:
    """The previous summary of a chat for its enrichment (EnrichRunner's previous_of): the body
    of the home wiki's (`home_repo`) chat file as the working copy holds it now (find_chat_file,
    chat_file_body), so a correction by hand counts, committed or not, and also when the file is
    of an older state of the chat (one that grew: not home_chat_file, which refuses that); else
    the summary of the chat's stored enrichment (`store`, current or not), also with a home wiki
    while it has no file for the chat; else None. The text as it is: whether whitespace counts
    as none is the Enricher's call. A file under one of the chat's names that cannot be read
    raises EnrichError, from the coded chat_file.unreadable: the chat fails and comes back next
    run."""
    def previous_of(document_id: str, events: list[Event]) -> str | None:
        if home_repo is not None:
            try:
                found = find_chat_file(home_repo, document_id, min(e.ts for e in events))
                body = None if found is None else chat_file_body(found[1])
            except READ_ERRORS as exc:
                cause = CodedError("chat_file.unreadable", why=exc)
                raise EnrichError(str(cause), input_tokens=None, output_tokens=None) from cause
            if body is not None:
                return body
        stored = store.get(document_id)
        return None if stored is None else stored.result["summary"]
    return previous_of


def preconditions_for(resolved: ResolvedSink, sink, log: EventLog, enrich_store: EnrichStore,
                      enrich: EnrichConfig | None, *,
                      area_error: Message | None) -> tuple[list[Precondition], str | None]:
    """The preconditions the Gate checks for this (built) sink, or an error message (not yet
    printed). Needed = the sink type's `requires`, plus "areas" when a tags filter is set; used =
    its `uses`. Available are the ENRICHMENT_PARTS when [enrich] (`enrich`) is configured, else
    nothing. A needed part that is not available is a config error (without [enrich]: the
    non-LLM mode). A tags filter needs the effective area list readable and valid; that it
    names areas in no list is only a warning (spine.enrich.areas.stale_tags), the caller's to
    print. A needed or used, available part makes the sink wait for a current enrichment (a sink
    that only uses it waits too, so a chat is not sent without and right after with it).
    Without [enrich], a sink that only uses areas pushes at once. `area_error` comes from
    spine.enrich.areas.area_list; the error holds its code (spine.messages.coded)."""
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
        return [], coded(f"sink {name!r}: {area_error.text}", area_error)
    if (needed | used) & available:
        return [EnrichmentCurrent(log, enrich_store)], None
    return [], None


def gate_for(cfg: Config, sink: SinkConfig, *, log: EventLog, enrich_store: EnrichStore,
             approval_store: ApprovalStore, area_error: Message | None
             ) -> tuple[ResolvedSink | None, object | None, Gate | None, str | None]:
    """Resolve and build (prepared_sink_for) ONE sink and make its Gate: (resolved, the built
    sink, the gate, None), or (None, None, None, the error message) — not yet printed or
    recorded; the caller does that. The gate's values come from resolved.config: its approvals
    by the [[sink]] name, and only a sink with approval = "manual" gets an ApprovalGate. With
    [enrich], a delivery carries the chat's areas as its tags; without it (the non-LLM mode)
    none, even where an enrichment is stored. `area_error` comes from spine.enrich.areas.area_list,
    read once per command. A sink that takes the home wiki's chat files (a built sink with a
    `home`: another wiki than the home wiki, a summary sink) delivers a chat only once the home
    wiki has its file for the chat as it is now: its gate gets HomeWikiCurrent as a delivery
    precondition, checked past the tags filter. spine.approval_view gates with this alone:
    nothing is written."""
    resolved, built, error = prepared_sink_for(cfg, sink, enrich_store=enrich_store)
    if error is not None:
        return None, None, None, error
    enrich = cfg.enrich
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


def runner_for(cfg: Config, sink: SinkConfig, *, log: EventLog, cursor: CursorStore,
               enrich_store: EnrichStore, approval_store: ApprovalStore,
               area_error: Message | None, progress=None
               ) -> tuple[ResolvedSink | None, SinkRunner | None, str | None]:
    """The SinkRunner of ONE sink, its sink and Gate from gate_for: (resolved, runner, None),
    or (None, None, the error message) — not yet printed or recorded; the caller does that. Its
    cursor and retry list are keyed by the provider (and the sink's namespace); the chats of
    the sink's async_sources go last, submitted asynchronously."""
    resolved, built, gate, error = gate_for(cfg, sink, log=log, enrich_store=enrich_store,
                                            approval_store=approval_store,
                                            area_error=area_error)
    if error is not None:
        return None, None, error
    c = resolved.config
    return resolved, SinkRunner(log, cursor, built, provider=c.provider, gate=gate,
                                progress=progress, async_sources=set(c.async_sources)), None
