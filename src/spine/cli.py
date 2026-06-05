# src/spine/cli.py
from __future__ import annotations

import argparse

from spine.export import export_jsonl, import_jsonl
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import NormalizationError


def _cmd_ingest(args) -> int:
    log = EventLog(args.db)
    try:
        summary = ingest_path(args.path, source=args.source, log=log, strict=args.strict)
    except NormalizationError as exc:
        print(f"strict abort: {exc}")
        log.close()
        return 2
    print(f"n_files={summary.n_files} n_new={summary.n_new} "
          f"n_duplicate={summary.n_duplicate} n_rejected={summary.n_rejected}")
    for fpath, reason in summary.rejected:
        print(f"  REJECTED {fpath}: {reason}")
    if args.error_log and summary.rejected:
        with open(args.error_log, "a", encoding="utf-8") as fh:
            for fpath, reason in summary.rejected:
                fh.write(f"{fpath}\t{reason}\n")
    log.close()
    return 0


def _cmd_export(args) -> int:
    log = EventLog(args.db)
    n = export_jsonl(log, args.out)
    log.close()
    print(f"exported={n} -> {args.out}")
    return 0


def _cmd_import(args) -> int:
    log = EventLog(args.db)
    try:
        n = import_jsonl(log, args.path)
    except NormalizationError as exc:
        print(f"import failed: {exc}")
        log.close()
        return 2
    log.close()
    print(f"imported={n} -> {args.db}")
    return 0


def _cmd_stats(args) -> int:
    log = EventLog(args.db)
    st = log.stats()
    log.close()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="spine")
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("ingest", help="normalize + append source files")
    pi.add_argument("path")
    pi.add_argument("--source", required=True, choices=["perplexity"])
    pi.add_argument("--db", default="spine.db")
    pi.add_argument("--strict", action="store_true")
    pi.add_argument("--error-log", default=None)
    pi.set_defaults(func=_cmd_ingest)

    pe = sub.add_parser("export", help="dump SSOT as JSONL")
    pe.add_argument("out")
    pe.add_argument("--db", default="spine.db")
    pe.set_defaults(func=_cmd_export)

    pm = sub.add_parser("import", help="load events from a JSONL dump (round-trip restore)")
    pm.add_argument("path")
    pm.add_argument("--db", default="spine.db")
    pm.set_defaults(func=_cmd_import)

    ps = sub.add_parser("stats", help="show SSOT stats")
    ps.add_argument("--db", default="spine.db")
    ps.set_defaults(func=_cmd_stats)

    args = p.parse_args(argv)
    return args.func(args)
