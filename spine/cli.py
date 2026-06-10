# spine/cli.py
from __future__ import annotations

import argparse
from pathlib import Path

from spine.config import Config, ConfigError, load_config
from spine.export import export_jsonl, import_jsonl
from spine.ingest import IngestSummary, ingest_path
from spine.log import EventLog
from spine.normalizer import NORMALIZERS
from spine.schema import NormalizationError
from spine.sink import CursorStore, SINK_BUILDERS, SinkRunner

DEFAULT_DB = "knowledge/spine.db"
DEFAULT_CONFIG = "spine.toml"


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


def _ingest_entries(args, log) -> int:
    """Resolve what to ingest: an explicit (path, --source) one-off, or every [[knowledge]]
    entry from config. Returns an rc (0 ok, 2 misconfig). Prints a per-entry report."""
    if args.path is not None:
        if args.source is None:
            print("ingest: --source is required when a path is given")
            return 2
        entries = [(args.path, args.source)]
    else:
        cfg = getattr(args, "_config", None)
        if cfg is None or not cfg.knowledge:
            print("ingest: no path given and no [[knowledge]] entries in config "
                  "(create spine.toml, pass --config, or give a path + --source)")
            return 2
        entries = [(e.path, e.format) for e in cfg.knowledge]

    total = IngestSummary()
    for path, source in entries:
        try:
            s = ingest_path(path, source=source, log=log, strict=args.strict)
        except NormalizationError as exc:
            print(f"strict abort [{source} {path}]: {exc}")
            return 2
        print(f"  [{source}] {path}: n_files={s.n_files} n_new={s.n_new} "
              f"n_duplicate={s.n_duplicate} n_skipped={s.n_skipped} n_rejected={s.n_rejected}")
        for fpath, reason in s.rejected:
            print(f"    REJECTED {fpath}: {reason}")
        if args.error_log and s.rejected:
            with open(args.error_log, "a", encoding="utf-8") as fh:
                for fpath, reason in s.rejected:
                    fh.write(f"{fpath}\t{reason}\n")
        total.n_files += s.n_files
        total.n_new += s.n_new
        total.n_duplicate += s.n_duplicate
        total.n_skipped += s.n_skipped
        total.n_rejected += s.n_rejected
    print(f"TOTAL n_files={total.n_files} n_new={total.n_new} "
          f"n_duplicate={total.n_duplicate} n_skipped={total.n_skipped} n_rejected={total.n_rejected}")
    return 0


def _cmd_ingest(args) -> int:
    log = EventLog(_resolve_db(args))
    rc = _ingest_entries(args, log)
    log.close()
    return rc


def _cmd_export(args) -> int:
    log = EventLog(_resolve_db(args))
    n = export_jsonl(log, args.out)
    log.close()
    print(f"exported={n} -> {args.out}")
    return 0


def _cmd_import(args) -> int:
    log = EventLog(_resolve_db(args))
    try:
        n = import_jsonl(log, args.path)
    except NormalizationError as exc:
        print(f"import failed: {exc}")
        log.close()
        return 2
    log.close()
    print(f"imported={n} -> {_resolve_db(args)}")
    return 0


def _build_sink(args):
    return SINK_BUILDERS[args.provider](args)


def _fill_sink_args(args) -> int | None:
    """Resolve provider/base_url/bank/api_key with precedence flag > config[sink]. Mutates
    args in place. Returns an error rc (2) if a required field (provider/base_url/bank) is
    unresolved, else None. api_key may stay None (= no auth)."""
    cfg = getattr(args, "_config", None)
    sink = cfg.sink if cfg is not None else None

    def pick(flag_val, attr):
        if flag_val is not None:
            return flag_val
        return getattr(sink, attr) if sink is not None else None

    args.provider = pick(args.provider, "provider")
    args.base_url = pick(args.base_url, "base_url")
    args.bank = pick(args.bank, "bank")
    args.api_key = pick(args.api_key, "api_key")
    _timeout = pick(getattr(args, "timeout", None), "timeout")
    args.timeout = _timeout if _timeout is not None else 120.0
    args.async_sources = tuple(sink.async_sources) if sink is not None else ()

    missing = [name for name, val in (("provider", args.provider),
                                      ("base-url", args.base_url),
                                      ("bank", args.bank)) if val is None]
    if missing:
        print(f"sync: missing required sink config: {', '.join(missing)} "
              f"(set [sink] in spine.toml or pass --{missing[0]})")
        return 2
    if args.provider not in SINK_BUILDERS:
        print(f"sync: unknown sink provider {args.provider!r}; "
              f"valid: {', '.join(sorted(SINK_BUILDERS))}")
        return 2
    return None


def _cmd_sync(args) -> int:
    rc = _fill_sink_args(args)
    if rc is not None:
        return rc
    db = _resolve_db(args)
    log = EventLog(db)
    cursor = CursorStore(db)
    sink = _build_sink(args)

    def _progress(i, n, document_id, items):
        print(f"[{i}/{n}] {document_id} -> {items} items")

    runner = SinkRunner(log, cursor, sink, sink_name=args.provider, progress=_progress,
                        async_sources=set(args.async_sources))
    summary = runner.replay() if args.replay else runner.sync()
    cursor.close()
    log.close()
    print(f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
          f"items={summary.n_items} failed={summary.n_failed}")
    for document_id, reason in summary.failed:
        print(f"  FAILED {document_id}: {reason}")
    return 2 if summary.n_failed else 0


def _cmd_run(args) -> int:
    args.path = None          # run always ingests every [[knowledge]] entry
    args.source = None
    db = _resolve_db(args)
    log = EventLog(db)
    rc = _ingest_entries(args, log)
    log.close()
    if rc != 0:
        return rc
    print("--- sync ---")     # visual break between the ingest and sync phases
    return _cmd_sync(args)    # re-opens the db; resolves + validates sink args itself


def _cmd_stats(args) -> int:
    log = EventLog(_resolve_db(args))
    st = log.stats()
    log.close()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="spine")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp):
        sp.add_argument("--db", default=None)
        sp.add_argument("--config", default=None,
                        help="path to spine.toml (default: ./spine.toml if present)")

    pi = sub.add_parser("ingest", help="normalize + append source files")
    pi.add_argument("path", nargs="?", default=None)
    pi.add_argument("--source", default=None, choices=sorted(NORMALIZERS))
    pi.add_argument("--strict", action="store_true")
    pi.add_argument("--error-log", default=None)
    add_common(pi)
    pi.set_defaults(func=_cmd_ingest)

    pe = sub.add_parser("export", help="dump SSOT as JSONL")
    pe.add_argument("out")
    add_common(pe)
    pe.set_defaults(func=_cmd_export)

    pm = sub.add_parser("import", help="load events from a JSONL dump (round-trip restore)")
    pm.add_argument("path")
    add_common(pm)
    pm.set_defaults(func=_cmd_import)

    ps = sub.add_parser("stats", help="show SSOT stats")
    add_common(ps)
    ps.set_defaults(func=_cmd_stats)

    py = sub.add_parser("sync", help="project the SSOT into a memory sink")
    py.add_argument("--provider", default=None, choices=sorted(SINK_BUILDERS))
    py.add_argument("--bank", default=None)
    py.add_argument("--base-url", default=None)
    py.add_argument("--api-key", default=None)
    py.add_argument("--timeout", type=float, default=None, help="per-upsert HTTP timeout (s)")
    py.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    add_common(py)
    py.set_defaults(func=_cmd_sync)

    pr = sub.add_parser("run", help="ingest every [[knowledge]] entry, then sync")
    pr.add_argument("--provider", default=None, choices=sorted(SINK_BUILDERS))
    pr.add_argument("--bank", default=None)
    pr.add_argument("--base-url", default=None)
    pr.add_argument("--api-key", default=None)
    pr.add_argument("--timeout", type=float, default=None, help="per-upsert HTTP timeout (s)")
    pr.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    pr.add_argument("--strict", action="store_true")
    pr.add_argument("--error-log", default=None)
    add_common(pr)
    pr.set_defaults(func=_cmd_run)

    args = p.parse_args(argv)
    try:
        args._config = _resolve_config(args)
    except ConfigError as exc:
        print(f"config error: {exc}")
        return 2
    return args.func(args)
