# spine-Refactoring, Stufe 1: Fehler und Doku – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Kaputte Eingaben enden mit Meldung und rc 2 statt mit einem Traceback, ein abgelehnter
Export fällt im cron auf, die Testlücken des Komplett-Reviews sind zu, die Migrationsreste weg, und
die Doku beschreibt, was der Code tut.

**Architecture:** Keine neue Struktur. `ingest_path` macht jede Ausnahme beim Lesen und Parsen einer
Datei zu deren Ablehnung; `_ingest_entries` meldet Ablehnungen, wie `_intake_enricher` Warnungen
meldet: Der Befehl läuft weiter und endet mit rc 2. `import_jsonl` nennt zu jedem Fehler die Zeile,
`validate_event` prüft auch `ts`, `ingested_at` und `meta` (die Felder außerhalb des ID-Hashs) und
scheitert an Werten falschen Typs mit einer Meldung, `spine export` lehnt eine fehlende Datenbank und ein unschreibbares
Ziel ab, `OpenAIChatClient.complete` gibt nur ganze Zahlen als Token weiter. Der Rest sind Tests,
Löschungen und Doku.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek, pytest.

**Spec:** `docs/superpowers/reviews/2026-11-13-spine-komplett-review.md`: §1 (F1–F6), §3
(Migrationsreste), §4 („Lücken“), §5, §6, §8 Schritt 1. Zeilenangaben dort gelten für 8fd3abb; der
Code ist seitdem unverändert.

**Arbeitszweig:** `claude/spine-refactoring-9ab656` (Worktree `.claude/worktrees/spine-refactoring-9ab656`),
abgezweigt von `v2/develop` = 4b8152f. Gearbeitet wird nur im Worktree; gemergt und gepusht nur mit
OK des Nutzers.

## Entscheidungen des Nutzers (2026-11-13)

1. **rc 2, wenn das Einlesen Dateien abgelehnt hat: ja.** Die guten Dateien werden trotzdem
   eingelesen; der Lauf meldet die Ablehnungen und endet mit rc 2, damit cron es merkt. Laut
   scheitern heißt rc 2 mit Meldung, nie ein Traceback.
2. **`provider` wird in jedem `[[sink]]` Pflicht** – in Stufe 3. F7 entfällt damit hier.
3. **Claude-Code-Artefakte: dokumentieren und den linearen Fall per Test festnageln.** Auf einer
   SSOT-Kopie vom September forkt keines von 134 Artefakten.
4. **Alle vier Stufen laufen ohne Halt durch;** Merge nach `v2/develop` und Push nur mit OK.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- **rc beim Einlesen:** `_ingest_entries` gibt `(rejected, rc)` zurück – `rejected` 2 nach einer
  Ablehnung, sonst 0; `rc` 2 bei Abbruch (Fehlkonfiguration, `--strict`), sonst `None` – nach dem
  Muster von `_intake_enricher` (`warned`, `rc`). `ingest`, `ingest --enrich` und `run` (auch mit
  `--enrich`) machen nach Ablehnungen weiter und enden mit `max(…, rejected)`.
- **`--strict` bleibt:** Die erste Ablehnung bricht ab (`strict abort [<source> <path>]: <reason>`).
- **Die Meldung sind die `REJECTED`-Zeilen** und `n_rejected` in `TOTAL` (keine `WARNING`-Zeile);
  das Laufprotokoll bekommt `details["ingest"]["rejected"]` = `[[path, reason], …]`, immer da. Beides
  wie `FAILED`/`failed` bei der Anreicherung.
- **Grund einer Ablehnung:** bei `NormalizationError` deren Text wie bisher, sonst `<Typ>: <Meldung>`
  (ohne Meldung nur `<Typ>`, wie `enricher.py` mit `str(exc) or type(exc).__name__`); mit `strict` wird
  daraus `NormalizationError(<Grund>)`. Abgefangen wird nur um Lesen, `detect`, `parse` und
  `build_events`; ein Datenbankfehler beim `append` bleibt ein Fehler.
- **Ein `--error-log`, das sich nicht schreiben lässt** (Ordner fehlt), bricht den Befehl wie ein
  strict abort ab: `ingest: cannot write the error log: <OSError>`, rc 2, statt eines Tracebacks.
- **`import_jsonl` liest binär und dekodiert je Zeile**, damit auch ein Kodierungsfehler seine Zeile
  bekommt. Meldungen: `cannot read <path>: <OSError>`, `line N: not a JSON object`,
  `line N: missing key '<key>'`, `line N: <Text der NormalizationError>`, sonst `line N: <Typ>: <Meldung>`.
- **`validate_event` prüft auch die Felder außerhalb des Hashs** (`ts`, `ingested_at`, `meta`): Dort
  sieht die ID-Prüfung des Imports keine Änderung, und `meta: null` bräche erst den nächsten Sync.
  Auf der SSOT-Kopie `knowledge/spine-new.db` (15138 Events) trifft keine neue Prüfung.
- **`spine export` lehnt eine Datenbank ab, die es nicht gibt,** statt eine leere anzulegen: Ein Backup
  aus dem falschen Verzeichnis wäre sonst still leer. `stats`, `docs`, `sync` bleiben, wie sie sind.
- **Token:** nur `int`, nicht `bool`; ist `usage` kein Objekt, sind beide `None`.
- **Der Korrekturweg (F3):** „`spine delete` und neu einlesen“ (Review) geht nicht – die Löschliste
  hält den Chat für immer heraus, das Einlesen zählt ihn als `n_deleted`. Ein Neuaufbau aus den
  Quell-Exporten verlöre die Löschliste und die Claude-Code-Sitzungen, die es nach etwa 30 Tagen nicht
  mehr gibt. Der Weg über den Dump: exportieren, alle Zeilen des Chats (`document_id`) aus dem Dump
  nehmen (jede Zeile wird für sich geprüft, keine Kette läuft über einen Chat hinaus), in eine frische
  Datenbank importieren (Löschliste und alle anderen Chats kommen mit), die Quelldateien des Chats mit
  dem reparierten Normalizer neu einlesen. In einer Kopie nachgeprüft (Dump 11 → 5 Zeilen, Import mit
  Löschliste, der Chat kommt zurück). Der genaue Text steht in Task 8.
- **F4-Docstrings:** `build_events` und `RawEvent` stimmen schon; `RawEvent` bekommt nur den Satz,
  dass `key` in der Datei eindeutig sein muss.
- **Ein bloßes `[sink]`** fällt unter die allgemeine Prüfung (`[[sink]] must be a table (use `[[sink]]`
  with a `name`)`), festgenagelt von einem umbenannten Test; `require_tags` ist ein gewöhnlicher
  unbekannter Schlüssel. Vom Tagger-Test in `test_cli_enrich.py` bleibt der `allow_abbrev`-Teil.
- **Artefakte** werden in `docs/sources.md` beschrieben (die einzige Seite über die Quellen), dazu ein
  Kommentar an `child_anchor[u] = first_key`.
- **Ablage der Doku:** ein `sed` über das Repo außer dem Review und diesem Plan, zwei Links in
  `docs/*.md` und eine Zeile der V2-Spec von Hand. V1-Pläne, die `docs/STATE.md` in ihren Schritten
  nennen, bleiben so. Honcho geht nur aus dem README; `docs/extending.md` behält es als Beispiel für
  ein anderes Speichermodell.
- **`tests/helpers.py` entsteht hier** mit dem Helfer für die Latin-1-Datei, den drei Testdateien
  brauchen; Stufe 4 baut die Datei aus.
- **Reihenfolge:** F6 zuerst, damit jeder neue Test schon mit `Path(__file__)` arbeitet; die Ablage
  der Doku zuletzt, damit die Pfade der früheren Tasks stimmen.

## Nachgeprüft: Abweichungen vom Review

- F3: siehe „Der Korrekturweg“ oben.
- F6: Aus einem anderen Verzeichnis scheitern auf 4b8152f 210 Tests, nicht 18 (913 bestehen); mit den
  Pfaden über `Path(__file__)` bestehen alle 1123 (in einer Kopie probiert).
- F4: Die Docstrings in `schema.py`/`ingest.py` sind nicht veraltet, nur die drei Doku-Stellen.
- §3: Ohne `_NO_SINK_OVERRIDES` und beide Sondermeldungen scheitern in den CLI- und Config-Tests genau
  die vier `require_tags`-Tests (in einer Kopie probiert).
- Echte Daten: Der Claude-Code-Korpus des Haupt-Checkouts (936 Dateien) ergibt keine Ablehnung;
  Export und Import von `knowledge/spine-new.db` ergeben 15138 Events ohne ID-Abweichung. Die übrigen
  Quellen liegen auf dem Mini: Dort kann der erste Lauf mit rc 2 enden – dann soll er das.

## Nicht in dieser Stufe

- F7 (Stufe 3, Entscheidung 2); R1–R8 (Stufen 2–4).
- Der Rest von §3 – toter Code, kleine Duplikate, Namen, doppelte Vorgaben, zwei Stile der
  Fehlermeldungen – und §4 außer den Lücken (Helfer, doppelte Tests, Runner-Fixtures): Stufe 4.
- Ein Befehl, der einen Chat korrigiert (der Weg über den Dump wird nur dokumentiert).
- Ein leerer `[[knowledge]]`-Ordner bleibt rc 0; ein vertipptes `--db` legt bei `stats`, `docs` und
  `sync` weiter eine leere Datenbank an.

## Global Constraints

- Kern ohne Zusatzpakete (Python ≥ 3.11); Tests mit pytest.
- Das SSOT-Schema `events` bleibt unverändert.
- Prompts, Limits und Schwellen gehören in Konfiguration oder Dateien, nicht in den Code.
- Breaking Changes erlaubt (vor v1), aber keine Migrations-Shims und keine Migrationshinweise in Code,
  Kommentaren oder Doku; einen Handgriff sagt man dem Nutzer.
- Laut scheitern: rc 2 mit einzeiliger Meldung, nie ein Traceback; angenommene Eingabe still zu
  ignorieren ist ein Defekt.
- Nie einen `api_key` oder Token ausgeben.
- KISS, YAGNI und DRY werden gewogen, nicht maximiert.
- Code, Kommentare und englische Docs auf Englisch; Specs und Pläne auf Deutsch (Bezeichner und
  Testcode Englisch).
- Toter Code: überflüssig (löschen) oder nicht verdrahtet (verdrahten); vorher alle Aufrufer greppen,
  auch Orchestratoren und Tests.
- Jede Task aktualisiert die Docs, die ihre Änderung betrifft (`docs/*.md`, `README.md`, Docstrings).
- Ein Test, der einen Defekt festnagelt, muss ohne Fix scheitern; ein Test, der heutiges Verhalten
  festnagelt, bekommt einen Mutationsschritt.
- Nie `git add -A` oder `git add .`: In `docs/superpowers/plans/` können ungetrackte Pläne anderer
  Stufen liegen. Jede Task staget ihre Dateien einzeln; was `git mv`/`git rm` getan hat, ist schon
  gestagt.
- Ausgangslage: `python3 -m pytest -q` → 1123 passed in etwa 173 s. Jede Task endet mit der ganzen
  Suite grün und einem Commit: `git commit -m "<Conventional-Commit-Zeile der Task>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

## Review Focus

1. **`spine export` aus dem falschen Verzeichnis** (kein `knowledge/spine.db`, vertipptes `--db`):
   rc 2, `export failed: no database at <path>`, keine leere Datenbank, kein leerer Dump. → Task 3.
2. **Ein erkannter Export falscher Form** (`conversations.json`, dessen zweites Element kein Objekt
   ist; ein Claude-Code-Datensatz mit `message` als String): nur diese Datei abgelehnt
   (`AttributeError: …`), die anderen eingelesen, rc 2. → Task 2.
3. **Eine Dump-Zeile, die JSON, aber kein Objekt ist** (`[1, 2]`, `5`, `"text"`, `null`):
   `import failed: line N: not a JSON object`, rc 2, nichts geschrieben. → Task 3.
4. **Ein Exportpfad in einem fehlenden Ordner:** rc 2, `export failed: …` mit dem Pfad. → Task 3.
5. **Ein Dump mit einem bearbeiteten Feld außerhalb der ID** (`meta: null`, `ingested_at: "later"`):
   der Import scheitert mit Zeilennummer statt später der Sync. → Task 3.

## Dateien

| Datei | Task |
|---|---|
| 16 Testdateien mit `Path("tests/…")` (Liste in Task 1) | 1 |
| `spine/ingest.py`, `tests/helpers.py` (neu), `tests/test_ingest.py` | 2 |
| `spine/cli.py` | 2 (`_ingest_entries`, `_record_ingest`, `_cmd_ingest`, `_cmd_run`), 3 (`_cmd_export`), 6 |
| `spine/schema.py` | 3 (`validate_event`), 8 (Docstring `RawEvent`) |
| `spine/export.py`, `tests/test_schema_finalize.py` | 3 |
| `spine/enrich/llm.py`, `tests/test_enrich_llm.py` | 4 |
| `tests/test_sink_hindsight.py` | 5 |
| `spine/config.py`, `tests/test_config.py` | 6 |
| `spine/normalizer/claude_code.py` (Kommentar), `tests/test_normalizer_claude_code.py` | 7 |
| `tests/test_cli.py` | 1, 2, 3, 6 |
| `tests/test_cli_enrich.py` | 1, 2, 6 |
| `tests/test_import.py` | 1, 3 |
| `README.md` | 3 (Zeile `spine/export.py`), 8 (Zeile `spine/ingest.py`), 9 |
| `docs/architecture.md` | 2, 8, 9 (ein Link) |
| `docs/sources.md` | 2, 7 |
| `docs/extending.md` | 4, 8 |
| `docs/claude-chat-import.md` | 6, 9 (ein Link) |
| `spine/README.md` (löschen) | 8 |
| `docs/STATE.md` (löschen), `docs/specs/`, `docs/plans/`, `docs/knowledge-pipeline-concept.md` (verschieben) | 9 |

---

### Task 1: Fixture-Pfade unabhängig vom Arbeitsverzeichnis (F6)

**Files:** `tests/test_approvals.py`, `test_cli.py`, `test_cli_enrich.py`, `test_delete.py`,
`test_enrich_enricher.py`, `test_enrich_runner.py`, `test_enrich_store.py`, `test_import.py`,
`test_ingest_idempotency.py`, `test_log_deletions.py`, `test_sink_radar.py`, `test_sink_render.py`,
`test_sink_runner.py`, `test_sink_wiki.py`, `test_sink_wiki_home.py`, `test_wiki_chatfile.py`

**Interfaces:**
- Produces: Jede Testdatei findet ihre Fixtures über `Path(__file__).parent / "fixtures" / …`
  (Modulkonstanten wie `FIX`, wie schon in `tests/test_ingest.py`).

- [ ] **Step 1: Den Fehler zeigen**

Run: `W=$(pwd); (cd "$(mktemp -d)" && python3 -m pytest -q "$W/tests")`
Expected: FAIL, `210 failed, 913 passed`

- [ ] **Step 2: Rundreise-Test schärfen** – in `test_export_import_roundtrip_preserves_lineage`
  (`tests/test_import.py`) direkt nach `n, _ = export_jsonl(src, out)`:

```python
    assert n > 0                         # an empty database would pass the comparison below
```

- [ ] **Step 3: Pfade umstellen.** Jedes `Path("tests/fixtures/…")` wird
  `Path(__file__).parent / "fixtures" / …`; in `tests/test_cli.py` werden die zwei TOML-Zeilen
  `path = "tests/fixtures/perplexity"` (in f-Strings) zu `path = "{FIX}"`.

Run: `git grep -n -e 'Path("tests/' -e '"tests/fixtures' -- tests`
Expected: keine Ausgabe

- [ ] **Step 4: Aus einem anderen Verzeichnis und aus dem Repo**

Run: `W=$(pwd); (cd "$(mktemp -d)" && python3 -m pytest -q "$W/tests")`, dann `python3 -m pytest -q`
Expected: beide `1123 passed`

- [ ] **Step 5: Mutation** – `FIX` in `tests/test_import.py` auf `… / "fixtures" / "nope"` setzen.

Run: `python3 -m pytest -q tests/test_import.py::test_export_import_roundtrip_preserves_lineage`
Expected: FAIL an `assert n > 0`; danach zurücksetzen.

- [ ] **Step 6: Commit** `test: fixture paths independent of the working directory` (`git add tests/`)

---

### Task 2: Jede kaputte Datei wird abgelehnt, der Lauf endet mit rc 2 (F1, Entscheidung 1)

**Files:**
- Create: `tests/helpers.py`
- Modify: `spine/ingest.py`, `spine/cli.py`, `docs/architecture.md` („Ingest path“, „Run log“),
  `docs/sources.md`
- Test: `tests/test_ingest.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Consumes: die `FIX`-Konstanten aus Task 1.
- Produces:
  - `tests/helpers.py`, eine Zeile:

```python
LATIN1_REASON = "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc4 in position 2: invalid continuation byte"
```

    und `dir_with_a_latin1_file(tmp_path: Path, *good: Path) -> tuple[Path, Path]` – legt
    `tmp_path / "in"` an, kopiert `good` hinein, schreibt `latin1.md` = `"# Ärger\n".encode("latin-1")`,
    gibt (Ordner, `latin1.md`) zurück.
  - `ingest_path` (Signatur gleich, mit Docstring): Ablehnung `(str(file), reason)` für jede Ausnahme
    aus Lesen, `detect`, `parse` und `build_events` – nur dort abgefangen, nicht um `log.append`.
    `reason` ist `str(exc)` für `NormalizationError`, sonst `f"{type(exc).__name__}: {exc}"`, und
    `type(exc).__name__` allein, wenn `str(exc)` leer ist. Mit `strict=True`
    `raise NormalizationError(reason) from exc`.
  - `--error-log`: Ein `OSError` beim Schreiben wird `_error(args, f"ingest: cannot write the error log: {exc}")`
    (nach `_record_ingest`), der Befehl bricht ab wie bei `--strict`.
  - `_ingest_entries(args, log) -> tuple[int, int | None]` = `(rejected, rc)`, mit Docstring.
  - `_record_ingest`: die Zählwerte wie bisher plus `"rejected"` aus allen Einträgen.
  - `_cmd_ingest` → `rejected` bzw. `max(warned, rejected, _run_enrichment(…))`;
    `_cmd_run` → `max(sync_rc, enrich_rc, warned, rejected)`.

- [ ] **Step 1: Write the failing tests** (BASE = `FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"`, 4 Events)

```python
# tests/test_ingest.py
def test_a_file_that_is_not_utf8_is_rejected_and_the_rest_ingested(tmp_path):
    # folder, latin1 = dir_with_a_latin1_file(tmp_path, BASE); perplexity, now=NOW
    # (s.n_files, s.n_new, s.n_rejected) == (2, 4, 1); s.rejected == [(str(latin1), LATIN1_REASON)]
def test_a_recognized_export_of_the_wrong_shape_is_a_rejection(tmp_path):           # Review Focus 2
    # conversations.json = [*json.loads((FIX_CHATGPT / "linear.json").read_text()), 5]
    # (s.n_new, s.n_rejected) == (0, 1)
    # s.rejected[0][1] == "AttributeError: 'int' object has no attribute 'get'"
def test_an_unexpected_error_in_one_session_rejects_only_that_file(tmp_path):       # Review Focus 2
    # claude-code folder: good.jsonl (copy of fixtures/claude_code/linear.jsonl) and broken.jsonl =
    # json.dumps({"type": "assistant", "sessionId": "s1", "uuid": "a1", "message": "not an object"})
    # s.n_new > 0; s.rejected == [(str(broken), "AttributeError: 'str' object has no attribute 'get'")]
def test_strict_turns_an_unexpected_error_into_a_normalization_error(tmp_path):
    # broken.jsonl alone, strict=True ->
    # pytest.raises(NormalizationError, match=r"^AttributeError: 'str' object has no attribute 'get'$")

# tests/test_cli.py
def test_ingest_with_a_rejected_file_ends_with_rc_2(tmp_path, capsys):
    # main(["ingest", str(folder), "--source", "perplexity", "--db", str(db)]) == 2
    # f"    REJECTED {latin1}: {LATIN1_REASON}" in the output lines
    # last line == "TOTAL n_files=2 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 n_rejected=1"
    # _runs(db)[0]: rc 2 and details["ingest"]["rejected"] == [[str(latin1), LATIN1_REASON]]
def test_run_goes_on_after_a_rejected_file_and_ends_with_rc_2(tmp_path, monkeypatch):
    # [[knowledge]] = folder (perplexity) + _ONE_SINK; cli._build_sink -> FakeSink
    # main(["run", "--config", ...]) == 2; fake.calls >= 1 (the sync ran)
    # (r.command, r.rc) == ("run", 2) and r.details["ingest"]["n_rejected"] == 1
def test_ingest_with_an_unwritable_error_log_fails_with_rc_2(tmp_path, capsys):
    # bad.md = "# not perplexity"; --error-log tmp_path / "no" / "errors.log" -> rc 2
    # last line starts with "ingest: cannot write the error log: "; _runs(db)[0].details["error"]
    # is that line

# tests/test_cli_enrich.py
def test_ingest_enrich_goes_on_after_a_rejected_file(tmp_path, monkeypatch):
    # cfg = _config(tmp_path, f'db = "{db}"\n'); _client(monkeypatch, [AI])
    # main(["ingest", str(folder), "--source", "perplexity", "--enrich", "--config", str(cfg)]) == 2
    # list(_stored(db).values()) == [("ai",)] and _last_run(db).rc == 2
```

Bestehende Tests in `tests/test_cli.py`: `test_cli_ingest_writes_error_log_for_bad_file` und
`test_cli_ingest_all_continues_past_bad_entry` erwarten rc 2; die Testkonstante `_INGEST_COUNTS`
bekommt `"rejected"`.

- [ ] **Step 2: Run to verify they fail**

Run: `python3 -m pytest -q tests/test_ingest.py tests/test_cli.py tests/test_cli_enrich.py`
Expected: FAIL (Tracebacks mit `UnicodeDecodeError`/`AttributeError`; rc 0 statt 2)

- [ ] **Step 3: Implement** die Ablehnung in `ingest_path` und die rc-Komposition in der CLI.

- [ ] **Step 4: Run to verify they pass** – derselbe Befehl → PASS

- [ ] **Step 5: Docs.** `docs/architecture.md`, „Ingest path“: Eine Datei, die nicht gelesen oder
  geparst werden kann (jede Ausnahme), wird abgelehnt (`REJECTED <path>: <reason>`), nichts von ihr
  kommt in die SSOT, die übrigen laufen weiter, und `ingest`/`run` enden nach ihren übrigen Schritten
  mit rc 2 (`--strict`: die erste Ablehnung bricht ab). „Run log“: `ingest` = die TOTAL-Zählwerte plus
  `rejected` als `[path, reason]`-Paare. `docs/sources.md`: ein Satz unter der Tabelle dazu.

- [ ] **Step 6: Gegen echte Daten**

Run: `T=$(mktemp -d); python3 -m spine ingest /Users/me/PycharmProjects/knowledge-pipeline/knowledge/claude-code --source claude-code --db "$T/cc.db"; echo "rc=$?"`
Expected: TOTAL-Zeile mit `n_rejected=0`, dann `rc=0` (2026-11-13: 936 Dateien, 876 übersprungen)

- [ ] **Step 7: Ganze Suite grün, Commit** `fix(ingest): reject any broken file and end the run with rc 2`
  (`spine/ingest.py spine/cli.py tests/ docs/architecture.md docs/sources.md`)

---

### Task 3: Import und Export ohne Traceback; `validate_event`, ID-Abweichung, CLI-Weg (F1, §4)

**Files:**
- Modify: `spine/schema.py` (`validate_event`), `spine/export.py` (`import_jsonl`, `_parse_event`),
  `spine/cli.py` (`_cmd_export`), `README.md` (Zeile `spine/export.py` der Komponententabelle)
- Test: `tests/test_schema_finalize.py`, `tests/test_import.py`, `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `validate_event(ev: Event) -> None`: heutige Meldungen bleiben; `invalid role: {role!r}` und
    `invalid ts_source: {ts_source!r}` auch für nicht hashbare Werte, `ts not ISO8601: {ts!r}` auch für
    Nicht-Strings; neu `ingested_at not ISO8601: {ingested_at!r}` und
    `meta is not an object: {type(meta).__name__}`.
  - `import_jsonl(log, in_path) -> tuple[int, int]` (Signatur gleich): `NormalizationError` für jede
    kaputte Eingabe; geschrieben wird erst nach der Prüfung der ganzen Datei. Die Datei wird binär
    gelesen und je Zeile dekodiert. Die Meldungen:
    - `cannot read {in_path}: {exc}` – ein `OSError` beim Öffnen oder Lesen;
    - `line {n}: not a JSON object` – die Zeile ist JSON, aber kein `dict`;
    - `line {n}: missing key {exc}` – ein `KeyError` (`exc` ist schon `'content'` mit Anführungszeichen);
    - `line {n}: {exc}` – eine `NormalizationError` (z. B. `unknown kind`, `id mismatch on restore`);
    - `line {n}: {type(exc).__name__}: {exc}` – jede andere Ausnahme der Zeile
      (`JSONDecodeError`, `UnicodeDecodeError`, `TypeError`, …).
  - `_cmd_export`: ohne Datenbank (`not Path(db).is_file()`) `export failed: no database at {db}`,
    rc 2, ohne `EventLog` zu öffnen; ein `OSError` beim Schreiben `export failed: {exc}`, rc 2.
    `_cmd_import` bleibt (`import failed: {exc}`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_schema_finalize.py  (replaces test_validate_rejects_bad_prev_id)
@pytest.mark.parametrize("field, value, message", [
    ("source", "", "empty source"),
    ("document_id", "", "empty document_id"),
    ("prev_id", "too-short", "invalid prev_id: 'too-short'"),
    ("role", "system", "invalid role: 'system'"),
    ("role", ["user"], "invalid role: ['user']"),
    ("content", "", "empty content"),
    ("ts_source", "native", "invalid ts_source: 'native'"),
    ("ts_source", ["ingest"], "invalid ts_source: ['ingest']"),
    ("ts", "", "empty ts"),
    ("ts", "yesterday", "ts not ISO8601: 'yesterday'"),
    ("ts", 5, "ts not ISO8601: 5"),
    ("ingested_at", "later", "ingested_at not ISO8601: 'later'"),
    ("meta", None, "meta is not an object: NoneType"),
    ("meta", [], "meta is not an object: list"),
])
def test_validate_rejects_each_bad_field(field, value, message):
    # validate_event(dataclasses.replace(finalize(_raw("Q1"), None, ING), **{field: value}))
    # raises NormalizationError; str(exc) == message

# tests/test_import.py  (each: fresh dst EventLog; afterwards list(dst.read(0)) == [])
def test_import_rejects_an_edited_event(tmp_path):                          # §4: id mismatch
    # _event_line with "content" changed -> match r"^line 1: id mismatch on restore: "
@pytest.mark.parametrize("line", ["[1, 2]", "5", '"text"', "null"])
def test_import_rejects_a_line_that_is_not_an_object(tmp_path, line):       # Review Focus 3
    # str(exc) == "line 1: not a JSON object"
def test_import_names_a_missing_key(tmp_path):
    # event line without "content" -> "line 1: missing key 'content'"
def test_import_rejects_a_field_of_the_wrong_type(tmp_path):
    # "content": 5 -> "line 1: TypeError: normalize() argument 2 must be str, not int"
def test_import_checks_the_fields_outside_the_id(tmp_path):                 # Review Focus 5
    # "meta": None -> "line 1: meta is not an object: NoneType"
    # "ingested_at": "later" -> "line 1: ingested_at not ISO8601: 'later'"
def test_import_of_a_file_that_is_not_utf8(tmp_path):
    # line 1 a valid event, line 2 b"\xc4" -> match r"^line 2: UnicodeDecodeError: "
def test_import_of_a_missing_file(tmp_path):
    # match rf"^cannot read {re.escape(str(path))}: "

# tests/test_cli.py
def test_cli_import_of_an_edited_dump_fails_with_rc_2(tmp_path, capsys):   # §4: the CLI path
    # export BASE (4 lines), change "content" of line 4, import into db2 -> rc 2
    # only output line starts with "import failed: line 4: id mismatch on restore: "; db2 has 0 events
def test_cli_import_of_a_missing_file_fails_with_rc_2(tmp_path, capsys):
    # only line starts with f"import failed: cannot read {tmp_path / 'nope.jsonl'}: "
def test_cli_export_into_a_missing_directory_fails_with_rc_2(tmp_path, capsys):   # Review Focus 4
    # ingest BASE into db first (else "no database at" fires); then
    # out = tmp_path / "no" / "dump.jsonl" -> rc 2; only line starts with "export failed: " and
    # contains str(out)
def test_cli_export_without_a_database_fails_with_rc_2(tmp_path, capsys):         # Review Focus 1
    # --db tmp_path / "none.db" -> rc 2; lines == [f"export failed: no database at {db}"];
    # neither db nor the dump exists afterwards
```

- [ ] **Step 2: Run to verify they fail**

Run: `python3 -m pytest -q tests/test_schema_finalize.py tests/test_import.py tests/test_cli.py`
Expected: FAIL (`TypeError` statt `NormalizationError`; `meta`/`ingested_at` gehen durch; Traceback
bei `export`; rc 0 ohne Datenbank). Die Fälle mit heutigem Verhalten (z. B. `empty source`) bestehen.

- [ ] **Step 3: Implement** `validate_event`, die Zeilenprüfung in `import_jsonl` und `_cmd_export`.

- [ ] **Step 4: Run to verify they pass**

Run: `python3 -m pytest -q tests/test_schema_finalize.py tests/test_import.py tests/test_export.py tests/test_cli.py`
Expected: PASS

- [ ] **Step 5: Mutationen,** je einzeln, danach zurücksetzen:
  1. in `validate_event` die Prüfung `empty source` herausnehmen → genau dieser Fall FAIL;
  2. in `_parse_event` den Vergleich `ev.id != row["id"]` herausnehmen →
     `test_import_rejects_an_edited_event` und `test_cli_import_of_an_edited_dump_fails_with_rc_2`
     FAIL (beide bestehen schon heute).

- [ ] **Step 6: Gegen echte Daten** (V2-Spec §5.8)

Run: `T=$(mktemp -d); cp /Users/me/PycharmProjects/knowledge-pipeline/knowledge/spine-new.db "$T/" && python3 -m spine export "$T/dump.jsonl" --db "$T/spine-new.db" && python3 -m spine import "$T/dump.jsonl" --db "$T/fresh.db"`
Expected: `exported events=15138 deleted=0 -> …`, `imported events=15138 deleted=0 -> …`

- [ ] **Step 7: Docs.** README, Zeile `spine/export.py`: Export und Import sind Sicherung und
  Wiederherstellung in eine frische Datenbank; der Import berechnet jede ID neu und lehnt den ganzen
  Dump ab, wenn eine abweicht (ein bearbeitetes Event lässt sich nicht importieren), nennt zu jedem
  Fehler die Zeile und überspringt Events gelisteter Chats; `export` lehnt eine fehlende Datenbank ab.
  „the only way to correct events under append-only“ entfällt.

- [ ] **Step 8: Ganze Suite grün, Commit**
  `fix(import): line-numbered errors instead of tracebacks; export refuses a missing database`
  (`spine/schema.py spine/export.py spine/cli.py README.md tests/`)

---

### Task 4: Nicht numerische `usage`-Werte des Endpunkts (F2)

**Files:** Modify `spine/enrich/llm.py` (`OpenAIChatClient.complete`, Docstring `Completion`),
`docs/extending.md` (LLM-Provider: `input_tokens`/`output_tokens`); Test `tests/test_enrich_llm.py`

**Interfaces:**
- Produces: `Completion.input_tokens`/`output_tokens` sind immer `int | None`; darauf verlassen sich
  `_Tally` (`spine/enrich/enricher.py`) und `LLMTally` (`spine/wiki/synth.py`).

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("usage, tokens", [
    ({"prompt_tokens": "7", "completion_tokens": 3.5}, (None, None)),
    ({"prompt_tokens": True, "completion_tokens": 3}, (None, 3)),
    ({"prompt_tokens": 7, "completion_tokens": None}, (7, None)),
    ("7 tokens", (None, None)),
    ([7, 3], (None, None)),
])
def test_usage_that_is_not_an_integer_gives_none_tokens(usage, tokens):
    reply = _ok("a")
    reply["usage"] = usage
    client = OpenAIChatClient("http://llm/v1", "m", transport=lambda p: reply)
    assert client.complete(USER, None) == Completion("a", "stop", *tokens)
```

- [ ] **Step 2: Run to verify it fails** – `python3 -m pytest -q tests/test_enrich_llm.py` → FAIL
  (`"7"` wird durchgereicht; `AttributeError` bei `"7 tokens"`)

- [ ] **Step 3: Implement** die Prüfung in `complete`; Docstring `Completion`: „None when it reports
  none or no integer“.

- [ ] **Step 4: Run to verify it passes**

Run: `python3 -m pytest -q tests/test_enrich_llm.py tests/test_enrich_enricher.py tests/test_wiki_synth.py`
Expected: PASS

- [ ] **Step 5: Docs.** `docs/extending.md`: `input_tokens`/`output_tokens` sind ganze Zahlen der API
  oder `None`, nie etwas anderes (sie werden aufsummiert).

- [ ] **Step 6: Ganze Suite grün, Commit** `fix(enrich): pass token counts on only as integers`
  (`spine/enrich/llm.py docs/extending.md tests/test_enrich_llm.py`)

---

### Task 5: Hindsight-Upsert und Builder unter Test (F5)

**Files:** Test `tests/test_sink_hindsight.py` (nur Tests; Vorbild `tests/test_sink_radar.py`)

**Interfaces:**
- Consumes: `HindsightSink(base_url, bank, api_key=None, timeout=120.0, author=None)`,
  `SINK_BUILDERS["hindsight"]`, `SinkDocument(document_id, content, context, timestamp, tags=())`,
  `Branch(fork_doc_id, turns)`, `render_branch`, `author_context`.

- [ ] **Step 1: Write the tests**

```python
@pytest.fixture
def posted(monkeypatch): ...
    # stub hindsight.urllib.request.urlopen; per request record
    # {"url", "method", "auth", "ctype", "body" (parsed JSON), "timeout"}; answer _Resp(200)

def test_upsert_posts_one_item_to_the_banks_memories_with_bearer(posted):
    # HindsightSink("http://h:8888/", "kb", api_key="secret", timeout=7.0).upsert(
    #     SinkDocument("perplexity:a", "transcript", "Title", "2026-01-01T10:00:00+00:00",
    #                  ("ai", "homelab")), async_=True)
    # posted == [{"url": "http://h:8888/v1/default/banks/kb/memories", "method": "POST",
    #             "auth": "Bearer secret", "ctype": "application/json",
    #             "body": {"async": True, "items": [{"content": "transcript",
    #                      "document_id": "perplexity:a", "context": "Title",
    #                      "timestamp": "2026-01-01T10:00:00+00:00", "tags": ["ai", "homelab"]}]},
    #             "timeout": 7.0}]
def test_upsert_leaves_out_what_is_empty(posted):
    # HindsightSink("http://h", "kb").upsert(SinkDocument("perplexity:a", "t", None, None))
    # auth is None; body == {"async": False, "items": [{"content": "t", "document_id": "perplexity:a"}]};
    # timeout == 120.0
def test_upsert_raises_when_hindsight_refuses(monkeypatch):
    # urlopen raises HTTPError 500 -> pytest.raises(urllib.error.HTTPError)
def test_registered_builder_passes_every_sink_arg(posted):
    # args = Namespace(base_url="http://h", bank="kb", api_key="k", timeout=30.0, author="Ada Example")
    # sink = SINK_BUILDERS["hindsight"](args); sink.namespace == "kb"
    # after sink.upsert(doc): (url, auth, timeout) == ("http://h/v1/default/banks/kb/memories", "Bearer k", 30.0)
    # sink.render(branch).context == author_context("Ada Example", render_branch(branch).context)
    #   (branch: one finalized event with meta {"title": "T"})
```

- [ ] **Step 2: Run them** – `python3 -m pytest -q tests/test_sink_hindsight.py` → PASS (heutiges Verhalten)

- [ ] **Step 3: Mutationen,** je einzeln einsetzen, laufen lassen, zurücksetzen – jede muss FAIL ergeben:
  1. `spine/sink/hindsight.py`: `/memories` → `/memory` (scheitern: `…_with_bearer`, Builder-Test).
  2. `spine/sink/__init__.py`, Builder `hindsight`: `api_key=None` (Builder-Test).
  3. `upsert`: `"async": False` statt `async_` (`…_with_bearer`).
  4. Builder ohne `author=…` (Builder-Test).

Danach: `git diff --stat spine/` → leer

- [ ] **Step 4: Ganze Suite grün, Commit** `test(sink): pin the Hindsight upsert and its builder`
  (`tests/test_sink_hindsight.py`)

---

### Task 6: Migrationsreste entfernen (§3)

**Files:** Modify `spine/config.py` (`_parse_sink`, `load_config`), `spine/cli.py`,
`docs/claude-chat-import.md`; Test `tests/test_config.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Produces: `require_tags` scheitert an `_reject_unknown_keys`; ein bloßes `[sink]` an der
  allgemeinen Prüfung; `_NO_SINK_OVERRIDES` gibt es nicht mehr, `delete`, `approvals`, `approve`,
  `reject` und `wiki` setzen nur `func` als Vorgabe.

- [ ] **Step 1: Write the failing test** – `test_bare_sink_table_points_at_new_syntax` wird:

```python
def test_sink_must_be_an_array_of_tables(tmp_path):
    for text in ('[sink]\nprovider = "hindsight"\n', 'sink = 5\n'):
        # load_config(_write(tmp_path, text)) raises ConfigError,
        # str(exc) == "[[sink]] must be a table (use `[[sink]]` with a `name`)"
```

- [ ] **Step 2: Run to verify it fails** –
  `python3 -m pytest -q tests/test_config.py::test_sink_must_be_an_array_of_tables` → FAIL (Sondermeldung)

- [ ] **Step 3: Löschen**
  - `spine/config.py`: den Block `if "require_tags" in s:` in `_parse_sink`; in `load_config` den Zweig
    `if isinstance(raw, dict):` und vom Kommentar darüber alles nach dem ersten Satz.
  - `spine/cli.py`: `_NO_SINK_OVERRIDES` samt Kommentar und die drei `**_NO_SINK_OVERRIDES` (mit
    `# no sink override flags`) in `main`. Überflüssig: `_sink_flag_snapshot` liest
    `getattr(args, n, None)`, `_flag_given` zählt `None` als nicht gegeben.
  - `tests/test_config.py`: `test_require_tags_key_is_rejected_with_hint`,
    `test_require_tags_false_is_rejected_too`, `test_old_tagger_block_is_an_unknown_key`,
    `test_require_tags_keeps_its_own_message_next_to_unknown_keys`. `tests/test_cli.py`:
    `test_cli_old_config_with_require_tags_is_rejected`, `test_cli_require_tags_flag_is_gone`.
    `tests/test_cli_enrich.py`: `test_tag_command_and_flag_are_gone` wird
    `test_a_prefix_of_a_flag_is_not_read_as_it` und behält nur `run --tag medical` mit dem Kommentar
    zu `allow_abbrev`.

Run: `git grep -n -e require_tags -e _NO_SINK_OVERRIDES -e 'is now \[\[sink' -e tagger -- spine tests`
Expected: keine Ausgabe

- [ ] **Step 4: Run to verify they pass**

Run: `python3 -m pytest -q tests/test_config.py tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py`
Expected: PASS

- [ ] **Step 5: Docs.** `docs/claude-chat-import.md`: „uses the [sink] from spine.toml“ → „uses the
  `[[sink]]` tables from spine.toml“.

- [ ] **Step 6: Ganze Suite grün, Commit**
  `refactor: drop the require_tags and [sink] migration messages and _NO_SINK_OVERRIDES`
  (`spine/config.py spine/cli.py docs/claude-chat-import.md tests/`)

---

### Task 7: Claude-Code-Artefakte bleiben linear (Entscheidung 3)

**Files:** Modify `spine/normalizer/claude_code.py` (Kommentar), `docs/sources.md`; Test
`tests/test_normalizer_claude_code.py`

**Interfaces:**
- Consumes: `_rec`, `_parse_recs`, `_sid` (Testdatei), `build_events` (`spine.ingest`),
  `enumerate_branches` (`spine.sink.branches`).
- Den Fork-Fall (Text und Write in einem Datensatz, `messy.jsonl`) decken
  `test_messy_artifact_threads_after_its_assistant_event` und
  `test_messy_followup_user_threads_to_assistant_not_artifact` ab; beide bleiben.

- [ ] **Step 1: Write the test**

```python
def test_a_write_in_its_own_record_stays_linear():
    # Claude Code writes the assistant's text and its tool call as separate records.
    sid = _sid(20)
    recs = [_rec(sid, "u1", None, "Write the spec"),
            _rec(sid, "a1", "u1", [{"type": "text", "text": "Writing it now."}], type_="assistant"),
            _rec(sid, "a2", "a1", [{"type": "tool_use", "name": "Write",
                                    "input": {"file_path": "/x/spec.md", "content": "# Spec"}}],
                 type_="assistant"),
            _rec(sid, "t1", "a2", [{"type": "tool_result", "content": "ok"}]),
            _rec(sid, "a3", "t1", "Done.", type_="assistant")]
    # art = the artifact event; a3 = the event of record "a3"
    # art.parent_key == f"{sid}:a1" and a3.parent_key == art.key
    # len(enumerate_branches(build_events(evs, "2026-06-05T10:00:00+00:00"))) == 1
```

- [ ] **Step 2: Run it** – `python3 -m pytest -q tests/test_normalizer_claude_code.py` → PASS

- [ ] **Step 3: Mutation** – in `ClaudeCodeNormalizer.parse` `child_anchor[u] = first_key` durch den
  Elternschlüssel des Datensatzes ersetzen (den Wert von `prev_key` vor der Schleife) → der neue Test
  FAIL; zurücksetzen.

- [ ] **Step 4: Kommentar und Docs**
  - Kommentar über `child_anchor[u] = first_key`: Nachfolger hängen am ersten Event des Datensatzes;
    ein Datensatz nur mit Write geht nach seinem Artefakt weiter, einer mit Text und Write forkt (das
    Artefakt ein Blatt). Keine Zählung im Kommentar (sie altert).
  - `docs/sources.md`, neuer Abschnitt unter der Tabelle (bisher gibt es dort nur die Tabelle), zu
    Claude Code: was ein Event wird (sichtbarer Text von Nutzer und
    Assistent; Gerüst des Harness fällt weg; eine angehängte Textdatei ein Nutzer-Event `attachment`;
    eine `.md`, die der Assistent mit Write schreibt, ein eigenes Assistenten-Event `artifact` mit
    `file_path`). Der Chat bleibt eine Linie, weil Claude Code Text und Tool-Aufrufe als getrennte
    Datensätze schreibt; nur ein Datensatz mit Text und Write zugleich forkt, das Artefakt ist dann ein
    Blatt und jeder Sink bekommt es als eigenen Zweig.

- [ ] **Step 5: Ganze Suite grün, Commit** `test(normalizer): Claude Code artefacts stay linear; document why`
  mit dem Satz „A September SSOT copy has 134 artefacts, none of them forks.“ im Text der Nachricht
  (`spine/normalizer/claude_code.py docs/sources.md tests/test_normalizer_claude_code.py`)

---

### Task 8: Doku – Korrekturweg, Normalizer-Vertrag, Cursor, Override-Flags (F3, F4, §5)

**Files:** Modify `README.md` (Zeile `spine/ingest.py`), `docs/architecture.md` („Ingest path“, „Sink
path“ Schritte 1 und 4, Invariante „The log is append-only“), `docs/extending.md` (`parse`, CLI-Flags
eines Providers), `spine/schema.py` (Docstring `RawEvent`); Delete `spine/README.md`

**Interfaces:**
- Consumes: der Absatz zur Ablehnung in „Ingest path“ (Task 2) bleibt; die README-Zeile
  `spine/export.py` hat Task 3 umgeschrieben.

- [ ] **Step 1: Normalizer-Vertrag (F4)**
  - `docs/extending.md`, `parse`: `RawEvent`s, Eltern vor Kindern; jedes mit den Inhaltsfeldern,
    `key` (in der Datei eindeutig; die Vorgabe `""` taugt nur für eine Datei mit einem Event) und
    `parent_key` (`key` des Turns davor, `None` für den ersten Turn eines Chats; eine lineare Quelle
    nimmt den vorigen Turn). Eine Datei darf mehrere Chats enthalten (je eine `document_id`); ein Kind
    hat die `document_id` seines Elternteils. Die Engine macht aus `parent_key` die `prev_id`; ein
    doppelter `key`, ein unbekannter `parent_key` oder ein Kind eines anderen Chats lehnt die Datei ab.
  - `docs/architecture.md`, „Ingest path“ Schritte 1–2: dasselbe aus Sicht von `build_events`;
    „Each file is one linear branch“ entfällt. „Forks emerge for free“: Forks in einer Datei kommen aus
    `parent_key` (ChatGPT, Claude-Chat), über Dateien hinweg aus dem Deduplizieren.
  - `README.md`, Zeile `spine/ingest.py`: übersetzt `parent_key` in `prev_id` (`build_events`) statt
    „threads `prev_id` per file“. `spine/schema.py`, Docstring `RawEvent`: `key` ist in der Datei eindeutig.
- [ ] **Step 2: Korrekturweg (F3).** `docs/architecture.md`, Invariante „The log is append-only“: der
  Satz „Correcting events still means `export → edit → import` into a fresh DB.“ wird (in einer Kopie
  nachgeprüft):

```markdown
  A single turn is never edited or deleted (that would break the chains). To correct a chat that
  was ingested wrongly (say, before a normalizer fix): `spine export` the SSOT; drop every line of
  that chat from the dump (its `document_id`, e.g.
  `grep -v '"document_id": "<id>"' dump.jsonl > fixed.jsonl`) — import checks each line on its own,
  and no chain crosses a chat; `spine import` the result into a fresh database, which brings the
  delete list and every other chat along; then ingest that chat's source files again with the fixed
  normalizer. What does not come along: the chat's enrichment (run `spine enrich`), its approvals,
  and the sync cursors, so every sink gets everything anew; documents a sink got from the wrong
  version stay there until replaced or deleted. Rebuilding from the source exports instead would
  lose the delete list and every Claude Code session whose log is gone.
```

  `git rm spine/README.md` („Phase 1, LLM-free“, falscher Korrekturweg; der Rest steht im README und
  in `docs/sources.md`).
- [ ] **Step 3: §5.** `docs/architecture.md`, Bild oben (Zeile 17): `cursor (per-sink offset)` →
  `cursor (per provider + namespace)`. „Sink path“ Schritt 1:
  `from_offset = cursor.get(provider, namespace)` – der Cursor gilt je `(provider, namespace)`
  (`SinkRunner(sink_name=…)` bekommt den Provider), nicht je `[[sink]]`-Name; Schritt 4:
  `cursor.set(provider, namespace, head)`. `docs/extending.md`: CLI-Flags eines Providers in die
  Subparser von `sync` **und** `run`, und in `_SINK_OVERRIDE_FLAGS`, wenn sie einen Sink überschreiben.
- [ ] **Step 4: Prüfen**

Run: `git grep -n -e 'in linear order' -e 'Each file is one linear' -e 'threads `prev_id` per file' -e 'cursor.get(sink_name' -e 'cursor.set(sink_name' -e 'export → edit → import' -e 'the only way to correct' -e 'per-sink offset' -- README.md ':(glob)docs/*.md' spine`
Expected: keine Ausgabe; danach `python3 -m pytest -q` → alle grün

- [ ] **Step 5: Commit** `docs: correction path, normalizer contract, cursor key and override flags`
  (`git add README.md docs/architecture.md docs/extending.md spine/schema.py`; `spine/README.md` hat
  `git rm` schon gestagt – im `git add` scheiterte es mit „pathspec did not match“)

---

### Task 9: Doku-Ablage – STATE weg, V1-Specs und -Pläne unter `docs/superpowers/` (§5)

**Files:** Delete `docs/STATE.md`; Move `docs/specs/*.md` → `docs/superpowers/specs/`,
`docs/plans/*.md` → `docs/superpowers/plans/` (keine Namensgleichheit, geprüft),
`docs/knowledge-pipeline-concept.md` → `docs/superpowers/specs/2026-06-03-knowledge-pipeline-concept.md`
(erster Commit d9f3c57, 2026-06-03); Modify `README.md`, `docs/architecture.md:4`,
`docs/claude-chat-import.md:116`, `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md:77` und
jede Datei, die `sed` trifft

**Interfaces:**
- Consumes: Task 8 hat `spine/README.md` gelöscht.

- [ ] **Step 1: Verschieben, löschen, Links per sed** (BSD-sed, macOS)

```bash
git mv docs/specs/*.md docs/superpowers/specs/
git mv docs/plans/*.md docs/superpowers/plans/
git mv docs/knowledge-pipeline-concept.md docs/superpowers/specs/2026-06-03-knowledge-pipeline-concept.md
git rm -q docs/STATE.md
rmdir docs/specs docs/plans              # git mv leaves the empty directories behind
git grep -l -z -e 'docs/specs/' -e 'docs/plans/' -e 'knowledge-pipeline-concept\.md' -- . \
    ':!docs/superpowers/reviews' ':!docs/superpowers/plans/2026-11-13-spine-review-stufe1-fehler-doku.md' \
  | xargs -0 sed -i '' \
      -e 's#docs/specs/#docs/superpowers/specs/#g' \
      -e 's#docs/plans/#docs/superpowers/plans/#g' \
      -e 's#docs/knowledge-pipeline-concept\.md#docs/superpowers/specs/2026-06-03-knowledge-pipeline-concept.md#g' \
      -e 's#`knowledge-pipeline-concept\.md`#`2026-06-03-knowledge-pipeline-concept.md`#g'
```

Relative Links `../specs/…` in den verschobenen Plänen bleiben gültig (Geschwister).

- [ ] **Step 2: Von Hand**
  - `docs/architecture.md:4`: `[`specs/`](specs/)` → `[`superpowers/specs/`](superpowers/specs/)`;
    `docs/claude-chat-import.md:116`: Link `specs/2026-06-11-…` → `superpowers/specs/2026-06-11-…`.
  - V2-Spec Zeile 77: Nach dem sed steht dort zweimal `docs/superpowers/specs/`; daraus wird „in
    `docs/superpowers/specs/`“.
  - `README.md`: der Statusblock (Zeilen 14–16) wird

```markdown
> **Status:** V1 (ingest, lineage, the Hindsight and radar sinks) runs in production. V2 —
> enrichment, the wiki, several wikis, later a local app — is being built on the laptop against
> SSOT copies, following [the V2 design](docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md)
> (milestones in its §5.9).
```

  - `README.md`: „Honcho planned“ (Zeile 5) und „Honcho…“ im Bild (Zeile 43) streichen. Doku-Karte:
    statt `docs/STATE.md` die V2-Spec (das deutsche V2-Design, der aktuelle Plan des Projekts); die
    Einträge zu Specs und Plänen zeigen auf `docs/superpowers/specs/` (Design-Specs, deutsch, V1 und
    V2) und `docs/superpowers/plans/` (umgesetzte Pläne), dazu `docs/superpowers/reviews/`.

- [ ] **Step 3: Prüfen**

Run: `git grep -n -e 'docs/specs/' -e 'docs/plans/' -e '](specs/' -e 'STATE.md' -e 'spine/README' -- README.md ':(glob)docs/*.md' spike spine tests`
Expected: keine Ausgabe

Run:
```bash
python3 - <<'EOF'
import re, pathlib
bad = []
for md in [pathlib.Path("README.md"), pathlib.Path("spike/README.md"), *pathlib.Path("docs").glob("*.md")]:
    for t in re.findall(r"\]\(([^)#\s]+)", md.read_text(encoding="utf-8")):
        if "://" not in t and "…" not in t and "," not in t and not (md.parent / t).exists():
            bad.append(f"{md}: {t}")
print("\n".join(bad) or "all links resolve")
EOF
```
Expected: `all links resolve`

Run: `git ls-files docs | grep -v '^docs/superpowers/'`
Expected: genau `docs/architecture.md`, `claude-chat-import.md`, `deleting.md`, `enrichment.md`,
`extending.md`, `sinks.md`, `sources.md`, `wiki.md`

Run: `python3 -m pytest -q` → alle grün

- [ ] **Step 4: Commit** `docs: V1 specs and plans under docs/superpowers, STATE.md gone, README points to V2`
  (`git mv`/`git rm` haben schon gestagt; dazu `git add -u` für die Dateien, die sed geändert hat.
  `git status --short` zeigt danach kein `??`, das in diesen Commit gehört.)

---

### Abschluss der Stufe

- [ ] Run: `python3 -m pytest -q` und `W=$(pwd); (cd "$(mktemp -d)" && python3 -m pytest -q "$W/tests")`
  → beide ohne Fehlschlag.
- [ ] Dem Nutzer berichten, was sich für ihn ändert: ein Lauf mit abgelehnter Datei endet mit rc 2;
  `export` ohne Datenbank scheitert; `require_tags` und ein bloßes `[sink]` sind gewöhnliche
  Konfigurationsfehler. Dann folgt Stufe 2 (Entscheidung 4).
