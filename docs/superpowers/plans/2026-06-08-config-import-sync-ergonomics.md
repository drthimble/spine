# Config-getriebene Import-/Sync-Ergonomie — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ChatGPT-Import auf Ordner-Ebene, eine `spine.toml`-Config für Ein-Kommando-Import/-Sync (+ kombiniertes `run`), und Per-Konversation-Fortschritt im Sync.

**Architecture:** Drei orthogonale Erweiterungen am Rand, **kein** Eingriff in Schema/SSOT/Idempotenz: (1) ein `files_glob`-Attribut am `Normalizer`-Protocol steuert die Datei-Discovery in `ingest._iter_files`; (2) ein neues, reines `config.py` (stdlib `tomllib`) plus CLI-Auflösung mit Präzedenz *Flag > Config > (nur `db`: Default, sonst Fehler)*; (3) ein optionaler `progress`-Callback im `SinkRunner`, den die CLF zum Drucken nutzt.

**Tech Stack:** Python ≥3.11 (lokal 3.13), stdlib-only Runtime (`tomllib`, `argparse`, `sqlite3`, `urllib`), `pytest` (einzige Dev-Dependency). Spec: `docs/superpowers/specs/2026-06-08-config-import-sync-ergonomics-design.md`.

**Invariante (nach jeder Task per `git diff` zu wahren):** `schema.py`, `log.py`, `export.py`, `sink/base.py`/`cursor.py`/`branches.py`/`render.py`/`hindsight.py` bleiben **byte-gleich**.

---

## File Structure

- **Neu:** `src/spine/config.py` — `Config`/`KnowledgeEntry`/`SinkConfig`, `load_config`, `ConfigError`. Reiner Parser/Validator, einziger IO = Datei lesen.
- **Neu:** `spine.toml.example` (committet, ohne echten Token).
- **Modify:** `.gitignore` (+ `spine.toml`).
- **Modify:** `src/spine/normalizer/base.py` — `files_glob: str` ins Protocol.
- **Modify:** `src/spine/normalizer/perplexity.py` — `files_glob = "*.md"`.
- **Modify:** `src/spine/normalizer/chatgpt.py` — `files_glob = "conversations.json"`.
- **Modify:** `src/spine/ingest.py` — `_iter_files(path, normalizer)`.
- **Modify:** `src/spine/sink/runner.py` — optionaler `progress`-Callback; `touched` stabil sortiert.
- **Modify:** `src/spine/cli.py` — Config-Auflösung (`_resolve_config`/`_resolve_db`/`_fill_sink_args`), optionale `ingest`-Args (Multi-Folder), Sink-Args aus Config, neues `run`-Kommando, `--config` auf allen Kommandos, Progress-Callback.
- **Modify (Doku):** `docs/extending.md`, `README.md`.
- **Tests:** neu `tests/test_config.py`; Ergänzungen in `tests/test_ingest.py` (Discovery), `tests/test_sink_runner.py` (Progress), `tests/test_cli.py` (Präzedenz, Multi-Folder, Sync-aus-Config, `run`, `--config`).

**Setup:** Alle Kommandos aus dem Repo-Root (`pyproject` setzt `pythonpath=src`). Tests: `python -m pytest -q`. Vor Task 1 sicherstellen, dass die Basis grün ist: `python -m pytest -q` → erwartet **105 passed** (Stand `docs/STATE.md`).

---

## Task 1: F1 — Per-Normalizer File-Discovery

**Files:**
- Modify: `src/spine/normalizer/base.py`
- Modify: `src/spine/normalizer/perplexity.py:14` (Klassen-Body von `PerplexityNormalizer`)
- Modify: `src/spine/normalizer/chatgpt.py:42-43` (Klassen-Body von `ChatGPTNormalizer`)
- Modify: `src/spine/ingest.py:27-30` (`_iter_files`) + `:66` (Aufrufstelle)
- Test: `tests/test_ingest.py` (neue Tests anhängen)

- [ ] **Step 1: Write the failing tests**

In `tests/test_ingest.py` anhängen (Imports oben in der Datei sicherstellen: `from pathlib import Path`, `from spine.ingest import ingest_path`, `from spine.log import EventLog`):

```python
ING = "2026-06-06T00:00:00+00:00"


def test_ingest_dir_finds_conversations_json_only(tmp_path):
    # ChatGPT export = a conversations.json in a folder with junk siblings.
    src = Path("tests/fixtures/chatgpt/linear.json").read_text(encoding="utf-8")
    (tmp_path / "conversations.json").write_text(src, encoding="utf-8")
    (tmp_path / "user.json").write_text('{"email": "x"}', encoding="utf-8")  # junk sibling
    log = EventLog(tmp_path / "db")
    summary = ingest_path(tmp_path, source="chatgpt", log=log, now=ING)
    log.close()
    assert summary.n_files == 1        # only conversations.json discovered
    assert summary.n_rejected == 0     # junk sibling not picked up
    assert summary.n_new > 0


def test_ingest_dir_still_globs_md_for_perplexity(tmp_path):
    log = EventLog(tmp_path / "db")
    summary = ingest_path(Path("tests/fixtures/perplexity"),
                          source="perplexity", log=log, now=ING)
    log.close()
    assert summary.n_files == 4        # 4 .md fixtures, *.md glob unchanged
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_ingest.py::test_ingest_dir_finds_conversations_json_only -v`
Expected: FAIL — `ingest_path` on a dir globs `*.md`, so `conversations.json` is not found → `n_files == 0` (assert fails).

- [ ] **Step 3: Add `files_glob` to the Normalizer protocol**

In `src/spine/normalizer/base.py`, das Protocol erweitern:

```python
# src/spine/normalizer/base.py
from __future__ import annotations

from pathlib import Path
from typing import Iterator, Protocol


class Normalizer(Protocol):
    source: str
    files_glob: str  # glob used to discover this source's files inside a directory
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...
```

- [ ] **Step 4: Declare `files_glob` on both normalizers**

In `src/spine/normalizer/perplexity.py`, direkt unter `source = "perplexity"`:

```python
class PerplexityNormalizer:
    source = "perplexity"
    files_glob = "*.md"
```

In `src/spine/normalizer/chatgpt.py`, direkt unter `source = "chatgpt"`:

```python
class ChatGPTNormalizer:
    source = "chatgpt"
    files_glob = "conversations.json"
```

- [ ] **Step 5: Use the normalizer's glob in `_iter_files`**

In `src/spine/ingest.py`, `_iter_files` umstellen und die Aufrufstelle anpassen:

```python
def _iter_files(path: Path, normalizer) -> list[Path]:
    if path.is_dir():
        return sorted(p for p in path.glob(normalizer.files_glob) if p.is_file())
    return [path]
```

Und in `ingest_path` (Zeile ~66) den bereits aufgelösten `normalizer` durchreichen:

```python
    for file in _iter_files(path, normalizer):
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/test_ingest.py -v`
Expected: PASS (beide neuen Tests grün).

- [ ] **Step 7: Full suite stays green**

Run: `python -m pytest -q`
Expected: alle bisherigen Tests + 2 neue grün.

- [ ] **Step 8: Commit**

```bash
git add src/spine/normalizer/base.py src/spine/normalizer/perplexity.py \
        src/spine/normalizer/chatgpt.py src/spine/ingest.py tests/test_ingest.py
git commit -m "feat(ingest): per-normalizer file discovery (chatgpt folder auto-detect)"
```

---

## Task 2: `config.py` — TOML-Parser + Validierung

**Files:**
- Create: `src/spine/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_config.py`:

```python
# tests/test_config.py
import pytest

from spine.config import Config, ConfigError, KnowledgeEntry, SinkConfig, load_config


def _write(tmp_path, text):
    p = tmp_path / "spine.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_load_full_config(tmp_path):
    p = _write(tmp_path, """
db = "my.db"

[[knowledge]]
path = "/data/ppx"
format = "perplexity"

[[knowledge]]
path = "/data/gpt"
format = "chatgpt"

[sink]
provider = "hindsight"
base_url = "http://host:8989"
bank = "knowledge"
api_key = "tok"
""")
    cfg = load_config(p)
    assert cfg.db == "my.db"
    assert cfg.knowledge == [
        KnowledgeEntry(path="/data/ppx", format="perplexity"),
        KnowledgeEntry(path="/data/gpt", format="chatgpt"),
    ]
    assert cfg.sink == SinkConfig(provider="hindsight", base_url="http://host:8989",
                                  bank="knowledge", api_key="tok")


def test_missing_file_raises(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_db_optional_and_sink_optional(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
format = "chatgpt"
""")
    cfg = load_config(p)
    assert cfg.db is None
    assert cfg.sink is None
    assert len(cfg.knowledge) == 1


def test_knowledge_entry_requires_path_and_format(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/data/gpt"
""")
    with pytest.raises(ConfigError, match="path.*format|format"):
        load_config(p)


def test_unknown_format_rejected_with_valid_list(tmp_path):
    p = _write(tmp_path, """
[[knowledge]]
path = "/x"
format = "bogus"
""")
    with pytest.raises(ConfigError, match="chatgpt|perplexity"):
        load_config(p)


def test_invalid_toml_raises(tmp_path):
    p = _write(tmp_path, "db = = =\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(p)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_config.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'spine.config'`.

- [ ] **Step 3: Write `src/spine/config.py`**

```python
# src/spine/config.py
from __future__ import annotations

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
    provider: str | None = None
    base_url: str | None = None
    bank: str | None = None
    api_key: str | None = None


@dataclass(frozen=True)
class Config:
    db: str | None = None
    knowledge: list[KnowledgeEntry] = field(default_factory=list)
    sink: SinkConfig | None = None


def load_config(path) -> Config:
    """Parse + validate a spine.toml. Raises ConfigError on a missing file, malformed TOML,
    an incomplete [[knowledge]] entry, or an unknown format. No CLI/IO side effects beyond
    reading the file. Empty/absent sections are legal: db, [sink], and [[knowledge]] are all
    optional here (the CLI decides what a given command actually requires)."""
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"config file not found: {p}")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {p}: {exc}") from exc

    db = data.get("db")
    if db is not None and not isinstance(db, str):
        raise ConfigError("`db` must be a string")

    knowledge: list[KnowledgeEntry] = []
    for i, entry in enumerate(data.get("knowledge", []), start=1):
        if not isinstance(entry, dict) or "path" not in entry or "format" not in entry:
            raise ConfigError(f"[[knowledge]] #{i} needs both `path` and `format`")
        fmt = entry["format"]
        if fmt not in NORMALIZERS:
            raise ConfigError(
                f"[[knowledge]] #{i} unknown format {fmt!r}; "
                f"valid: {', '.join(sorted(NORMALIZERS))}")
        knowledge.append(KnowledgeEntry(path=entry["path"], format=fmt))

    sink = None
    if "sink" in data:
        s = data["sink"]
        if not isinstance(s, dict):
            raise ConfigError("[sink] must be a table")
        sink = SinkConfig(provider=s.get("provider"), base_url=s.get("base_url"),
                          bank=s.get("bank"), api_key=s.get("api_key"))

    return Config(db=db, knowledge=knowledge, sink=sink)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_config.py -v`
Expected: PASS (alle 6 grün).

- [ ] **Step 5: Commit**

```bash
git add src/spine/config.py tests/test_config.py
git commit -m "feat(config): stdlib-tomllib spine.toml parser + validation"
```

---

## Task 3: CLI — Config-Auflösung (`_resolve_config`, `_resolve_db`)

**Files:**
- Modify: `src/spine/cli.py` (Helper + `--config`/`--db`-Defaults; noch keine Verhaltensänderung der Kommandos außer `stats`)
- Test: `tests/test_cli.py` (anhängen)

**Hinweis zur Präzedenz:** `--config X` lädt X und ist ein **harter Fehler**, wenn X fehlt. Ohne `--config` wird `./spine.toml` im cwd geladen, falls vorhanden; fehlt es, ist das **kein** Fehler (Config optional). `db`-Auflösung: Flag > `config.db` > `"spine.db"`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_cli.py` anhängen:

```python
def _toml(tmp_path, text, name="spine.toml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_cli_explicit_missing_config_is_hard_error(tmp_path, capsys):
    rc = main(["stats", "--config", str(tmp_path / "nope.toml")])
    assert rc == 2
    assert "config" in capsys.readouterr().out.lower()


def test_cli_stats_uses_db_from_config(tmp_path, capsys):
    # ingest into a known db, then point stats at it purely via config.
    db = tmp_path / "fromcfg.db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    cfg = _toml(tmp_path, f'db = "{db}"\n')
    rc = main(["stats", "--config", str(cfg)])
    assert rc == 0
    assert "count=4" in capsys.readouterr().out


def test_cli_db_flag_overrides_config(tmp_path, capsys):
    db = tmp_path / "real.db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    cfg = _toml(tmp_path, 'db = "/nonexistent/should-not-be-used.db"\n')
    rc = main(["stats", "--config", str(cfg), "--db", str(db)])  # flag wins
    assert rc == 0
    assert "count=4" in capsys.readouterr().out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_cli.py::test_cli_explicit_missing_config_is_hard_error tests/test_cli.py::test_cli_stats_uses_db_from_config -v`
Expected: FAIL — `stats` kennt `--config` noch nicht (`SystemExit`/argparse error: "unrecognized arguments: --config").

- [ ] **Step 3: Add resolver helpers + wire `stats`/`export`/`import`**

In `src/spine/cli.py` oben die Imports + Konstanten + Helper ergänzen:

```python
from pathlib import Path

from spine.config import Config, ConfigError, load_config

DEFAULT_DB = "spine.db"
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
```

`main()` so umbauen, dass jedes Sub-Parser `--config` bekommt, `--db`-Default `None` ist, und die Config **einmal** zentral aufgelöst wird (ConfigError → rc 2). Konkret:

```python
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
    py.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    add_common(py)
    py.set_defaults(func=_cmd_sync)

    args = p.parse_args(argv)
    try:
        args._config = _resolve_config(args)
    except ConfigError as exc:
        print(f"config error: {exc}")
        return 2
    return args.func(args)
```

Die bestehenden Handler `_cmd_export`/`_cmd_import`/`_cmd_stats` nutzen jetzt `_resolve_db(args)` statt `args.db`:

```python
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


def _cmd_stats(args) -> int:
    log = EventLog(_resolve_db(args))
    st = log.stats()
    log.close()
    print(f"count={st['count']} max_offset={st['max_offset']} sources={st['sources']}")
    return 0
```

> **Hinweis:** `_cmd_ingest` und `_cmd_sync` werden in Task 4/5 umgebaut — vorerst müssen sie weiterhin importieren/laufen. `_cmd_ingest` referenziert `args.path`/`args.source`/`args.db`: `args.db` ist jetzt `None`-fähig → in Task 4 auf `_resolve_db` umgestellt. Damit Task 3 die Suite grün hält, in `_cmd_ingest` **nur** die `--db`-Default-Auflösung minimal nachziehen (eine Zeile), den Rest in Task 4:

```python
def _cmd_ingest(args) -> int:
    log = EventLog(_resolve_db(args))   # was: EventLog(args.db)
    try:
        summary = ingest_path(args.path, source=args.source, log=log, strict=args.strict)
    ...
```

Und `_cmd_sync` analog `EventLog(_resolve_db(args))` + `CursorStore(_resolve_db(args))` statt `args.db` (Sink-Args bleiben bis Task 5 wie sie sind, weil bestehende Tests sie explizit übergeben).

- [ ] **Step 4: Run the new tests to verify they pass**

Run: `python -m pytest tests/test_cli.py -v`
Expected: PASS — inklusive der bestehenden CLI-Tests (sie übergeben `--db`/Sink-Args weiterhin explizit; Default `None` greift dort nicht).

- [ ] **Step 5: Full suite stays green**

Run: `python -m pytest -q`
Expected: alles grün.

- [ ] **Step 6: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "feat(cli): --config on all commands, config-resolved db default"
```

---

## Task 4: CLI — `ingest` aus Config (Multi-Folder, ein Kommando)

**Files:**
- Modify: `src/spine/cli.py` (`_cmd_ingest` → Single-Lauf **oder** Multi-Folder aus Config)
- Test: `tests/test_cli.py` (anhängen)

- [ ] **Step 1: Write the failing tests**

In `tests/test_cli.py` anhängen:

```python
def test_cli_ingest_all_from_config(tmp_path, capsys):
    # two knowledge entries: a perplexity dir and a chatgpt folder (conversations.json).
    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (Path("tests/fixtures/chatgpt/linear.json")).read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "all.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "tests/fixtures/perplexity"
format = "perplexity"

[[knowledge]]
path = "{gpt_dir}"
format = "chatgpt"
""")
    rc = main(["ingest", "--config", str(cfg)])      # no path, no --source
    assert rc == 0
    out = capsys.readouterr().out
    assert "perplexity" in out and "chatgpt" in out   # per-entry report
    # both sources landed in the same db:
    main(["stats", "--config", str(cfg)])
    stats_out = capsys.readouterr().out
    assert "perplexity" in stats_out and "chatgpt" in stats_out


def test_cli_ingest_no_path_no_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                        # no ./spine.toml here
    rc = main(["ingest"])
    assert rc == 2
    assert "knowledge" in capsys.readouterr().out.lower()


def test_cli_ingest_single_still_works(tmp_path, capsys):
    db = tmp_path / "one.db"
    rc = main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_cli.py::test_cli_ingest_all_from_config tests/test_cli.py::test_cli_ingest_no_path_no_config_errors -v`
Expected: FAIL — `_cmd_ingest` ruft `ingest_path(None, ...)` und kennt Multi-Folder nicht (TypeError / falsches Verhalten).

- [ ] **Step 3: Rewrite `_cmd_ingest` to handle single OR config-driven multi-folder**

In `src/spine/cli.py`:

```python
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
              f"n_duplicate={s.n_duplicate} n_rejected={s.n_rejected}")
        for fpath, reason in s.rejected:
            print(f"    REJECTED {fpath}: {reason}")
        if args.error_log and s.rejected:
            with open(args.error_log, "a", encoding="utf-8") as fh:
                for fpath, reason in s.rejected:
                    fh.write(f"{fpath}\t{reason}\n")
        total.n_files += s.n_files
        total.n_new += s.n_new
        total.n_duplicate += s.n_duplicate
        total.n_rejected += s.n_rejected
    print(f"TOTAL n_files={total.n_files} n_new={total.n_new} "
          f"n_duplicate={total.n_duplicate} n_rejected={total.n_rejected}")
    return 0


def _cmd_ingest(args) -> int:
    log = EventLog(_resolve_db(args))
    rc = _ingest_entries(args, log)
    log.close()
    return rc
```

Import von `IngestSummary` oben in `cli.py` ergänzen:

```python
from spine.ingest import IngestSummary, ingest_path
```

> Hinweis: `--strict`-Semantik bleibt erhalten (Abbruch mit rc 2 bei der ersten `NormalizationError`); ohne `--strict` sammeln die `IngestSummary.rejected`-Listen die Ablehnungen wie bisher pro Eintrag.

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_cli.py -v`
Expected: PASS — neue Tests grün, bestehende `ingest`-Tests (`test_cli_ingest_then_stats` etc.) weiter grün (Single-Pfad unverändert; Output enthält weiterhin `n_new=4` über die Pro-Eintrag-Zeile).

> Falls ein bestehender Test exakt `n_new=4` am Zeilenanfang erwartet: die Pro-Eintrag-Zeile lautet `  [perplexity] <path>: n_files=1 n_new=4 ...` und `capsys`-`in`-Checks (`"n_new=4" in out`) bleiben erfüllt. Kein bestehender Test bricht.

- [ ] **Step 5: Full suite stays green**

Run: `python -m pytest -q`
Expected: alles grün.

- [ ] **Step 6: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "feat(cli): ingest every [[knowledge]] entry from config in one command"
```

---

## Task 5: CLI — `sync` aus Config + Präzedenz, Pflichtfeld-Fehler

**Files:**
- Modify: `src/spine/cli.py` (`_cmd_sync` → Sink-Args aus Config auflösen; `_build_sink` unverändert)
- Test: `tests/test_cli.py` (anhängen)

- [ ] **Step 1: Write the failing tests**

In `tests/test_cli.py` anhängen:

```python
def test_cli_sync_args_from_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "s.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    captured = {}

    def fake_build(args):
        captured["provider"] = args.provider
        captured["base_url"] = args.base_url
        captured["bank"] = args.bank
        captured["api_key"] = args.api_key
        return FakeSink()

    monkeypatch.setattr(cli, "_build_sink", fake_build)
    cfg = _toml(tmp_path, f"""
db = "{db}"

[sink]
provider = "hindsight"
base_url = "http://cfg-host:8989"
bank = "knowledge"
api_key = "cfgtok"
""")
    rc = main(["sync", "--config", str(cfg)])         # no sink flags
    assert rc == 0
    assert captured == {"provider": "hindsight", "base_url": "http://cfg-host:8989",
                        "bank": "knowledge", "api_key": "cfgtok"}


def test_cli_sync_flag_overrides_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "s.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    captured = {}
    monkeypatch.setattr(cli, "_build_sink",
                        lambda args: captured.update(base_url=args.base_url) or FakeSink())
    cfg = _toml(tmp_path, f"""
db = "{db}"

[sink]
provider = "hindsight"
base_url = "http://cfg-host:8989"
bank = "knowledge"
""")
    rc = main(["sync", "--config", str(cfg), "--base-url", "http://flag-host:1"])
    assert rc == 0
    assert captured["base_url"] == "http://flag-host:1"   # flag wins over config


def test_cli_sync_missing_sink_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                            # no ./spine.toml, no flags
    rc = main(["sync"])
    assert rc == 2
    err = capsys.readouterr().out.lower()
    assert "base-url" in err or "bank" in err or "provider" in err
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_cli.py::test_cli_sync_args_from_config tests/test_cli.py::test_cli_sync_missing_sink_config_errors -v`
Expected: FAIL — `_cmd_sync` füllt Sink-Args noch nicht aus der Config; `args.base_url` ist `None` → `captured` falsch / kein sauberer Fehler.

- [ ] **Step 3: Add `_fill_sink_args` and use it in `_cmd_sync`**

In `src/spine/cli.py`:

```python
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

    missing = [name for name, val in (("provider", args.provider),
                                      ("base-url", args.base_url),
                                      ("bank", args.bank)) if val is None]
    if missing:
        print(f"sync: missing required sink config: {', '.join(missing)} "
              f"(set [sink] in spine.toml or pass --{missing[0]})")
        return 2
    return None
```

`_cmd_sync` umbauen:

```python
def _cmd_sync(args) -> int:
    rc = _fill_sink_args(args)
    if rc is not None:
        return rc
    db = _resolve_db(args)
    log = EventLog(db)
    cursor = CursorStore(db)
    sink = _build_sink(args)
    runner = SinkRunner(log, cursor, sink, sink_name=args.provider)
    summary = runner.replay() if args.replay else runner.sync()
    cursor.close()
    log.close()
    print(f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
          f"items={summary.n_items}")
    return 0
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_cli.py -v`
Expected: PASS. Der bestehende `test_cli_sync_against_fake` übergibt Sink-Args explizit → `_fill_sink_args` lässt sie unverändert; weiterhin grün.

- [ ] **Step 5: Full suite stays green**

Run: `python -m pytest -q`
Expected: alles grün.

- [ ] **Step 6: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "feat(cli): resolve sink args from config; clear error on missing required fields"
```

---

## Task 6: Sync-Fortschritt — `progress`-Callback im `SinkRunner` + CLI-Ausgabe

**Files:**
- Modify: `src/spine/sink/runner.py`
- Modify: `src/spine/cli.py` (`_cmd_sync` übergibt einen druckenden Callback)
- Test: `tests/test_sink_runner.py` (anhängen)

- [ ] **Step 1: Write the failing test**

In `tests/test_sink_runner.py` anhängen (Imports oben prüfen/ergänzen: `from pathlib import Path`, `from spine.ingest import ingest_path`, `from spine.log import EventLog`, `from spine.sink.base import FakeSink`, `from spine.sink.cursor import CursorStore`, `from spine.sink.runner import SinkRunner`, `from spine.schema import compute_document_id`):

```python
def test_sync_reports_progress_per_conversation(tmp_path):
    DOC_A = compute_document_id("chatgpt", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
    DOC_B = compute_document_id("chatgpt", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
    db = tmp_path / "p.db"
    log = EventLog(db)
    # forks.json = two conversations (DOC_A, DOC_B), one with a fork (2 branches).
    ingest_path(Path("tests/fixtures/chatgpt/forks.json"), source="chatgpt", log=log,
                now="2026-06-06T00:00:00+00:00")

    seen = []
    runner = SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight",
                        progress=lambda i, n, doc, items: seen.append((i, n, doc, items)))
    summary = runner.sync()
    log.close()

    assert [row[0] for row in seen] == [1, 2]               # 1-based running index
    assert all(row[1] == 2 for row in seen)                 # total = 2 conversations
    assert {row[2] for row in seen} == {DOC_A, DOC_B}       # both conversations reported
    assert sum(row[3] for row in seen) == summary.n_items   # per-conv item counts sum to total
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_sink_runner.py::test_sync_reports_progress_per_conversation -v`
Expected: FAIL — `SinkRunner.__init__` kennt `progress` nicht (`TypeError: unexpected keyword argument 'progress'`).

- [ ] **Step 3: Add the `progress` callback to `SinkRunner`**

`src/spine/sink/runner.py` umbauen:

```python
# src/spine/sink/runner.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from spine.log import EventLog
from spine.sink.base import Sink
from spine.sink.branches import enumerate_branches
from spine.sink.cursor import CursorStore
from spine.sink.render import render_branch

# progress(index, total, document_id, n_items_for_this_conversation)
ProgressFn = Callable[[int, int, str, int], None]


@dataclass
class SyncSummary:
    n_new_events: int = 0
    n_conversations: int = 0      # distinct document_ids with new events (touched)
    n_items: int = 0              # branch documents upserted


class SinkRunner:
    """Generic engine: projects the append-only log into a Sink (provider-agnostic;
    the analog of ingest.py for normalizers)."""

    def __init__(self, log: EventLog, cursor: CursorStore, sink: Sink,
                 *, sink_name: str = "default", progress: ProgressFn | None = None):
        self.log = log
        self.cursor = cursor
        self.sink = sink
        self.sink_name = sink_name
        self.progress = progress

    def sync(self) -> SyncSummary:
        from_offset = self.cursor.get(self.sink_name)
        head = self.log.stats()["max_offset"]
        new_events = list(self.log.read(from_offset))
        touched = sorted({e.document_id for e in new_events})   # stable order for progress
        summary = SyncSummary(n_new_events=len(new_events), n_conversations=len(touched))
        for i, document_id in enumerate(touched, start=1):
            events = self.log.events_for_document(document_id)
            conv_items = 0
            for branch in enumerate_branches(events):
                self.sink.upsert(render_branch(branch))
                conv_items += 1
            summary.n_items += conv_items
            if self.progress is not None:
                self.progress(i, len(touched), document_id, conv_items)
        self.cursor.set(self.sink_name, head)
        return summary

    def replay(self) -> SyncSummary:
        """Rebuild from offset 0 (e.g. into a fresh/empty bank)."""
        self.cursor.set(self.sink_name, 0)
        return self.sync()
```

> Änderung gegenüber vorher: `touched` ist jetzt eine **sortierte Liste** (vorher Set in nichtdeterministischer Reihenfolge). Funktional identisch für die Sink-Upserts, aber stabile Progress-/Test-Reihenfolge.

- [ ] **Step 4: Run the test to verify it passes**

Run: `python -m pytest tests/test_sink_runner.py -v`
Expected: PASS — neuer Test grün, bestehende Runner-Tests weiter grün (Default `progress=None` = altes Verhalten).

- [ ] **Step 5: Wire a printing callback into the CLI**

In `src/spine/cli.py`, `_cmd_sync` so erweitern, dass es den Callback übergibt:

```python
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

    runner = SinkRunner(log, cursor, sink, sink_name=args.provider, progress=_progress)
    summary = runner.replay() if args.replay else runner.sync()
    cursor.close()
    log.close()
    print(f"new_events={summary.n_new_events} conversations={summary.n_conversations} "
          f"items={summary.n_items}")
    return 0
```

- [ ] **Step 6: Run the full suite**

Run: `python -m pytest -q`
Expected: alles grün.

- [ ] **Step 7: Commit**

```bash
git add src/spine/sink/runner.py src/spine/cli.py tests/test_sink_runner.py
git commit -m "feat(sync): per-conversation progress callback + CLI output"
```

---

## Task 7: CLI — kombiniertes `run` (ingest-all + sync)

**Files:**
- Modify: `src/spine/cli.py` (`run`-Subparser + `_cmd_run`)
- Test: `tests/test_cli.py` (anhängen)

- [ ] **Step 1: Write the failing test**

In `tests/test_cli.py` anhängen:

```python
def test_cli_run_ingests_then_syncs(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = Path("tests/fixtures/chatgpt/linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "{gpt_dir}"
format = "chatgpt"

[sink]
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
""")
    rc = main(["run", "--config", str(cfg)])
    assert rc == 0
    assert fake.calls >= 1          # sync ran after ingest and projected the conversation(s)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_cli.py::test_cli_run_ingests_then_syncs -v`
Expected: FAIL — `argparse`: "invalid choice: 'run'".

- [ ] **Step 3: Add the `run` command**

In `src/spine/cli.py`, `_cmd_run` ergänzen. Es nutzt `_ingest_entries` (Task 4) und die Sync-Logik (Task 6). `run` ist immer config-getrieben für den Ingest (kein `path`/`--source`), erlaubt aber Sink-Flag-Overrides:

```python
def _cmd_run(args) -> int:
    args.path = None          # run always ingests every [[knowledge]] entry
    args.source = None
    db = _resolve_db(args)
    log = EventLog(db)
    rc = _ingest_entries(args, log)
    log.close()
    if rc != 0:
        return rc
    return _cmd_sync(args)    # re-opens the db; resolves + validates sink args itself
```

`run`-Subparser in `main()` registrieren (gleiche Sink-Flags wie `sync` + `--strict`/`--error-log` für den Ingest-Teil + common):

```python
    pr = sub.add_parser("run", help="ingest every [[knowledge]] entry, then sync")
    pr.add_argument("--provider", default=None, choices=sorted(SINK_BUILDERS))
    pr.add_argument("--bank", default=None)
    pr.add_argument("--base-url", default=None)
    pr.add_argument("--api-key", default=None)
    pr.add_argument("--replay", action="store_true", help="rebuild from offset 0")
    pr.add_argument("--strict", action="store_true")
    pr.add_argument("--error-log", default=None)
    add_common(pr)
    pr.set_defaults(func=_cmd_run)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_cli.py::test_cli_run_ingests_then_syncs -v`
Expected: PASS.

- [ ] **Step 5: Full suite stays green**

Run: `python -m pytest -q`
Expected: alles grün.

- [ ] **Step 6: Commit**

```bash
git add src/spine/cli.py tests/test_cli.py
git commit -m "feat(cli): add `run` command (ingest-all then sync)"
```

---

## Task 8: Doku, `spine.toml.example`, `.gitignore`

**Files:**
- Create: `spine.toml.example`
- Modify: `.gitignore`
- Modify: `docs/extending.md`
- Modify: `README.md`

(Keine Tests — Doku/Config. Verifikation = die Suite bleibt grün + manueller Lese-Check.)

- [ ] **Step 1: Create `spine.toml.example`**

```toml
# spine.toml.example — copy to spine.toml and fill in. spine.toml is gitignored
# (it holds a token + private paths). All commands auto-read ./spine.toml; override
# the location with --config PATH.

# Path/name of the SQLite SSOT. Only field with a built-in default (spine.db).
db = "spine.db"

# Knowledge folders to import. Each entry: a path (folder or file) + its format.
# A folder is scanned by the format's discovery glob (perplexity: *.md,
# chatgpt: conversations.json).
[[knowledge]]
path   = "/abs/path/to/perplexity-exports"
format = "perplexity"

[[knowledge]]
path   = "/abs/path/to/chatgpt-export"   # folder containing conversations.json
format = "chatgpt"

# Memory sink (the brain to project into). Required for `sync`/`run` unless passed as flags.
[sink]
provider = "hindsight"
base_url = "http://192.0.2.10:8989"
bank     = "knowledge"
api_key  = "YOUR_TOKEN_HERE"             # optional; omit for an unauthenticated sink
```

- [ ] **Step 2: Add `spine.toml` to `.gitignore`**

An `.gitignore` anhängen:

```
# Local config: holds a token + private paths. Commit spine.toml.example instead.
spine.toml
```

- [ ] **Step 3: Document `files_glob` in `docs/extending.md`**

Im Normalizer-Abschnitt von `docs/extending.md` ergänzen, dass ein Normalizer neben `source`/`detect`/`parse` jetzt ein **`files_glob`** deklariert (z.B. `"*.md"`, `"conversations.json"`), das die Verzeichnis-Discovery in `ingest._iter_files` steuert. Beispiel-Satz: „Ein neuer Normalizer setzt `files_glob` auf das Muster, das seine Export-Dateien in einem Ordner findet — ein exakter Dateiname (`conversations.json`) hält fremde Geschwister draußen, ein Glob (`*.md`) nimmt alle passenden."

- [ ] **Step 4: Update `README.md` Quickstart**

Im Quickstart-Block einen config-getriebenen Pfad ergänzen (zusätzlich zum bestehenden expliziten):

````markdown
# Or: configure once in spine.toml (copy spine.toml.example), then:
python -m spine ingest          # ingest every [[knowledge]] entry
python -m spine sync            # project into the configured [sink]
python -m spine run             # both: ingest-all, then sync
````

- [ ] **Step 5: Verify the suite + a real dry run**

Run: `python -m pytest -q`
Expected: alles grün.

Manueller Smoke-Test (eine echte Mini-Config gegen `FakeSink` ist schon getestet; hier nur Argparse/Hilfe):
Run: `python -m spine run --help`
Expected: zeigt `--config`, `--provider`, `--bank`, `--base-url`, `--replay`.

- [ ] **Step 6: Commit**

```bash
git add spine.toml.example .gitignore docs/extending.md README.md
git commit -m "docs: spine.toml.example, gitignore, files_glob + config quickstart"
```

---

## Final verification

- [ ] **Run the full suite once more**

Run: `python -m pytest -q`
Expected: alle Tests grün (Basis 105 + neue: ~6 config + ~2 ingest-discovery + ~1 runner-progress + ~8 cli = grob 122+).

- [ ] **Confirm the SSOT core is byte-identical**

Run: `git diff --stat main -- src/spine/schema.py src/spine/log.py src/spine/export.py src/spine/sink/base.py src/spine/sink/cursor.py src/spine/sink/branches.py src/spine/sink/render.py src/spine/sink/hindsight.py`
Expected: **leer** (keine Änderung an Schema/SSOT/Sink-Kern).

- [ ] **Update `docs/STATE.md`** — Feature als erledigt eintragen (kurzer Block + Verweis auf Spec/Plan), wie bei den vorherigen Phasen. Commit.

---

## Self-Review (vom Planautor durchgeführt, 2026-06-08)

**Spec-Abdeckung:**
- §3 (F1 file-discovery) → Task 1. ✅
- §4.1 (TOML/Ort/Auto-Quelle/`--config`-Hartfehler) → Task 2 (`load_config`) + Task 3 (`_resolve_config`). ✅
- §4.2 (Schema) → Task 2 + `spine.toml.example` (Task 8). ✅
- §4.3 (`config.py`) → Task 2. ✅
- §4.4 (Präzedenz; nur `db` Default, Rest Fehler, `api_key` optional) → Task 3 (`_resolve_db`) + Task 5 (`_fill_sink_args`). ✅
- §4.5 (`--config` auf allen Kommandos; ingest-all; sync-aus-config; `run`) → Task 3 (export/import/stats) + Task 4 (ingest) + Task 5 (sync) + Task 7 (run). ✅
- §4.6 (Multi-Folder-Verhalten, Sammel-Bericht, `--strict`) → Task 4. ✅
- §5 (F3 Progress, print-frei via Callback, `replay` nutzt denselben Pfad) → Task 6. ✅
- §6 (Fehlerbehandlung) → Task 3 (config-Hartfehler), Task 4 (kein knowledge), Task 5 (fehlende Sink-Felder). ✅
- §7 (Tests) → je Task TDD-Tests. ✅
- §8 (Datei-/Code-Karte, byte-gleiche Invariante) → File Structure + Final verification. ✅
- §9 (Entscheidungen: `run`, `--config` symmetrisch, gitignore) → Task 7, Task 3, Task 8. ✅

**Placeholder-Scan:** kein TBD/TODO; jeder Code-Step zeigt vollständigen Code. ✅

**Typ-Konsistenz:** `_resolve_config`/`_resolve_db`/`_fill_sink_args`/`_ingest_entries`/`_cmd_run` durchgängig gleich benannt und signiert; `ProgressFn = Callable[[int,int,str,int],None]` passt zu CLI-`_progress(i,n,document_id,items)` und Test-`lambda i,n,doc,items`; `Config`/`KnowledgeEntry`/`SinkConfig`-Felder konsistent zwischen Task 2 und den CLI-Tasks. ✅
