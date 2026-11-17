# Rohdaten-Archiv — Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein optionaler Schalter „Alle Rohdaten behalten“: Uploads werden vor dem Löschen gepackt
abgelegt (gleicher Inhalt einmal), Claude-Code-Ordner werden mit Fassungen gespiegelt; Spine
löscht nie etwas aus dem Archiv.

**Architecture:** Ein neues Modul `spine/archive.py` mit einer Klasse `Archive` (`keep` für eine
Upload-Datei, `mirror` für einen Ordner am Ort). `load_config` liest eine Tabelle `[archive]`.
`ingest_path` bekommt das Archiv und archiviert vor dem `unlink`; `_ingest_entries` in
`spine/cli.py` spiegelt danach in einem Abschnitt `--- archive ---` jeden Ordner eines Formats ohne
`consume`. Die App bekommt eine Karte „Rohdaten“ mit einem Haken, der `[archive]` schreibt oder
entfernt.

**Tech Stack:** Python ≥ 3.11, im Kern nur Standardbibliothek (`lzma`, `hashlib`, `os`). App:
Flask, Jinja, tomlkit. Tests: pytest.

**Spec:** `docs/superpowers/specs/2026-11-17-v2-rohdaten-archiv-design.md`

## Global Constraints

- Der Kern (`spine/`) nutzt nur die Standardbibliothek. Keine neue Abhängigkeit, auch kein zstd.
- Das Schema von `events` ist tabu; `spine/log.py` und `spine/schema.py` bleiben unverändert.
- Spine löscht nie eine Datei im Archiv (auch nicht `spine delete`). Einzige Ausnahme: Regel 4
  ersetzt eine Fassung, die der Anfang der Quelle ist, an ihrem Platz.
- Laut scheitern: ein Fehler beim Archivieren ist eine Zeile `NOT ARCHIVED <datei>: <grund>`,
  kein Traceback, und der Befehl endet mit rc 2. Eine Upload-Datei, die nicht archiviert ist, wird
  nicht gelöscht.
- Archivdateien enden immer auf `.xz` (`lzma`, Format XZ, `preset=level`). Standard-`level` 6.
- Kein Migrations-Code und keine Migrations-Hinweise im Repo.
- Code, Kommentare und englische Doku sind englisch; Texte in der App sind deutsch.
- Kein `git add -A`; jede Datei einzeln hinzufügen.
- Echte Daten (`knowledge/`, `~/.claude/projects`) werden in Tests nie benutzt; nur Fixtures und
  `tmp_path`.
- Volle Testsuite: `uv run --extra app --with pytest pytest -q` (ohne `--with pytest` werden die
  App-Tests still übersprungen).

## Review Focus

1. **Das Archiv liegt im gespiegelten Ordner** (etwa `path = "knowledge/archive"` und ein
   Claude-Code-Eintrag, der auf `knowledge` zeigt): `mirror` muss den Archivordner überspringen,
   sonst archiviert es sich selbst und wächst bei jedem Lauf. Test in Task 3.
2. **Eine Sitzung wächst, während sie gepackt wird:** Das Änderungsdatum muss *vor* dem Lesen
   genommen werden, sonst trägt die Archivdatei das neue Datum mit altem Inhalt und Regel 1 hält
   sie für aktuell. Test in Task 3 (Datum ändert sich nach dem Spiegeln → nächster Lauf vergleicht
   neu).
3. **Archiv nicht beschreibbar oder Platte voll:** die Upload-Datei bleibt liegen, Zeile `NOT
   ARCHIVED`, rc 2, die Events sind trotzdem drin. Test in Task 4.
4. **Eine kaputte `.xz` im Archiv** (von Hand beschädigt): `LZMAError` wird zur Meldung, die
   übrigen Dateien laufen weiter. Test in Task 3.
5. **Zwei verschiedene Uploads mit gleichem Namen** (zwei `conversations-000.zip` aus zwei
   Exporten): beide bleiben, unterschieden durch die Prüfsumme. Test in Task 2.

---

### Task 1: `[archive]` in der Konfiguration

**Files:**
- Modify: `spine/config.py` (`_TOP_LEVEL_KEYS`, neue `ArchiveConfig`, `Config.archive`,
  `load_config`)
- Modify: `spine.toml.example` (auskommentierter Block `# [archive]` vor `# [app]`)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class ArchiveConfig: path: str; level: int = 6` in
  `spine/config.py`; `Config.archive: ArchiveConfig | None = None`. `path` ist schon verankert
  (`_anchor` gegen den Ordner der `spine.toml`, wie `db`).

- [ ] **Step 1: Tests schreiben**

```python
def test_archive_absent_is_none(tmp_path):
    assert load_config(toml(tmp_path, 'db = "x.db"\n')).archive is None

def test_archive_path_is_anchored_and_level_defaults_to_6(tmp_path):
    cfg = load_config(toml(tmp_path, '[archive]\npath = "knowledge/archive"\n'))
    assert cfg.archive == ArchiveConfig(path=str(tmp_path / "knowledge/archive"), level=6)

def test_archive_level_is_read(tmp_path):
    cfg = load_config(toml(tmp_path, '[archive]\npath = "/a"\nlevel = 9\n'))
    assert cfg.archive.level == 9 and cfg.archive.path == "/a"

@pytest.mark.parametrize("body, message", [
    ('archive = "x"\n', "[archive] must be a table"),
    ('[archive]\nlevel = 6\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = " "\n', "[archive] path must be a non-empty string"),
    ('[archive]\npath = "a"\nlevel = 10\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevel = true\n', "[archive] level must be an integer from 0 to 9"),
    ('[archive]\npath = "a"\nlevle = 6\n', "[archive]: unknown key(s)"),
])
def test_archive_errors(tmp_path, body, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(toml(tmp_path, body))
```

(`toml` aus `tests/cli_helpers.py` oder der Helfer, den `tests/test_config.py` schon nutzt.)

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `uv run --with pytest pytest tests/test_config.py -q -k archive`
Expected: FAIL (`ArchiveConfig` fehlt / `unknown top-level key(s)`)

- [ ] **Step 3: Umsetzen**

`"archive"` in `_TOP_LEVEL_KEYS`, `_ARCHIVE_KEYS = frozenset({"path", "level"})`, eine
`_parse_archive(a, config_dir) -> ArchiveConfig` im Stil von `_parse_enrich`; die Fehlertexte
genau wie in den Tests. `load_config`s Docstring nennt `[archive]`. In `spine.toml.example`:

```toml
# Keep every raw file Spine reads, packed with xz (the app's "Alle Rohdaten behalten"):
# uploads before they are removed, Claude Code folders mirrored. Spine never deletes there.
# [archive]
# path = "knowledge/archive"   # relative to this file
# level = 6                    # xz preset 0-9
```

- [ ] **Step 4: Tests laufen**

Run: `uv run --with pytest pytest tests/test_config.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/config.py spine.toml.example tests/test_config.py
git commit -m "feat(config): [archive] table for the raw-file archive"
```

---

### Task 2: `Archive.keep` für Uploads

**Files:**
- Create: `spine/archive.py`
- Test: `tests/test_archive.py`

**Interfaces:**
- Produces:
  - `class Archive: def __init__(self, root: Path, level: int = 6)` — `root` ist der Archivordner
    (wird bei Bedarf angelegt, `parents=True`).
  - `Archive.keep(self, fmt: str, file: Path) -> bool` — legt `file` als
    `<root>/<fmt>/<sha12>-<file.name>.xz` ab; `False`, wenn dort schon eine Datei `<sha12>-*.xz`
    liegt (nichts geschrieben), sonst `True`. `sha12` = erste 12 Hex-Zeichen von SHA-256 des
    Inhalts. Wirft `OSError` (und `lzma.LZMAError`) an den Aufrufer.
  - `_write_xz(src: Path, dest: Path, level: int, mtime_ns: int | None) -> None` (Modulfunktion):
    packt `src` im Strom (Blöcke von 1 MiB) in eine temporäre Datei im Ordner von `dest`
    (Name beginnt mit `.`, endet auf `.tmp`), `flush` + `os.fsync`, `os.replace` auf `dest`; mit
    `mtime_ns` danach `os.utime(dest, ns=(mtime_ns, mtime_ns))`. Bei einem Fehler wird die
    temporäre Datei entfernt und der Fehler weitergeworfen. Task 3 nutzt sie.

- [ ] **Step 1: Tests schreiben** (`tests/test_archive.py`)

```python
def test_keep_writes_packed_copy_named_by_hash(tmp_path):
    src = tmp_path / "in" / "claude-export-2026-11-17.json"; src.parent.mkdir()
    src.write_bytes(b'[{"uuid": "a"}]')
    assert Archive(tmp_path / "arc").keep("claude-chat", src) is True
    [kept] = (tmp_path / "arc" / "claude-chat").iterdir()
    sha12 = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    assert kept.name == f"{sha12}-claude-export-2026-11-17.json.xz"
    assert lzma.decompress(kept.read_bytes()) == src.read_bytes()
    assert src.exists()                                   # keep never removes the source

def test_keep_same_content_twice_writes_once(tmp_path):
    a = _file(tmp_path, "a/conversations-000.zip", b"same")
    b = _file(tmp_path, "b/other-name.zip", b"same")
    arc = Archive(tmp_path / "arc")
    assert arc.keep("claude-chat-export", a) is True
    assert arc.keep("claude-chat-export", b) is False
    assert len(list((tmp_path / "arc" / "claude-chat-export").iterdir())) == 1

def test_keep_same_name_other_content_keeps_both(tmp_path):          # Review Focus 5
    arc = Archive(tmp_path / "arc")
    arc.keep("claude-chat-export", _file(tmp_path, "a/conversations-000.zip", b"one"))
    arc.keep("claude-chat-export", _file(tmp_path, "b/conversations-000.zip", b"two"))
    assert len(list((tmp_path / "arc" / "claude-chat-export").glob("*-conversations-000.zip.xz"))) == 2

def test_keep_leaves_no_temp_file_when_writing_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "fsync", _raise(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        Archive(tmp_path / "arc").keep("hermes", _file(tmp_path, "in/session_export_1.jsonl", b"x"))
    assert list((tmp_path / "arc" / "hermes").iterdir()) == []
```

(`_file(tmp_path, rel, data)` und `_raise(exc)` sind kleine Helfer in der Testdatei.)

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `uv run --with pytest pytest tests/test_archive.py -q`
Expected: FAIL (`ModuleNotFoundError: spine.archive`)

- [ ] **Step 3: `spine/archive.py` mit `Archive`, `keep`, `_write_xz` umsetzen**

Prüfsumme im Strom (`hashlib.sha256`, 1-MiB-Blöcke). Der Vergleich auf schon vorhanden ist ein
`glob(f"{sha12}-*.xz")` im Formatordner. Modul-Docstring: was das Archiv ist und dass Spine dort
nie löscht.

- [ ] **Step 4: Tests laufen**

Run: `uv run --with pytest pytest tests/test_archive.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/archive.py tests/test_archive.py
git commit -m "feat(archive): keep an upload packed, same content once"
```

---

### Task 3: `Archive.mirror` für Ordner am Ort (Claude Code)

**Files:**
- Modify: `spine/archive.py`
- Test: `tests/test_archive.py`

**Interfaces:**
- Consumes: `_write_xz` aus Task 2.
- Produces:
  - `@dataclass class MirrorResult: n_files: int = 0; n_archived: int = 0; failed: list[tuple[str, str]]`
    (`failed`: `(str(pfad), grund)`; `default_factory=list`).
  - `Archive.mirror(self, fmt: str, root: Path, progress: Callable[[int, int, str], None] | None = None) -> MirrorResult`
    — spiegelt alle regulären Dateien unter `root` nach `<archive>/<fmt>/<Ankerpfad>.xz`.
    `progress(i, n, ankerpfad)` wird für jede Datei aufgerufen, die geschrieben oder ersetzt wurde
    (`i` = Position unter allen `n` Dateien). `n_archived` zählt diese Dateien.
  - `anchor(root: Path) -> Path` (Modulfunktion): der Ordner, gegen den relativ gerechnet wird —
    `root.parent`, wenn `root` direkt eine `*.jsonl` enthält (ein einzelner Projektordner), sonst
    `root`.

**Regeln** (aus der Spec, hier nur die festgelegten Werte): Hauptdatei `<rel>.xz`; datierte
Fassung `<rel>.<YYYYMMDDTHHMMSS>.xz` (UTC, Änderungsdatum der umbenannten Hauptdatei; ist der Name
belegt, `-2`, `-3` … vor `.xz`), erkannt per `re.fullmatch(re.escape(name) + r"\.\d{8}T\d{6}(-\d+)?\.xz", ...)`.
`os.stat` der Quelle **vor** dem Lesen; geschrieben wird mit diesem `st_mtime_ns`. Reihenfolge je
Datei:

1. Hauptdatei da und `st_mtime_ns` gleich → nichts.
2. Keine Fassung → packen.
3. Quelle gleich einer Fassung oder ihr Anfang → nichts.
4. Eine Fassung ist Anfang der Quelle → diese Fassung an ihrem Platz ersetzen.
5. Sonst → Hauptdatei in datierte Fassung umbenennen, Quelle wird Hauptdatei.

Vergleich als Modulfunktion `_relation(src: Path, packed: Path) -> str` mit den Werten `"same"`,
`"src_is_prefix"`, `"packed_is_prefix"`, `"diverged"`: liest `src` und `lzma.open(packed)` im
Gleichschritt in Blöcken, bis eine Seite endet.

Übersprungen werden: Symlinks (kein Folgen, `os.walk(followlinks=False)`, `lstat`), alles unter
dem Archivordner selbst, falls er unter `root` liegt, und temporäre Dateien des Archivs. Ein
`OSError` oder `lzma.LZMAError` bei einer Datei kommt in `failed` (Grund wie
`spine.ingest._rejection_reason`), die übrigen Dateien laufen weiter; ist `root` selbst nicht
lesbar, ist das ein einziger Eintrag in `failed`.

- [ ] **Step 1: Tests schreiben** (Fixture: ein Baum unter `tmp_path/"projects"` mit
  `-Users-x-proj/s1.jsonl`, `-Users-x-proj/s1/subagents/a.jsonl`, `-Users-x-proj/s1/tool-results/t.json`,
  `-Users-x-proj/img.jpg`)

```python
def test_mirror_copies_every_file_under_the_anchor(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    r = arc.mirror("claude-code", root)
    assert r.n_files == 4 and r.n_archived == 4 and r.failed == []
    out = tmp_path / "arc" / "claude-code" / "-Users-x-proj"
    assert lzma.decompress((out / "s1.jsonl.xz").read_bytes()) == (root / "-Users-x-proj/s1.jsonl").read_bytes()
    assert (out / "s1/subagents/a.jsonl.xz").exists() and (out / "img.jpg.xz").exists()

def test_mirror_of_a_project_folder_anchors_at_its_parent(tmp_path):
    root = _projects(tmp_path)
    Archive(tmp_path / "arc").mirror("claude-code", root / "-Users-x-proj")
    assert (tmp_path / "arc/claude-code/-Users-x-proj/s1.jsonl.xz").exists()

def test_unchanged_file_is_not_rewritten(tmp_path):                 # rule 1
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    assert arc.mirror("claude-code", root).n_archived == 0

def test_grown_session_replaces_its_version(tmp_path):              # rule 4
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    s1 = root / "-Users-x-proj/s1.jsonl"; _append(s1, b'{"more": 1}\n')
    assert arc.mirror("claude-code", root).n_archived == 1
    out = tmp_path / "arc/claude-code/-Users-x-proj"
    assert lzma.decompress((out / "s1.jsonl.xz").read_bytes()) == s1.read_bytes()
    assert sorted(p.name for p in out.glob("s1.jsonl*.xz")) == ["s1.jsonl.xz"]
    assert (out / "s1.jsonl.xz").stat().st_mtime_ns == s1.stat().st_mtime_ns

def test_rewritten_file_keeps_the_old_version_dated(tmp_path):      # rule 5
    ...  # s1 overwritten with other bytes → s1.jsonl.xz (new) + s1.jsonl.<YYYYMMDDTHHMMSS>.xz (old)

def test_older_copy_from_a_second_root_changes_nothing(tmp_path):   # rule 3
    ...  # root A has s1 grown, root B has its prefix under the same anchor path:
         # mirror A, mirror B, mirror A again → one file s1.jsonl.xz holding A's content,
         # second and third run n_archived == 0

def test_two_roots_with_diverged_copies_do_not_swap(tmp_path):      # rules 3+5
    ...  # A and B diverge: after A, B, A, B exactly two versions, and runs 3 and 4 archive 0

def test_deleted_source_stays_in_the_archive(tmp_path): ...
def test_archive_inside_the_root_is_skipped(tmp_path): ...          # Review Focus 1
    # arc = Archive(root / "archive"); mirror twice; nothing under claude-code/archive/
def test_symlinks_are_not_followed(tmp_path): ...
def test_changed_mtime_after_mirror_is_compared_again(tmp_path): ... # Review Focus 2
    # os.utime the source to a new time without changing bytes → rule 3, n_archived == 0,
    # and the run after that still compares (no crash, no new version)
def test_broken_xz_is_reported_and_others_go_on(tmp_path): ...    # Review Focus 4
    # overwrite s1.jsonl.xz with b"junk", change s1's mtime → failed has s1, others fine
def test_progress_names_written_files(tmp_path): ...
    # calls == [(i, 4, "-Users-x-proj/…"), …] for the four files, sorted by path
```

Die mit `...` angedeuteten Tests schreibt der Umsetzer aus dem Kommentar; ihre Assertions sind
dort festgelegt.

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `uv run --with pytest pytest tests/test_archive.py -q`
Expected: die neuen Tests FAIL (`mirror` fehlt), die aus Task 2 PASS

- [ ] **Step 3: `mirror`, `anchor`, `_relation`, `MirrorResult` umsetzen**

Dateien sortiert nach Ankerpfad, damit `progress` und Tests stabil sind. Packen nacheinander
(kein Thread-Pool in diesem Schritt; das bleibt eine spätere Optimierung).

- [ ] **Step 4: Tests laufen**

Run: `uv run --with pytest pytest tests/test_archive.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/archive.py tests/test_archive.py
git commit -m "feat(archive): mirror a folder read in place, with versions"
```

---

### Task 4: Ingest und CLI archivieren

**Files:**
- Modify: `spine/ingest.py` (`IngestSummary`, `ingest_path`)
- Modify: `spine/cli.py` (`_ingest_entries`)
- Test: `tests/test_ingest.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `Archive`, `Archive.keep`, `Archive.mirror`, `MirrorResult` (Tasks 2–3);
  `Config.archive` (Task 1).
- Produces:
  - `IngestSummary.n_archived: int = 0` (in `COUNTS` nach `n_removed`; `counts_line` druckt es nur,
    wenn > 0, wie `n_removed`) und `IngestSummary.unarchived: list[tuple[str, str]]` (von `add`
    angehängt).
  - `ingest_path(path, *, source, log, strict=False, now=None, archive: Archive | None = None)`.

**Verhalten:**
- `ingest_path`: Für ein `consume`-Format mit `archive` wird vor `file.unlink()`
  `archive.keep(source, file)` aufgerufen. `OSError`/`lzma.LZMAError` → `(str(file), grund)` in
  `unarchived`, Datei bleibt, weiter mit der nächsten. Sonst `n_archived += 1` (auch wenn `keep`
  `False` liefert: die Datei ist archiviert), dann wie heute löschen. Ohne `archive` und für
  Formate ohne `consume` ändert sich nichts.
- `_ingest_entries`: `archive = Archive(Path(cfg.archive.path), cfg.archive.level)` wenn
  `args._config` ein `[archive]` hat, sonst `None`; an `ingest_path` übergeben. Je Eintrag nach den
  `NOT REMOVED`-Zeilen: `    NOT ARCHIVED <datei>: <grund>` je `unarchived`.
- Danach, nur mit `archive` und nur wenn ein Eintrag ein Format ohne `consume` hat und sein Pfad
  ein Ordner ist: Zeile `--- archive ---`, dann je solchem Eintrag `archive.mirror(format,
  Path(path), progress)` mit `progress` = `print(f"[{i}/{n}] {anker} -> archived")` (Spalte 0,
  damit die App sie als Zähler liest), dann `  [{format}] {path}: n_files={r.n_files}
  n_archived={r.n_archived}` und `    NOT ARCHIVED <datei>: <grund>` je `failed`. Die Zahlen gehen
  in `total.n_archived`/`total.unarchived`. Eine einzelne Claude-Code-Datei (`spine ingest
  <datei>.jsonl`) wird nicht gespiegelt.
- `TOTAL`-Zeile wie heute (nach dem Archiv-Abschnitt). Rückgabe: erster Wert 2, wenn
  `total.n_rejected` **oder** `total.unarchived`, sonst 0.

- [ ] **Step 1: Tests schreiben**

```python
# tests/test_ingest.py
def test_consumed_file_is_archived_before_it_is_removed(tmp_path):
    src = copy_to(tmp_path / "in", BASE)                      # perplexity consumes
    s = ingest_path(src, source="perplexity", log=EventLog(tmp_path / "db"), now=NOW,
                    archive=Archive(tmp_path / "arc"))
    assert s.n_archived == 1 and s.n_removed == 1 and not src.exists()
    [kept] = (tmp_path / "arc" / "perplexity").iterdir()
    assert lzma.decompress(kept.read_bytes()) == BASE.read_bytes()

def test_file_that_cannot_be_archived_stays(tmp_path, monkeypatch):   # Review Focus 3
    src = copy_to(tmp_path / "in", BASE)
    monkeypatch.setattr(Archive, "keep", _raise(OSError(28, "No space left on device")))
    s = ingest_path(src, source="perplexity", log=EventLog(tmp_path / "db"), now=NOW,
                    archive=Archive(tmp_path / "arc"))
    assert src.exists() and s.n_removed == 0 and s.n_new == 4
    assert s.unarchived == [(str(src), "OSError: [Errno 28] No space left on device")]

def test_without_archive_nothing_changes(tmp_path): ...   # n_archived == 0, counts_line has no n_archived

# tests/test_cli.py
def test_ingest_with_archive_mirrors_claude_code_and_prints_section(tmp_path, capsys):
    # spine.toml: [archive] path = "arc"; [[knowledge]] claude-code at a copy of
    # tests/fixtures/claude_code; perplexity folder with BASE
    assert main(["ingest", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    assert "--- archive ---" in out and re.search(r"^\[1/\d+\] .+ -> archived$", out, re.M)
    assert (tmp_path / "arc" / "claude-code").is_dir() and (tmp_path / "arc" / "perplexity").is_dir()

def test_ingest_without_archive_prints_no_archive_section(tmp_path, capsys): ...
def test_unarchived_file_ends_with_rc_2(tmp_path, capsys, monkeypatch): ...
    # Archive.keep raises → rc 2, a line "    NOT ARCHIVED <file>: OSError: …", the file still there
def test_one_off_single_claude_code_file_is_not_mirrored(tmp_path): ...
def test_one_off_upload_is_archived_when_config_has_archive(tmp_path): ...
    # spine ingest <perplexity file> --source perplexity --config <toml with [archive]>
    # → file gone, one .xz under arc/perplexity
```

(`_raise(exc)` wie in `tests/test_archive.py`: eine Funktion, die `exc` wirft; in beiden
Testdateien lokal oder in `tests/helpers.py`.)

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `uv run --with pytest pytest tests/test_ingest.py tests/test_cli.py -q -k archiv`
Expected: FAIL (`unexpected keyword argument 'archive'`)

- [ ] **Step 3: `ingest_path` und `_ingest_entries` wie oben umsetzen**

Docstrings von `ingest_path` und `_ingest_entries` um das Archiv ergänzen (wann archiviert, was
bei einem Fehler bleibt, rc).

- [ ] **Step 4: Ganze Kern-Suite**

Run: `uv run --with pytest pytest -q tests/test_ingest.py tests/test_cli.py tests/test_archive.py tests/test_config.py`
Expected: PASS (bestehende Tests, die `IngestSummary`-Felder oder `COUNTS` aufzählen, an die neuen
Felder anpassen)

- [ ] **Step 5: Commit**

```bash
git add spine/ingest.py spine/cli.py tests/test_ingest.py tests/test_cli.py
git commit -m "feat(ingest): archive uploads before removal, mirror in-place folders"
```

---

### Task 5: App — Karte „Rohdaten“ und Abschnitt im Fortschritt

**Files:**
- Modify: `spine_app/queries/settings.py` (`SettingsView`, `read_settings`)
- Modify: `spine_app/web/settings_routes.py` (`SECTIONS`, `CARDS`, neue Route)
- Modify: `spine_app/web/templates/settings.html` (neue Karte nach „Quellen“)
- Modify: `spine_app/web/routes.py` (`SECTION_LABELS`)
- Test: `tests/test_app_settings_web.py`, `tests/test_app_web.py` (bzw. wo `run_bar` getestet wird)

**Interfaces:**
- Consumes: `[archive]` aus Task 1.
- Produces:
  - `SettingsView.archive_path: str | None` — `path` aus `[archive]` wie geschrieben, `None` ohne
    Tabelle; `SettingsView.archive_size: int | None` — Summe der Dateigrößen unter dem verankerten
    Pfad in Bytes, `None` ohne Tabelle oder wenn der Ordner fehlt. (Beide mit Standardwert, damit
    `locked` ohne sie auskommt.)
  - `POST /settings/archive`, Formularfeld `keep` (Checkbox, Wert `on`).
  - `SECTION_LABELS["archive"] = "Rohdaten sichern"`.

**Verhalten:**
- `keep=on`: gibt es keine Tabelle `[archive]`, schreibt die Route `[archive]` mit
  `path = "knowledge/archive"` (über `edit_config`) und legt den verankerten Ordner an; eine
  vorhandene Tabelle bleibt unverändert (auch ein eigener `path`/`level`). Ohne `keep`: die Tabelle
  wird entfernt, das Archiv auf der Platte bleibt. Redirect `?saved=archive#archive`.
- Karte `card("archive", "Rohdaten", "an" if view.archive_path else "aus")`: Checkbox „Alle
  Rohdaten behalten“ (angehakt, wenn `archive_path`), Knopf „Speichern“. Hilfe (`div.help`):
  „Spine legt jede eingelesene Datei gepackt im Archiv ab, bevor es sie löscht, und spiegelt die
  Claude-Code-Ordner ganz. Aus dem Archiv löscht Spine nie etwas, auch nicht beim Löschen eines
  Chats.“ Mit Haken zusätzlich eine Zeile mit Ordner und Größe („`knowledge/archive` · 308 MB“;
  ganze MB, unter 1 MB „unter 1 MB“). Ohne Haken der Satz: „Solange der Haken aus ist, kommen
  eingelesene Uploads nicht ins Archiv; sie sind danach gelöscht.“

- [ ] **Step 1: Tests schreiben**

```python
def test_archive_card_switches_the_table(client, inst):
    inst.config_path.write_text(SOURCE, encoding="utf-8")
    page = _page(client)
    assert _states(page)["archive"] == "aus" and 'name="keep"' in _card(page, "archive")
    r = client.post(f"{BASE}/settings/archive", data={"keep": "on"}, headers=OWN)
    assert r.status_code == 303 and r.headers["Location"] == "/settings?saved=archive#archive"
    cfg = load_config(inst.config_path)
    assert cfg.archive.path == str(inst.config_path.parent / "knowledge/archive")
    assert (inst.config_path.parent / "knowledge/archive").is_dir()
    assert _states(_page(client))["archive"] == "an"
    r = client.post(f"{BASE}/settings/archive", data={}, headers=OWN)
    assert load_config(inst.config_path).archive is None
    assert (inst.config_path.parent / "knowledge/archive").is_dir()        # archive stays

def test_archive_card_keeps_a_hand_written_path_and_level(client, inst): ...
    # '[archive]\npath = "/x/arc"\nlevel = 9\n' + keep=on → lines unchanged
def test_archive_card_shows_folder_and_size(client, inst): ...
    # a 2_000_000-byte file under knowledge/archive → card shows "knowledge/archive" and "2 MB"
def test_run_bar_labels_the_archive_section(): ...
    # a running ingest job whose last section line is "--- archive ---" and counter "[3/10] …"
    # → text == "Rohdaten sichern: 3 von 10"
```

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `uv run --extra app --with pytest pytest tests/test_app_settings_web.py tests/test_app_web.py -q -k archive`
Expected: FAIL

- [ ] **Step 3: Umsetzen** (Route im Stil von `save_author`; `_edit` und `saved` wiederverwenden)

- [ ] **Step 4: App-Suite**

Run: `uv run --extra app --with pytest pytest tests/ -q -k app`
Expected: PASS (Tests, die `CARDS`/`SECTIONS` oder die Reihenfolge der Karten aufzählen,
anpassen)

- [ ] **Step 5: Commit**

```bash
git add spine_app/queries/settings.py spine_app/web/settings_routes.py spine_app/web/templates/settings.html spine_app/web/routes.py tests/test_app_settings_web.py tests/test_app_web.py
git commit -m "feat(app): card Rohdaten switches the raw-file archive"
```

---

### Task 6: Doku und volle Suite

**Files:**
- Modify: `docs/sources.md` (Absatz „Keeping the raw files“ nach der Tabelle)
- Modify: `docs/app.md` (Abschnitt „The settings“: die Karte „Rohdaten“)
- Modify: `docs/deleting.md` (ein Satz: ein gelöschter Chat bleibt im Archiv)
- Modify: `docs/architecture.md` (Rezept zum Korrigieren eines Chats, Zeile ~590: die Rohdateien
  liegen im Archiv, falls `[archive]` an war)

**Inhalt (englisch):** was `[archive]` tut (Uploads vor dem Löschen, Claude-Code-Ordner ganz, mit
Fassungen `<name>.<YYYYMMDDTHHMMSS>.xz`), wo es liegt, dass Spine dort nie löscht, wie man eine
Datei herausholt (`xz -dk <datei>.xz`) und erneut einliest (entpackt in den Ordner des Formats
legen), dass zwei dauerhaft überlappende Claude-Code-Einträge bei jedem Lauf zusätzlich entpacken,
und dass der erste Lauf mit Haken einen großen Claude-Code-Ordner einige Minuten packt.

- [ ] **Step 1: Doku schreiben**

- [ ] **Step 2: Volle Suite**

Run: `uv run --extra app --with pytest pytest -q`
Expected: PASS, keine übersprungenen App-Tests wegen fehlendem pytest

- [ ] **Step 3: Commit**

```bash
git add docs/sources.md docs/app.md docs/deleting.md docs/architecture.md
git commit -m "docs: the raw-file archive"
```
