# spine/cli.py
from __future__ import annotations

import argparse
import json
from contextlib import ExitStack, closing
from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timezone
from functools import partial
from pathlib import Path

from spine.approvals import ApprovalGate, ApprovalStore
from spine.config import (COMMON_SINK_KEYS, SINK_PROVIDER_KEYS, Config, ConfigError, EnrichConfig,
                          SinkConfig, home_wiki, load_config, resolve_routing)
from spine.delete import branch_ids_to_delete, delete_document, refuse_v1_database
from spine.enrich import (DEFAULT_MERGE_PROMPT, DEFAULT_PROMPT, ENRICHMENT_PARTS, LLM_PROVIDERS,
                          MERGE_PROMPT_REQUIRED, PROMPT_REQUIRED, AreaList, AreaListError,
                          ChatClient, EnrichRunner, EnrichStore, Enricher, Vocabulary, load_areas,
                          load_prompt, merge_vocabularies)
from spine.export import export_jsonl, import_jsonl
from spine.ingest import IngestSummary, ingest_path
from spine.log import EventLog, document_title
from spine.normalizer import NORMALIZERS
from spine.runlog import RunLog
from spine.schema import NormalizationError
from spine.sink import (DELETING_PROVIDERS, SINK_BUILDERS, CursorStore, ResolvedSink, SinkDocument,
                        SinkRunner)
from spine.sink.preconditions import EnrichmentCurrent, Precondition
from spine.sink.wiki import DEFAULT_MAINTAIN_PAGES, HomeWikiCurrent, PublishError
from spine.template import TemplateFileError
from spine.wiki.chatfile import DEFAULT_CHAT_TEMPLATE, ChatFile, load_chat_template
from spine.wiki.forge import DEFAULT_BRANCH, FORGES, read_token
from spine.wiki.pagefile import DEFAULT_PAGE_TEMPLATE, load_page_template, page_template_findings
from spine.wiki.repo import WikiRepoError, check_repo
from spine.wiki.state import load_vocabulary
from spine.wiki.synth import (DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT, PAGE_PROMPT_REQUIRED,
                              SPLIT_PROMPT_REQUIRED, load_wiki_prompt)
from spine.wiki.topics import Rules, TopicsFileError

DEFAULT_DB = "knowledge/spine.db"
DEFAULT_CONFIG = "spine.toml"

# Commands that write one run record each. `main` records it, so `run` (which calls sync
# internally) still yields exactly one entry; the commands put their counts into
# args._run_details, one key per stage that ran ("ingest", "enrich", "sinks", "delete", "wiki"),
# and _error and _warn the run's "error" and "warnings".
_RECORDED_COMMANDS = ("ingest", "sync", "run", "enrich", "delete", "wiki")
_INGEST_COUNTS = ("n_files", "n_new", "n_duplicate", "n_skipped", "n_rejected", "n_deleted")
_ENRICH_COUNTS = ("n_total", "n_enriched", "n_skipped", "n_failed", "n_left", "n_split",
                  "n_repaired", "input_tokens", "output_tokens", "seconds")


def _error(args, message: str) -> int:
    """Print a command's error and keep it as the run's `error` for the run log; returns rc 2."""
    print(message)
    args._run_details["error"] = message
    return 2


def _warn(args, warnings: list[str]) -> int:
    """Print each warning of a command that goes on (`WARNING: <warning>`) and keep them as the
    run's `warnings` for the run log; returns the rc the command ends with at least: 2 if there
    is a warning, else 0."""
    for warning in warnings:
        print(f"WARNING: {warning}")
    if warnings:
        args._run_details.setdefault("warnings", []).extend(warnings)
    return 2 if warnings else 0


def _resolve_config(args) -> Config | None:
    """--config X → load X (hard error if missing). No --config → load ./spine.toml if it
    exists, else None (config is optional)."""
    explicit = getattr(args, "config", None)
    if explicit is not None:
        return load_config(explicit)                      # ConfigError → caught in main()
    default = Path(DEFAULT_CONFIG)
    return load_config(default) if default.is_file() else None


def _resolve_db(args) -> str:
    if args.db is not None:
        return args.db
    cfg = getattr(args, "_config", None)
    if cfg is not None and cfg.db is not None:
        return cfg.db
    return DEFAULT_DB


def _parse_ingested_at(value: str) -> str:
    """Normalize a --ingested-at value (YYYY-MM-DD or full ISO-8601) to a tz-aware UTC ISO
    string, matching ingest._now_iso(). Naive input is assumed UTC. Raises ValueError on bad
    input (caught by the caller)."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.isoformat()


def _ingest_entries(args, log) -> tuple[int, int | None]:
    """Ingest an explicit (path, --source) one-off, or every [[knowledge]] entry from config.
    Prints a line per entry, a `REJECTED <file>: <reason>` line per rejected file and the TOTAL
    line, and records the counts as the run's "ingest". Returns (rejected, rc): `rejected` is 2
    when a file was rejected (the other files and entries go on), else 0; `rc` is 2 when the
    command stops (bad flags or config, --strict at the first rejection, an --error-log that
    cannot be written) once the error is printed and recorded, else None."""
    if args.path is not None:
        if args.source is None:
            return 0, _error(args, "ingest: --source is required when a path is given")
        entries = [(args.path, args.source)]
    else:
        misused = []
        if args.source is not None:
            misused.append("--source")
        if getattr(args, "ingested_at", None) is not None:
            misused.append("--ingested-at")
        if misused:
            return 0, _error(args, f"ingest: {' and '.join(misused)} only applies to a single "
                                   f"explicit path — use: spine ingest <path> --source NAME "
                                   f"[--ingested-at WHEN]. Omit it to ingest every [[knowledge]] "
                                   f"entry from config.")
        cfg = getattr(args, "_config", None)
        if cfg is None or not cfg.knowledge:
            return 0, _error(args, "ingest: no path given and no [[knowledge]] entries in config "
                                   "(create spine.toml, pass --config, or give a path + "
                                   "--source)")
        entries = [(e.path, e.format) for e in cfg.knowledge]

    now = None
    raw_now = getattr(args, "ingested_at", None)
    if raw_now is not None:
        try:
            now = _parse_ingested_at(raw_now)
        except ValueError:
            return 0, _error(args, f"ingest: invalid --ingested-at {raw_now!r} "
                                   f"(use YYYY-MM-DD or ISO-8601)")

    total = IngestSummary()
    for path, source in entries:
        try:
            s = ingest_path(path, source=source, log=log, strict=args.strict, now=now)
        except NormalizationError as exc:
            _record_ingest(args, total)          # the entries ingested before the abort
            return 0, _error(args, f"strict abort [{source} {path}]: {exc}")
        print(f"  [{source}] {path}: n_files={s.n_files} n_new={s.n_new} "
              f"n_duplicate={s.n_duplicate} n_deleted={s.n_deleted} n_skipped={s.n_skipped} "
              f"n_rejected={s.n_rejected}")
        for fpath, reason in s.rejected:
            print(f"    REJECTED {fpath}: {reason}")
        total.n_files += s.n_files
        total.n_new += s.n_new
        total.n_duplicate += s.n_duplicate
        total.n_deleted += s.n_deleted
        total.n_skipped += s.n_skipped
        total.n_rejected += s.n_rejected
        total.rejected.extend(s.rejected)
        if args.error_log and s.rejected:
            try:
                with open(args.error_log, "a", encoding="utf-8") as fh:
                    for fpath, reason in s.rejected:
                        fh.write(f"{fpath}\t{reason}\n")
            except OSError as exc:
                _record_ingest(args, total)      # the entries ingested so far, this one too
                return 0, _error(args, f"ingest: cannot write the error log: {exc}")
    print(f"TOTAL n_files={total.n_files} n_new={total.n_new} "
          f"n_duplicate={total.n_duplicate} n_deleted={total.n_deleted} "
          f"n_skipped={total.n_skipped} n_rejected={total.n_rejected}")
    _record_ingest(args, total)
    return (2 if total.n_rejected else 0), None


def _record_ingest(args, total: IngestSummary) -> None:
    details = {k: getattr(total, k) for k in _INGEST_COUNTS}
    details["rejected"] = [[path, reason] for path, reason in total.rejected]
    args._run_details["ingest"] = details


def _cmd_ingest(args) -> int:
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    log = EventLog(_resolve_db(args))
    rejected, rc = _ingest_entries(args, log)
    log.close()
    if rc is not None:
        return rc
    if enricher is not None:
        # A rejected file does not stop the enrichment of the chats that came in.
        return max(warned, rejected, _run_enrichment(args, enricher))
    return rejected


def _cmd_export(args) -> int:
    db = _resolve_db(args)
    if not Path(db).is_file():
        # EventLog would create an empty database, and the backup would be silently empty.
        print(f"export failed: no database at {db}")
        return 2
    log = EventLog(db)
    try:
        n_events, n_deleted = export_jsonl(log, args.out)
    except OSError as exc:
        print(f"export failed: {exc}")
        return 2
    finally:
        log.close()
    print(f"exported events={n_events} deleted={n_deleted} -> {args.out}")
    return 0


def _cmd_import(args) -> int:
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    log = EventLog(_resolve_db(args))
    try:
        n_events, n_deleted = import_jsonl(log, args.path)
    except NormalizationError as exc:
        print(f"import failed: {exc}")
        log.close()
        return 2
    log.close()
    print(f"imported events={n_events} deleted={n_deleted} -> {_resolve_db(args)}")
    if enricher is not None:
        return max(warned, _run_enrichment(args, enricher))
    return 0


def _build_sink(resolved: ResolvedSink, prepared: dict):
    """The sink of a resolved [[sink]]. `prepared` holds the keywords _prepare_wiki (for `spine
    delete` _prepare_wiki_forge) returned for a wiki, else it is {}."""
    return SINK_BUILDERS[resolved.config.provider](resolved, prepared)


@dataclass(frozen=True)
class SinkFlags:
    """The sink flags of `sync`/`run`, as parsed: --provider and the override flags, None (False
    for --include-untagged) where not given. Read from args once per command (_sink_flags)."""
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None
    timeout: float | None = None
    tags: tuple[str, ...] | None = None
    include_untagged: bool = False


def _sink_flags(args) -> SinkFlags | None:
    """The SinkFlags of a command's args; None for a command without these flags (delete, the
    approval commands, wiki)."""
    if not hasattr(args, "bank"):
        return None
    values = {field.name: getattr(args, field.name) for field in fields(SinkFlags)}
    if values["tags"] is not None:
        values["tags"] = tuple(values["tags"])         # argparse appends to a list
    return SinkFlags(**values)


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


def _provider_flag_error(cfg: Config | None, flags: SinkFlags, cmd: str) -> str | None:
    """--provider names the provider of the sync from flags alone. Next to a [[sink]] of
    spine.toml, which names its own provider, it is an error, even when it repeats that one:
    the message (`cmd` first, not yet printed), else None."""
    if cfg is not None and cfg.sinks and flags.provider is not None:
        return (f"{cmd}: --provider applies only without a [[sink]] in spine.toml (every "
                f"[[sink]] names its provider)")
    return None


def _select_sinks(cfg: Config | None, flags: SinkFlags | None, name: str | None,
                  cmd: str) -> tuple[list[SinkConfig], str | None]:
    """Decide which sink(s) this invocation targets: (sinks, None), or ([], the error message,
    not yet printed; the caller prints and records it). `name` is --sink; `flags` is None for a
    command without the sink flags (as if none were given); `cmd` prefixes the messages (`sync`
    also serves `run`).
    With [[sink]] config: --provider is an error (_provider_flag_error, checked first); --sink
    NAME picks one, else fan out to all; the override flags require --sink when >1 sink is
    defined (they can't sensibly apply to all at once). With no [[sink]] config: synthesize a
    single sink from flags (the no-config 'small usage' path)."""
    flags = flags or SinkFlags()
    cfg_sinks = list(cfg.sinks.values()) if (cfg is not None and cfg.sinks) else []
    if not cfg_sinks:
        if name is not None:
            return [], (f"{cmd}: --sink {name!r} given but no [[sink]] is defined (add a [[sink]] "
                        f"to spine.toml, or drop --sink and pass sink flags)")
        return [SinkConfig(name="(flags)")], None     # everything comes from flags

    error = _provider_flag_error(cfg, flags, cmd)
    if error is not None:
        return [], error
    if name is not None:
        chosen = [s for s in cfg_sinks if s.name == name]
        if not chosen:
            return [], (f"{cmd}: unknown --sink {name!r}; defined: "
                        f"{', '.join(s.name for s in cfg_sinks)}")
        return chosen, None

    if len(cfg_sinks) > 1:
        used = [label for key, label in _SINK_OVERRIDE_FLAGS.items()
                if _flag_given(key, getattr(flags, key))]
        if used:
            return [], (f"{cmd}: {', '.join(used)} require --sink NAME when multiple sinks are "
                        f"defined ({len(cfg_sinks)}: {', '.join(s.name for s in cfg_sinks)})")
    return cfg_sinks, None


def _resolve_one_sink(cfg: Config | None, sink: SinkConfig,
                      flags: SinkFlags | None) -> tuple[ResolvedSink | None, str | None]:
    """Resolve ONE sink: (its ResolvedSink, None), or (None, the error message, not yet printed;
    the caller prints and records it). Its config is the [[sink]] with the override flags given
    (precedence flag > this sink's config): base_url, bank, api_key, timeout and the routing
    (tags, include_untagged; the invariant checked by resolve_routing). A value neither gives
    stays None, so the sink's constructor holds its default. The provider is the sink's own
    (spine.toml has checked its keys for it); only the sink of the flags path takes it from
    --provider. The author is the top-level `author` for a `with_author` sink, else None; the
    home is the home wiki's [[sink]] (home_wiki; as configured, unchecked: _prepare_wiki checks
    it) for another wiki than the home wiki (§5.5.5), else (the home wiki itself, any other
    provider, the flags path) None. `flags` is None for a command without the sink flags: as if
    none were given. An error, `sink '<name>': …`: a value the provider needs is unresolved (any
    but a wiki: provider/base_url/bank; the message names their flags only where the command has
    them), an override flag is given that the provider does not take (--base-url, --bank,
    --api-key or --timeout at a wiki), or the routing invariant is violated. In fan-out the
    override flags are gated out (_select_sinks), so none is given."""
    name = sink.name
    has_flags = flags is not None
    flags = flags or SinkFlags()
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
    refused = [_SINK_OVERRIDE_FLAGS[key] for key in given
               if key not in COMMON_SINK_KEYS | SINK_PROVIDER_KEYS[provider]]
    if refused:
        return None, f"sink {name!r}: provider {provider!r} does not take {', '.join(refused)}"
    try:
        tags, include_untagged = resolve_routing(
            given.get("tags", sink.tags), given.get("include_untagged", sink.include_untagged))
    except ConfigError as exc:
        return None, f"sink {name!r}: {exc}"
    config = replace(sink, **(given | {"provider": provider, "tags": tags,
                                       "include_untagged": include_untagged}))
    # with_author stands only on a [[sink]] of spine.toml, so cfg is set when it is true.
    author = cfg.author if config.with_author else None
    home = home_wiki(cfg) if cfg is not None and provider == "wiki" else None
    if home is not None and home.name == name:
        home = None                                    # the home wiki itself
    return ResolvedSink(config, author=author, home=home), None


def _prepare_wiki_forge(resolved: ResolvedSink) -> tuple[dict | None, str | None]:
    """The part of _prepare_wiki that `spine delete` runs as well: the repo must be the top of a
    git work tree (never a folder inside another repo, where its commit would land); with a
    forge, its token is read (token_env or token_file: a missing, empty or unreadable source
    names itself, never the token) and the forge built (FORGES[forge](web_url, token)). Returns
    (the WikiSink keywords for them, None): {} without a forge, else the forge, the token and
    its source (`forge`, `token`, `token_source`); or (None, the error message, not yet
    printed). Deleting never reads the home wiki, so its repo is checked by _prepare_wiki alone.
    No template, prompt or LLM, nothing on the network."""
    c = resolved.config
    try:
        check_repo(c.repo)
    except WikiRepoError as exc:
        return None, f"sink {c.name!r}: {exc}"
    if c.forge is None:
        return {}, None
    try:
        token = read_token(c.token_env, c.token_file)
        forge = FORGES[c.forge](c.web_url, token)
    except ValueError as exc:
        return None, f"sink {c.name!r}: {exc}"
    source = ""
    if c.token_env is not None:
        source = f"token_env {c.token_env}"
    elif c.token_file is not None:
        source = f"token_file {c.token_file}"
    return {"forge": forge, "token": token, "token_source": source}, None


def _maintains_pages(sink: SinkConfig) -> bool:
    """Whether a wiki [[sink]] writes its pages: its maintain_pages, else WikiSink's default."""
    return sink.maintain_pages if sink.maintain_pages is not None else DEFAULT_MAINTAIN_PAGES


def _prepare_wiki(resolved: ResolvedSink, enrich: EnrichConfig | None,
                  enrich_store: EnrichStore) -> tuple[dict | None, str | None]:
    """Check a resolved wiki sink before it is built and return (the WikiSink keywords its
    builder takes besides the resolved sink, None), or (None, the error message, not yet
    printed): the repo and the forge as _prepare_wiki_forge checks them (its keywords); for
    another wiki than the home wiki, the home wiki's repo (it copies its chat files from there:
    a repo check_repo refuses is `sink '<name>': the home wiki '<home>': <reason>`); for the
    home wiki, the chat template (`chat_template`; another wiki has none) and, with
    maintain_pages (_maintains_pages), the page template, the page prompt and the split prompt
    (`page_template`, `page_prompt`, `split_prompt`; each configured or shipped) readable and
    valid, the page template also in the structure of the page it renders
    (page_template_findings, on an empty page); the chat files come from the stored enrichments
    (`enrichment_of`). With maintain_pages and [enrich] (`enrich`), its provider must be known:
    the pages are written through its LLM (`client`), in its `language` and with its token
    estimate (`chars_per_token`); without [enrich] the wiki gets no client (sync then skips it:
    it needs the enrichment). Without maintain_pages the page template, the prompts and the LLM
    are left alone: another instance writes the pages. A progress line is printed per page fold
    or rebuild and per split check (`progress`)."""
    prepared, error = _prepare_wiki_forge(resolved)
    if error is not None:
        return None, error
    c, home = resolved.config, resolved.home
    name = c.name
    maintain_pages = _maintains_pages(c)
    files = []
    if home is not None:
        try:
            check_repo(home.repo)
        except WikiRepoError as exc:
            return None, f"sink {name!r}: the home wiki {home.name!r}: {exc}"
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
    for what, path, shipped, load, keyword in files:
        path = path or str(shipped)
        try:
            prepared[keyword] = load(path)
        except (OSError, UnicodeDecodeError) as exc:
            return None, f"sink {name!r}: the {what} {path!r} cannot be read ({_reason(exc)})"
        except TemplateFileError as exc:
            return None, f"sink {name!r}: the {what} is invalid: {exc}"
    prepared["enrichment_of"] = enrich_store.get
    prepared["progress"] = print
    if not maintain_pages:
        return prepared, None
    findings = page_template_findings(prepared["page_template"])
    if findings:
        path = c.page_template or str(DEFAULT_PAGE_TEMPLATE)
        return None, (f"sink {name!r}: the page template is invalid: {path}: "
                      f"{'; '.join(findings)}")
    if enrich is not None:
        if enrich.provider not in LLM_PROVIDERS:
            return None, (f"sink {name!r}: unknown LLM provider {enrich.provider!r}; "
                          f"valid: {', '.join(sorted(LLM_PROVIDERS))}")
        prepared["client"] = _build_llm_client(enrich)
        prepared["language"] = enrich.language
        prepared["chars_per_token"] = enrich.chars_per_token
    return prepared, None


def _pull(name: str, sink) -> str | None:
    """Before anything writes into the sink `name`: its optional `pull` hook (WikiSink: bring
    its forge's branch in; without a forge it does nothing); a sink without one has nothing to
    pull. Returns the error message (not yet printed) when the pull fails — a merge conflict, a
    forge out of reach, a refused token — else None."""
    pull = getattr(sink, "pull", None)
    if pull is None:
        return None
    try:
        pull()
    except WikiRepoError as exc:
        return f"sink {name!r}: {exc}"
    return None


def _sink_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None, *,
              enrich_store: EnrichStore | None = None
              ) -> tuple[ResolvedSink | None, object | None, str | None]:
    """Resolve ONE sink (_resolve_one_sink), prepare a wiki and build it: (resolved, the built
    sink, None), or (None, None, the error message) — not yet printed or recorded; the caller
    does that. With `enrich_store` a wiki is prepared whole (_prepare_wiki: sync, the approval
    commands, `spine wiki`); without it only its repo and forge (_prepare_wiki_forge: `spine
    delete`, which writes no chat file)."""
    resolved, error = _resolve_one_sink(cfg, sink, flags)
    if error is not None:
        return None, None, error
    prepared = {}
    if resolved.config.provider == "wiki":
        if enrich_store is not None:
            prepared, error = _prepare_wiki(resolved, cfg.enrich if cfg is not None else None,
                                            enrich_store)
        else:
            prepared, error = _prepare_wiki_forge(resolved)
        if error is not None:
            return None, None, error
    return resolved, _build_sink(resolved, prepared), None


def _runner_for(cfg: Config | None, sink: SinkConfig, flags: SinkFlags | None, *,
                log: EventLog, cursor: CursorStore, enrich_store: EnrichStore,
                approval_store: ApprovalStore, area_list: AreaList | None,
                area_error: str | None,
                progress=None) -> tuple[ResolvedSink | None, SinkRunner | None, str | None]:
    """Resolve, build (_sink_for) and gate ONE sink: (resolved, runner, None), or (None, None,
    the error message) — not yet printed or recorded; the caller does that. The runner's values
    come from resolved.config: its cursor and retry list are keyed by the provider (and the
    sink's namespace); its approvals by the [[sink]] name, and only a sink with
    approval = "manual" gets an ApprovalGate. With [enrich], a delivery carries the chat's areas
    as its tags; without it (the non-LLM mode) none, even where an enrichment is stored.
    `area_list`/`area_error` come from _area_list, read once per command. Another wiki than the
    home wiki (a built sink with a `home`) delivers a chat only once the home wiki has its file
    for the chat as it is now: its runner gets HomeWikiCurrent as a delivery precondition,
    checked past the tags filter."""
    resolved, built, error = _sink_for(cfg, sink, flags, enrich_store=enrich_store)
    if error is not None:
        return None, None, error
    enrich = cfg.enrich if cfg is not None else None
    preconditions, error = _preconditions_for(resolved, built, log, enrich_store, enrich,
                                              area_list=area_list, area_error=area_error)
    if error is not None:
        return None, None, error
    c = resolved.config
    home = getattr(built, "home", None)
    approvals = ApprovalGate(log, approval_store, c.name) if c.approval == "manual" else None
    areas_of = enrich_store.areas if enrich is not None else None
    return resolved, SinkRunner(
        log, cursor, built, sink_name=c.provider, progress=progress,
        async_sources=set(c.async_sources), areas_of=areas_of, preconditions=preconditions,
        tags_filter=c.tags, include_untagged=c.include_untagged, approvals=approvals,
        delivery_preconditions=[HomeWikiCurrent(log, home)] if home is not None else []), None


def _cmd_sync(args) -> int:
    cfg = getattr(args, "_config", None)
    flags = _sink_flags(args)
    sinks, error = _select_sinks(cfg, flags, args.sink, "sync")
    if error is not None:
        return _error(args, error)
    # The home wiki runs first (§5.5.5): every other wiki copies its chat files from the home
    # wiki's working copy, so they find this run's. The rest keeps the order of spine.toml.
    home = home_wiki(cfg) if cfg is not None else None
    if home is not None:
        sinks = sorted(sinks, key=lambda sink_cfg: sink_cfg.name != home.name)
    db = _resolve_db(args)
    log = EventLog(db)
    cursor = CursorStore(db)
    enrich_store = EnrichStore(db)
    approval_store = ApprovalStore(db)
    # Read once for every sink.
    area_list, area_error = _area_list(cfg.enrich if cfg is not None else None)
    multi = len(sinks) > 1

    def _progress(i, n, document_id, items):
        print(f"[{i}/{n}] {document_id} -> {items} items")

    overall_rc = 0
    seen_targets: dict[tuple, str] = {}      # (provider, namespace) -> first sink that claimed it
    for sink_cfg in sinks:
        if multi:                            # attribute output to the sink when fanning out
            print(f"--- sink: {sink_cfg.name} ---")
        resolved, runner, error = _runner_for(cfg, sink_cfg, flags, log=log, cursor=cursor,
                                              enrich_store=enrich_store,
                                              approval_store=approval_store, area_list=area_list,
                                              area_error=area_error, progress=_progress)
        if error is None:
            error = _pull(sink_cfg.name, runner.sink)    # a wiki: the forge's branch first
        if error is not None:
            print(error)
            args._run_details.setdefault("sinks", {})[sink_cfg.name] = {"error": error}
            overall_rc = 2                   # report + keep going so one bad sink can't block others
            continue
        # The cursor is keyed by (provider, the sink's namespace: a bank, a wiki's repo), not by
        # the sink's name — so two sinks with the same provider and namespace share one
        # cursor/retry set, and the second would process nothing.
        provider = resolved.config.provider
        target = (provider, runner.sink.namespace)
        if target in seen_targets:
            print(f"  WARNING: sink {sink_cfg.name!r} targets the same {provider}/"
                  f"{target[1]} as {seen_targets[target]!r}; they share one cursor, so this run "
                  f"likely projects nothing for it (give it a distinct bank)")
        else:
            seen_targets[target] = sink_cfg.name
        summary = runner.replay() if args.replay else runner.sync()
        counts = {
            "n_new_events": summary.n_new_events, "n_conversations": summary.n_conversations,
            "n_items": summary.n_items, "n_deferred": summary.n_deferred,
            "n_excluded": summary.n_excluded, "n_unapproved": summary.n_unapproved,
            "n_failed": summary.n_failed, "finish_error": summary.finish_error}
        if summary.failed:
            counts["failed"] = [[document_id, reason] for document_id, reason in summary.failed]
        if summary.warnings:
            counts["warnings"] = list(summary.warnings)
        details = summary.finish_details     # what the sink's finish() returned (the wiki's counts)
        if details:
            counts["finish"] = dict(details)
        args._run_details.setdefault("sinks", {})[sink_cfg.name] = counts
        print(f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
              f"items={summary.n_items} deferred={summary.n_deferred} "
              f"excluded={summary.n_excluded} failed={summary.n_failed} "
              f"unapproved={summary.n_unapproved}")
        if details and _print_finish(details, resolved.config.branch):
            overall_rc = 2                   # a page or publishing failed; the next run retries
        if summary.n_unapproved:
            print(f"  {summary.n_unapproved} conversation(s) await approval: "
                  f"spine approvals --sink {sink_cfg.name}")
        for w in summary.warnings:
            print(f"  WARNING: {w}")
        for document_id, reason in summary.failed:
            print(f"  FAILED {document_id}: {reason}")
        if summary.n_failed:
            overall_rc = 2
        if summary.finish_error is not None:
            print(f"  FINISH FAILED: {summary.finish_error}")
            overall_rc = 2
    approval_store.close()
    enrich_store.close()
    cursor.close()
    log.close()
    return overall_rc


def _print_finish(details: dict, branch: str | None = None) -> bool:
    """Print what a sink's finish returned: a `PAGE FAILED <entry>` line per entry of its
    `page_failures` (the wiki's pages that failed), then the other values as
    `finish: key=value …`. Of what the wiki's publish added, `updated` is left out and
    `pull_request` when it is empty (nothing to publish); after a fallback (the push to the
    protected `branch`, DEFAULT_BRANCH when the [[sink]] names none, refused) a NOTE line names
    the pull request, opened or updated, and a `publish_error` is a `PUBLISH FAILED: <error>`
    line instead. True if a page failed or publishing did."""
    rest = dict(details)
    failures = rest.pop("page_failures", None) or []
    error = rest.pop("publish_error", None)
    updated = rest.pop("updated", False)
    url = rest.get("pull_request")
    if url == "":
        del rest["pull_request"]
    for entry in failures:
        print(f"  PAGE FAILED {entry}")
    print("  finish: " + " ".join(f"{k}={v}" for k, v in rest.items()))
    if rest.get("fallback") and url:
        print(f"  NOTE: push to {branch or DEFAULT_BRANCH} refused (protected branch); "
              f"{'updated' if updated else 'opened'} pull request {url}")
    if error is not None:
        print(f"  PUBLISH FAILED: {error}")
    return bool(failures) or error is not None


def _wiki_sink(cfg: Config | None, name: str | None) -> tuple[SinkConfig | None, str | None]:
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


def _cmd_wiki(args) -> int:
    """`spine wiki regen` rebuilds the pages of the topics named (--all: every generated page)
    from all their chats; `spine wiki relabel` gives every chat file the labels of its current
    enrichment. Both then finish the wiki run as sync does (the pages, the derived files, one
    commit; another wiki first makes its copies equal to the home wiki's files). Without --sink
    the wiki is the home wiki. The wiki is resolved and checked like a sync's (another wiki
    with the home wiki's repo), and needs [enrich] (its LLM writes the pages) and
    maintain_pages; every check comes before the first LLM call or write. With a
    forge, the forge's branch is pulled first (a failure is `sink '<name>': <reason>`, rc 2)
    and the run published as sync's is. A broken wiki (its repo, an invalid topics.toml, a file
    that cannot be read) is `FINISH FAILED`, rc 2; so is a page that failed and a publish that
    failed. Recorded as the run's "wiki": the action, the sink and finish's dict (or
    `finish_error`)."""
    action = args.wiki_cmd
    if action == "regen" and bool(args.topics) == args.all:
        return _error(args, "wiki regen: name topics or pass --all")
    cfg = args._config
    sink_cfg, error = _wiki_sink(cfg, args.sink)
    if error is not None:
        return _error(args, error)
    if cfg.enrich is None:
        return _error(args, "wiki: needs [enrich] in spine.toml (the pages are written by the "
                            "LLM)")
    if not _maintains_pages(sink_cfg):
        # WikiSink's own refusal, before anything is read, pulled or written.
        return _error(args, f"wiki {action}: this wiki does not maintain pages "
                            f"(maintain_pages = false)")
    with closing(EnrichStore(_resolve_db(args))) as enrich_store:
        resolved, sink, error = _sink_for(cfg, sink_cfg, _sink_flags(args),
                                          enrich_store=enrich_store)
        if error is None:
            error = _pull(sink_cfg.name, sink)
        if error is not None:
            return _error(args, error)
        record = {"action": action, "sink": sink_cfg.name}
        try:
            if action == "regen":
                details = sink.regenerate(None if args.all else list(args.topics))
            else:
                details = sink.relabel()
        except (WikiRepoError, TopicsFileError, OSError, UnicodeDecodeError) as exc:
            # Before ValueError: TopicsFileError and UnicodeDecodeError are ValueErrors.
            record["finish_error"] = _reason(exc)
            args._run_details["wiki"] = record
            print(f"  FINISH FAILED: {record['finish_error']}")
            return 2
        except ValueError as exc:
            # A topic without a page or with an own one; a wiki without maintain_pages.
            return _error(args, f"wiki {action}: {exc}")
    record["finish"] = dict(details)
    args._run_details["wiki"] = record
    shown = dict(details)
    if action == "relabel":
        print("relabel: " + " ".join(f"{label}={shown.pop(key)}" for label, key in (
            ("relabeled", "relabeled"), ("unchanged", "relabel_unchanged"),
            ("skipped", "relabel_skipped"))))
    return 2 if _print_finish(shown, resolved.config.branch) else 0


def _cmd_delete(args) -> int:
    """Delete one whole chat from the SSOT and from every targeted sink that can delete. Without
    --yes only a preview is printed (rc 2). A run that failed halfway is resumed by re-running.
    A wiki is checked as far as deleting needs (_prepare_wiki_forge: the repo, the token, the
    forge); with --yes, every sink with a `pull` hook (a wiki) is pulled before anything is
    deleted; either failing stops the command before it touches the SSOT or any sink. A pull
    request that published the deletion is named on the wiki's status line."""
    cfg = getattr(args, "_config", None)
    if cfg is None or not cfg.sinks:
        return _error(args, "delete: no [[sink]] is defined; add every sink the chat was synced "
                            "to in spine.toml (or pass --config) so it is deleted there too")
    flags = _sink_flags(args)
    sink_cfgs, error = _select_sinks(cfg, flags, args.sink, "delete")
    if error is not None:
        return _error(args, error)
    sinks: list[tuple[str, object]] = []
    for sink_cfg in sink_cfgs:
        _, sink, error = _sink_for(cfg, sink_cfg, flags)
        if error is not None:
            return _error(args, error)       # nothing is touched until every sink resolves
        sinks.append((sink_cfg.name, sink))

    db = _resolve_db(args)
    log = EventLog(db)
    enrichments = EnrichStore(db)
    approvals = ApprovalStore(db)
    try:
        if not args.yes:
            rc = _preview_delete(args.document_id, log, sinks)
            args._run_details["delete"] = {"document_id": args.document_id, "preview": True}
            return rc
        # delete_document's own first checks, before a pull reaches out to a forge.
        refuse_v1_database(log)
        branch_ids_to_delete(args.document_id, log)
        for name, sink in sinks:
            error = _pull(name, sink)
            if error is not None:
                return _error(args, error)
        report = delete_document(args.document_id, log=log, sinks=sinks,
                                 deleted_at=datetime.now(timezone.utc).isoformat(),
                                 enrichments=enrichments, approvals=approvals)
    except (LookupError, RuntimeError) as exc:
        return _error(args, f"delete: {exc}")
    finally:
        approvals.close()
        enrichments.close()
        log.close()
    args._run_details["delete"] = {"document_id": report.document_id,
                                   "n_events_purged": report.n_events_purged,
                                   "sinks": dict(report.sinks)}
    print(f"{report.document_id}: events_purged={report.n_events_purged} "
          f"branches={len(report.branch_ids)}")
    pull_requests = {name: getattr(sink, "last_publish", {}).get("pull_request")
                     for name, sink in sinks}
    for name, status in report.sinks.items():
        url = pull_requests.get(name)
        print(f"  {name}: {status}" + (f" (pull request: {url})" if url else ""))
    if not report.ok:
        print("re-run with --yes to retry the failed sinks (the chat stays on the delete list)")
        return 2
    untouched = _untouched_deleting_sinks(cfg, {name for name, _ in sinks})
    if untouched:
        print(f"not touched: {', '.join(untouched)} — re-run without --sink to delete there too")
    return 0


def _untouched_deleting_sinks(cfg: Config, touched: set[str]) -> list[str]:
    """The configured sinks outside `touched` (a --sink run) that could have deleted the chat,
    in spine.toml's order: known by their provider (DELETING_PROVIDERS), none is built."""
    return [name for name, sink_cfg in cfg.sinks.items()
            if name not in touched and sink_cfg.provider in DELETING_PROVIDERS]


def _preview_delete(document_id: str, log: EventLog, sinks: list[tuple[str, object]]) -> int:
    refuse_v1_database(log)                                  # RuntimeError, like delete_document
    branch_ids = branch_ids_to_delete(document_id, log)      # LookupError for an unknown chat
    events = log.events_for_document(document_id)
    print(f"document: {document_id}")
    if events:
        print(f"title: {document_title(events[0].meta, events[0].content)}")
    if log.is_deleted(document_id):
        print("already deleted, will retry sink deletions")
    print(f"events: {len(events)}")
    print(f"branches: {len(branch_ids)}")
    print("sinks: " + ", ".join(name if hasattr(sink, "delete") else f"{name} (cannot delete)"
                                for name, sink in sinks))
    print("re-run with --yes to delete")
    return 2


def _with_manual_sink(args, cmd: str, action) -> int:
    """The frame of approvals/approve/reject: the one --sink NAME, which must have
    approval = "manual", built into a SinkRunner over the stores of the SSOT file. Returns
    action(args, runner, log, sink_name)'s rc; the stores are closed on every path."""
    cfg = getattr(args, "_config", None)
    flags = _sink_flags(args)
    sinks, error = _select_sinks(cfg, flags, args.sink, cmd)
    if error is not None:
        return _error(args, error)
    (sink_cfg,) = sinks                      # --sink is required: exactly one, or an error
    if sink_cfg.approval != "manual":
        return _error(args, f'{cmd}: sink {sink_cfg.name!r} has approval = "auto"; only sinks '
                            f'with approval = "manual" take approvals')
    db = _resolve_db(args)
    with ExitStack() as stack:
        log = stack.enter_context(closing(EventLog(db)))
        cursor = stack.enter_context(closing(CursorStore(db)))
        enrich_store = stack.enter_context(closing(EnrichStore(db)))
        approval_store = stack.enter_context(closing(ApprovalStore(db)))
        area_list, area_error = _area_list(cfg.enrich if cfg is not None else None)
        _, runner, error = _runner_for(cfg, sink_cfg, flags, log=log, cursor=cursor,
                                       enrich_store=enrich_store, approval_store=approval_store,
                                       area_list=area_list, area_error=area_error)
        if error is not None:
            return _error(args, error)
        return action(args, runner, log, sink_cfg.name)


def _chat_error(cmd: str, document_id: str, log: EventLog) -> str | None:
    """Why `cmd` cannot take this chat, or None. "Deleted" is checked first: a deleted chat
    whose events are purged already is not unknown."""
    if log.is_deleted(document_id):
        return f"{cmd}: {document_id} is deleted"
    if not log.event_ids_for_document(document_id):
        return f"{cmd}: unknown document: {document_id}"
    return None


def _chat_title(log: EventLog, document_id: str) -> str:
    first = log.events_for_document(document_id)[0]
    return document_title(first.meta, first.content)


def _cmd_approvals(args) -> int:
    misused = [flag for flag, given in (("--all", args.all), ("--match", args.match is not None),
                                        ("--source", args.source is not None)) if given]
    if args.show is not None and misused:
        return _error(args, f"approvals: {' and '.join(misused)} cannot be combined with --show")
    return _with_manual_sink(args, "approvals",
                             _show_chat if args.show is not None else _list_approvals)


def _list_approvals(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """The chats waiting for a decision (`new`, `changed`), newest first; --all adds the decided
    ones (`approved`, `rejected`). Deleted, deferred and excluded chats are never listed."""
    n_open = 0
    for info in log.document_overview(match=args.match, source=args.source):
        verdict, _ = runner.gate(info.document_id)
        if verdict not in ("unapproved", "deliver"):
            continue
        status = runner.approvals.status(info.document_id)
        is_open = verdict == "unapproved" and status in ("new", "changed")
        if not (is_open or args.all):
            continue
        n_open += is_open
        print(f"{info.document_id}  {info.source}  {info.last_ts}  {info.n_events}  {status}  "
              f"{info.title}")
    print(f"{n_open} open for {name}")
    return 0


def _show_chat(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """Exactly what the sink would get for the chat, item by item (one per branch; the wiki's
    one chat file as its text, another wiki's its copy of the home wiki's file). A chat that
    waits ("deferred") is shown as what it waits for (runner.waiting_for). While it waits for
    its enrichment, its tags are not known yet, and the tags line says so; a chat file is made
    from the enrichment alone, so it is not shown then: `(waiting for the enrichment: …)`
    instead, also when the sink cannot render the chat without an enrichment (RuntimeError,
    WikiSink.render_chat), and for another wiki, whose copy follows the enrichment through the
    home wiki. While another wiki's chat waits for the home wiki: `(waiting for the home wiki:
    <reason>)`, the reason render_chat gives (no file there yet, one that cannot be read, or
    one of an older state of the chat)."""
    error = _chat_error("approvals", args.show, log)
    if error is not None:
        return _error(args, error)
    verdict, tags = runner.gate(args.show)
    waiting = runner.waiting_for(args.show) if verdict == "deferred" else []
    if "enrichment" in waiting and getattr(runner.sink, "home", None) is not None:
        # The copy would fail on the home wiki's file, which waits for the enrichment as well:
        # name the enrichment's state, as for the home wiki.
        why = ("no enrichment to write" if runner.sink.enrichment_of(args.show) is None
               else "the stored enrichment is not current")
        print(f"(waiting for the enrichment: {args.show}: {why})")
        return 0
    try:
        items = runner.documents(args.show, tags)
    except RuntimeError as exc:
        what = "the home wiki" if "home wiki" in waiting else "the enrichment"
        print(f"(waiting for {what}: {exc})")
        return 0
    for i, item in enumerate(items):
        if i:
            print()
        if isinstance(item, SinkDocument):
            shown = ("(waiting for the enrichment)" if verdict == "deferred"
                     else ", ".join(item.tags) or "(none)")
            print(f"=== {item.document_id} ===\ncontext: {item.context}\n"
                  f"timestamp: {item.timestamp}\ntags: {shown}\n\n{item.content}")
        elif isinstance(item, ChatFile):
            if verdict == "deferred":
                # Made from the stored enrichment, which is stale: never its old summary.
                print(f"(waiting for the enrichment: {item.chat_id}: the stored enrichment is "
                      f"not current)")
            else:
                print(item.text, end="" if item.text.endswith("\n") else "\n")
        else:
            print(json.dumps(item, ensure_ascii=False, indent=2))
    return 0


def _cmd_approve(args) -> int:
    return _with_manual_sink(args, "approve", _approve)


def _approve(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """Validate every id first, so one bad id writes nothing; then approve each chat as it is
    now and put it on the sink's retry list, so the next sync delivers it. A chat that waits
    ("deferred") is marked with what it waits for (runner.waiting_for): `(waits for its
    enrichment)`, delivered by the first sync after the enrichment is current — unless its
    areas then miss the sink's tags filter — or, for another wiki, `(waits for the home wiki)`,
    delivered by the first sync after the home wiki has its file for the chat as it is now.
    No network."""
    ids = list(dict.fromkeys(args.document_ids))
    errors = []
    verdicts = {}
    for document_id in ids:
        error = _chat_error("approve", document_id, log)
        if error is None:
            verdicts[document_id] = runner.gate(document_id)[0]
            if verdicts[document_id] == "excluded":
                error = (f"approve: {document_id} is excluded by the tags filter of sink "
                         f"{name!r} and would never be delivered")
        if error is not None:
            errors.append(error)
    if errors:
        print("\n".join(errors))
        return 2
    now = datetime.now(timezone.utc).isoformat()
    n_next = 0
    for document_id in ids:
        runner.approvals.decide(document_id, "approved", now)
        runner.enqueue(document_id)
        waits = verdicts[document_id] == "deferred"
        n_next += not waits
        note = ""
        if waits:
            note = ("  (waits for the home wiki)" if "home wiki" in runner.waiting_for(document_id)
                    else "  (waits for its enrichment)")
        print(f"approved {document_id}  {_chat_title(log, document_id)}{note}")
    print(f"next sync delivers {n_next} chat(s) to {name}")
    return 0


def _cmd_reject(args) -> int:
    return _with_manual_sink(args, "reject", _reject)


def _reject(args, runner: SinkRunner, log: EventLog, name: str) -> int:
    """Reject each chat, then remove it from this sink only (the SSOT and the other sinks keep
    it). The removal runs on every reject, also for a chat never delivered (an id the bank does
    not have counts as done), so a re-run retries a failed removal without any record of it. A
    sink with a `pull` hook (a wiki) is pulled first, like for `spine delete`; a failed pull
    decides nothing."""
    ids = list(dict.fromkeys(args.document_ids))
    errors = [e for e in (_chat_error("reject", d, log) for d in ids) if e is not None]
    if errors:
        print("\n".join(errors))
        return 2
    error = _pull(name, runner.sink)
    if error is not None:
        return _error(args, error)
    now = datetime.now(timezone.utc).isoformat()
    delete = getattr(runner.sink, "delete", None)
    failed = False
    for document_id in ids:
        # The decision comes first, so a removal that fails can never be followed by a delivery.
        runner.approvals.decide(document_id, "rejected", now)
        if delete is None:
            print(f"rejected {document_id}: {name} cannot delete; a delivered copy stays")
            continue
        try:
            delete(list(branch_ids_to_delete(document_id, log)))
        except PublishError as exc:
            failed = True                      # the file is gone here; the forge still has it
            print(f"rejected {document_id}: removed, but {exc}")
        except Exception as exc:
            failed = True
            print(f"rejected {document_id}: removal failed: {str(exc) or type(exc).__name__}")
        else:
            print(f"rejected {document_id}: removed from {name}")
    if failed:
        print("re-run reject to retry the removal (the chat stays rejected)")
        return 2
    return 0


def _cmd_docs(args) -> int:
    log = EventLog(_resolve_db(args))
    infos = log.document_overview(match=args.match, source=args.source)
    log.close()
    for i in infos:
        print(f"{i.document_id}  {i.source}  {i.last_ts}  {i.n_events}  {i.title}")
    return 0


def _cmd_run(args) -> int:
    # Before anything is read in or enriched.
    error = _provider_flag_error(getattr(args, "_config", None), _sink_flags(args), "run")
    if error is not None:
        return _error(args, error)
    args.path = None          # run always ingests every [[knowledge]] entry
    args.source = None
    enricher, warned, rc = _intake_enricher(args)
    if rc is not None:
        return rc
    db = _resolve_db(args)
    log = EventLog(db)
    rejected, rc = _ingest_entries(args, log)
    log.close()
    if rc is not None:
        return rc
    # A rejected file stops neither the enrichment nor the sync; the run ends with rc 2.
    enrich_rc = 0
    if enricher is not None:
        print("--- enrich ---")
        # A failed chat does not stop the sync: it waits there, and the run ends with rc 2.
        enrich_rc = _run_enrichment(args, enricher)
    print("--- sync ---")     # visual break between the ingest and sync phases
    sync_rc = _cmd_sync(args)  # re-opens the db; resolves + validates sink args itself
    return max(sync_rc, enrich_rc, warned, rejected)


def _area_list(enrich: EnrichConfig | None) -> tuple[AreaList | None, str | None]:
    """The area list of [enrich] (`enrich`) as (list, error); (None, None) without [enrich]. A
    file that cannot be read, or whose content is not a valid area list, gives the error message
    (not yet printed) instead: every sink with a tags filter reports it as its own error, the
    others still run."""
    if enrich is None:
        return None, None
    try:
        return load_areas(enrich.areas), None
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"the [enrich] area list {enrich.areas!r} cannot be read ({_reason(exc)})"
    except AreaListError as exc:
        return None, f"the [enrich] area list is invalid: {exc}"


def _reason(exc: Exception) -> str:
    """Why a file could not be read (or what failed): the OS's message without the path, else
    the error text."""
    return exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)


def _preconditions_for(resolved: ResolvedSink, sink, log: EventLog, enrich_store: EnrichStore,
                       enrich: EnrichConfig | None, *, area_list: AreaList | None,
                       area_error: str | None) -> tuple[list[Precondition], str | None]:
    """The preconditions SinkRunner checks for this (built) sink, or an error message (not yet
    printed). Needed = the sink type's `requires`, plus "areas" when a tags filter is set; used =
    its `uses`. Available are the ENRICHMENT_PARTS when [enrich] (`enrich`) is configured, else
    nothing. A needed part that is not available is a config error (without [enrich]: the
    non-LLM mode). A tags filter must name areas of the area list, so it needs the list readable
    and valid. A needed or used, available part makes the sink wait for a current enrichment (a
    sink that only uses it waits too, so a chat is not sent without and right after with it).
    Without [enrich], a sink that only uses areas pushes at once. `area_list`/`area_error` come
    from _area_list."""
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
    if tags:
        if area_error is not None:
            return [], f"sink {name!r}: {area_error}"
        unknown = set(tags) - set(area_list.names)
        if unknown:
            return [], (f"sink {name!r}: tags filter names unknown area(s): "
                        f"{', '.join(sorted(unknown))}; areas: {', '.join(area_list.names)}")
    if (needed | used) & available:
        return [EnrichmentCurrent(log, enrich_store)], None
    return [], None


def _build_llm_client(cfg: EnrichConfig) -> ChatClient:
    """The LLM client of `[enrich] provider` (which _enrich_setup has checked). Tests patch
    this."""
    return LLM_PROVIDERS[cfg.provider](cfg)


def _enrich_setup(args, cmd: str) -> tuple[Enricher | None, str | None, list[str]]:
    """The Enricher for `[enrich]` and its warnings, or the error message (none of them printed
    yet; `cmd` starts each): no [enrich] (the non-LLM mode), an unknown provider, an area list or
    a prompt file (configured or shipped) that cannot be read or is invalid, or a home wiki whose
    vocabulary cannot be read. The vocabulary comes from the working copy of every wiki [[sink]]
    (in the order of spine.toml), each as its last run left it, merged; without a wiki there is
    none. A side wiki whose vocabulary cannot be read is left out with a warning naming its sink
    (§5.5.5): a colleague's typo in a shared wiki must not stop every instance, and the sync
    pulls the fix. Sends nothing, so it runs before anything is read in or sent to the LLM."""
    cfg = getattr(args, "_config", None)
    enrich = cfg.enrich if cfg is not None else None
    if enrich is None:
        return None, f"{cmd}: no [enrich] in spine.toml (non-LLM mode)", []
    if enrich.provider not in LLM_PROVIDERS:
        return None, (f"{cmd}: unknown LLM provider {enrich.provider!r}; "
                      f"valid: {', '.join(sorted(LLM_PROVIDERS))}"), []
    area_list, area_error = _area_list(enrich)
    if area_error is not None:
        return None, f"{cmd}: {area_error}", []
    prompts = []
    for path, required in ((enrich.prompt or str(DEFAULT_PROMPT), PROMPT_REQUIRED),
                           (enrich.merge_prompt or str(DEFAULT_MERGE_PROMPT),
                            MERGE_PROMPT_REQUIRED)):
        try:
            prompts.append(load_prompt(path, required=required))
        except (OSError, UnicodeDecodeError) as exc:
            return None, (f"{cmd}: the [enrich] prompt {path!r} cannot be read "
                          f"({_reason(exc)})"), []
        except TemplateFileError as exc:
            return None, f"{cmd}: the [enrich] prompt is invalid: {exc}", []
    prompt, merge_prompt = prompts
    home = home_wiki(cfg)
    vocabularies, warnings = [], []
    for wiki in (s for s in cfg.sinks.values() if s.provider == "wiki"):
        vocabulary, reason = _wiki_vocabulary(wiki)
        if reason is None:
            vocabularies.append(vocabulary)
        elif wiki is home:
            return None, f"{cmd}: sink {wiki.name!r}: {reason}", []
        else:
            warnings.append(f"{cmd}: sink {wiki.name!r}: {reason}; enriching without its topics")
    return Enricher(_build_llm_client(enrich), area_list, language=enrich.language,
                    max_input_tokens=enrich.max_input_tokens,
                    chars_per_token=enrich.chars_per_token, prompt=prompt,
                    merge_prompt=merge_prompt,
                    vocabulary=merge_vocabularies(vocabularies)), None, warnings


def _wiki_vocabulary(wiki: SinkConfig) -> tuple[Vocabulary | None, str | None]:
    """The vocabulary of a wiki sink's working copy, or why it cannot be read: a repo that is
    missing or not the top of a work tree, a topics.toml or mapping.toml that is invalid or
    cannot be read."""
    try:
        return load_vocabulary(wiki.repo, Rules(**wiki.wiki_rules)), None
    except WikiRepoError as exc:
        return None, str(exc)
    except TopicsFileError as exc:
        return None, f"the wiki's topics are invalid: {exc}"


def _intake_enricher(args) -> tuple[Enricher | None, int, int | None]:
    """--enrich on ingest/import/run, checked before anything is read in: (enricher, warned,
    None), `warned` being _warn's rc once the warnings are printed and recorded (2 when a side
    wiki's vocabulary is left out: the command goes on and ends with rc 2); (None, 0, None)
    without the flag; (None, 0, 2) once the error is printed and recorded."""
    if not args.enrich:
        return None, 0, None
    enricher, error, warnings = _enrich_setup(args, args.cmd)
    if error is not None:
        return None, 0, _error(args, error)
    return enricher, _warn(args, warnings), None


def _enrich_progress(i: int, n: int, document_id: str, status: str, detail: str) -> None:
    if status == "enriched":
        print(f"[{i}/{n}] {document_id} -> enriched {detail}")
    elif status == "failed":
        print(f"[{i}/{n}] {document_id} -> FAILED: {detail}")
    # "skipped": current already, no LLM call -> nothing to report


def _run_enrichment(args, enricher: Enricher, *, force: bool = False,
                    document_ids: tuple[str, ...] = (), since: str | None = None,
                    limit: int | None = None) -> int:
    """Enrich the chats whose enrichment is missing or stale (`force`: every candidate; the
    candidates as EnrichRunner selects them). Prints a line per chat sent to the LLM, the totals
    and the failed chats, and records the counts as the run's "enrich". rc 2 if a chat failed."""
    db = _resolve_db(args)
    with closing(EventLog(db)) as log, closing(EnrichStore(db)) as store:
        runner = EnrichRunner(log, store, enricher, force=force, document_ids=document_ids,
                              since=since, limit=limit, progress=_enrich_progress)
        summary = runner.run(now=datetime.now(timezone.utc).isoformat())
    print(f"total={summary.n_total} enriched={summary.n_enriched} skipped={summary.n_skipped} "
          f"failed={summary.n_failed} left={summary.n_left} split={summary.n_split} "
          f"repaired={summary.n_repaired} input_tokens={summary.input_tokens} "
          f"output_tokens={summary.output_tokens} seconds={summary.seconds:.0f}")
    for document_id, reason in summary.failed:
        print(f"  FAILED {document_id}: {reason}")
    details = {k: getattr(summary, k) for k in _ENRICH_COUNTS}
    details["failed"] = [[document_id, reason] for document_id, reason in summary.failed]
    args._run_details["enrich"] = details
    return 2 if summary.n_failed else 0


def _cmd_enrich(args) -> int:
    """Everything is checked before the first LLM call: a problem prints its message(s), rc 2,
    and nothing is enriched; a side wiki whose vocabulary cannot be read only warns, and the
    command ends with rc 2. --all re-enriches every candidate (within the ids and --since)."""
    enricher, error, warnings = _enrich_setup(args, "enrich")
    if error is not None:
        return _error(args, error)
    warned = _warn(args, warnings)
    since = None
    if args.since is not None:
        try:
            # Normalized, since the runner compares it as text with the ISO timestamps.
            since = date.fromisoformat(args.since).isoformat()
        except ValueError:
            return _error(args, f"enrich: invalid --since {args.since!r} (use YYYY-MM-DD)")
    if args.limit is not None and args.limit <= 0:
        return _error(args, "enrich: --limit must be a positive integer")
    ids = tuple(dict.fromkeys(args.document_ids))   # once each, or --all would send it twice
    with closing(EventLog(_resolve_db(args))) as log:
        errors = [e for e in (_chat_error("enrich", d, log) for d in ids) if e is not None]
    if errors:
        return _error(args, "\n".join(errors))
    return max(warned, _run_enrichment(args, enricher, force=args.all, document_ids=ids,
                                       since=since, limit=args.limit))


def _cmd_stats(args) -> int:
    db = _resolve_db(args)
    log = EventLog(db)
    st = log.stats()
    log.close()
    runlog = RunLog(db)
    last = runlog.last()
    runlog.close()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    if last:
        run = last[0]
        # A delete preview ends with rc 2 by design; mark it so it does not read as a failure.
        preview = " (preview)" if run.details.get("delete", {}).get("preview") else ""
        print(f"last_run: {run.command} {run.started_at} rc={run.rc}{preview}")
    else:
        print("last_run: none")
    return 0


def _run_recorded(args) -> int:
    """Run the command with one run record around it. A run that ends with rc 2 is recorded
    like any other; one that raises is recorded with rc 1 (what the process exits with) and the
    exception as its `error`."""
    runlog = RunLog(_resolve_db(args))
    run_id = runlog.start(args.cmd, datetime.now(timezone.utc).isoformat())
    rc = 1
    try:
        rc = args.func(args)
        return rc
    except BaseException as exc:
        args._run_details["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        runlog.finish(run_id, datetime.now(timezone.utc).isoformat(), rc, args._run_details)
        runlog.close()


def main(argv=None) -> int:
    # allow_abbrev=False on every parser: an unknown flag is an error, never read as an
    # abbreviation (a removed or mistyped flag that is a prefix of `--tags` would otherwise
    # silently become a routing filter).
    p = argparse.ArgumentParser(prog="spine", allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)

    def command(name, **kwargs):
        return sub.add_parser(name, allow_abbrev=False, **kwargs)

    def add_common(sp):
        sp.add_argument("--db", default=None)
        sp.add_argument("--config", default=None,
                        help="path to spine.toml (default: ./spine.toml if present)")

    def add_enrich_optin(sp, when):
        sp.add_argument("--enrich", action="store_true",
                        help=f"{when}, enrich the chats whose enrichment is missing or stale "
                             f"(needs [enrich] in spine.toml)")

    def add_routing_opts(sp):
        sp.add_argument("--tags", action="append", default=None, metavar="AREA",
                        help="push only conversations in this area of the [enrich] area list "
                             "(repeatable; waits until their enrichment is current; needs "
                             "[enrich])")
        sp.add_argument("--include-untagged", action="store_true",
                        help="with --tags: also push conversations that ended up without areas")

    pi = command("ingest", help="normalize + append source files")
    pi.add_argument("path", nargs="?", default=None)
    pi.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    pi.add_argument("--strict", action="store_true")
    pi.add_argument("--error-log", default=None)
    pi.add_argument("--ingested-at", default=None, metavar="WHEN",
                    help="override ingested_at for this whole run (YYYY-MM-DD or ISO-8601); "
                         "sources with no original timestamp (e.g. perplexity) also use it as "
                         "ts. Run the fixed-date source on its own so other sources keep now()")
    add_enrich_optin(pi, "then")
    add_common(pi)
    pi.set_defaults(func=_cmd_ingest)

    pe = command("export", help="dump SSOT as JSONL")
    pe.add_argument("out")
    add_common(pe)
    pe.set_defaults(func=_cmd_export)

    pm = command("import", help="load events from a JSONL dump (round-trip restore)")
    pm.add_argument("path")
    add_enrich_optin(pm, "then")
    add_common(pm)
    pm.set_defaults(func=_cmd_import)

    ps = command("stats", help="show SSOT stats")
    add_common(ps)
    ps.set_defaults(func=_cmd_stats)

    # --provider of sync and run: a wiki needs its repo from a [[sink]].
    providers = sorted(set(SINK_BUILDERS) - {"wiki"})

    py = command("sync", help="project the SSOT into a memory sink")
    py.add_argument("--sink", default=None, metavar="NAME",
                    help="target just this [[sink]] (default: fan out to every defined sink)")
    py.add_argument("--provider", default=None, choices=providers)
    py.add_argument("--bank", default=None)
    py.add_argument("--base-url", default=None)
    py.add_argument("--api-key", default=None)
    py.add_argument("--timeout", type=float, default=None, help="per-upsert HTTP timeout (s)")
    py.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    add_routing_opts(py)
    add_common(py)
    py.set_defaults(func=_cmd_sync)

    pr = command("run", help="ingest every [[knowledge]] entry, then sync")
    pr.add_argument("--sink", default=None, metavar="NAME",
                    help="target just this [[sink]] (default: fan out to every defined sink)")
    pr.add_argument("--provider", default=None, choices=providers)
    pr.add_argument("--bank", default=None)
    pr.add_argument("--base-url", default=None)
    pr.add_argument("--api-key", default=None)
    pr.add_argument("--timeout", type=float, default=None, help="per-upsert HTTP timeout (s)")
    pr.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    pr.add_argument("--strict", action="store_true")
    pr.add_argument("--error-log", default=None)
    add_enrich_optin(pr, "between ingest and sync")
    add_routing_opts(pr)
    add_common(pr)
    pr.set_defaults(func=_cmd_run)

    pn = command("enrich", help="LLM-enrich the chats whose enrichment is missing or stale, "
                                "newest first (needs [enrich] in spine.toml)")
    pn.add_argument("document_ids", nargs="*", metavar="DOCUMENT_ID",
                    help="only these chats (default: every chat)")
    pn.add_argument("--all", action="store_true",
                    help="re-enrich every candidate, current or not")
    pn.add_argument("--since", default=None, metavar="YYYY-MM-DD",
                    help="only chats whose last turn is on or after this day")
    pn.add_argument("--limit", type=int, default=None, metavar="N",
                    help="send at most N chats to the LLM; the rest waits for the next run")
    add_common(pn)
    pn.set_defaults(func=_cmd_enrich)

    pd = command("delete", help="delete one whole chat from the SSOT and every sink")
    pd.add_argument("document_id", help="the chat's document_id (find it with `spine docs`)")
    pd.add_argument("--yes", action="store_true",
                    help="really delete (without it: only a preview, rc 2)")
    pd.add_argument("--sink", default=None, metavar="NAME",
                    help="delete from just this [[sink]] (default: every defined sink)")
    add_common(pd)
    pd.set_defaults(func=_cmd_delete)

    def add_manual_sink(sp, func):
        sp.add_argument("--sink", required=True, metavar="NAME",
                        help='the [[sink]] with approval = "manual"')
        add_common(sp)
        sp.set_defaults(func=func)

    pa = command("approvals", help='list the chats a sink with approval = "manual" '
                                   'waits to have decided')
    pa.add_argument("--match", default=None, metavar="TEXT",
                    help="only chats whose title or document_id contains TEXT (any case)")
    pa.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    pa.add_argument("--all", action="store_true",
                    help="also list the decided chats (approved, rejected)")
    pa.add_argument("--show", default=None, metavar="DOCUMENT_ID",
                    help="print exactly what the sink would get for this chat")
    add_manual_sink(pa, _cmd_approvals)

    pv = command("approve", help="let chats reach a manual sink (as they are now) with "
                                 "the next sync")
    pv.add_argument("document_ids", nargs="+", metavar="DOCUMENT_ID")
    add_manual_sink(pv, _cmd_approve)

    pj = command("reject", help="keep chats out of a manual sink and remove them from it")
    pj.add_argument("document_ids", nargs="+", metavar="DOCUMENT_ID")
    add_manual_sink(pj, _cmd_reject)

    pw = command("wiki", help="rebuild the wiki's topic pages, or relabel its chat files "
                              "(needs a wiki [[sink]] and [enrich])")
    wiki_sub = pw.add_subparsers(dest="wiki_cmd", required=True, metavar="{regen,relabel}")

    def wiki_command(name, **kwargs):
        sp = wiki_sub.add_parser(name, allow_abbrev=False, **kwargs)
        sp.add_argument("--sink", default=None, metavar="NAME",
                        help="the wiki [[sink]] (default: the home wiki)")
        add_common(sp)
        sp.set_defaults(func=_cmd_wiki)
        return sp

    pg = wiki_command("regen", help="rebuild topic pages from all their chats through the LLM "
                                    "(edited summaries flow in)")
    pg.add_argument("topics", nargs="*", metavar="TOPIC",
                    help="the topics whose pages to rebuild (as in the index, e.g. ai/hermes)")
    pg.add_argument("--all", action="store_true",
                    help="rebuild every generated page: LLM calls for every chat of every page")
    wiki_command("relabel", help="give every chat file the topic labels of its current "
                                 "enrichment (splits kept), then run the wiki")

    pc = command("docs", help="list chats: document_id, source, last ts, events, title")
    pc.add_argument("--match", default=None, metavar="TEXT",
                    help="only chats whose title or document_id contains TEXT (any case)")
    pc.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    add_common(pc)
    pc.set_defaults(func=_cmd_docs)

    args = p.parse_args(argv)
    try:
        args._config = _resolve_config(args)
    except ConfigError as exc:
        print(f"config error: {exc}")
        return 2
    args._run_details = {}
    if args.cmd in _RECORDED_COMMANDS:
        return _run_recorded(args)
    return args.func(args)
