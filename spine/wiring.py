# spine/wiring.py
"""How the commands get their sinks from spine.toml: select the sinks a command targets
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
from spine.enrich import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, MERGE_PROMPT_REQUIRED,
                          PROMPT_REQUIRED, ChatClient, EnrichStore, OpenAIChatClient,
                          load_prompt)
from spine.enrich.enricher import EnrichError
from spine.enrich.runner import PreviousFn
from spine.errtext import os_reason
from spine.facts.shared import FactsSetup, facts_path
from spine.facts.store import FactStore
from spine.log import EventLog
from spine.messages import CodedError, Message, coded
from spine.schema import Event
from spine.secret import read_secret
from spine.sink import (DELETING_PROVIDERS, SINK_BUILDERS, CursorStore, Gate, ResolvedSink,
                        SinkRunner)
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent, Precondition
from spine.template import TemplateFileError
from spine.wiki.anchors import slug
from spine.wiki.chatfile import READ_ERRORS, chat_file_body, find_chat_file
from spine.wiki.forge import Forge, read_token
from spine.wiki.forges import FORGES
from spine.wiki.git import Author, WikiRepoError, author_of
from spine.wiki.language import LanguagePack, PackError, find_pack
from spine.wiki.pagefile import page_template_findings
from spine.wiki.pages import PageSetup
from spine.wiki.plan import PageRules
from spine.wiki.publish import Publisher
from spine.wiki.repo import MissingWorkingCopy, check_repo
from spine.wiki.settings import (SETTINGS_FILE, WikiSettings, WikiSettingsError, builds_pages,
                                 builds_pages_in, decides_facts, read_settings)
from spine.wiki.synth import (DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT, PAGE_PROMPT_REQUIRED,
                              SPLIT_PROMPT_REQUIRED, load_wiki_prompt)


class SinkSetupError(Exception):
    """A sink, or the LLM client of [enrich], cannot be set up. `text` is the message as the
    caller prints and records it (not yet printed): a coded one's CodedText with its codes
    (spine.messages.coded), which str() would give as a plain str."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def add_sync_flags(parser: argparse.ArgumentParser) -> None:
    """The flags `sync` and `run` both take: --sink and --replay."""
    parser.add_argument("--sink", default=None, metavar="NAME",
                        help="target just this sink (default: fan out to every defined sink)")
    parser.add_argument("--replay", action="store_true", help="rebuild from offset 0")


def select_sinks(cfg: Config | None, name: str | None, cmd: str) -> list[SinkConfig]:
    """select_named_sinks for a command whose --sink names at most one sink (`name`)."""
    return select_named_sinks(cfg, None if name is None else [name], cmd)


def select_named_sinks(cfg: Config | None, names: Sequence[str] | None,
                       cmd: str) -> list[SinkConfig]:
    """Decide which sinks this invocation targets. `names` are the --sink values (None: not
    given; only `spine delete` repeats --sink): those sinks, in spine.toml's order, else every
    sink. Raises SinkSetupError when one of them is unknown (the first) or spine.toml defines
    no sink, --sink or not. `cmd` prefixes the messages (`run` checks its selection as `run`
    before it reads anything in, and its sync selects again as `sync`)."""
    cfg_sinks = list(cfg.sinks.values()) if (cfg is not None and cfg.sinks) else []
    if not cfg_sinks:
        raise SinkSetupError(
            f"{cmd}: no sink is defined; add a [sinks.<name>] to spine.toml (or pass --config)")
    if names:
        unknown = [n for n in names if n not in cfg.sinks]
        if unknown:
            raise SinkSetupError(f"{cmd}: unknown --sink {unknown[0]!r}; defined: "
                                 f"{', '.join(s.name for s in cfg_sinks)}")
        return [s for s in cfg_sinks if s.name in names]
    return cfg_sinks


def init_sink(cfg: Config | None, name: str | None) -> SinkConfig:
    """The sink `spine wiki init` sets up and `spine wiki settings` changes the settings of: the
    facts sink named by --sink (`name`; its clone of the facts wiki), else wiki_sink's. Raises
    wiki_sink's SinkSetupError."""
    chosen = cfg.sinks.get(name) if cfg is not None and name is not None else None
    if chosen is not None and chosen.provider == "facts":
        return chosen
    return wiki_sink(cfg, name)


def wiki_sink(cfg: Config | None, name: str | None) -> SinkConfig:
    """The wiki sink of `spine wiki`: the one named by --sink (`name`: any wiki, the home
    wiki or another), else the home wiki (home_wiki: with several wikis the one with
    home = true). Raises SinkSetupError when spine.toml has no wiki sink or `name` names none."""
    wikis = [s for s in cfg.sinks.values() if s.provider == "wiki"] if cfg is not None else []
    if not wikis:
        raise SinkSetupError("wiki: no sink with provider 'wiki' in spine.toml")
    if name is None:
        return home_wiki(cfg)
    chosen = [s for s in wikis if s.name == name]
    if not chosen:
        raise SinkSetupError(f"wiki: --sink {name!r} is no wiki sink; wiki sinks: "
                             f"{', '.join(s.name for s in wikis)}")
    return chosen[0]


def page_wiki(cfg: Config | None, name: str | None) -> SinkConfig:
    """The wiki sink of `spine wiki regen` and `relabel`: the one named by --sink (`name`,
    as wiki_sink takes it), else the only wiki sink (its own checks say what it lacks: a working
    copy, settings, pages), else the one wiki whose pages this instance builds: its working
    copy's _meta/wiki.toml has pages = true and spine.toml's author as its maintainer
    (builds_pages_in). A wiki without a working copy or settings yet builds none here, nor does
    one whose settings cannot be read or used (its own run names why). Raises SinkSetupError
    when no wiki builds its pages here, or several do (named in spine.toml's order)."""
    wikis = [s for s in cfg.sinks.values() if s.provider == "wiki"] if cfg is not None else []
    if name is not None or not wikis:
        return wiki_sink(cfg, name)
    if len(wikis) == 1:
        return wikis[0]
    pages = [s for s in wikis if builds_pages_in(Path(s.repo), cfg.author)]
    if not pages:
        raise SinkSetupError(f"wiki: no wiki builds its pages here (none has pages = true and "
                             f"maintainer = {cfg.author!r} in its {SETTINGS_FILE})")
    if len(pages) > 1:
        raise SinkSetupError(f"wiki: several wikis build their pages here "
                             f"({', '.join(s.name for s in pages)}); name one with --sink")
    return pages[0]


def untouched_deleting_sinks(cfg: Config, touched: set[str]) -> list[str]:
    """The configured sinks outside `touched` (a --sink run) that could have deleted the chat,
    in spine.toml's order: known by their provider (DELETING_PROVIDERS), none is built."""
    return [name for name, sink_cfg in cfg.sinks.items()
            if name not in touched and sink_cfg.provider in DELETING_PROVIDERS]


def _resolve(cfg: Config, sink: SinkConfig) -> ResolvedSink:
    """Resolve ONE sink of `cfg` into its ResolvedSink. Its config is the sink as
    spine.toml gives it (load_config has checked its keys for its provider), with the api_key
    read from its api_key_env or api_key_file (read_secret; None without either, so the sink's
    constructor holds its default). The author is the top-level `author` for a wiki (its chat
    files name it) and a `with_author` sink, else None; the commit author is `author` and
    `author_email` (git.author_of) for a wiki and a facts sink, else None; the home is the home
    wiki's sink (home_wiki; as configured, unchecked: prepared_sink_for checks it) for a sink
    that takes the home wiki's chat files — another wiki than the home wiki
    (v2-wiki-team-app-design §5.5.5) and a summary sink (provider "hindsight", content =
    "summary") — else (the home wiki itself, any other sink) None.
    Raises SinkSetupError, `sink '<name>': …`, when the api_key's source is missing, empty or
    unreadable (the message names the source as written, a Hindsight connection's token_env or
    token_file, never the key)."""
    name = sink.name
    # A Hindsight sink's key comes from its connection's token_env or token_file: the message
    # names those keys.
    kind = "token" if sink.provider == "hindsight" else "api_key"
    try:
        api_key = read_secret(kind, sink.api_key_env, sink.api_key_file)
    except ValueError as exc:
        raise SinkSetupError(f"sink {name!r}: {exc}")
    config = replace(sink, api_key=api_key)
    author = cfg.author if config.provider == "wiki" or config.with_author else None
    commit_author = (author_of(cfg.author, cfg.author_email)
                     if config.provider in ("wiki", "facts") else None)
    takes_home = config.provider == "wiki" or is_summary_sink(config)
    home = home_wiki(cfg) if takes_home else None
    if home is not None and home.name == name:
        home = None                                    # the home wiki itself
    return ResolvedSink(config, author=author, commit_author=commit_author, home=home)


def check_home(resolved: ResolvedSink) -> None:
    """The home wiki's repo of a sink that takes the home wiki's chat files (`resolved.home`:
    another wiki, a summary sink): raises SinkSetupError when check_repo refuses it,
    `sink '<name>': the home wiki '<home>': <reason>`, holding a code of its own after the
    sink's place (sink.home.no_working_copy for a missing repo, else sink.home.unusable with
    check_repo's reason), so the app says which home wiki; else (also without a home) nothing."""
    home = resolved.home
    if home is None:
        return
    try:
        check_repo(home.repo)
    except MissingWorkingCopy:
        refused = Message("sink.home.no_working_copy", {"home": home.name, "path": home.repo})
    except WikiRepoError as exc:
        refused = Message("sink.home.unusable", {"home": home.name, "why": exc})
    else:
        return
    raise SinkSetupError(coded(f"sink {resolved.config.name!r}: {refused.text}", refused))


def wiki_settings(sink: SinkConfig) -> WikiSettings:
    """The settings of the wiki `sink`, from its working copy's _meta/wiki.toml
    (present_settings). Raises SinkSetupError `sink '<name>': …` when the file is missing (the
    coded wiki.settings_missing: the wiki does not run before `spine wiki init` writes it), and
    present_settings' when it cannot be read or used."""
    settings = present_settings(sink)
    if settings is None:
        missing = Message("wiki.settings_missing", {"path": sink.repo})
        raise SinkSetupError(coded(f"sink {sink.name!r}: {missing.text}", missing))
    return settings


def present_settings(sink: SinkConfig) -> WikiSettings | None:
    """The settings of the wiki `sink` (read_settings of its repo); None without the file.
    Raises SinkSetupError `sink '<name>': …` when it cannot be read or is invalid (the message
    names the file)."""
    try:
        return read_settings(Path(sink.repo))
    except WikiSettingsError as exc:
        raise SinkSetupError(f"sink {sink.name!r}: {exc}")
    except (OSError, UnicodeDecodeError) as exc:
        raise SinkSetupError(
            f"sink {sink.name!r}: {SETTINGS_FILE} cannot be read ({os_reason(exc)})")


def _prepare_wiki_forge(resolved: ResolvedSink) -> dict:
    """The part of _prepare_wiki that `spine delete` runs as well: the repo must be the top of a
    git work tree (never a folder inside another repo, where its commit would land;
    check_repo: a missing repo is `wiki repo <repo> does not exist (run spine wiki init)`, its
    coded message held by the error: spine.messages.coded); with
    a forge, its token is read and the forge built (wiki_forge: a missing, empty or
    unreadable source names itself, never the token).
    Returns the Publisher's keywords: {} without a forge, else the forge, the token and its
    source (`forge`, `token`, `token_source`). Raises SinkSetupError when check_repo refuses
    the repo or the token cannot be read or the forge refuses it.
    Deleting never reads the home wiki, so its repo is not checked here (check_home is for a
    sink prepared whole). No template, prompt or LLM, nothing on the network."""
    c = resolved.config
    try:
        check_repo(c.repo)
    except WikiRepoError as exc:
        raise SinkSetupError(coded(f"sink {c.name!r}: {exc}", exc))
    if c.forge is None:
        return {}
    try:
        forge, token = wiki_forge(c)
    except ValueError as exc:
        raise SinkSetupError(f"sink {c.name!r}: {exc}")
    return {"forge": forge, "token": token, "token_source": token_source(c)}


def wiki_forge(sink: SinkConfig) -> tuple[Forge, str | None]:
    """(the forge, its token) of the wiki sink `sink`, which has a forge (its connection's): the
    token read from token_env or token_file (None without either) and the forge built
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


def facts_publisher(sink: SinkConfig, *, author: Author | None = None) -> Publisher:
    """The Publisher of the facts sink `sink`: its repo (the clone of the facts wiki) on its
    connection's forge, clone_url and branch, with the token of its connection (wiki_forge) and
    `author` as the author of the commits it makes, always pushing directly (mode
    "direct_write": Spine writes the facts you confirm without a pull request). Nothing on the
    network. Raises SinkSetupError, `sink '<name>': <reason>`, when the token's source is
    missing, empty or unreadable or the forge refuses it (the message names the source, never
    the token)."""
    try:
        forge, token = wiki_forge(sink)
    except ValueError as exc:
        raise SinkSetupError(f"sink {sink.name!r}: {exc}")
    return Publisher(sink.repo, forge, name=sink.name, clone_url=sink.clone_url, token=token,
                     token_source=token_source(sink), branch=sink.branch, mode="direct_write",
                     author=author)


def wiki_publisher(sink: SinkConfig, *, author: Author | None) -> Publisher | None:
    """The Publisher of the wiki sink `sink` as the sink is built with it (sink._build_wiki): its
    repo on its connection's forge, clone_url, branch, mode and push_attempts, with the token of
    its connection (wiki_forge) and `author` as the author of the commits it makes; None for a
    local wiki (no forge). Nothing on the network. Raises SinkSetupError, `sink '<name>':
    <reason>`, when the token's source is missing, empty or unreadable or the forge refuses it
    (the message names the source, never the token)."""
    if sink.forge is None:
        return None
    try:
        forge, token = wiki_forge(sink)
    except ValueError as exc:
        raise SinkSetupError(f"sink {sink.name!r}: {exc}")
    return Publisher(sink.repo, forge, name=sink.name, clone_url=sink.clone_url, token=token,
                     token_source=token_source(sink), branch=sink.branch, mode=sink.mode,
                     push_attempts=sink.push_attempts, author=author)


def _prepare_facts(resolved: ResolvedSink, enrich: EnrichConfig | None,
                   enrich_store: EnrichStore, db: str | Path) -> dict:
    """Check a resolved facts sink before it is built and return the keywords its builder takes
    besides the resolved sink: its repo must be the top of a git work tree (check_repo: a
    missing one is `wiki repo <repo> does not exist (run spine wiki init)`, coded) with its
    settings (wiki_settings: a facts wiki without a valid _meta/wiki.toml does not run, and no
    LLM client is built), its `publisher` (facts_publisher, with the resolved commit author),
    the LLM `client` of [enrich] (llm_client; None without [enrich], when preconditions_for
    refuses the sink anyway), the enrichment lookup `enrichment_of` (enrich_store.get) and the
    inbox `store`, a FactStore on the SSOT file `db`, opened last: the sink's close() closes it.
    Raises SinkSetupError, `sink '<name>': …`, when a check fails."""
    c = resolved.config
    try:
        check_repo(c.repo)
    except WikiRepoError as exc:
        raise SinkSetupError(coded(f"sink {c.name!r}: {exc}", exc))
    wiki_settings(c)                     # every wiki has a maintainer, the facts wiki too
    prepared = {"publisher": facts_publisher(c, author=resolved.commit_author),
                "enrichment_of": enrich_store.get, "client": None}
    if enrich is not None:
        try:
            prepared["client"] = llm_client(enrich, "strict")
        except SinkSetupError as exc:
            raise SinkSetupError(f"sink {c.name!r}: {exc.text}")
    prepared["store"] = FactStore(db)
    return prepared


def _prepare_wiki(resolved: ResolvedSink, enrich: EnrichConfig | None, enrich_store: EnrichStore,
                  languages: str | None, db: str | Path) -> dict:
    """Check a resolved wiki sink before it is built and return the keywords its builder takes
    besides the resolved sink. Raises SinkSetupError when one of these checks fails: the repo
    and the forge as _prepare_wiki_forge checks them (its keywords, which build the Publisher;
    every other one is a WikiSink keyword); for another wiki than the home wiki, the home
    wiki's repo (it copies its chat files from there: a repo check_repo refuses is
    `sink '<name>': the home wiki '<home>': <reason>`); for the home wiki, the chat template
    (another wiki renders none): that of the pack of [enrich] language, as the chat files hold
    the summary (without [enrich] none: the wiki cannot deliver, see below). The wiki's
    settings (wiki_settings: a wiki without its _meta/wiki.toml does not run); whether the wiki
    writes chat files at all is their `accepts` (`accepts_chats`), and this instance builds its
    pages when builds_pages holds for them and the resolved author. Then, building the pages,
    the wiki's pack (wiki_language: its `language`, else the summaries'
    language), the page prompt and the split prompt (each configured or shipped) readable and
    valid, the pack's page template also in the structure of the page it renders
    (page_template_findings, on an empty page, with the anchor rule of the wiki's forge,
    Forgejo's without one). Packs are found among the own ones in `languages`
    (Config.languages) or the shipped ones; one that is none or broken is
    `sink '<name>': <why>`. The chat files come from the stored enrichments (`enrichment_of`).
    Building the pages and with [enrich] (`enrich`), its key must be readable (llm_client), and
    `pages` is the PageSetup the page step writes with: through its LLM, with the wiki's pack
    (the LLM writes in its llm_language), with its token estimate, the sink's page_rules
    and the forge's anchor rule, printing a progress line per page fold or rebuild and per split
    check. Without [enrich] the wiki gets no page setup: it cannot deliver anyway
    (preconditions_for refuses a sink that needs the enrichment), and without the pages the
    page template, the prompts, the LLM and the wiki's pack are left alone (another instance
    builds them, or none). A wiki whose `accepts` has "facts" needs an author that can be a
    file name in `_facts/` (facts_path; else `sink '<name>': …`), and with [enrich] it gets
    `facts`, the FactsSetup of its user's facts file: the author, the chats enriched since a
    date (enrich_store.recent) and the sink's max_chat_age_days; where the resolved author
    decides the wiki's facts (decides_facts: the maintainer, pages or not) also the LLM client
    of [enrich] in strict mode (llm_client) and the SSOT file `db` of its basket."""
    prepared = _prepare_wiki_forge(resolved)
    c, home = resolved.config, resolved.home
    name = c.name
    settings = wiki_settings(c)
    pages = builds_pages(settings, resolved.author)
    prepared["accepts_chats"] = "chats" in settings.accepts
    if "facts" in settings.accepts:
        try:
            facts_path(resolved.author)
        except ValueError as exc:
            raise SinkSetupError(f"sink {name!r}: {exc}")
        if enrich is not None:
            client = None
            if decides_facts(settings, resolved.author):
                try:
                    client = llm_client(enrich, "strict")
                except SinkSetupError as exc:
                    raise SinkSetupError(f"sink {name!r}: {exc.text}")
            prepared["facts"] = FactsSetup(user=resolved.author, recent=enrich_store.recent,
                                           max_chat_age_days=c.max_chat_age_days,
                                           client=client,
                                           db=None if client is None else Path(db))

    def pack_of(pack_id: str) -> LanguagePack:
        """The language pack `pack_id`. Raises SinkSetupError when it is none or broken (why,
        the sink named)."""
        try:
            return find_pack(pack_id, languages)
        except PackError as exc:
            raise SinkSetupError(f"sink {name!r}: {exc}")

    # (what, path, load, keyword) of each file to read; `texts` gets what each keyword holds.
    files, texts = [], {}
    if home is not None:
        check_home(resolved)
    elif enrich is not None:
        texts["chat_template"] = pack_of(enrich.language).chat
    if pages:
        pack = pack_of(wiki_language(c, enrich))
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
            raise SinkSetupError(
                f"sink {name!r}: the {what} {path!r} cannot be read ({os_reason(exc)})")
        except TemplateFileError as exc:
            raise SinkSetupError(f"sink {name!r}: the {what} is invalid: {exc}")
    prepared["enrichment_of"] = enrich_store.get
    if "chat_template" in texts:
        prepared["chat_template"] = texts["chat_template"]
    if not pages:
        return prepared
    # The anchors as the wiki's forge makes them; Forgejo's rule without a forge.
    forge = prepared.get("forge")
    anchor_rule = slug if forge is None else forge.slug
    findings = page_template_findings(texts["page_template"], slug=anchor_rule)
    if findings:
        raise SinkSetupError(f"sink {name!r}: the page template is invalid: "
                             f"{pack.folder / 'page.md'}: {'; '.join(findings)}")
    if enrich is not None:
        try:
            client = llm_client(enrich)
        except SinkSetupError as exc:
            raise SinkSetupError(f"sink {name!r}: {exc.text}")
        prepared["pages"] = PageSetup.build(
            client, template=texts["page_template"], page_prompt=texts["page_prompt"],
            split_prompt=texts["split_prompt"], pack=pack,
            chars_per_token=enrich.chars_per_token, page_rules=PageRules(**c.page_rules),
            slug=anchor_rule, progress=print)
    return prepared


def build_sink(resolved: ResolvedSink, prepared: dict):
    """The Sink of a resolved sink table. `prepared` holds the keywords _prepare_wiki (for `spine
    delete` _prepare_wiki_forge) returned for a wiki, else it is {}. Tests patch this."""
    return SINK_BUILDERS[resolved.config.provider](resolved, prepared)


def build_llm_client(cfg: EnrichConfig) -> ChatClient:
    """The LLM client of [enrich]: an OpenAIChatClient, for any OpenAI-compatible endpoint (the
    rest of EnrichConfig, tags, language, max_input_tokens, belongs to the enricher). Tests
    patch this."""
    return OpenAIChatClient(cfg.base_url, cfg.model, api_key=cfg.api_key, timeout=cfg.timeout,
                            max_output_tokens=cfg.max_output_tokens, sampling=cfg.sampling,
                            extra_body=cfg.extra_body)


def keyed_enrich(enrich: EnrichConfig) -> EnrichConfig:
    """`enrich` with its api_key read from api_key_env or api_key_file by read_secret (None
    without either), as build_llm_client takes it. Raises SinkSetupError, its text without the
    caller's prefix, when the key's source is missing, empty or unreadable (the message names
    the source, never the key)."""
    try:
        key = read_secret("api_key", enrich.api_key_env, enrich.api_key_file)
    except ValueError as exc:
        raise SinkSetupError(str(exc))
    return replace(enrich, api_key=key)


def llm_client(enrich: EnrichConfig, mode: str = "standard") -> ChatClient:
    """The LLM client of [enrich] in the LLM mode `mode` (EnrichConfig.in_mode: "standard" for the
    enrichment and the topic pages, "strict" for the facts sink), built by build_llm_client from
    keyed_enrich's `enrich`. Raises
    keyed_enrich's SinkSetupError: _prepare_wiki puts `sink '<name>': ` before its text,
    cli._enrich_setup `<cmd>: `."""
    return build_llm_client(keyed_enrich(enrich).in_mode(mode))


def sink_for(cfg: Config, sink: SinkConfig) -> tuple[ResolvedSink, object]:
    """Resolve ONE sink (_resolve) and build it with only what deleting and checking need:
    (resolved, the built sink). Raises SinkSetupError when it cannot be resolved or prepared.
    A wiki gets only its repo and forge checked (_prepare_wiki_forge): `spine delete` writes
    no chat file and reads no home wiki, `spine check` checks the home wiki's repo itself. A
    facts sink gets nothing checked (it deletes nothing; `spine check` checks it itself): built
    without a publisher, it pulls nothing. Such a sink can delete, never deliver: a sink that
    delivers comes from prepared_sink_for."""
    resolved = _resolve(cfg, sink)
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared = _prepare_wiki_forge(resolved)
    return resolved, build_sink(resolved, prepared)


def settings_sink_for(cfg: Config, sink: SinkConfig) -> tuple[ResolvedSink, object]:
    """The sink whose _meta/wiki.toml `spine wiki init` and `spine wiki settings` write, commit
    and publish: (resolved, the built sink), whose `publisher` publishes them. A wiki as
    sink_for builds it; a facts sink with its repo checked (check_repo, coded as in
    _prepare_facts) and its Publisher (facts_publisher, the resolved commit author), so it
    pulls its facts wiki fast-forward and pushes directly; no settings, LLM or inbox. Raises
    SinkSetupError when it cannot be resolved or prepared."""
    if sink.provider != "facts":
        return sink_for(cfg, sink)
    resolved = _resolve(cfg, sink)
    c = resolved.config
    try:
        check_repo(c.repo)
    except WikiRepoError as exc:
        raise SinkSetupError(coded(f"sink {c.name!r}: {exc}", exc))
    publisher = facts_publisher(c, author=resolved.commit_author)
    return resolved, build_sink(resolved, {"publisher": publisher})


def prepared_sink_for(cfg: Config, sink: SinkConfig, *, enrich_store: EnrichStore,
                      db: str | Path | None = None) -> tuple[ResolvedSink, object]:
    """Resolve ONE sink (_resolve), prepare it whole and build it, as everything that writes
    chats into it needs it (sync, the approval commands, `spine wiki`): (resolved, the built
    sink). Raises SinkSetupError when it cannot be resolved or prepared. A wiki is prepared by
    _prepare_wiki (its chat files come from `enrich_store`; the basket of the maintainer's
    facts in the SSOT file `db`, else cfg.db), a facts sink by _prepare_facts (its inbox in
    `db`, else cfg.db; the caller closes the built sink), a summary sink
    gets the home wiki's repo checked (check_home: it sends the chat files from there)."""
    resolved = _resolve(cfg, sink)
    prepared = {}
    if resolved.config.provider == "wiki":
        prepared = _prepare_wiki(resolved, cfg.enrich, enrich_store, cfg.languages,
                                 cfg.db if db is None else db)
    elif resolved.config.provider == "facts":
        prepared = _prepare_facts(resolved, cfg.enrich, enrich_store,
                                  cfg.db if db is None else db)
    elif resolved.home is not None:
        check_home(resolved)                          # a summary sink
    return resolved, build_sink(resolved, prepared)


def pull(name: str, sink) -> None:
    """Before anything writes into the sink `name`: its optional `pull` hook (WikiSink: bring
    its forge's branch in, without a forge it does nothing; FactsSink: fast-forward the facts
    wiki, so its pages are read as the forge has them); a sink without one has nothing to
    pull. Raises SinkSetupError when the pull fails — a merge conflict, a forge out of reach, a
    refused token, a facts wiki clone with uncommitted changes or commits origin lacks."""
    hook = getattr(sink, "pull", None)
    if hook is None:
        return
    try:
        hook()
    except WikiRepoError as exc:
        raise SinkSetupError(f"sink {name!r}: {exc}")


def ready(name: str, sink) -> None:
    """Before a sync writes into the sink `name`, after pull: its optional `ready` hook
    (HindsightSink with create_bank = false: its bank must exist); a sink without one is ready.
    Raises SinkSetupError "sink '<name>': <reason>" when the hook raises RuntimeError (a missing
    bank, a refused listing) or OSError (the server out of reach)."""
    hook = getattr(sink, "ready", None)
    if hook is None:
        return
    try:
        hook()
    except RuntimeError as exc:
        raise SinkSetupError(f"sink {name!r}: {exc}")
    except OSError as exc:
        raise SinkSetupError(f"sink {name!r}: {os_reason(exc)}")


def enrich_prompts(enrich: EnrichConfig) -> tuple[str, str]:
    """The prompt and the merge prompt of [enrich] (`enrich`; each configured or shipped), read
    and checked, as (prompt, merge prompt). Raises SinkSetupError, its text without the
    caller's prefix, for the first that cannot be read or is invalid."""
    prompts = []
    for path, required in ((enrich.prompt or str(DEFAULT_PROMPT), PROMPT_REQUIRED),
                           (enrich.merge_prompt or str(DEFAULT_MERGE_PROMPT),
                            MERGE_PROMPT_REQUIRED)):
        try:
            prompts.append(load_prompt(path, required=required))
        except (OSError, UnicodeDecodeError) as exc:
            raise SinkSetupError(
                f"the [enrich] prompt {path!r} cannot be read ({os_reason(exc)})")
        except TemplateFileError as exc:
            raise SinkSetupError(f"the [enrich] prompt is invalid: {exc}")
    return prompts[0], prompts[1]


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
                      tag_error: Message | None) -> list[Precondition]:
    """The preconditions the Gate checks for this (built) sink, from the sink type's
    `enrichment` ("required", "used" or None); a tags filter makes it required. Raises
    SinkSetupError when it is required and no [enrich] (`enrich`) is configured (the non-LLM
    mode), or a tags filter is set and the effective tag list cannot be read or is invalid; that
    it names tags in no list is only a warning (spine.enrich.tags.stale_tags), the caller's to
    print. With [enrich], a sink that requires or uses the enrichment waits for a current one (a
    sink that only uses it waits too, so a chat is not sent without and right after with its
    tags). Without [enrich], a sink that only uses it pushes at once. `tag_error` comes from
    spine.enrich.tags.tag_list; the error holds its code (spine.messages.coded)."""
    name, tags = resolved.config.name, resolved.config.tags
    own = getattr(sink, "enrichment", None)
    depends = "required" if tags else own
    if depends == "required" and enrich is None:
        why = "" if own == "required" else " for its tags filter"
        raise SinkSetupError(f"sink {name!r}: needs the enrichment{why} but no [enrich] is "
                             f"configured (non-LLM mode)")
    if tags and tag_error is not None:
        raise SinkSetupError(coded(f"sink {name!r}: {tag_error.text}", tag_error))
    if depends is not None and enrich is not None:
        return [EnrichmentCurrent(log, enrich_store)]
    return []


def close_sink(sink) -> None:
    """The built sink's optional `close` hook (FactsSink: its inbox's store)."""
    close = getattr(sink, "close", None)
    if close is not None:
        close()


def gate_for(cfg: Config, sink: SinkConfig, *, log: EventLog, enrich_store: EnrichStore,
             approval_store: ApprovalStore, tag_error: Message | None,
             db: str | Path | None = None) -> tuple[ResolvedSink, object, Gate]:
    """Resolve and build (prepared_sink_for) ONE sink and make its Gate: (resolved, the built
    sink, the gate). Raises SinkSetupError when the sink cannot be built or gated. The gate's
    values come from resolved.config: its approvals by the sink name, and only a sink with
    approval = "manual" gets an ApprovalGate. With [enrich], a delivery carries the chat's
    tags; without it (the non-LLM mode) none, even where an enrichment is stored.
    `tag_error` comes from spine.enrich.tags.tag_list, read once per command. A sink that
    takes the home wiki's chat files (a built sink with a `home`: another wiki than the home
    wiki, a summary sink) delivers a chat only once the home wiki has its file for the chat as
    it is now: its gate gets HomeWikiCurrent as a delivery precondition, checked past the tags
    filter. spine.approval_view gates with this alone: nothing is written. `db` is the SSOT
    file of a facts sink's inbox (prepared_sink_for); the caller closes the built sink
    (close_sink), which is closed here when the gate cannot be made. A built sink with
    `use_gate` (a wiki: its user's facts file follows what the gate would deliver) gets the
    gate's verdict."""
    resolved, built = prepared_sink_for(cfg, sink, enrich_store=enrich_store, db=db)
    enrich = cfg.enrich
    try:
        preconditions = preconditions_for(resolved, built, log, enrich_store, enrich,
                                          tag_error=tag_error)
    except SinkSetupError:
        close_sink(built)
        raise
    c = resolved.config
    home = getattr(built, "home", None)
    approvals = ApprovalGate(log, approval_store, c.name) if c.approval == "manual" else None
    gate = Gate(log, preconditions=preconditions,
                tags_of=enrich_store.tags if enrich is not None else None,
                tags_filter=c.tags, include_untagged=c.include_untagged,
                delivery_preconditions=[HomeWikiCurrent(log, home)] if home is not None else [],
                approvals=approvals)
    use_gate = getattr(built, "use_gate", None)
    if use_gate is not None:
        use_gate(gate.verdict)
    return resolved, built, gate


def runner_for(cfg: Config, sink: SinkConfig, *, log: EventLog, cursor: CursorStore,
               enrich_store: EnrichStore, approval_store: ApprovalStore,
               tag_error: Message | None, progress=None,
               db: str | Path | None = None) -> tuple[ResolvedSink, SinkRunner]:
    """The SinkRunner of ONE sink, its sink and Gate from gate_for (`db`: a facts sink's SSOT
    file; the caller closes runner.sink, close_sink): (resolved, runner). Raises gate_for's
    SinkSetupError. Its cursor and retry list are keyed by the provider (and the sink's
    namespace); the chats of the sink's async_sources go last, submitted asynchronously."""
    resolved, built, gate = gate_for(cfg, sink, log=log, enrich_store=enrich_store,
                                     approval_store=approval_store, tag_error=tag_error, db=db)
    c = resolved.config
    return resolved, SinkRunner(log, cursor, built, provider=c.provider, gate=gate,
                                progress=progress, async_sources=set(c.async_sources))
