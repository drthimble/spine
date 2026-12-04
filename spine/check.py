"""`spine check`: the configuration and what it reaches, checked without changing anything. The
database is opened read-only (a missing one is not created), the sources are only listed (a
single file opened for reading), the [enrich] files read and its model asked a few test
questions (spine.enrich.thinking.probe_thinking), the sinks built as `spine delete` builds
them (no enrichment store: nothing opens the database for writing) and asked once through their
optional `probe()` (spine/probe.py: one bounded GET); a wiki with a forge has its
origin read from git's configuration and its branch's rights read from the forge's API (no
fetch, no commit, no push), and before spine wiki init has cloned its repo, the forge asked
about the repository, the token's right to push and the branch; a facts sink's clone of the
facts wiki is checked the same way, and its token must be allowed to push to the branch
directly. A wiki's working copy has its settings read (_meta/wiki.toml). No detail holds a key or
a token: every message it passes on names a secret's source, never its value."""
from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from spine import wiring
from spine.config import Config, SinkConfig, SourceEntry
from spine.enrich.tags import stale_tags, stale_tags_warning, tag_list
from spine.enrich.thinking import (ThinkingFinding, ThinkingWay, load_ways, probe_thinking,
                                   toml_inline)
from spine.errtext import os_reason
from spine.ingest import iter_files
from spine.log import EventLog
from spine.messages import Message, coded, coded_text
from spine.normalizer import NORMALIZERS
from spine.probe import Notice, ProbeError
from spine.template import TemplateFileError
from spine.wiki.forge import Forge, ForgeError, RepositoryNotFound, token_hint
from spine.wiki.git import WikiRepoError
from spine.wiki.init import missing_branch_message
from spine.wiki.remote import auth_refused, check_origin, require_origin
from spine.wiki.repo import check_repo
from spine.wiki.settings import builds_pages

# What a sink check turns into a fail line: a failure of the sink's repo, forge, files or service.
# Any other exception is a bug and goes on.
_SINK_FAILURES = (OSError, WikiRepoError, ForgeError, ProbeError, TemplateFileError)


@dataclass(frozen=True)
class CheckResult:
    """One line of `spine check`: `status` is "ok", "warn" (fine, but worth a note), "fail" (the
    command that needs it would fail) or "skip" (nothing to check); `subject` names what was
    checked ("db", "source <format> <path>", "tags", "[enrich]", "sink '<name>'"), `detail` the
    finding or the reason, a CodedText when it holds a coded message (spine.messages: the line
    gets its JSON line). `data` is what a program needs of the finding, for a line that has
    some: the [enrich] line of a model that thinks first, the setting that helps
    (_thinking_result). It never holds a key."""
    status: str
    subject: str
    detail: str
    data: dict | None = None


def iter_checks(cfg: Config, *, db: str,
                parts: frozenset[str] | None = None) -> Iterator[CheckResult]:
    """Check `cfg` and what it reaches, in this order: the database file `db`, every
    [[sources]] entry, the tag list and [enrich] (the part "enrich"; no tag list without
    [enrich]), every sink (in spine.toml's order; a wiki or a facts sink may have a second line
    for its settings, _check_settings); each result is yielded as its check
    ends, before the next one runs (a probe may take PROBE_TIMEOUT).
    `parts` narrows it to some of "db", "sources", "enrich" and to the sinks named
    `sink:<name>` (a name spine.toml does not define is a fail line); None checks everything."""
    def wanted(part: str) -> bool:
        return parts is None or part in parts

    if wanted("db"):
        yield _check_db(db)
    if wanted("sources"):
        if not cfg.sources:
            yield CheckResult("skip", "sources", "no [[sources]] in spine.toml")
        for entry in cfg.sources:
            yield _check_source(entry)
    if wanted("enrich"):
        if cfg.enrich is not None:
            yield _check_tags(cfg)
        yield _check_enrich(cfg)
    if parts is None:
        if not cfg.sinks:
            yield CheckResult("skip", "sinks", "no sink in spine.toml")
        names = list(cfg.sinks)
    else:
        named = {part.removeprefix("sink:") for part in parts if part.startswith("sink:")}
        names = [name for name in cfg.sinks if name in named] + sorted(named - set(cfg.sinks))
    for name in names:
        yield _check_sink(cfg, name)
        sink = cfg.sinks.get(name)
        if sink is not None and sink.provider in ("wiki", "facts"):
            settings = _check_settings(cfg, sink)
            if settings is not None:
                yield settings


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _check_db(db: str) -> CheckResult:
    """The SSOT file: opened read-only and its chats counted; a missing file is fine (the first
    run creates it) and is not created."""
    if not os.path.lexists(db):
        return CheckResult("ok", "db", "not created yet; the first run creates it")
    try:
        with closing(EventLog(db, readonly=True)) as log:
            n = len(log.document_ids())
    except sqlite3.Error as exc:
        return CheckResult("fail", "db", "is a folder" if os.path.isdir(db) else str(exc))
    return CheckResult("ok", "db", _count(n, "chat"))


def _check_source(entry: SourceEntry) -> CheckResult:
    """A [[sources]] entry, named by its name and its path as written, at its resolved path as
    `ingest` reads it: a file (opened once, so one ingest cannot read fails), or a folder with
    the files its format's `files_glob` finds (as ingest finds them)."""
    subject = f"source {entry.name} {entry.path}"
    path = Path(entry.resolved)
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return CheckResult("fail", subject, "missing")
    except OSError as exc:
        return CheckResult("fail", subject, f"cannot be read ({os_reason(exc)})")
    if not stat.S_ISDIR(mode):
        try:
            if stat.S_ISREG(mode):              # ingest opens it (a FIFO's open would block)
                open(path, "rb").close()
        except OSError as exc:
            return CheckResult("fail", subject, f"cannot be read ({os_reason(exc)})")
        return CheckResult("ok", subject, "1 file")
    files, unreadable = iter_files(path, NORMALIZERS[entry.format])
    if not unreadable:
        return CheckResult("ok", subject, _count(len(files), "file"))
    place, exc = unreadable[0]
    if place == path:
        return CheckResult("fail", subject, f"cannot be read ({os_reason(exc)})")
    return CheckResult("fail", subject, (f"{_count(len(files), 'file')}; {len(unreadable)} "
                                         f"cannot be read, e.g. {place} ({os_reason(exc)})"))


def _check_tags(cfg: Config) -> CheckResult:
    """The effective tag list of `cfg` (tag_list; [enrich] configured): `<n> tags
    (own <n>, wiki '<name>' <n>, …)`, the count of the effective list and of each list that
    contributes. A wiki left out of it and a tags filter naming tags in no list
    (stale_tags; the sink still runs) follow as a warn, each after "; "; an own list (or
    the home wiki's) that cannot be read or is invalid is a fail."""
    effective = tag_list(cfg)
    if effective.error is not None:
        return CheckResult("fail", "tags", coded_text(effective.error))
    own, *wikis = effective.sources
    counts = ", ".join([f"own {len(own.tags.names)}",
                        *(f"wiki {wiki.label!r} {len(wiki.tags.names)}" for wiki in wikis)])
    warnings: list[str] = [coded_text(warning) for warning in effective.warnings]
    for sink in cfg.sinks.values():
        stale = stale_tags(sink.tags, effective.tags)
        if stale:
            warnings.append(stale_tags_warning(sink.name, stale))
    detail = coded("; ".join([f"{_count(len(effective.tags.names), 'tag')} ({counts})",
                              *warnings]), *warnings)
    return CheckResult("warn" if warnings else "ok", "tags", detail)


def _check_enrich(cfg: Config) -> CheckResult:
    """[enrich] of `cfg`, step by step, the first failure ending it: the tag list (the
    effective one, tag_list), the prompts, the list of ways to turn thinking off, the
    LLM client (its key source), then the client's probe and, after a finding that
    is no Notice, the test question (probe_thinking), whose finding follows the probe's on the
    line (_thinking_result)."""
    subject = "[enrich]"
    enrich = cfg.enrich
    if enrich is None:
        return CheckResult("skip", subject, "no [enrich] (non-LLM mode)")
    tag_error = tag_list(cfg).error
    error = None if tag_error is None else coded_text(tag_error)
    if error is None:
        try:
            wiring.enrich_prompts(enrich)
        except wiring.SinkSetupError as exc:
            error = exc.text
    if error is None:
        try:
            ways = load_ways(None if enrich.thinking_off is None else Path(enrich.thinking_off))
        except ValueError as exc:
            error = str(exc)
    if error is None:
        try:
            keyed = wiring.keyed_enrich(enrich)
        except wiring.SinkSetupError as exc:
            error = exc.text
    if error is not None:
        return CheckResult("fail", subject, error)
    client = wiring.build_llm_client(keyed)
    try:
        found = client.probe()
        if isinstance(found, Notice):         # e.g. the model not listed: its calls would fail
            return CheckResult("warn", subject, str(found))
        # A client per test question: wiring.build_llm_client, as tests patch it.
        finding = probe_thinking(keyed, ways, wiring.build_llm_client)
    except ProbeError as exc:
        return CheckResult("fail", subject, str(exc))
    return _thinking_result(subject, f"{found}; ", finding, keyed.model, ways)


def _thinking_result(subject: str, found: str, finding: ThinkingFinding, model: str,
                     ways: list[ThinkingWay]) -> CheckResult:
    """The [enrich] line after the test question: `found` (the probe's finding and "; ") and what
    the question found. A model that thinks first is a warn, with the setting that helps as the
    line's data, holding `model` (the app writes it only while that model is configured): the
    way's name and its piece of extra_body, or the max_output_tokens to set. None of the texts
    is the coded message of a cut-off answer (spine.enrich.llm.AnswerCutOff), which the app
    tells a run's cut-off answers by; the line of a model that answers directly and that of one
    no way and no limit helps are coded themselves (check.thinking.*)."""
    if finding.kind == "direct":
        direct = Message("check.thinking.direct", {})
        return CheckResult("ok", subject, coded(found + direct.text, direct))
    if finding.kind == "off":
        piece = next(way.extra_body for way in ways if way.name == finding.way)
        return CheckResult(
            "warn", subject, (f"{found}thinks first; turn it off with [enrich] extra_body = "
                              f"{toml_inline(finding.extra_body)}"),
            data={"model": model, "way": finding.way, "extra_body": piece})
    if finding.kind == "raise":
        return CheckResult(
            "warn", subject, (f"{found}thinks first, no known way turns it off; set [enrich] "
                              f"max_output_tokens = {finding.max_output_tokens}"),
            data={"model": model, "max_output_tokens": finding.max_output_tokens})
    forced = Message("check.thinking.forced", {})
    return CheckResult("warn", subject, coded(found + forced.text, forced))


def _probe(subject: str, adapter, without: CheckResult) -> CheckResult:
    """The adapter's optional probe (spine/probe.py): a Notice is a warn, any other finding ok,
    a ProbeError a fail; `without` when it has none."""
    probe = getattr(adapter, "probe", None)
    if probe is None:
        return without
    try:
        finding = probe()
    except ProbeError as exc:
        return CheckResult("fail", subject, str(exc))
    return CheckResult("warn" if isinstance(finding, Notice) else "ok", subject, str(finding))


def _check_sink(cfg: Config, name: str) -> CheckResult:
    """One sink: built as sink_for builds it without an enrichment store (its key or token
    read, a wiki's repo and forge checked), the home wiki's repo of a sink that copies from it
    (check_home), then a wiki's forge (_check_wiki) or the sink's probe. A wiki with a forge
    whose repo does not exist yet has only its forge asked (_check_forge_ahead), as has a facts
    sink without its clone; with it, a facts sink is checked by _check_facts."""
    subject = f"sink {name!r}"
    sink = cfg.sinks.get(name)
    if sink is None:
        return CheckResult("fail", subject, (f"no such sink in spine.toml; defined: "
                                             f"{', '.join(cfg.sinks) or 'none'}"))
    try:
        if (sink.provider in ("wiki", "facts") and sink.forge is not None
                and not os.path.lexists(sink.repo)):
            # sink_for refuses the missing repo (spine wiki init clones it; check_repo), but
            # the forge can be asked already. A dangling link is not missing, as there.
            return _check_forge_ahead(subject, sink)
        if sink.provider == "facts":
            return _check_facts(subject, sink)
        try:
            resolved, built = wiring.sink_for(cfg, sink)
            wiring.check_home(resolved)
        except wiring.SinkSetupError as exc:
            # The messages name the sink first; the subject does that already. A coded message
            # in them stays held (coded: removeprefix gives a plain str).
            return CheckResult("fail", subject,
                               coded(exc.text.removeprefix(f"{subject}: "), exc.text))
        provider = resolved.config.provider
        if provider == "wiki":
            return _check_wiki(subject, built, wiring.token_source(resolved.config))
        return _probe(subject, built, CheckResult("skip", subject,
                                                  f"no reachability check for {provider}"))
    except _SINK_FAILURES as exc:
        return CheckResult("fail", subject, coded(str(exc), exc))


def _check_settings(cfg: Config, sink: SinkConfig) -> CheckResult | None:
    """The settings of the wiki `sink` (a wiki or a facts sink: its facts wiki) in its working
    copy (wiring.wiki_settings): a fail when its _meta/wiki.toml is missing
    (`wiki.settings_missing`: the sink does not run), cannot be read or is invalid; an ok line
    `pages built by <maintainer>` when another instance builds its pages, `no topic pages
    (pages = false)` when nobody does, an ok line that no wiki sink of this instance builds
    them when it maintains a facts sink's wiki with pages on but has no wiki sink for that wiki
    (_builds_pages_here); None when this instance builds them (builds_pages with spine.toml's
    author), and before the wiki has a working copy (check_repo refuses it: the
    sink's own line says why)."""
    subject = f"sink {sink.name!r}"
    try:
        check_repo(sink.repo)
    except WikiRepoError:
        return None
    try:
        settings = wiring.wiki_settings(sink)
    except wiring.SinkSetupError as exc:
        return CheckResult("fail", subject, coded(exc.text.removeprefix(f"{subject}: "), exc.text))
    if builds_pages(settings, cfg.author):
        if sink.provider == "wiki" or _builds_pages_here(cfg, sink):
            return None
        return CheckResult("ok", subject, "pages = true, but no wiki sink of this instance "
                                          "builds them; add one for this wiki to build them")
    if not settings.pages:
        return CheckResult("ok", subject, "no topic pages (pages = false)")
    return CheckResult("ok", subject, f"pages built by {settings.maintainer}")


def _builds_pages_here(cfg: Config, sink: SinkConfig) -> bool:
    """Whether a wiki sink of `cfg` writes the wiki of the facts sink `sink`: one of the same
    connection (a facts sink always has one)."""
    return any(other.provider == "wiki" and other.connection == sink.connection
               for other in cfg.sinks.values())


def _check_facts(subject: str, sink: SinkConfig) -> CheckResult:
    """A facts sink whose repo is there: its token read and its forge built
    (wiring.facts_publisher; a token that cannot be read is the detail), its repo the top of a
    git work tree (check_repo), origin exactly its clone URL (read from git's configuration, no
    fetch), then the forge asked about the token's rights on the branch: Spine pushes the facts
    you confirm to it directly, never as a pull request, so a branch the token cannot push to
    fails, protected or not. A forge error is the detail as _forge_failure gives it. Raises
    WikiRepoError."""
    try:
        publisher = wiring.facts_publisher(sink)
    except wiring.SinkSetupError as exc:
        return CheckResult("fail", subject, exc.text.removeprefix(f"{subject}: "))
    repo, forge, branch = publisher.repo, publisher.forge, publisher.branch
    source = wiring.token_source(sink)
    check_repo(repo)
    require_origin(repo)
    check_origin(repo, publisher.clone_url)
    try:
        protected, can_push = forge.branch_rights(branch)
    except ForgeError as exc:
        return CheckResult("fail", subject, _forge_failure(exc, True, source))
    if can_push:
        return CheckResult("ok", subject, f"can push to {branch}")
    why = f"{branch} is protected" if protected else f"the token cannot push to {branch}"
    return CheckResult("fail", subject, (
        f"{why}: Spine writes confirmed facts directly, without a pull request; give the "
        f"token's user the right to push to {branch} ({token_hint(source)})"))


def _check_forge_ahead(subject: str, sink: SinkConfig) -> CheckResult:
    """A wiki sink with a forge whose repo is not there yet: its token read and its forge
    built as for a run (wiring.wiki_forge), then the forge asked what the clone and the first
    push need: that it shows the repository (Forge.repository), that the token may push to it
    (spine pushes its branch, or in mode pr_only spine/<name>, there), and that the repository
    is empty or has the branch (Forge.has_branch; else missing_branch_message with
    Forge.branches). Always a fail, since a run fails without the repo. A problem that would
    make spine wiki init fail as well is the detail alone: a token that cannot be read, the
    forge's error (_forge_failure), `the token cannot push to <full_name>: …` (full_name the
    project path: owner/repo, or group/…/project on GitLab), the missing branch. Else cloning is
    the next step: `wiki repo <repo> does not exist (run spine wiki init); the forge is ready:
    <full_name> <empty|has branch '<branch>'>, <the token can push[, changes go as pull
    requests (mode pr_only)]|no token: …>`. Without a token git clones and pushes with your own
    credentials, which the API does not see: the right to push is not asked, and a repository
    the forge does not show to an anonymous user is `…; the forge was not checked: …`. GETs
    only while all is well (at most two on Forgejo, three on GitHub, four on GitLab with a token), nothing
    written."""
    try:
        forge, token = wiring.wiki_forge(sink)
    except ValueError as exc:
        return CheckResult("fail", subject, str(exc))
    source = wiring.token_source(sink)
    branch = sink.branch
    missing = Message("wiki.no_working_copy", {"path": sink.repo})
    try:
        try:
            empty, can_push = forge.repository()
        except RepositoryNotFound:
            if token is not None:
                raise
            return CheckResult("fail", subject, coded(
                f"{missing.text}; the forge was not checked: it shows no repository "
                f"{forge.full_name} without a token (git uses your own credentials)", missing))
        if token is not None and not can_push:
            return CheckResult("fail", subject, _cannot_push(forge, source))
        if not empty and not forge.has_branch(branch):
            return CheckResult("fail", subject, missing_branch_message(branch, forge.branches()))
    except ForgeError as exc:
        return CheckResult("fail", subject, _forge_failure(exc, token is not None, source))
    if token is None:
        pushes = "no token: pushes go with your own git credentials (not checked)"
    elif sink.mode == "pr_only":
        pushes = "the token can push, changes go as pull requests (mode pr_only)"
    else:
        pushes = "the token can push"
    state = "empty" if empty else f"has branch {branch!r}"
    return CheckResult("fail", subject, coded(
        f"{missing.text}; the forge is ready: {forge.full_name} {state}, {pushes}", missing))


def _cannot_push(forge: Forge, source: str) -> str:
    """The detail for a token whose user may not push to the forge's repository."""
    return (f"the token cannot push to {forge.full_name}: it needs write access to this "
            f"repository ({token_hint(source)})")


def _forge_failure(exc: ForgeError, has_token: bool, source: str) -> str:
    """The forge's error as a check's detail, with the hint at the token's source (`source`,
    forge.token_hint) as a publish gives it when the forge refused the token
    (remote.auth_refused) or, with a token, shows no repository to it."""
    message = str(exc)
    if (isinstance(exc, RepositoryNotFound) and has_token) or auth_refused(message):
        return f"{message} ({token_hint(source)})"
    return message


def _check_wiki(subject: str, wiki, source: str) -> CheckResult:
    """A built wiki: without a forge its repo is all (sink_for checked it); with one, origin must
    be exactly its clone URL (read from git's configuration, no fetch). Then, in mode pr_only,
    changes go as pull requests: the branch's rights do not matter, but spine pushes
    spine/<name> into the repository, so the token (pr_only needs one) must be allowed to push
    there (Forge.repository). Else the forge tells the token's rights on the branch: can push,
    or protected (a pull request then), or neither, which fails. Without a token the forge's
    answer is an anonymous user's (a 404, or no right to push) and git pushes with the user's
    own credentials, which the forge's API does not see: protected, or not checked. A forge
    error is the detail as _forge_failure gives it, with the hint at the token's source
    (`source`). Raises WikiRepoError."""
    publisher = wiki.publisher
    if publisher is None:
        return CheckResult("ok", subject, "local repo")
    repo, forge, branch = publisher.repo, publisher.forge, publisher.branch
    require_origin(repo)
    check_origin(repo, publisher.clone_url)
    token = publisher.has_token
    try:
        if publisher.mode == "pr_only":
            if token and not forge.repository()[1]:
                return CheckResult("fail", subject, _cannot_push(forge, source))
            return CheckResult("ok", subject, "changes go as pull requests (mode pr_only)")
        protected, can_push = forge.branch_rights(branch)
    except ForgeError as exc:
        return CheckResult("fail", subject, _forge_failure(exc, token, source))
    if can_push and token:
        return CheckResult("ok", subject, f"can push to {branch}")
    if protected:
        return CheckResult("ok", subject, f"{branch} is protected: changes go as pull requests")
    if token:
        return CheckResult("fail", subject, f"the token cannot push to {branch}")
    return CheckResult("ok", subject,
                       "no token: pushes go with your own git credentials (not checked)")
