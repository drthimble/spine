"""`spine check`: the configuration and what it reaches, checked without changing anything. The
database is opened read-only (a missing one is not created), the sources are only listed (a
single file opened for reading), the [enrich] files read, the sinks built as `spine delete`
builds them (no enrichment store: nothing opens the database for writing) and asked once
through their optional `probe()` (spine/probe.py: one bounded GET); a wiki with a forge has its
origin read from git's configuration and its branch's rights read from the forge's API (no
fetch, no commit, no push). No detail holds a key or a token: every message it passes on names
a secret's source, never its value."""
from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from spine import wiring
from spine.config import Config, EnrichConfig, KnowledgeEntry
from spine.ingest import _iter_files
from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.probe import Notice, ProbeError
from spine.template import TemplateFileError
from spine.wiki.forge import ForgeError
from spine.wiki.remote import check_origin, has_origin
from spine.wiki.repo import WikiRepoError

# The parts a check may be narrowed to, besides one sink each (`sink:<name>`).
PARTS = frozenset({"db", "sources", "enrich"})

# What a sink check turns into a fail line: a failure of the sink's repo, forge, files or service.
# Any other exception is a bug and goes on.
_SINK_FAILURES = (OSError, WikiRepoError, ForgeError, ProbeError, TemplateFileError)


@dataclass(frozen=True)
class CheckResult:
    """One line of `spine check`: `status` is "ok", "warn" (fine, but worth a note), "fail" (the
    command that needs it would fail) or "skip" (nothing to check); `subject` names what was
    checked ("db", "source <format> <path>", "[enrich]", "sink '<name>'"), `detail` the finding
    or the reason."""
    status: str
    subject: str
    detail: str


def run_checks(cfg: Config, *, db: str,
               parts: frozenset[str] | None = None) -> list[CheckResult]:
    """Every result of iter_checks, as a list."""
    return list(iter_checks(cfg, db=db, parts=parts))


def iter_checks(cfg: Config, *, db: str,
                parts: frozenset[str] | None = None) -> Iterator[CheckResult]:
    """Check `cfg` and what it reaches, in this order: the database file `db`, every
    [[knowledge]] entry, [enrich], every [[sink]] (in spine.toml's order); each result is
    yielded as its check ends, before the next one runs (a probe may take PROBE_TIMEOUT).
    `parts` narrows it to some of PARTS and to the sinks named `sink:<name>` (a name spine.toml
    does not define is a fail line); None checks everything. A part outside these is a
    ValueError, raised by the call itself, before any check."""
    if parts is not None:
        unknown = {part for part in parts if part not in PARTS and not part.startswith("sink:")}
        if unknown:
            raise ValueError(f"unknown check part(s): {', '.join(sorted(unknown))}")
    return _checks(cfg, db, parts)


def _checks(cfg: Config, db: str, parts: frozenset[str] | None) -> Iterator[CheckResult]:
    """iter_checks' results, `parts` already checked."""
    def wanted(part: str) -> bool:
        return parts is None or part in parts

    if wanted("db"):
        yield _check_db(db)
    if wanted("sources"):
        if not cfg.knowledge:
            yield CheckResult("skip", "sources", "no [[knowledge]] in spine.toml")
        for entry in cfg.knowledge:
            yield _check_source(entry)
    if wanted("enrich"):
        yield _check_enrich(cfg.enrich)
    if parts is None:
        if not cfg.sinks:
            yield CheckResult("skip", "sinks", "no [[sink]] in spine.toml")
        names = list(cfg.sinks)
    else:
        named = {part.removeprefix("sink:") for part in parts if part.startswith("sink:")}
        names = [name for name in cfg.sinks if name in named] + sorted(named - set(cfg.sinks))
    for name in names:
        yield _check_sink(cfg, name)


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


def _check_source(entry: KnowledgeEntry) -> CheckResult:
    """A [[knowledge]] entry, its path relative to the current folder as `ingest` reads it: a
    file (opened once, so one ingest cannot read fails), or a folder with the files its format's
    `files_glob` finds (as ingest finds them)."""
    subject = f"source {entry.format} {entry.path}"
    path = Path(entry.path)
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return CheckResult("fail", subject, "missing")
    except OSError as exc:
        return CheckResult("fail", subject, f"cannot be read ({wiring.reason(exc)})")
    if not stat.S_ISDIR(mode):
        try:
            if stat.S_ISREG(mode):              # ingest opens it (a FIFO's open would block)
                open(path, "rb").close()
        except OSError as exc:
            return CheckResult("fail", subject, f"cannot be read ({wiring.reason(exc)})")
        return CheckResult("ok", subject, "1 file")
    files, unreadable = _iter_files(path, NORMALIZERS[entry.format])
    if not unreadable:
        return CheckResult("ok", subject, _count(len(files), "file"))
    place, exc = unreadable[0]
    if place == path:
        return CheckResult("fail", subject, f"cannot be read ({wiring.reason(exc)})")
    return CheckResult("fail", subject, (f"{_count(len(files), 'file')}; {len(unreadable)} "
                                         f"cannot be read, e.g. {place} ({wiring.reason(exc)})"))


def _check_enrich(enrich: EnrichConfig | None) -> CheckResult:
    """[enrich], step by step, the first failure ending it: the area list, the prompts, the LLM
    client (its provider and key source), then the client's probe."""
    subject = "[enrich]"
    if enrich is None:
        return CheckResult("skip", subject, "no [enrich] (non-LLM mode)")
    _, error = wiring.area_list(enrich)
    if error is None:
        _, error = wiring.enrich_prompts(enrich)
    if error is None:
        client, error = wiring.llm_client(enrich)
    if error is not None:
        return CheckResult("fail", subject, error)
    return _probe(subject, client, CheckResult(
        "ok", subject, f"area list and prompts readable; no reachability check for provider "
                       f"{enrich.provider!r}"))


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
    """One [[sink]]: built as sink_for builds it without an enrichment store (its key or token
    read, a wiki's repo and forge checked), the home wiki's repo of a sink that copies from it
    (check_home), then a wiki's forge (_check_wiki) or the sink's probe."""
    subject = f"sink {name!r}"
    sink = cfg.sinks.get(name)
    if sink is None:
        return CheckResult("fail", subject, (f"no such [[sink]] in spine.toml; defined: "
                                             f"{', '.join(cfg.sinks) or 'none'}"))
    try:
        resolved, built, error = wiring.sink_for(cfg, sink, None)
        if error is None:
            error = wiring.check_home(resolved)
        if error is not None:
            # The messages name the sink first; the subject does that already.
            return CheckResult("fail", subject, error.removeprefix(f"{subject}: "))
        provider = resolved.config.provider
        if provider == "wiki":
            return _check_wiki(subject, built)
        return _probe(subject, built, CheckResult("skip", subject,
                                                  f"no reachability check for {provider}"))
    except _SINK_FAILURES as exc:
        return CheckResult("fail", subject, str(exc))


def _check_wiki(subject: str, wiki) -> CheckResult:
    """A built wiki: without a forge its repo is all (sink_for checked it); with one, origin must
    be the forge's repository (read from git's configuration, no fetch). Then, in mode pr_only,
    changes go as pull requests (the branch's rights do not matter); else the forge tells the
    token's rights on the branch: can push, or protected (a pull request then), or neither,
    which fails with a token and is fine without one (git pushes with the user's own
    credentials, which the forge's API does not see). Raises WikiRepoError or ForgeError."""
    publisher = wiki.publisher
    if publisher is None:
        return CheckResult("ok", subject, "local repo")
    repo, forge, branch = publisher.repo, publisher.forge, publisher.branch
    if not has_origin(repo):
        return CheckResult("fail", subject,
                           f"wiki repo {repo} has no remote 'origin' (forge needs one)")
    check_origin(repo, forge.full_name)
    if publisher.mode == "pr_only":
        return CheckResult("ok", subject, "changes go as pull requests (mode pr_only)")
    protected, can_push = forge.branch_rights(branch)
    if can_push:
        return CheckResult("ok", subject, f"can push to {branch}")
    if protected:
        return CheckResult("ok", subject, f"{branch} is protected: changes go as pull requests")
    if publisher.has_token:
        return CheckResult("fail", subject, f"the token cannot push to {branch}")
    return CheckResult("ok", subject,
                       "no token: pushes go with your own git credentials (not checked)")
