# spine-Review, Stufe 4: Rest und Abschlusstest – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Was das Komplett-Review nach Stufe 1–3 noch offen lässt, wird erledigt: `gate` beantwortet in
einem Durchgang, was mit einem Chat geschieht und worauf er wartet (R7); ein Commit der Wiki startet
ein `git ls-files` statt acht (R8); die letzten Wege zu einem Traceback werden einzeilige Fehler mit rc 2;
toter Code, kleine Duplikate und alte Namen verschwinden; die Testsuite teilt ihre Helfer und verliert
ihre Doppel. Zum Schluss läuft die ganze Pipeline einmal gegen die Testdaten in `~/m1-gate` und gegen
das Forgejo-Test-Repo (Wunsch des Nutzers).

**Architecture:** `SinkRunner.gate` liefert ein `Verdict(kind, tags, waiting)`; `waiting_for` und der
Wartetext im Runner entfallen, den Text trägt jede `Precondition` (`waiting`). `repo.commit_all` fragt
git einmal nach allen Wiki-Pfaden und ordnet die Treffer in Python den Pfadangaben zu; ein Test hält
diese Zuordnung gegen git selbst. `main` fängt jeden Fehler der Datenbank (Ordner, keine SQLite-Datei,
schreibgeschützt, gesperrt) und meldet ihn in einer Zeile; `export` schreibt durch einen Symlink und behält den Modus eines früheren Dumps; `ingest` lehnt einen
Unterordner ab, den eine rekursive Suche nicht lesen kann. Kleine Hilfsfunktionen der Wiki wohnen je
einmal in `chatfile.py`/`pagefile.py`; Vorgaben von `[enrich]` nur in `EnrichConfig`. Die Tests
bekommen `tests/cli_helpers.py`, `tests/conftest.py` und gemeinsame Helfer in `tests/helpers.py` und
`tests/wiki_helpers.py`; kein Testmodul importiert mehr aus einem anderen.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek, git über die Kommandozeile, pytest; für den
Abschlusstest das gehostete LLM aus `~/m1-gate/m3.toml` und Forgejo (`git.example.com`).

**Spec:** `docs/superpowers/reviews/2026-11-13-spine-komplett-review.md`: §2 R7, R8; §3 (der Rest der
Aufräumliste); §4 (Tests); §7 (bewusst nicht ändern); §8 Schritt 4. Rohbefunde:
`side-session-notes/local_1b8e2ee2…/komplett-review-rohbefunde/` (core #5–#8, #10; enrich #6–#10;
sinks #2, #4, #5, #7, #8; wiki #4–#9; cli #5, #7). Die Sammelliste „Für Stufe 4 vorgemerkt“ und die
Rulings im Ledger `side-session-notes/local_260f6fbd…/spine-refactoring-ledger.md`. Zeilenangaben dort
beziehen sich auf 8fd3abb; dieser Plan nennt Funktionen und Sätze.

**Arbeitszweig:** der Session-Zweig `claude/spine-refactoring-9ab656` (abgezweigt von `v2/develop` =
4b8152f), nach Stufe 3 (abgeschlossen mit ihrer Fix-Welle: HEAD 8e71ec7, 1223 passed). Der Plan setzt
den Code **nach** Stufe 3 voraus: Sink-Verdrahtung in `spine/wiring.py` (`sink_for`, `runner_for`,
`preconditions_for`, `reason`, `untouched_deleting_sinks`, die Test-Nähte `build_sink` und
`build_llm_client`), `ResolvedSink`/`SinkFlags`, `Publisher` in `spine/wiki/publish.py`,
`tests/test_cli_wiki.py` (importiert Namen aus `tests.test_cli`), Fehler je Sink als
`sink '<name>': …`, `provider` Pflicht. Zurück nach `v2/develop` und nach forgejo erst mit OK des
Nutzers.

**Vorab erprobt** (in einer Kopie des Worktrees auf 370e443, Stufe 3 Task 3; ein Prüfer hat die
Zahlen auf 8e71ec7 nachgezogen):
- Suite: 1208 passed in 167,1 s (auf 8e71ec7: 1223). Mit `-W always::ResourceWarning`: 103 Warnungen
  in der ganzen Suite; einzeln gestartet `tests/test_sink_runner.py` 55, `tests/test_enrich_runner.py`
  18, `tests/test_cli.py` 4 (aus spine: `_cmd_sync` schließt seine vier Stores nicht, wenn ein
  Builder wirft), alle anderen 0.
- R8 als Prototyp (ein `ls-files -z` über alle `WIKI_PATHS`, Zuordnung per Regex): 1208 passed; die
  fünf git-lastigen Dateien (`test_sink_wiki_remote`, `test_wiki_remote`, `test_sink_wiki`,
  `test_sink_wiki_home`, `test_wiki_repo`) 117,0 s → 86,8 s, die ganze Suite 167,1 s → 133,7 s. Die
  Zuordnung stimmte für alle acht Pfadangaben mit `git ls-files -- <pathspec>` überein, auf 22 Pfaden
  mit Umlaut, Punktdateien, `.tmp`-Dateien, einer ignorierten und einer von Hand gelöschten,
  getrackten Datei.
- Tracebacks auf 370e443 nachgestellt: `--db <Textdatei>` bei `stats`, `docs`, `ingest`, `sync`,
  `enrich` → `sqlite3.DatabaseError: file is not a database`; `--db <Ordner>` →
  `sqlite3.OperationalError: unable to open database file`; `spine export .`, `/` und `""` →
  `ValueError: PosixPath('.') has an empty name`; ein Ordner mit Modus `r--r--r--` bei `ingest` →
  `PermissionError` aus `is_file`; ein Unterordner mit Modus 000 unter `**` (claude-code) → still
  übergangen, `n_files=0`, rc 0. Ein Dump mit Modus 0600 wird nach `export` 0644; ein Symlink als
  Ziel wird durch eine Datei ersetzt, sein Ziel bleibt alt. Auf 8e71ec7 (Prüfer): eine DB mit Modus
  0444 → `ingest`, `sync`, `enrich`, `delete` werfen `sqlite3.OperationalError: attempt to write a
  readonly database` in `RunLog.start` (`spine/runlog.py`, von `_run_recorded` vor seinem `try`
  gerufen); eine gesperrte DB (ein anderer Prozess in `BEGIN IMMEDIATE`) → `stats` rc 0 (WAL-Leser
  warten nicht), `ingest` nach 5,5 s Traceback in `RunLog.start`; `--db x.db/sub.db` mit `x.db` als
  Datei → `FileExistsError` aus dem `mkdir` in `EventLog`/`RunLog`. Eine Text-Datei oder ein Ordner
  als `--db`, zentral gefangen, hinterlässt kein `-wal`, `-shm` oder Journal.
- Echte Daten: Der Claude-Code-Korpus in `knowledge/claude-code` (Hauptcheckout, 936 Dateien) liest
  in eine frische DB mit `n_new=4813 n_duplicate=302 n_skipped=876 n_rejected=0` ein (rund 1,5 s),
  in eine Kopie von `m3.db` mit `n_new=0 n_duplicate=5115`. `m3.db` exportiert `events=15090
  deleted=2`, die Rundreise in eine frische DB ergibt dieselben Zahlen je Quelle; `~/m1-gate/v1.jsonl`
  (V1-Dump) importiert `events=15138 deleted=0`.

## Entscheidungen des Nutzers (2026-11-13)

1. **`ingest` endet mit rc 2, wenn Dateien abgelehnt wurden** (Stufe 1, erledigt).
2. **`provider` ist Pflicht in jedem `[[sink]]`** (Stufe 3).
3. **Claude-Code-Artefakte: dokumentieren und den linearen Fall per Test festhalten** (Stufe 1,
   erledigt).
4. **Alle Stufen laufen ohne Halt durch;** Merge nach `v2/develop` und Push nur mit OK des Nutzers.
5. Wörtlich: „Nach den Stufen alles einmal ordentlich durchtesten, mit den Testdaten ausprobieren.“
   → Task 12.
6. Wörtlich: „Ja, Forgejo“ – der Abschlusstest pusht auf einen **frisch angelegten Zweig** im
   Forgejo-Test-Repo `Karl/testing-pipeline` (wie das Tor von „Mehrere Wikis“), mit der Token-Datei
   des früheren Tors, und prüft das Ergebnis über die Forge.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

**R7 (Task 1)**
- `Verdict(kind, tags=(), waiting=())` ist eine frozen Dataclass in `spine/sink/runner.py`; `waiting`
  enthält die **Namen** der nicht bereiten Vorbedingungen (Tupel, Reihenfolge des Runners).
- `gate` fragt jede Vorbedingung der Stufe, an der es hält, genau einmal (kein Kurzschluss), damit
  `waiting` vollständig ist; Vorbedingungen der späteren Stufe fragt es dann nicht.
- Den Text der Warnung trägt jede Vorbedingung (`Precondition.waiting`, mit `{n}`); der Rückfalltext
  `_WAITING_OTHER` entfällt (nur Tests erreichten ihn).
- Die CLI vergleicht mit `EnrichmentCurrent.name` und `HomeWikiCurrent.name`, nicht mit Literalen.

**R8 (Task 2)**
- Ein `git ls-files -z --cached --others --exclude-standard -- <alle WIKI_PATHS>`; welche Pfadangabe
  vorhanden ist, entscheidet eine Übersetzung der beiden Formen in `WIKI_PATHS` (wörtlich; `:(glob)`
  mit `**/` und `*`) in einen Regex; ein Test hält sie gegen `git ls-files -- <pathspec>`.

**Traceback-Pfade (Task 3)**
- **Fehler der Datenbank fängt `main` um den ganzen Befehl** (Ruling des Controllers, Option A):
  `except sqlite3.Error` → eine Zeile `cannot use the database <db>: <why>`, rc 2; `<why>` ist
  `is a folder`, wenn `<db>` ein Ordner ist, sonst der Text des Fehlers. Eine Prüfung vorab sähe
  „schreibgeschützt“ und „gesperrt“ nicht, deshalb kein `_db_error`.
- `_run_recorded` trägt einen solchen Fehler mit rc 2 (nicht 1) und dieser Zeile als `error` ein;
  scheitert danach auch das Schreiben des Eintrags, wird dieser zweite Fehler verschluckt (die Zeile
  erscheint einmal). Andere Ausnahmen bleiben rc 1 mit Traceback (Programmfehler).
- `OSError` wird nur beim Öffnen der Stores gefangen, nicht um den ganzen Befehl: `EventLog` und
  `RunLog` (die beiden, die den Ordner der DB anlegen) geben ein gescheitertes `mkdir` als
  `sqlite3.OperationalError` mit dem Text des `OSError` weiter, so fängt es derselbe Handler.
- `export` auf einen Ordner als DB bleibt `export failed: no database at <db>`.
- **Ein Symlink als Ziel von `export` wird durchschrieben** (Temp-Datei neben dem Ziel des Links, das
  ersetzt wird; der Link bleibt). Begründung: Ein Link ist der Weg, einen festen Namen auf einen
  gewählten Dump zu zeigen (ein anderes Laufwerk, ein Datumsname); `>` und `cp` schreiben durch, und
  den Link still zu ersetzen hieße, das Ziel des Nutzers zu ignorieren, während der Befehl Erfolg
  meldet.
- Ein ersetzter Dump behält seinen Modus; ein neuer bekommt den der umask (wie heute).
- Ein Ordner als Ziel (auch `.`, `/`, `""`) ist `cannot write <Ziel>: [Errno 21] Is a directory:
  '<Ziel>'`, bevor eine Temp-Datei entsteht.
- Unterordner, die sich nicht lesen lassen, sucht `ingest` nur bei rekursivem `files_glob` (`**`,
  heute claude-code) – mit `os.walk(onerror=…)` –, und lehnt jeden wie einen unlesbaren Ordner ab;
  ein Treffer, dessen Art sich nicht feststellen lässt (`stat` → `PermissionError`), wird mit diesem
  Fehler abgelehnt; ein verschwundener Treffer oder toter Symlink wird wie heute übergangen.

**Toter Code (Task 4)**
- Gelöscht: `chatfile.chat_path`, die ID-Prüfung in `EnrichRunner._candidates`,
  `EnrichOutcome.calls` und `EnrichError.calls`, `IngestSummary.skipped`, der Parameter
  `document_id` von `perplexity._parse_round`, die beiden `status >= 300`, der Monkeypatch-Haken auf
  `store_module.ENRICH_VERSION`.
- `_ROOT_SENTINEL` zieht als `ROOT_SENTINEL` in `tests/test_normalizer_claude_chat.py` (Testdaten;
  der Normalizer nimmt jeden unbekannten Elternteil als Wurzel).
- `LLMTally.repairs` wird gemeldet: `page_repairs` in den Details der Wiki (Signal fürs Nachschärfen
  des Seitenprompts; die Anreicherung meldet ihre Reparaturen schon je Chat).

**Kleine Duplikate (Tasks 5, 6, 7)**
- `first_json_line` in `spine/normalizer/base.py`; `EventLog.read_with_offsets`; `IngestSummary`
  zählt selbst (`COUNTS`, `add`, `counts_line`).
- Laufprotokoll eines Schritts = `dataclasses.asdict(<Summary>)` für ingest, enrich und sync; dafür
  heißt `SyncSummary.finish_details` künftig `finish` (der Schlüssel im Protokoll bleibt `finish`);
  `failed`, `warnings` und `finish` stehen dann immer im Eintrag eines Sinks.
- Die Prüfung des LLM-Providers steht einmal (`wiring.llm_client`); die Meldungen bleiben.
- Die Vorgaben von `[enrich]` stehen nur in `EnrichConfig`; `Enricher`, `OpenAIChatClient`,
  `PageWriter`, `Splitter` und `WikiSink` nehmen sie als `EnrichConfig.<feld>` zur Vorgabe; ebenso
  `PageWriter(batch_tokens=PageRules.batch_tokens)` und
  `Splitter(excerpt_chars=PageRules.split_excerpt_chars)`.
- Die Modi einer Forge-Wiki stehen einmal: `MODES` in `spine/wiki/forge.py` (`config.py` und
  `publish.py` lesen ihn).
- **`_reason` bleibt zweimal** (`wiring.reason`, `pages._reason`): verschiedene Schichten, verschiedene
  Rückfälle (`pages` nennt den Typnamen); ein gemeinsamer Ort bräuchte ein neues Kernmodul für vier
  Zeilen oder einen Import gegen die Schichtung.
- Wiki: `NONE`, `one_line`, `struck`, `front_matter_end`, `READ_ERRORS` in `chatfile.py`; `escape`,
  `FENCE`, `is_date` in `pagefile.py`; `Topic.promoted`; `plan.oversize_tokens`; in
  `spine/sink/wiki.py` `_home_chat_file` und `WikiSink._as_copy`.

**Namen (Task 8)**
- `SinkRunner(provider=…)` statt `sink_name=`, ohne Vorgabe; `CursorStore.pending_get/add/remove/
  clear` statt `failures_*`. **Die Tabelle `sink_failures` behält ihren Namen:** Umbenennen ließe die
  Wiederhollisten bestehender SSOT-Dateien verwaisen, und wartende Chats würden nie wieder besucht.
- Dazu in `spine/wiring.py`: der Parameter `area_list` von `preconditions_for` und `runner_for` heißt
  `areas` (er verdeckt die Funktion `area_list`), die lokale Variable `pull` in `wiring.pull` heißt
  `hook`.

**Minors aus Stufe 3 (Task 9)** – aus dem Gesamt-Review der Stufe 3, Ruling des Controllers: vier
werden umgesetzt (in der Task aufgeführt); fallen gelassen: Vertrag der Pull-Fehler,
Testabdeckung von `args`, wiederholtes `cfg.enrich`, das Literal `120.0`, Hinweis beim Fan-out.

**Tests (Tasks 10, 11)**
- Gemeinsam werden Funktionen und Klassen, die in mehreren Testmodulen gleich stehen, und jeder Name,
  den ein Testmodul aus einem anderen importiert. Konstanten (Fixture-Pfade wie `FIX`, `BASE`; Texte
  wie `_AUTHOR`) bleiben je Modul, außer ein anderes Modul importiert sie.
- `REPAIR` und `LENGTH_ERROR` stehen in `tests/helpers.py` **als Literale**, nicht aus spine
  importiert: Der festgenagelte Text bleibt so ein Test (Review §7).
- Die Stores eines Tests schließt die Fixture `close_after` (`tests/conftest.py`); jedes
  `CursorStore(db)` bleibt ein eigenes Objekt (die Tests prüfen Zustand über Store-Objekte hinweg).
- Von den fünf Buildern in `tests/test_sink_runner.py` werden die drei, die einen Runner bauen
  (`_runner`, `_enriched_runner`, `_manual`), einer; die zwei Daten-Builder (`_one_doc`,
  `_two_docs`) bleiben.
- `test_tally_sums_tokens_over_calls` (Wiki) bleibt, umbenannt: Sein eigener Teil ist, dass
  `PageWriter.fold` eine vorhandene Zählung über mehrere Stapel weiterführt.

**Abschlusstest (Task 12)**
- Den Lauf führt ein **Subagent** aus (Ruling des Controllers), mit Rückgabe an den Controller bei
  jedem Traceback, bei Überschreitung der Kosten und wenn der Laufordner oder der Forgejo-Zweig schon
  existiert.
- Frischer Laufordner `~/m1-gate/abschluss-stufe4` (Kopien; nichts Bestehendes in `~/m1-gate` wird
  verändert, `m3.db` wird nur unveränderlich gelesen), frischer Forgejo-Zweig
  `abschluss-stufe4-<JJJJMMTT-HHMM>`.
- Stichprobe für das LLM: drei kleine, nicht aktuelle Chats (2.000–8.000 Zeichen) plus ein
  gewachsener Chat; die drei freigegebenen Garten-Chats sind die kleinsten. Erwartet 10–14 Aufrufe,
  unter 100K Input-Tokens; darüber wird angehalten. Nie `--enrich`, nie `spine enrich` ohne IDs, nie
  `wiki regen --all` oder `relabel` (rund 386 Chats sind nicht angereichert).
- `kp validate` läuft mit `uv run --no-sync` (keine Abhängigkeiten im anderen Repo nachziehen);
  fehlt die Umgebung, wird der Schritt als übersprungen notiert.
- Die Nebenwiki pflegt keine Seiten (`maintain_pages = false`), damit nur die Hauptwiki LLM-Kosten für
  Seiten hat.

## Nachgeprüft: Abweichungen vom Review

- **R7:** bestätigt. Doppelt gefragt wird an drei Stellen: `sync` (`gate`, dann `_waiting_warnings`
  über `waiting_for`, sobald nichts geliefert wurde), `approvals --show` und `approve` (je `gate`, dann
  `waiting_for`). `HomeWikiCurrent.ready` liest dabei jedes Mal die Events und die Datei.
- **R8:** bestätigt, Zahlen siehe „Vorab erprobt“ (Review: 69,7 s → 46,8 s auf vier Dateien).
- **ResourceWarnings:** heute 55 (`test_sink_runner.py`) und 18 (`test_enrich_runner.py`), nicht 73;
  dazu 4 unter `test_cli.py`, die aus spine kommen (`_cmd_sync` schließt seine Stores nicht, wenn ein
  Builder wirft).
- **Toter Code:** alle Fundstellen bestätigt. `chat_path` rufen nur zwei Asserts in
  `tests/test_wiki_chatfile.py` (das `chat_path` in `tests/test_cli.py` ist eine Methode einer
  Testklasse). Die ID-Prüfung in `_candidates` prüft die CLI vorher (`_chat_error`, festgehalten von
  `test_enrich_unknown_id_or_bad_since_writes_nothing`). `IngestSummary.skipped` liest nur
  `test_dir_ingest_finds_sessions_and_skips_subagents`. `calls` lesen nur zehn Asserts in
  `tests/test_enrich_enricher.py`; dieselbe Zahl gibt `len(client.calls)` des Fake-Clients.
  `status >= 300` ist unerreichbar: urllib wirft für jeden Status außerhalb 2xx, den es nicht
  weiterleitet, `HTTPError`.
- **Schon erledigt:** die unbenutzten Re-Exporte in `spine/sink/__init__.py` (Stufe 2); „Fehlermeldungen
  je Sink in zwei Stilen“ (Stufe 3, Task 5); der Ledger-Punkt „Artefakt-Stummel behält in Hindsight die
  nackte ID“ steht schon in `docs/sources.md`.
- **Nicht im Review, beim Nachstellen gefunden und aufgenommen (Ruling B1):** eine schreibgeschützte
  DB, eine gesperrte DB und `--db` unter einer Datei geben heute Tracebacks (siehe „Vorab erprobt“);
  eine Prüfung vorab sähe die ersten beiden nicht, deshalb fängt `main` die Fehler zentral (Task 3).
  `ingest_path` auf einen Pfad in einem nicht durchsuchbaren Ordner wirft schon bei `path.is_dir()`
  (Task 3 fängt es mit).
- **`_MODES` doppelt** (`config.py` und `publish.py`) nennt das Review nicht; Stufe 3 hat es für
  Stufe 4 vorgemerkt. Ebenso doppelt: `PageWriter(batch_tokens=20000)` und
  `Splitter(excerpt_chars=600)` neben `PageRules` (Task 6).
- **Minors aus Stufe 2** (Ledger): die Trennung des Reihenfolge-Tests ist erledigt (Fix-Welle
  f90ebe8); die verlorene Parametrize-ID und ein Token-Assert auf Ebene des Enrichers fallen weg
  (Ruling).

## Nicht in dieser Stufe

- `HindsightSink` baut `Request` und Bearer dreimal (Rohbefund sinks #7, nicht im Review §3).
- Die gleichen Fixture-Konstanten in rund 20 Testmodulen (siehe Festlegung „Tests“).
- Hindsight und radar live im Abschlusstest: Die Testdaten haben keine Bank und keinen Zugang; ihr
  Code ändert sich in dieser Stufe nur um den toten `status`-Zweig (Unit-Tests). Ihre neuen
  Konfigurationsregeln prüft der Abschlusstest ohne Netz.
- Ein Korrekturweg für einen einzelnen Chat (Feature, siehe Ledger).
- SSOT-Schema `events`; der Name der Tabelle `sink_failures`.

## Global Constraints

- Kern ohne Zusatzpakete (Python ≥ 3.11); Tests mit pytest. Das SSOT-Schema `events` bleibt
  unverändert, ebenso die Tabellennamen der Stores.
- Prompts, Limits und Schwellen gehören in Konfiguration oder Dateien; feste Werte für Transport sind
  Mechanik (Review §7), aber jede Vorgabe steht an genau einem Ort.
- Breaking Changes erlaubt (vor v1), aber keine Migrations-Shims, keine Alias-Namen, keine
  Migrationshinweise in Code, Kommentaren oder Doku; einen Handgriff sagt der Controller dem Nutzer.
- Laut scheitern: rc 2 mit einer einzeiligen Meldung, nie ein Traceback; eine angenommene Eingabe
  still zu ignorieren ist ein Defekt. Nie einen `api_key` oder Token ausgeben.
- KISS, YAGNI und DRY werden gewogen, nicht maximiert.
- Code, Kommentare und englische Docs auf Englisch; Pläne auf Deutsch (Bezeichner und Testcode
  Englisch).
- Toter Code: überflüssig (löschen) oder nicht verdrahtet (verdrahten); vorher alle Aufrufer greppen,
  auch Orchestratoren (`spine/cli.py`, `spine/wiring.py`) und Tests.
- Review §7 gilt: die Baumdurchläufe der Normalizer bleiben, wie sie sind (sie ergeben die IDs); der
  V1-Schutz bleibt; zwei Stufen von Vorbedingungen; Cursor je `(provider, namespace)`; `FakeSink`/
  `FakeChatClient` im Paket; `wiring.build_sink`/`wiring.build_llm_client` als Test-Nähte; das
  Laufprotokoll über `args._run_details`; festgenagelte Meldungstexte bleiben wörtlich, wo eine Task
  nichts anderes sagt.
- Jede Task aktualisiert die Docs, die ihre Änderung betrifft (`README.md`, `docs/*.md`,
  `spine.toml.example`, Docstrings); Pläne, Specs und Reviews unter `docs/superpowers/` sind
  Geschichte und bleiben.
- Ein neuer Test, der eine Eigenschaft festhält, wird einmal scheitern gesehen: vor der Änderung oder
  per Mutation, die danach zurückgenommen wird.
- Nie `git add -A`, `git add .` oder ganze Ordner (`git add tests/`): In `docs/superpowers/plans/`
  liegen ungetrackte Pläne. Jede Task staget ihre Dateien einzeln.
- Der Controller legt jedem Brief diese Global Constraints bei (`global-constraints.md`).
- Jede Task notiert zu Beginn `python3 -m pytest -q` (nach Stufe 3: 1223 passed) und endet mit
  der ganzen Suite grün und einem Commit:
  `git commit -m "<Zeile der Task>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

## Review Focus

1. **Eine Vorbedingung wird je Chat und Lauf mehrmals gefragt** (teuer bei `HomeWikiCurrent`, und
   zwei Antworten können sich widersprechen). Erwartung: `sync`, `approvals --show` und `approve`
   fragen jede Vorbedingung höchstens einmal je Chat. →
   `test_a_sync_asks_each_precondition_once_per_chat` (Task 1).
2. **Die Zuordnung der `ls-files`-Treffer weicht von git ab:** Eine Datei, die git committen würde,
   fehlt im Commit, oder `git commit -- <pathspec>` scheitert an einer Angabe ohne Treffer. →
   `test_present_agrees_with_git_for_every_wiki_path` (Task 2).
3. **Die Datenbank ist kein SQLite, ein Ordner, schreibgeschützt oder gesperrt, oder sie scheitert
   mitten im Befehl.** Erwartung: rc 2 mit genau einer Zeile `cannot use the database <db>: …`, keine
   Spur in einer kaputten Datei; scheitert sie mitten im Befehl, steht der Lauf mit rc 2 und dieser
   Zeile im Protokoll. → `test_a_db_that_is_no_database_stops_every_command`,
   `test_a_read_only_database_stops_every_recorded_command`,
   `test_a_database_error_mid_command_is_one_line_and_recorded` (Task 3).
4. **`export` über einen Symlink oder einen 0600-Dump:** Erwartung: Der Link bleibt und zeigt auf den
   neuen Dump; der Modus bleibt 0600. → `test_export_writes_through_a_symlink`,
   `test_export_keeps_the_mode_of_an_earlier_dump` (Task 3).
5. **Ein Unterordner unter einem rekursiven Glob lässt sich nicht lesen.** Erwartung: abgelehnt,
   rc 2, die übrigen Dateien eingelesen; bei einem flachen Glob kein Fehler. →
   `test_a_subfolder_that_cannot_be_listed_is_rejected_under_a_recursive_glob`,
   `test_a_flat_glob_does_not_look_into_subfolders` (Task 3).

## Dateien

| Datei | Task |
|---|---|
| `spine/sink/runner.py`, `spine/sink/preconditions.py` | 1 (`Verdict`, `waiting`), 5 (`SyncSummary.finish`), 8 (`provider`, `pending_*`) |
| `spine/sink/wiki.py` | 1 (`HomeWikiCurrent.waiting`), 4 (`page_repairs`), 6 (Vorgaben), 7 (`_home_chat_file`, `_as_copy`, `READ_ERRORS`, `promoted`) |
| `spine/cli.py` | 1 (Freigabe-Befehle), 3 (`main`, `_run_recorded`), 5 (Laufprotokoll, Zählwerte), 6 (`_enrich_setup`), 9 (`_cmd_run`), 11 (`_cmd_sync` schließt seine Stores) |
| `spine/wiring.py` | 6 (`llm_client`), 8 (`provider=`, `areas`, `hook`), 9 (`flags`) |
| `spine/runlog.py`, `spine/log.py` | 3 (`mkdir` → `sqlite3.OperationalError`), 5 (`read_with_offsets`) |
| `spine/wiki/repo.py` | 2 |
| `spine/export.py`, `spine/ingest.py` | 3, 4 (`skipped`), 5 (`read_with_offsets`, Zählwerte) |
| `spine/config.py` | 6 (`MODES`), 9 (Text der Routing-Regel) |
| `spine/enrich/*.py`, `spine/normalizer/*.py`, `spine/sink/hindsight.py`, `spine/sink/radar.py`, `spine/sink/cursor.py`, `spine/sink/base.py` | 4, 5, 6, 8 |
| `spine/wiki/chatfile.py`, `pagefile.py`, `pages.py`, `plan.py`, `report.py`, `synth.py`, `topics.py`, `forge.py`, `publish.py` | 4 (`chat_path`), 6 (`MODES`, Vorgaben), 7 |
| `tests/helpers.py`, `tests/wiki_helpers.py`, `tests/enrich_helpers.py`; neu `tests/cli_helpers.py`, `tests/conftest.py` | 3 (Ordner-Helfer), 10, 11 |
| fast alle `tests/test_*.py` | je Task die genannten; 10 und 11 viele |
| `README.md`, `docs/architecture.md`, `docs/extending.md`, `docs/sources.md`, `docs/wiki.md` | je die Sätze der Task |
| dieser Plan (Abschnitt „Ergebnis“ von Task 12) | 12 |

Die Tasks laufen streng nacheinander; jede liest die Dateien so, wie die vorige sie hinterlassen hat.
Task 4 muss vor Task 5 liegen (sonst landete die Liste `skipped` mit Hunderten Pfaden im
Laufprotokoll).

---

### Task 1: `gate` liefert ein `Verdict`; den Wartetext trägt die Vorbedingung (R7)

**Files:**
- Modify: `spine/sink/runner.py` (`Verdict`, `SinkRunner.gate`, `sync`; `waiting_for`,
  `_waiting_warnings`, `_WAITING`, `_WAITING_OTHER` löschen; Kommentar an `SyncSummary.warnings`),
  `spine/sink/preconditions.py` (`Precondition.waiting`, `EnrichmentCurrent.waiting`),
  `spine/sink/wiki.py` (`HomeWikiCurrent.waiting`), `spine/cli.py` (`_list_approvals`, `_show_chat`,
  `_approve`)
- Test: `tests/test_sink_runner.py`
- Docs: `README.md` (Zeile `spine/sink/`), `docs/architecture.md` (Abschnitte zum Gate, zu
  „Preconditions & the non-LLM mode“ und zu `approve`), `docs/extending.md`, falls es das Protokoll
  `Precondition` beschreibt (`git grep -n "Precondition" -- docs/extending.md`)

**Interfaces:**
- Consumes: nichts aus dieser Stufe.
- Produces (`spine/sink/runner.py`):

```python
@dataclass(frozen=True)
class Verdict:
    """What sync does with one chat (SinkRunner.gate). `kind` is "deleted", "deferred",
    "excluded", "unapproved" or "deliver"; `tags` are the areas a delivery carries (empty while
    the chat is deleted or waits for one of the runner's `preconditions`: its areas are not read
    then); `waiting` names the preconditions a deferred chat waits for, in the runner's order
    (empty unless `kind` is "deferred")."""
    kind: str
    tags: tuple[str, ...] = ()
    waiting: tuple[str, ...] = ()
```

  - `SinkRunner.gate(document_id: str) -> Verdict`: Reihenfolge wie heute (deleted → deferred
    (`preconditions`) → excluded → deferred (`delivery_preconditions`) → unapproved → deliver). Hält
    es an einer Stufe von Vorbedingungen, fragt es **jede** Vorbedingung dieser Stufe genau einmal
    und nennt die nicht bereiten in `waiting`; die spätere Stufe fragt es dann nicht.
  - `sync` fragt `gate` einmal je Chat und zählt `waiting` der zurückgestellten Chats; sind welche
    zurückgestellt und ist nichts geliefert, kommt je Vorbedingung (Reihenfolge `preconditions`, dann
    `delivery_preconditions`, je Name einmal) mit Zähler > 0 die Warnung
    `precondition.waiting.format(n=<Zahl der Chats>)`. Ein Chat, der auf zwei wartet, zählt für
    beide (wie heute).
  - `SyncSummary.warnings`: Kommentar „what the deferred chats wait for, one line per precondition,
    when nothing was delivered“.
- Produces (Protokoll `Precondition` in `spine/sink/preconditions.py`): `name: str`, `waiting: str`
  (die Warnung von `sync`, wenn Chats auf sie warten und keiner geliefert wurde; `{n}` = Zahl der
  Chats), `ready(document_id) -> bool`. Die Texte ziehen wörtlich aus `_WAITING` um:
  - `EnrichmentCurrent.waiting = "{n} conversation(s) wait for a current enrichment and none were
    pushed — run `spine enrich` (or `run --enrich`)."`
  - `HomeWikiCurrent.waiting = "{n} conversation(s) wait for the home wiki (no chat file there for
    their current state): run `spine sync` with the home wiki first."`
- Produces (`spine/cli.py`): `_list_approvals` liest `runner.gate(id).kind`; `_show_chat` nimmt
  `verdict = runner.gate(args.show)` und `verdict.waiting`; `_approve` merkt sich das `Verdict` je ID
  und fragt danach nichts mehr nach. Statt `"enrichment"`/`"home wiki"` stehen
  `EnrichmentCurrent.name`/`HomeWikiCurrent.name`. Ausgaben und rc bleiben byte-gleich.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests** (`tests/test_sink_runner.py`)

```python
class _Gate:   # the stub as today, plus: `waiting` (default f"{{n}} wait for {name}") and
               # `calls`, a Counter of the document ids `ready` was asked for

def test_a_sync_asks_each_precondition_once_per_chat(tmp_path):     # Review Focus 1
    # log = _two_docs(db); put_enrichment for both (s:med areas medical, s:gar areas garden)
    # a = _Gate({"s:med"}, "a")         (plain: s:gar not ready)
    # b = _Gate((), "b")                (delivery: s:med not ready)
    # SinkRunner(log, CursorStore(db), FakeSink(), sink_name="hindsight", preconditions=[a],
    #            delivery_preconditions=[b], areas_of=EnrichStore(db).areas).sync()
    # assert s.n_deferred == 2 and s.n_items == 0 and len(s.warnings) == 2
    # assert a.calls == Counter({"s:med": 1, "s:gar": 1})
    # assert b.calls == Counter({"s:med": 1})          # s:gar stopped at `a`

def test_the_waiting_text_comes_from_the_precondition(tmp_path):
    # log = _one_doc(db); gate = _Gate((), "stub", waiting="{n} chat(s) wait for the stub")
    # s = SinkRunner(..., preconditions=[gate]).sync()
    # assert s.warnings == ["1 chat(s) wait for the stub"]
```

Run: `python3 -m pytest -q tests/test_sink_runner.py -k "once_per_chat or waiting_text"`
Expected: FAIL (`a.calls` zählt 2 je Chat: `gate` und `_waiting_warnings`; der Text kommt aus dem
Rückfall `_WAITING_OTHER`).

- [ ] **Step 3: Implement** `Verdict`, `gate`, `sync`, die Texte an den Vorbedingungen, die CLI wie
  unter **Interfaces**; `waiting_for`, `_waiting_warnings`, `_WAITING`, `_WAITING_OTHER` löschen.

- [ ] **Step 4: Die übrigen Tests nachziehen** (`tests/test_sink_runner.py`)
  - `runner.gate(x) == ("excluded", ("garden",))` usw. → `== Verdict("excluded", ("garden",))`
    (`from spine.sink.runner import SinkRunner, Verdict`).
  - `test_waiting_for_names_the_preconditions_not_ready` →
    `test_a_deferred_verdict_names_every_precondition_not_ready`:
    `runner.gate("s:x").waiting == ("b", "b2")`, dann `("c",)`, dann `runner.gate("s:x").kind ==
    "deliver"`; der Runner ohne Vorbedingungen: `Verdict("deliver")`.
  - `test_waiting_for_follows_the_gate` → `test_the_verdict_waits_only_for_what_stops_the_gate`:
    dieselben Fälle über `gate(doc).waiting` (`("enrichment",)`, `()` beim ausgeschlossenen und beim
    gelöschten Chat, `("home wiki",)`).
  - `test_the_warning_names_what_deferred_chats_wait_for`: Der Stub der Hauptwiki bekommt
    `waiting=HomeWikiCurrent.waiting`; der Fall mit `_Gate(name="a")`, `_Gate(name="b")` erwartet
    `["2 wait for a", "2 wait for b"]`. Die beiden langen Texte bleiben als Literale im Test.

- [ ] **Step 5: Run to verify they pass**

Run: `python3 -m pytest -q tests/test_sink_runner.py tests/test_sink_preconditions.py tests/test_cli_approvals.py tests/test_cli_wiki.py tests/test_sink_wiki_home.py`
Expected: PASS (die CLI-Ausgaben sind unverändert).

- [ ] **Step 6: Mutationen,** je einzeln, danach zurücknehmen:
  1. In `sync` für die Warnungen `self.gate(document_id)` je zurückgestelltem Chat noch einmal
     rufen → `test_a_sync_asks_each_precondition_once_per_chat` FAIL.
  2. In `gate` nur den ersten nicht bereiten Namen nehmen (Kurzschluss) →
     `test_a_deferred_verdict_names_every_precondition_not_ready` FAIL.

- [ ] **Step 7: Nachsuchen**

Run: `git grep -n -e "waiting_for" -e "_WAITING" -e '"home wiki" in' -e '"enrichment" in' -- spine tests README.md ':(glob)docs/*.md'`
Expected: keine Ausgabe.

- [ ] **Step 8: Docs**
  - `README.md`, Zeile `spine/sink/`: `runner.py` = `SinkRunner` (`gate` → `Verdict`: deleted →
    deferred → excluded → deferred (delivery preconditions) → unapproved → deliver, with the tags a
    delivery carries and what a deferred chat waits for); `preconditions.py` = `Precondition`
    Protocol (`name`, `waiting` = sync's warning, `ready`) + `EnrichmentCurrent`.
  - `docs/architecture.md`: `SinkRunner.gate(document_id)` gibt ein `Verdict`; „(`SinkRunner.waiting_for`,
    the names of the preconditions not ready)“ → „(the verdict's `waiting`; the warning's text is the
    precondition's `waiting`)“; bei `approve` `runner.waiting_for` → „the verdict's `waiting`“.

- [ ] **Step 9: Ganze Suite grün, Commit**
  `refactor(sink): gate returns a Verdict with what a chat waits for; the precondition carries its text`
  (`git add spine/sink/runner.py spine/sink/preconditions.py spine/sink/wiki.py spine/cli.py tests/test_sink_runner.py README.md docs/architecture.md`, dazu `docs/extending.md`, falls geändert)

---

### Task 2: Ein `git ls-files` je Commit der Wiki (R8)

**Files:**
- Modify: `spine/wiki/repo.py` (`commit_all`, `_present`, neu `_matches`, `_pathspec_regex`)
- Test: `tests/test_wiki_repo.py`

**Interfaces:**
- Consumes: nichts.
- Produces (`spine/wiki/repo.py`, privat):
  - `_present(repo, extra_env: dict[str, str] | None = None) -> list[str]`: die `WIKI_PATHS` (in
    ihrer Reihenfolge), zu denen der Index eine Datei führt oder der Arbeitsbaum eine nicht
    ignorierte, unverfolgte hat – aus **einem** `git ls-files -z --cached --others
    --exclude-standard -- <alle WIKI_PATHS>` (mit `-z`: kein Quoting von Umlauten).
  - `_matches(pathspec: str, path: str) -> bool`: ob `path` (relativ zum Repo, wie `ls-files` ihn
    nennt) zu `pathspec` gehört, wie git es entscheidet: eine wörtliche Angabe trifft sich selbst und
    alles darunter (`spec` oder `spec/…`); `:(glob)` übersetzt `**/` in „null oder mehr Ordner“ und
    `*` in „beliebig viele Zeichen außer `/`“, alles andere wörtlich. Eine andere Magie (`:(icase)`
    usw.) ist ein `ValueError` (WIKI_PATHS nutzt keine).
  - `commit_all` ruft `_present` einmal; Meldungen, Rückgaben und die übrigen git-Befehle bleiben.

- [ ] **Step 1: Die Zahl der Tests notieren** und die Zeit der git-lastigen Tests:
  `python3 -m pytest -q tests/test_sink_wiki_remote.py tests/test_wiki_remote.py tests/test_sink_wiki.py tests/test_sink_wiki_home.py tests/test_wiki_repo.py`
  (beim Planen 117,0 s).

- [ ] **Step 2: Write the tests** (`tests/test_wiki_repo.py`)

```python
def test_present_agrees_with_git_for_every_wiki_path(tmp_path):        # Review Focus 2
    # repo = init_repo(tmp_path / "w"); write "x\n" to: chats/a.md, chats/2026/b.md,
    #   chats/x/y/c.md, chats/2026/.DS_Store, chats/2026/.b.md.123.tmp, chats/2026/b.md.tmp,
    #   chats/2026/ä.md, chats/2026/ign.md, pages/ai/p.md, pages/top.md, _meta/pages/ai/p.json,
    #   _meta/pages/p.json.tmp, _meta/topics.toml, _meta/mapping.toml, _meta/review.md,
    #   notes/n.md, README.md, README.md.d/x.md, SCHEMA.md, wiki-schema.toml, x.md, chats.md;
    #   .gitignore = "chats/2026/ign.md\n"
    # git add + commit chats/2026/b.md and README.md, then delete chats/2026/b.md by hand
    # listed = set of `git ls-files -z --cached --others --exclude-standard -- *WIKI_PATHS`
    # for spec in WIKI_PATHS:
    #     by_git = set of `git ls-files -z --cached --others --exclude-standard -- spec`
    #     assert {p for p in listed if repo_module._matches(spec, p)} == by_git, spec
    # assert repo_module._present(repo) == [spec for spec in WIKI_PATHS if by_git_of[spec]]
    # remove pages/ and _meta/pages/ (rm -r): assert the two page globs are not in _present(repo)

def test_commit_all_lists_the_wiki_paths_once(tmp_path, monkeypatch):
    # wrap repo_module._run as def run(repo, *args, **kw): seen.append(args[0]); return real(...)
    #   (args[0] is the git subcommand)
    # write chats/2026/x.md; assert commit_all(repo, "m") is True
    # assert seen.count("ls-files") == 1
```

Run: `python3 -m pytest -q tests/test_wiki_repo.py -k "agrees_with_git or lists_the_wiki_paths_once"`
Expected: FAIL (`_matches` fehlt; `ls-files` läuft achtmal).

- [ ] **Step 3: Implement** wie unter **Interfaces**; der Docstring von `commit_all` sagt „one
  `git ls-files` over all of them“.

- [ ] **Step 4: Run** `python3 -m pytest -q tests/test_wiki_repo.py tests/test_wiki_remote.py tests/test_sink_wiki.py`
  → PASS.

- [ ] **Step 5: Mutationen,** je einzeln, danach zurücknehmen:
  1. `**/` als „ein oder mehr Ordner“ übersetzen → `test_present_agrees_with_git_for_every_wiki_path`
     FAIL (`chats/a.md`, `pages/top.md`).
  2. Eine wörtliche Angabe als Präfix ohne `/`-Grenze nehmen (`README\.md.*`) → derselbe Test FAIL
     (`README.md.d/x.md`, das git der Angabe `README.md` nicht zuordnet).

- [ ] **Step 6: Die Zeit erneut messen** (dieselben fünf Dateien) und beide Zahlen im Bericht nennen.

- [ ] **Step 7: Docs:** `git grep -n "ls-files" -- README.md ':(glob)docs/*.md'` → keine Ausgabe
  erwartet; sonst den Satz anpassen.

- [ ] **Step 8: Ganze Suite grün, Commit**
  `perf(wiki): one git ls-files per commit, matched to the wiki paths in Python`
  (`git add spine/wiki/repo.py tests/test_wiki_repo.py`)

---

### Task 3: Die letzten Traceback-Pfade: die Datenbank, `export`, unlesbare Ordner beim Einlesen

**Files:**
- Modify: `spine/cli.py` (neu `_database_message`, `main`, `_run_recorded`), `spine/log.py` und
  `spine/runlog.py` (das `mkdir` im Konstruktor), `spine/export.py` (`export_jsonl`),
  `spine/ingest.py` (`_iter_files`, `ingest_path`, Docstring „A database error …“)
- Test: `tests/test_cli.py`, `tests/test_export.py`, `tests/test_ingest.py`, `tests/helpers.py`
  (neu `unsearchable_folder`; `unlistable_folder` bekommt `name="locked"`)
- Docs: `README.md` (Zeile `spine/export.py`, „next to it“; ein Satz zu Fehlern der Datenbank),
  `docs/architecture.md` (Absatz zu abgelehnten Dateien, „A folder that cannot be listed …“, der Satz
  „A database error while appending …“ und der Absatz „Run log“), `docs/sources.md` (Satz zu
  abgelehnten Dateien)

**Interfaces:**
- Consumes: nichts.
- Produces (`spine/cli.py`):

```python
def _database_message(db: str, exc: BaseException) -> str:
    """The one line for a database the command cannot use: `cannot use the database <db>:
    <why>`, <why> being "is a folder" when `db` is a folder, else the error's text (`file is not
    a database`, `attempt to write a readonly database`, `database is locked`, …)."""
```

  - `main`: nach dem Laden der Konfiguration (`config error: …` bleibt zuerst) läuft der ganze
    Befehl – auch das Öffnen und Starten des Laufprotokolls in `_run_recorded` – in
    `try … except sqlite3.Error`; dort `print(_database_message(_resolve_db(args), exc))`, rc 2.
  - `_run_recorded`: Ein `sqlite3.Error` des Befehls wird mit rc 2 und `_database_message(…)` als
    `error` eingetragen und weitergereicht (`main` druckt ihn); scheitert dann auch das Schreiben des
    Eintrags mit einem `sqlite3.Error`, wird dieser zweite verschluckt. Lässt sich das Protokoll gar
    nicht öffnen oder starten, gibt es keinen Eintrag. Jede andere Ausnahme wie heute: rc 1, Traceback
    (`test_cli_command_that_raises_is_recorded_with_rc_1` bleibt).
  - `EventLog.__init__` und `RunLog.__init__`: ein `OSError` aus dem `mkdir` des Ordners der DB wird
    `sqlite3.OperationalError(str(exc))` (from exc) – so fängt `main` nur das Öffnen der Stores, nicht
    jeden `OSError` eines Befehls. `--db x.db/sub.db` mit `x.db` als Datei wird damit
    `cannot use the database x.db/sub.db: [Errno 17] File exists: 'x.db'`.
  - Unverändert: `export` mit einem Ordner als DB meldet `export failed: no database at <db>`
    (`_cmd_export` prüft `is_file` vorher).
- Produces (`spine/export.py`): `export_jsonl(log, out_path)` – Ziel ist `out_path`, als Symlink
  dessen Ziel (`Path.resolve()`); ein Ordner als Ziel →
  `OSError(errno.EISDIR, os.strerror(errno.EISDIR), str(out_path))`, bevor etwas geschrieben wird;
  die Temp-Datei entsteht neben dem Ziel und **innerhalb** des `try`; ein ersetzter Dump gibt seinen
  Modus an die Temp-Datei weiter (`os.chmod` vor `os.replace`). Alles wie heute verpackt:
  `cannot write <out_path>: <OSError>`. Der Docstring sagt das (Symlink, Modus, Ordner).
- Produces (`spine/ingest.py`):
  - `_iter_files(path: Path, normalizer) -> tuple[list[Path], list[tuple[Path, OSError]]]`: die
    regulären Dateien unter `files_glob` und die unlesbaren Stellen: der Ordner `path` selbst, wenn er
    sich nicht listen lässt; bei einem `files_glob` mit `**` jeder Ordner darunter, der sich nicht
    listen lässt (`os.walk(path, onerror=…)`, folgt keinen Symlinks wie `Path.glob`); jeder Treffer,
    dessen `stat` mit einem anderen `OSError` als `FileNotFoundError` scheitert. Ein
    `FileNotFoundError` (toter Symlink, verschwunden) übergeht den Treffer wie heute `is_file()`.
  - `ingest_path`: jede unlesbare Stelle zählt als Datei und wird abgelehnt mit
    `cannot read <stelle>: <OSError>` (wie heute der Ordner); `strict` hebt an der ersten. Lässt sich
    schon die Art von `path` nicht feststellen (`path.is_dir()` wirft), wird `path` so abgelehnt.
    Docstring entsprechend.
- Produces (`tests/helpers.py`): `unlistable_folder(parent: Path, *files: Path, name: str = "locked")`
  (heute mit `tmp_path`; der Ordner entsteht als `parent / name`) und
  `unsearchable_folder(parent, *files, name="unsearchable")`: dasselbe mit Modus `0o444` (listbar,
  nicht durchsuchbar), danach `0o755`.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_cli.py
_EVERY_COMMAND = [["ingest"], ["export", "out.jsonl"], ["import", "dump.jsonl"], ["stats"],
                  ["sync"], ["run"], ["enrich"], ["delete", "x:y"], ["approvals", "--sink", "s"],
                  ["approve", "x:y", "--sink", "s"], ["reject", "x:y", "--sink", "s"],
                  ["wiki", "regen"], ["docs"]]

@pytest.mark.parametrize("argv", _EVERY_COMMAND, ids=lambda a: a[0])
@pytest.mark.parametrize("kind", ["file", "folder"])
def test_a_db_that_is_no_database_stops_every_command(tmp_path, monkeypatch, capsys, argv,
                                                      kind):                  # Review Focus 3
    # monkeypatch.chdir(tmp_path); spine.toml in tmp_path with one [[sink]] "s" (provider
    #   hindsight, base_url, bank, approval = "manual"): approvals/approve/reject check the config
    #   before they open the database
    # db = tmp_path / "x.db"; file: db.write_text("not a database\n"); folder: db.mkdir()
    # before = sorted(p.name for p in tmp_path.iterdir()) and (file) db.read_bytes()
    # assert main([*argv, "--db", str(db)]) == 2
    # file:   capsys lines == [f"cannot use the database {db}: file is not a database"]
    # folder: capsys lines == [f"cannot use the database {db}: is a folder"],
    #         except export: [f"export failed: no database at {db}"]
    # the listing (and the bytes) unchanged: no -wal, -shm, journal, run record

_RECORDED = [["ingest", str(BASE), "--source", "perplexity"], ["sync"], ["run"], ["enrich"],
             ["delete", "x:y"], ["wiki", "regen"]]

@needs_an_unlistable_folder                       # root writes a read-only file anyway
@pytest.mark.parametrize("argv", _RECORDED, ids=lambda a: a[0])
def test_a_read_only_database_stops_every_recorded_command(tmp_path, capsys, argv):
    # db = tmp_path / "ro.db"; main(["ingest", str(BASE), "--source", "perplexity", "--db", db])
    # db.chmod(0o444); capsys.readouterr()
    # assert main([*argv, "--db", str(db)]) == 2
    # capsys lines == [f"cannot use the database {db}: attempt to write a readonly database"]
    # finally db.chmod(0o644)

def test_a_database_error_mid_command_is_one_line_and_recorded(tmp_path, monkeypatch, capsys):
    # monkeypatch EventLog.append to raise sqlite3.OperationalError("database is locked")
    # assert main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)]) == 2
    # line = f"cannot use the database {db}: database is locked"
    # capsys lines[-1] == line and lines.count(line) == 1
    # monkeypatch.undo(); run = _runs(db)[0]: run.rc == 2 and run.details["error"] == line

def test_a_db_below_a_file_is_one_line(tmp_path, capsys):
    # (tmp_path / "f").write_text("x"); db = tmp_path / "f" / "sub.db"
    # for argv in (["stats"], ["ingest", str(BASE), "--source", "perplexity"]):
    #     assert main([*argv, "--db", str(db)]) == 2
    #     capsys lines == [f"cannot use the database {db}: [Errno 17] File exists: "
    #                      f"'{tmp_path / 'f'}'"]

@pytest.mark.parametrize("out", [".", "/", "", "sub"])
def test_export_into_a_folder_is_an_error(tmp_path, monkeypatch, capsys, out):
    # chdir(tmp_path); (tmp_path / "sub").mkdir(); ingest BASE into db
    # shown = str(Path(out))       ("" shows as ".")
    # assert main(["export", out, "--db", str(db)]) == 2
    # last line == f"export failed: cannot write {shown}: [Errno 21] Is a directory: '{shown}'"
    # no file named *.tmp anywhere below tmp_path

@needs_an_unlistable_folder
def test_ingest_of_an_unlistable_subfolder_ends_with_rc_2(tmp_path, capsys):
    # folder tmp_path/"cc" with FIX_CLAUDE_CODE/"linear.jsonl"; unlistable_folder(cc, FORKS) as sub
    # assert main(["ingest", str(cc), "--source", "claude-code", "--db", db]) == 2
    # a line startswith f"    REJECTED {sub}: cannot read {sub}: [Errno 13] "
    # last line == "TOTAL n_files=2 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 n_rejected=1"
    #   (n_new as linear.jsonl gives it; look it up once)

# tests/test_export.py
def test_export_keeps_the_mode_of_an_earlier_dump(tmp_path):              # Review Focus 4
    # export once; out.chmod(0o600); export again
    # assert stat.S_IMODE(out.stat().st_mode) == 0o600

def test_export_writes_through_a_symlink(tmp_path):                       # Review Focus 4
    # real = tmp_path / "keep" / "dump.jsonl" with "old\n"; link = tmp_path / "latest.jsonl" -> real
    # export_jsonl(log, link) == (n, 0) with n > 0
    # assert link.is_symlink() and link.resolve() == real.resolve()
    # assert len(real.read_text().splitlines()) == n
    # no *.tmp in tmp_path or tmp_path/"keep"

# tests/test_ingest.py
@needs_an_unlistable_folder
def test_files_of_a_folder_that_cannot_be_searched_are_rejected(tmp_path):
    # with unsearchable_folder(tmp_path, FIX / BASE, FIX / LORA) as folder:
    #     s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    # assert (s.n_files, s.n_new, s.n_rejected) == (2, 0, 2)
    # for each (path, reason): reason.startswith(f"cannot read {path}: [Errno 13] ")

@needs_an_unlistable_folder
def test_a_subfolder_that_cannot_be_listed_is_rejected_under_a_recursive_glob(tmp_path):
    # Review Focus 5. cc = tmp_path / "cc" with linear.jsonl;
    # with unlistable_folder(cc, FIX_CLAUDE_CODE / "forks.jsonl") as sub:
    #     s = ingest_path(cc, source="claude-code", log=log, now=NOW)
    # assert s.n_files == 2 and s.n_new > 0 and s.n_rejected == 1
    # ((path, reason),) = s.rejected; path == str(sub)
    # reason.startswith(f"cannot read {sub}: [Errno 13] ")
    # strict=True: raises NormalizationError starting f"{sub}: cannot read {sub}: [Errno 13] "

@needs_an_unlistable_folder
def test_a_file_in_a_folder_that_cannot_be_searched_is_rejected(tmp_path):
    # with unsearchable_folder(tmp_path, FIX / BASE) as folder:
    #     s = ingest_path(folder / BASE, source="perplexity", log=log, now=NOW)
    # assert (s.n_files, s.n_rejected) == (1, 1)
    # s.rejected[0][1].startswith(f"cannot read {folder / BASE}: [Errno 13] ")

@needs_an_unlistable_folder
def test_a_flat_glob_does_not_look_into_subfolders(tmp_path):            # Review Focus 5
    # folder with FIX / BASE; with unlistable_folder(folder, FIX / LORA):
    #     s = ingest_path(folder, source="perplexity", ...)
    # assert (s.n_files, s.n_rejected) == (1, 0)
```

  `FIX_CLAUDE_CODE` steht in `tests/test_ingest.py` schon; in `tests/test_cli.py` daneben anlegen.
  Bestehende Aufrufe von `unlistable_folder(tmp_path, …)` bleiben gültig (gleicher Ordner
  `tmp_path / "locked"`).

Run: `python3 -m pytest -q tests/test_cli.py tests/test_export.py tests/test_ingest.py -k "no_database or read_only_database or mid_command or below_a_file or into_a_folder or unlistable_subfolder or keeps_the_mode or through_a_symlink or cannot_be_searched or recursive_glob or flat_glob"`
Expected: FAIL (Tracebacks bei der Datenbank und der Lauf mit rc 1 eingetragen, `ValueError` bei
`.`, Modus 0644, der Link ersetzt, `PermissionError` beim Suchen, der Unterordner still übergangen);
`test_a_flat_glob_…` PASS (heute richtig; Mutation in Step 6).

- [ ] **Step 3: Implement** `_database_message`, den Handler in `main`, `_run_recorded` und das
  `mkdir` in `EventLog`/`RunLog` wie unter **Interfaces**.

- [ ] **Step 4: Implement** `export_jsonl` wie unter **Interfaces**.

- [ ] **Step 5: Implement** `_iter_files` und `ingest_path` wie unter **Interfaces**.

- [ ] **Step 6: Mutationen,** je einzeln, danach zurücknehmen:
  1. Den Handler in `main` entfernen → `test_a_read_only_database_stops_every_recorded_command` und
     `test_a_database_error_mid_command_is_one_line_and_recorded` FAIL (Traceback). Den Zweig
     `is a folder` streichen → der Ordner-Fall von `test_a_db_that_is_no_database_stops_every_command`
     FAIL (SQLite sagt `unable to open database file`). In `_run_recorded` rc 1 statt 2 eintragen →
     `…_mid_command_…` FAIL.
  2. `os.walk` ohne `onerror` → `test_a_subfolder_that_cannot_be_listed_…` FAIL.
  3. `os.walk` auch bei flachem Glob → `test_a_flat_glob_does_not_look_into_subfolders` FAIL.
  4. Einen `stat`-Fehler als „keine Datei“ nehmen → `test_files_of_a_folder_that_cannot_be_searched…`
     FAIL.
  5. In `export_jsonl` `resolve()` weglassen → `test_export_writes_through_a_symlink` FAIL.

- [ ] **Step 7: Run** `python3 -m pytest -q tests/test_cli.py tests/test_export.py tests/test_import.py tests/test_ingest.py tests/test_ingest_claude_code.py`
  → PASS.

- [ ] **Step 8: Docs**
  - `README.md`, Zeile `spine/export.py`: „…writes the dump into a temp file next to it that replaces
    an earlier dump only once the new one is complete“ → „…writes the dump into a temp file next to the
    output file (through a symlink: next to the file it points to, which it replaces); an earlier dump
    is replaced only once the new one is complete and keeps its mode; a folder as the output is an
    error.“ Dazu im CLI-Teil (wo `--db` beschrieben ist, sonst unter den Befehlen): „A database the
    command cannot use – a folder, a file SQLite cannot read, a read-only or a locked one – ends it
    with one line, `cannot use the database <path>: <why>` (rc 2).“
  - `spine/ingest.py` (Docstring von `ingest_path`) und `docs/architecture.md`: „A database error
    while appending is not caught (it propagates).“ → „A database error while appending is not caught
    here: it propagates, and the CLI ends the command with `cannot use the database <db>: <error>`
    (rc 2).“ Im Absatz „Run log“ (`git grep -n "rc 1" -- README.md ':(glob)docs/*.md'`): ein Befehl,
    der an der Datenbank scheitert, steht mit rc 2 und dieser Zeile im Protokoll, sofern es sich noch
    schreiben lässt.
  - `docs/architecture.md` und `docs/sources.md`, Satz zu abgelehnten Dateien: „A folder that cannot
    be listed is rejected …“ ergänzen um „…; so is, for claude-code's recursive search, every folder
    below it that cannot be listed, and every file whose folder cannot be searched“.

- [ ] **Step 9: Ganze Suite grün, Commit**
  `fix: one-line errors for a database the command cannot use, export into a folder or through a symlink, unreadable folders while ingesting`
  (`git add spine/cli.py spine/log.py spine/runlog.py spine/export.py spine/ingest.py tests/helpers.py tests/test_cli.py tests/test_export.py tests/test_ingest.py README.md docs/architecture.md docs/sources.md`)

---

### Task 4: Toter Code (Review §3)

**Files:**
- Modify: `spine/wiki/chatfile.py` (`chat_path`), `spine/enrich/runner.py` (`_candidates`, Import von
  `ENRICH_VERSION`), `spine/enrich/store.py` (Kommentar in `is_current`), `spine/enrich/enricher.py`
  (`EnrichOutcome`, `EnrichError`), `spine/enrich/llm.py` (`_token_count(value: object)`),
  `spine/ingest.py` (`IngestSummary.skipped`), `spine/normalizer/perplexity.py` (`_parse_round`),
  `spine/normalizer/claude_chat.py` (`_ROOT_SENTINEL`), `spine/sink/hindsight.py`,
  `spine/sink/radar.py` (`status >= 300`), `spine/sink/wiki.py` (`page_repairs` in `_finish`)
- Test: `tests/test_wiki_chatfile.py`, `tests/test_enrich_runner.py`, `tests/test_enrich_enricher.py`,
  `tests/test_enrich_store.py`, `tests/test_sink_preconditions.py`, `tests/test_ingest_claude_code.py`,
  `tests/test_normalizer_claude_chat.py`, `tests/test_sink_wiki.py`, `tests/test_sink_wiki_home.py`,
  `tests/test_cli_wiki.py` (`page_repairs` ändert die Details und die gedruckte Zeile `finish:`:
  `git grep -n -e '"page_calls"' -e 'page_calls=' -- tests` – beim Prüfen 8 in `test_sink_wiki`,
  3 in `test_sink_wiki_home`, 6 in `test_cli_wiki`)
- Docs: `docs/wiki.md` (Beispielzeile `finish:`, der Punkt zu `page_calls` und der Satz „shows what a
  run cost (`page_calls`, …)“)

**Interfaces:**
- Consumes: nichts.
- Produces:
  - `chatfile.chat_path` gelöscht; die beiden Asserts in `tests/test_wiki_chatfile.py` prüfen
    `chat_paths(…)[0]` (dieselben Literale).
  - `EnrichRunner`: `document_ids` müssen Chats der SSOT sein (die CLI prüft sie mit `_chat_error`);
    der Docstring sagt das, `LookupError` entfällt. Der Fall „unknown document“ in
    `test_enrich_runner.py` entfällt; die CLI hält ihn mit
    `test_enrich_unknown_id_or_bad_since_writes_nothing` fest.
  - `EnrichOutcome(result, chat_date, parts, repairs, repair_errors, input_tokens, output_tokens)` –
    ohne `calls` (Docstring entsprechend); `EnrichError(message, *, input_tokens, output_tokens)`.
  - `IngestSummary` ohne `skipped`; `n_skipped` bleibt.
  - `PerplexityNormalizer._parse_round(self, round_text: str, base_meta: dict) -> list[dict]`.
  - `tests/test_normalizer_claude_chat.py`: `ROOT_SENTINEL = "00000000-0000-4000-8000-000000000000"`
    mit dem Kommentar „the parent Claude's export gives a chat's first message“; `claude_chat.py`
    behält nur seinen Kommentar („a parent that is the sentinel or otherwise not a known message …“).
  - `HindsightSink.upsert`/`RadarSink.upsert`: `with urllib.request.urlopen(…): pass` ohne
    Statusprüfung (urllib wirft für jeden Status außerhalb 2xx, den es nicht weiterleitet).
  - `EnrichRunner.run` speichert `enrich_version=ENRICH_VERSION` (Import aus `spine.enrich.schema`,
    wie `store.py`); `from spine.enrich import store as store_module` entfällt, ebenso der Kommentar
    „so a test can raise it“ in `is_current`.
  - `WikiSink._finish`, Details: nach `"page_calls": tally.calls` neu `"page_repairs": tally.repairs`.
  - `spine/enrich/llm.py`: `_token_count(value: object) -> int | None` (nur die Annotation; Ledger,
    Stufe 1).

- [ ] **Step 1: Die Zahl der Tests notieren**, dann jede Fundstelle noch einmal prüfen:

Run: `git grep -n -E -e "chat_path\b" -e "out\.calls|err\.calls|calls=tally" -e "\.skipped\b" -e "_ROOT_SENTINEL" -e "status >= 300" -e "store_module" -- spine tests` und `git grep -n "LookupError" -- spine/enrich/runner.py tests/test_enrich_runner.py`
Expected: wie unter „Nachgeprüft“; jeder andere Treffer wird vor dem Löschen gelesen und im Bericht
genannt.

- [ ] **Step 2: Write the failing test** (`tests/test_sink_wiki.py`)

```python
def test_sync_reports_the_page_repairs(tmp_path):
    # a wiki with PROMOTE as in test_sync_writes_chat_files_index_mapping_review_and_commits;
    # the fake LLM answers the page call first with "not json", then with page_reply(...)
    # details = the sync's finish details
    # assert (details["page_calls"], details["page_repairs"]) == (2, 1)
```

Run: `python3 -m pytest -q tests/test_sink_wiki.py -k page_repairs` → FAIL (`KeyError: 'page_repairs'`).

- [ ] **Step 3: Löschen und verdrahten** wie unter **Interfaces**.

- [ ] **Step 4: Tests nachziehen**
  - `tests/test_enrich_enricher.py`: jedes `out.calls`/`err.calls` wird `len(client.calls)` des
    Fake-Clients des Tests (dieselbe Zahl; im Tupel an dieselbe Stelle).
  - `tests/test_ingest_claude_code.py::test_dir_ingest_finds_sessions_and_skips_subagents`: statt
    der Liste prüft er, dass kein Event aus `subagents/agent-deadbeef.jsonl` in der SSOT liegt (keine
    `document_id`, die die Session-ID dieser Datei trägt); `n_skipped == 1` bleibt.
  - `tests/test_enrich_runner.py::test_version_bump_makes_every_enrichment_stale` →
    `test_an_older_enrich_version_is_stale`: beide Chats mit
    `put_enrichment(db, log, d, version=ENRICH_VERSION - 1)`; ein Lauf reichert beide an (2, 2, 0, 0,
    0) und speichert `ENRICH_VERSION`; der nächste überspringt beide.
  - `tests/test_sink_preconditions.py`: statt des Monkeypatch
    `put_enrichment(db, log, "s:x", version=ENRICH_VERSION - 1)` → nicht bereit; danach aktuell →
    bereit. `tests/test_enrich_store.py`: die zwei Monkeypatch-Zeilen entfallen (der Fall
    `version=ENRICH_VERSION - 1` steht schon da).
  - Jeder Test, der die Details einer Wiki als ganzes Dict vergleicht, bekommt `"page_repairs": 0`;
    jede festgenagelte Zeile `finish: … page_calls=N …` bekommt danach ` page_repairs=0` (oder den
    Wert des Laufs).

- [ ] **Step 5: Mutation** – `page_repairs` aus `tally.calls` melden → `test_sync_reports_the_page_repairs`
  FAIL; zurücknehmen.

- [ ] **Step 6: Nachsuchen**

Run: `git grep -n -e "def chat_path\b" -e "calls=tally" -e "\.skipped\b" -e "_ROOT_SENTINEL" -e "status >= 300" -e "store_module" -- spine tests`
Expected: keine Ausgabe.

- [ ] **Step 7: Docs** – `docs/wiki.md`: in der Beispielzeile `finish:` nach `page_calls=6`
  `page_repairs=0`; der Punkt zu den Kosten: „`page_calls`, `page_input_tokens` and
  `page_output_tokens` are what the pages cost (repair rounds included); `page_repairs` counts the
  repair rounds among the calls – many of them say the page prompt asks for something the model gets
  wrong; the token counts are 0 when the endpoint reports no usage.“ Der Satz „shows what a run cost
  (`page_calls`, `page_input_tokens`, `page_output_tokens`)“ nennt `page_repairs` mit.

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor: drop dead code (chat_path, calls, skipped, status checks, the ENRICH_VERSION hook); report page_repairs`
  (`git add` die geänderten Dateien aus **Files** einzeln)

---

### Task 5: Kleine Duplikate im Kern: Zählwerte und Laufprotokoll (Review §3)

**Files:**
- Modify: `spine/normalizer/base.py`, `spine/normalizer/claude_code.py`, `spine/normalizer/hermes.py`
  (`first_json_line`); `spine/log.py` (`read_with_offsets`), `spine/export.py`; `spine/ingest.py`
  (`IngestSummary`), `spine/cli.py` (`_ingest_entries`, `_record_ingest`, `_run_enrichment`,
  `_cmd_sync`; `_INGEST_COUNTS`, `_ENRICH_COUNTS` löschen); `spine/sink/runner.py`
  (`SyncSummary.finish`), `spine/sink/base.py` (Docstring nennt `finish_details`)
- Test: `tests/test_normalizer_helpers.py`, `tests/test_log_append.py`, `tests/test_ingest.py`,
  `tests/test_cli.py`, `tests/test_cli_enrich.py` (und jede Datei mit `finish_details` oder einem
  ganzen Laufeintrag)
- Docs: `docs/architecture.md`, `docs/extending.md` (`SyncSummary.finish`, Absatz „Run log“)

**Interfaces:**
- Consumes: Task 4 (`IngestSummary` ohne `skipped`).
- Produces:
  - `spine/normalizer/base.py`: `first_json_line(text: str) -> dict | None` – das erste nicht leere
    Zeilenobjekt als dict, sonst None (Rumpf aus `claude_code._first_json_line`; vorher mit dem aus
    `hermes.py` vergleichen und eine Abweichung im Bericht nennen). Beide Normalizer importieren es.
  - `EventLog.read_with_offsets(from_offset: int = 0) -> Iterator[tuple[int, Event]]`; `read` gibt
    davon die Events; `export._iter_events_with_offset` entfällt, `export.py` liest `log._con` nicht
    mehr.
  - `IngestSummary`: `COUNTS: ClassVar[tuple[str, ...]] = ("n_files", "n_new", "n_duplicate",
    "n_deleted", "n_skipped", "n_rejected")` (die Reihenfolge der Ausgabe);
    `add(self, other: IngestSummary) -> None` (Zähler summiert, `rejected` angehängt);
    `counts_line(self) -> str` (`"n_files=… n_new=… … n_rejected=…"`). Die CLI druckt
    `f"  [{source}] {path}: {s.counts_line()}"` und `f"TOTAL {total.counts_line()}"` – byte-gleich
    zu heute.
  - Laufprotokoll: `args._run_details["ingest"] = asdict(total)`,
    `args._run_details["enrich"] = asdict(summary)`, der Eintrag eines Sinks `asdict(summary)` (bei
    einem Fehler des Sinks weiter `{"error": …}`). `SyncSummary.finish_details` heißt `finish`.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_normalizer_helpers.py
@pytest.mark.parametrize("text, expected", [("", None), ("\n\n{\"a\": 1}\n{\"b\": 2}", {"a": 1}),
                                            ("[1]", None), ("{bad", None), ("  \n{}", {})])
def test_first_json_line(text, expected):
    assert first_json_line(text) == expected

# tests/test_log_append.py
def test_read_with_offsets_gives_each_event_its_offset(tmp_path):
    # append three events; list(log.read_with_offsets()) == [(1, e1), (2, e2), (3, e3)]
    # list(log.read_with_offsets(1)) == [(2, e2), (3, e3)]

# tests/test_ingest.py
def test_ingest_summaries_add_up():
    # a = IngestSummary(n_files=1, n_new=2, rejected=[("x", "r")]); b = IngestSummary(n_files=3,
    #   n_rejected=1, rejected=[("y", "s")]); a.add(b)
    # assert a.counts_line() == ("n_files=4 n_new=2 n_duplicate=0 n_deleted=0 n_skipped=0 "
    #                            "n_rejected=1") and a.rejected == [("x", "r"), ("y", "s")]
```

  Kein neuer CLI-Test für das Laufprotokoll: `tests/test_cli.py` vergleicht die Schlüssel schon mit
  `_INGEST_COUNTS` und `_SINK_COUNTS` (Konstanten im Test). Diese werden aus den Feldern abgeleitet
  (`{f.name for f in fields(IngestSummary)}`, ebenso `SyncSummary`), und für `enrich` kommt in
  `tests/test_cli_enrich.py` an den Test, der den Laufeintrag liest, ein Assert
  `set(r.details["enrich"]) == {f.name for f in fields(EnrichSummary)}` dazu. Danach scheitern die
  Sink-Asserts (heute fehlen `failed`, `warnings`, `finish` im Eintrag, solange sie leer sind).

Run: `python3 -m pytest -q tests/test_normalizer_helpers.py tests/test_log_append.py tests/test_ingest.py tests/test_cli.py tests/test_cli_enrich.py`
Expected: FAIL (die drei neuen Tests; die Schlüssel der Sink-Einträge).

- [ ] **Step 3: Implement** in dieser Reihenfolge, nach jedem Punkt die betroffenen Tests:
  `first_json_line`; `read_with_offsets` und `export.py`; `IngestSummary` und die CLI; `asdict` fürs
  Laufprotokoll und `SyncSummary.finish`.

- [ ] **Step 4: Tests nachziehen:** jeder Vergleich eines ganzen Sink-Eintrags im Laufprotokoll
  bekommt `"failed": [], "warnings": [], "finish": None` (oder die Werte des Laufs);
  `summary.finish_details` → `summary.finish`.

- [ ] **Step 5: Mutation** – in `_cmd_sync` den Eintrag wieder von Hand ohne die leeren Listen bauen
  → die abgeleiteten Schlüssel-Asserts in `tests/test_cli.py` FAIL; zurücknehmen.

- [ ] **Step 6: Nachsuchen**

Run: `git grep -n -e "_first_json_line" -e "_INGEST_COUNTS" -e "_ENRICH_COUNTS" -e "finish_details" -e "log\._con" -- spine docs README.md`
Expected: keine Ausgabe (Pläne unter `docs/superpowers/` ausgenommen).

- [ ] **Step 7: Docs** – `docs/architecture.md` und `docs/extending.md`:
  `SyncSummary.finish_details` → `SyncSummary.finish`; im Absatz „Run log“ (architecture.md): „each
  stage records its whole summary (`ingest`, `enrich`; a sink's entry is its `SyncSummary`, with
  `finish` what its finish hook returned)“. Docstring in `spine/sink/base.py` ebenso.

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor: one home each for first_json_line, the offsets of the log, the ingest counts and the run record`
  (`git add` die geänderten Dateien einzeln)

---

### Task 6: Kleine Duplikate in Anreicherung und Konfiguration: LLM-Provider, Vorgaben, Modi (Review §3)

**Files:**
- Modify: `spine/wiring.py` (`llm_client`, `_prepare_wiki`), `spine/cli.py` (`_enrich_setup`);
  `spine/enrich/enricher.py`, `spine/enrich/llm.py`, `spine/wiki/synth.py`, `spine/sink/wiki.py`
  (Vorgaben); `spine/wiki/forge.py`, `spine/config.py`, `spine/wiki/publish.py` (`MODES`)
- Test: `tests/test_config.py`, `tests/test_wiki_synth.py`

**Interfaces:**
- Consumes: Task 5 (`spine/cli.py`, `spine/sink/wiki.py` wie danach).
- Produces:
  - `spine/wiring.py`: `llm_client(enrich: EnrichConfig) -> tuple[ChatClient | None, str | None]` –
    `(None, f"unknown LLM provider {p!r}; valid: {…}")` oder `(build_llm_client(enrich), None)`.
    `_prepare_wiki` und `cli._enrich_setup` (an seiner heutigen ersten Prüfung; den Client nimmt es
    am Ende) rufen es und setzen ihr Präfix davor (`sink '<name>': `, `<cmd>: `).
  - Vorgaben: `Enricher(…, language=EnrichConfig.language,
    max_input_tokens=EnrichConfig.max_input_tokens, chars_per_token=EnrichConfig.chars_per_token)`,
    `OpenAIChatClient(…, timeout=EnrichConfig.timeout,
    max_output_tokens=EnrichConfig.max_output_tokens)`, `PageWriter` (`language`, `chars_per_token`),
    `Splitter` (`language`), `WikiSink` (`language`, `chars_per_token`) ebenso; dazu
    `PageWriter(batch_tokens=PageRules.batch_tokens)` und
    `Splitter(excerpt_chars=PageRules.split_excerpt_chars)` (`synth.py` importiert `PageRules` aus
    `spine/wiki/plan.py`; `plan.py` importiert `synth.py` nicht).
  - `spine/wiki/forge.py`: `MODES = ("direct_write", "pr_only")` – the ways a wiki with a forge
    publishes; `config.py` (statt `_MODES`) und `publish.py` (statt seines `_MODES`) lesen ihn.
    Meldungen bleiben.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the tests**

```python
# tests/test_config.py
@pytest.mark.parametrize("cls, names", [
    (Enricher, ("language", "max_input_tokens", "chars_per_token")),
    (OpenAIChatClient, ("timeout", "max_output_tokens")),
    (PageWriter, ("language", "chars_per_token")), (Splitter, ("language",)),
    (WikiSink, ("language", "chars_per_token"))])
def test_the_enrich_defaults_live_in_enrich_config(cls, names):
    params = inspect.signature(cls).parameters
    for name in names:
        assert params[name].default == getattr(EnrichConfig, name), name

# tests/test_wiki_synth.py
@pytest.mark.parametrize("cls, param, field", [(PageWriter, "batch_tokens", "batch_tokens"),
                                               (Splitter, "excerpt_chars", "split_excerpt_chars")])
def test_the_page_defaults_live_in_page_rules(cls, param, field):
    assert inspect.signature(cls).parameters[param].default == getattr(PageRules, field)
```

  (Die Listen sind an den Signaturen geprüft: `Splitter` hat kein `chars_per_token`.)

Run: `python3 -m pytest -q tests/test_config.py tests/test_wiki_synth.py -k "defaults_live"`
Expected: PASS (heute gleich, aber doppelt). Für den Nachweis: `EnrichConfig.language = "English"`
und `PageRules.batch_tokens = 1` setzen → FAIL (die Konstruktoren haben eigene Literale);
zurücknehmen.

- [ ] **Step 3: Implement** `wiring.llm_client` und seine zwei Aufrufer, dann die Vorgaben, dann
  `MODES`.

- [ ] **Step 4: Tests:** Die Meldungen „unknown LLM provider“ halten `tests/test_cli_wiki.py`
  (`sink 'wiki': unknown LLM provider 'nope'; valid: openai`) und `tests/test_cli_enrich.py`
  (`enrich: unknown LLM provider 'bogus'; valid: openai`) unverändert fest.
  Run: `python3 -m pytest -q tests/test_cli_wiki.py tests/test_cli_enrich.py tests/test_config.py tests/test_wiki_synth.py tests/test_imports.py` → PASS.

- [ ] **Step 5: Mutation** – mit den neuen Vorgaben `EnrichConfig.language = "English"` setzen →
  `test_the_enrich_defaults_live_in_enrich_config` PASS (sie folgen); dann in `Enricher` wieder
  `"German"` hineinschreiben → FAIL; beides zurücknehmen.

- [ ] **Step 6: Nachsuchen**

Run: `git grep -n -e '"German"' -e "= 3\.0" -e "100_000" -e "8192" -e "900\.0" -e "20000" -e "= 600" -- spine`
Expected: nur `spine/config.py` (`EnrichConfig`) und `spine/wiki/plan.py` (`PageRules`).

Run: `git grep -n -e "_MODES" -e "LLM_PROVIDERS" -- spine`
Expected: `LLM_PROVIDERS` nur in `spine/enrich/` und in `spine/wiring.py` (Import und
`llm_client`); `_MODES` nirgends.

- [ ] **Step 7: Docs:** keine Doku nennt die Vorgaben der Konstruktoren
  (`git grep -n -e "_MODES" -e "batch_tokens=" -- README.md ':(glob)docs/*.md'` → keine Ausgabe).

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor: one LLM provider check; the enrich and page defaults live in EnrichConfig and PageRules; forge.MODES`
  (`git add` die geänderten Dateien einzeln)

---

### Task 7: Kleine Duplikate in der Wiki (Review §3)

**Files:**
- Modify: `spine/wiki/chatfile.py`, `spine/wiki/pagefile.py`, `spine/wiki/pages.py`,
  `spine/wiki/plan.py`, `spine/wiki/report.py`, `spine/wiki/synth.py`, `spine/wiki/topics.py`,
  `spine/sink/wiki.py`
- Test: `tests/test_wiki_topics.py`, `tests/test_wiki_plan.py`, `tests/test_sink_wiki_home.py`,
  `tests/test_wiki_pagefile.py`

**Interfaces:**
- Consumes: Task 6 (nichts direkt; dieselben Dateien `synth.py`, `sink/wiki.py`).
- Produces – je Helfer ein Zuhause, die Kopien entfallen; vor jedem Ersetzen die Rümpfe vergleichen
  und eine Abweichung im Bericht nennen:

| Helfer (öffentlich) | Zuhause | ersetzt |
|---|---|---|
| `NONE = "—"` | `chatfile.py` | `chatfile._NONE`, `pagefile._NONE` |
| `one_line(s: str) -> str` | `chatfile.py` | `pagefile._one_line`, `report._one_line`, `synth._one_line`; das rekursive `chatfile._one_line(item)` (über dicts) heißt künftig `_one_line_fields` und nimmt `one_line` für Strings |
| `struck(text: str) -> str` (erst `one_line`, dann `~~…~~`, leer → `NONE`) | `chatfile.py` | `chatfile._struck`, `pagefile._struck` |
| `front_matter_end(lines: list[str]) -> int \| None` (Index der schließenden `---`, wenn die erste Zeile `---` ist) | `chatfile.py` | das `next(…)` in `chatfile._front_matter`, `pagefile._body`, `pages._body` |
| `READ_ERRORS = (FrontMatterError, OSError, UnicodeDecodeError)` | `chatfile.py` | `pages._READ_ERRORS`, `sink/wiki._READ_ERRORS` |
| `escape(s: str) -> str` | `pagefile.py` | `pagefile._escape`, `report._escape` |
| `FENCE` | `pagefile.py` | `pagefile._FENCE`, `synth._CODE_FENCE` |
| `is_date(value: object) -> bool` (`[0-9]{4}-[0-9]{2}-[0-9]{2}` und `date.fromisoformat`) | `pagefile.py` | die Prüfung in `pagefile._date` und `synth._date` (ihre Fehlerklassen und Texte bleiben) |
| `Topic.promoted` (Property: `status != "candidate"`) | `topics.py` | `sink/wiki._PROMOTED`, `plan.page_topics` (`in ("topic", "dormant")`), `report` (`!= "candidate"`, `promoted_on is not None`), `topics.py` (`!= "candidate"`) |
| `oversize_tokens(chars: int, chars_per_token: float, page_rules: PageRules) -> float \| None` (geschätzte Tokens, wenn sie `split_tokens` übersteigen) | `plan.py` | `too_large` in `split_due`, `size` in `pages._status` |
| `_home_chat_file(home: Path, document_id: str, events: list[Event]) -> tuple[str \| None, str \| None]` (Text der Datei der Hauptwiki für den Chat, wie er jetzt ist, oder der Grund) | `sink/wiki.py` | die Suche in `HomeWikiCurrent.ready` und `WikiSink._copy` |
| `WikiSink._as_copy(self, text: str, labels: list[str]) -> str` (`rewrite_topics`, dann `set_author` mit eigenem Autor) | `sink/wiki.py` | die Zieltexte in `_copy` und `_sync_from_home` |
| `is_current(e, chat.content_fp)` | – | die nachgebaute Bedingung in `chatfile.relabel_chats` |

  Die Gründe von `_home_chat_file` sind die Texte von heute ohne `<document_id>: `:
  `the home wiki's chat file cannot be read (<error>)`, `no chat file in the home wiki yet`,
  `the home wiki's chat file is of an older state of the chat`; `_copy` wirft
  `RuntimeError(f"{document_id}: {reason}")` (Meldungen byte-gleich), `ready` ist
  `_home_chat_file(…)[0] is not None` (ohne Events False).
  `[0-9]` statt `\d`: `\d` nähme auch Ziffern anderer Schriften.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_wiki_topics.py
def test_a_topic_is_promoted_unless_it_is_a_candidate():
    # a model built as in the existing model tests with a topic, a dormant and a candidate
    # assert [t.promoted for t in (topic, dormant, candidate)] == [True, True, False]
    # assert all(t.promoted == (t.promoted_on is not None) for t in model.topics.values())

# tests/test_wiki_plan.py
def test_oversize_tokens_counts_only_above_the_split_threshold():
    # rules = PageRules(split_tokens=1000)
    # assert oversize_tokens(3000, 3.0, rules) is None            # exactly 1000: not above
    # assert oversize_tokens(3003, 3.0, rules) == 1001.0

# tests/test_sink_wiki_home.py
@pytest.mark.parametrize("state", ["missing", "unreadable", "older", "current"])
def test_ready_and_the_copy_agree_on_the_home_file(tmp_path, state):
    # the setup of the existing HomeWikiCurrent tests; prepare the home file per `state`
    # ready = HomeWikiCurrent(log, home).ready(doc)
    # copied: the other wiki's render_chat(doc, events, tags) without RuntimeError
    # assert ready == copied == (state == "current")
```

Run: `python3 -m pytest -q tests/test_wiki_topics.py tests/test_wiki_plan.py tests/test_sink_wiki_home.py -k "promoted_unless or oversize or agree_on_the_home_file"`
Expected: FAIL (`promoted`, `oversize_tokens` fehlen); `test_ready_and_the_copy_agree…` PASS (heute
richtig, doppelt gebaut; Mutation in Step 5).

- [ ] **Step 3: Implement** die Tabelle Zeile für Zeile; nach jeder Zeile die Testdateien der
  Module dieser Zeile (etwa `tests/test_wiki_report.py` für `escape`).

- [ ] **Step 4: Run** einmal am Ende `python3 -m pytest -q tests/test_wiki_*.py tests/test_sink_wiki*.py tests/test_imports.py`
  → PASS (kein Kreis: `report.py` importiert neu `pagefile`, `synth.py` `chatfile`).

- [ ] **Step 5: Mutation** – in `_home_chat_file` den Vergleich des Fingerabdrucks weglassen →
  `test_ready_and_the_copy_agree_on_the_home_file[older]` FAIL; zurücknehmen.

- [ ] **Step 6: Nachsuchen**

Run: `git grep -n -e "def _one_line(s" -e "def _escape" -e "def _struck" -e "^_NONE" -e "_READ_ERRORS" -e "_CODE_FENCE" -e "_PROMOTED" -e '("topic", "dormant")' -e '!= "candidate"' -e "e.enrich_version != ENRICH_VERSION" -- spine`
Expected: keine Ausgabe.

- [ ] **Step 7: Docs:** keine Doku nennt diese privaten Helfer
  (`git grep -n -e "_one_line" -e "_PROMOTED" -- README.md ':(glob)docs/*.md'` → keine Ausgabe).

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor(wiki): one home for each small helper; Topic.promoted, oversize_tokens, one lookup of the home wiki's file`
  (`git add` die geänderten Dateien einzeln)

---

### Task 8: Namen, die nicht mehr stimmen (Review §3)

**Files:**
- Modify: `spine/sink/runner.py`, `spine/sink/cursor.py`, `spine/wiring.py` (die einzige
  Konstruktion von `SinkRunner` in spine; dazu `areas` und `hook`), `spine/cli.py` (nur der Docstring
  von `_with_manual_sink`, der `sink_name` nennt)
- Test: `tests/test_sink_runner.py`, `tests/test_delete.py`, `tests/test_sink_radar.py`,
  `tests/test_sink_wiki.py`, `tests/test_sink_wiki_home.py`, `tests/test_sink_cursor.py`,
  `tests/test_cli_approvals.py` und jede weitere Datei, die `git grep` unten nennt (54 Konstruktionen
  in Tests)
- Docs: `docs/architecture.md` (`SinkRunner(sink_name=…)`, `cursor.failures_*`)

**Interfaces:**
- Consumes: Task 1 (`runner.py`).
- Produces:
  - `SinkRunner(log, cursor, sink, *, provider: str, progress=None, …)`: `provider` ohne Vorgabe
    (heute `sink_name="default"`); `self.provider`. Docstring: the provider names the cursor and
    the retry list (with the sink's namespace), never the `[[sink]]` name.
  - `CursorStore.pending_get(provider, namespace="") -> set[str]`, `pending_add`, `pending_remove`,
    `pending_clear` statt `failures_*`; Docstring: „the pending list (the retry list): chats whose
    upsert failed, chats that wait for a precondition, and chats an approval put back“. Die Tabelle
    heißt weiter `sink_failures`.
  - `spine/wiring.py`: `preconditions_for(…, *, areas: AreaList | None, area_error: str | None)` und
    `runner_for(…, areas: AreaList | None, area_error: …)` statt `area_list=` (der Name verdeckte die
    Funktion `area_list`; Aufrufer und Docstrings mit); in `pull` heißt die lokale Variable `hook`.
  - `cli._with_manual_sink`, Docstring: `action(args, runner, log, name)`.

- [ ] **Step 1: Die Zahl der Tests notieren**, dann die Stellen:
  `git grep -n -e "sink_name=" -e "\.sink_name\b" -e "failures_" -e "area_list=" -- spine tests README.md ':(glob)docs/*.md'`.

- [ ] **Step 2: Umbenennen** (BSD-sed), danach jede Zeile von Hand prüfen:

```bash
sed -i '' -e 's/sink_name=/provider=/g' -e 's/self\.sink_name/self.provider/g' \
    -e 's/= sink_name$/= provider/' \
    -e 's/sink_name: str = "default"/provider: str/' spine/sink/runner.py spine/wiring.py
sed -i '' -e 's/failures_get/pending_get/g' -e 's/failures_add/pending_add/g' \
    -e 's/failures_remove/pending_remove/g' -e 's/failures_clear/pending_clear/g' \
    spine/sink/runner.py spine/sink/cursor.py
sed -i '' -e 's/sink_name=/provider=/g' -e 's/failures_get/pending_get/g' \
    -e 's/failures_add/pending_add/g' -e 's/failures_remove/pending_remove/g' \
    -e 's/failures_clear/pending_clear/g' \
    $(git grep -l -e "sink_name=" -e "failures_" -- tests)
```

  `provider` steht direkt nach `*` (nur Schlüsselwort, ohne Vorgabe). Beim Planen gaben alle 55
  Konstruktionen von `SinkRunner` `sink_name` an; baut einer ihn doch ohne, scheitert er jetzt laut
  und bekommt `provider="hindsight"`. `area_list=` → `areas=` und `pull` → `hook` von Hand in
  `spine/wiring.py` (und in Tests, die `preconditions_for` mit `area_list=` rufen).

- [ ] **Step 3: Run** `python3 -m pytest -q` → PASS.

- [ ] **Step 4: Mutation** – in `wiring.runner_for` den `[[sink]]`-Namen statt des Providers
  übergeben → der Fan-out-Test in `tests/test_cli.py`, der `cur.get("hindsight", "bank-a")` liest,
  FAIL (Namen im Bericht nennen); zurücknehmen.

- [ ] **Step 5: Nachsuchen**

Run: `git grep -n -e "sink_name=" -e "\.sink_name\b" -e "failures_get" -e "failures_add" -e "failures_remove" -e "failures_clear" -e "area_list=" -- spine tests README.md ':(glob)docs/*.md'`
Expected: keine Ausgabe (`sink_failures` als Tabellenname und Testnamen mit `sink_name` matchen
keines der Muster).

- [ ] **Step 6: Docs** – `docs/architecture.md`: „passes the provider as `SinkRunner(provider=…)`“;
  „per-`(provider, namespace)` *pending list* (`cursor.pending_*`, the table `sink_failures`): failed,
  deferred and approved-again chats“.

- [ ] **Step 7: Ganze Suite grün, Commit**
  `refactor(sink): SinkRunner(provider=…), CursorStore.pending_* and wiring's areas say what they hold`
  (`git add` die geänderten Dateien einzeln)

---

### Task 9: Minors aus dem Gesamt-Review der Stufe 3

Triage des Controllers nach dem Gesamt-Review der Stufe 3; die Task braucht keine Datei außerhalb des
Repos. Fallen gelassen (Ruling): Vertrag der Pull-Fehler, Testabdeckung von `args`, wiederholtes
`cfg.enrich`, das Literal `120.0`, Hinweis beim Fan-out. Schon in der Fix-Welle der Stufe 3 erledigt:
Kommentar in der Konfiguration, `Publisher` nach `forge`, `docs/extending.md`, Docstring von
`SinkFlags`, ausgefranste Zeilen. Der Minor „kein Test hält fest, dass ein nicht berührter Sink, der
sich nicht auflösen ließe, genannt wird“ steht in Task 11.

**Files:**
- Modify: `spine/wiring.py` (`select_sinks`, `_resolve`), `spine/config.py` (`resolve_routing`),
  `spine/cli.py` (`_cmd_run`)
- Test: `tests/test_imports.py`, `tests/test_config.py`, `tests/test_cli.py` (und jede Datei, die den
  alten Text der Routing-Regel festhält: `git grep -n "include_untagged = true needs" -- tests`)
- Docs: jede Stelle, die den Text der Routing-Regel nennt (`git grep -n "include_untagged = true needs" -- README.md ':(glob)docs/*.md' spine.toml.example`)

**Interfaces:**
- Consumes: Task 8 (`spine/wiring.py`).
- Produces:
  - (a) `wiring.select_sinks` und `wiring._resolve`: `flags = SinkFlags() if flags is None else
    flags` statt `flags or SinkFlags()` (ein `SinkFlags` ist immer wahr; nur lesbarer, kein Test).
  - (b) `config.resolve_routing`: `ConfigError("include_untagged needs a tags filter (tags in
    [[sink]] or --tags)")` – die Regel feuert auch für `--include-untagged` ohne `--tags`, der alte
    Text nannte nur `[[sink]]`. Ein Sink meldet sie als `sink '<name>': include_untagged needs a tags
    filter (tags in [[sink]] or --tags)`.
  - (c) `tests/test_imports.py` hält fest, dass `spine.wiring` `spine.cli` nie lädt.
  - (d) `_cmd_run` prüft vor dem Einlesen jeden Fehler der Auswahl über
    `wiring.select_sinks(cfg, flags, args.sink, "run")` (statt nur `provider_flag_error`): ein
    unbekanntes `--sink`, `--provider` neben `[[sink]]`, Override-Flags ohne `--sink` bei mehreren
    Sinks. Meldungen mit dem Präfix `run: `; `_cmd_sync` wählt danach wie heute.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_imports.py
def test_the_wiring_never_loads_the_cli(loaded):
    assert "spine.cli" not in loaded["spine.wiring"]

# tests/test_cli.py
def test_run_checks_the_sink_selection_before_it_reads_anything_in(tmp_path, capsys):
    # spine.toml: db, [[knowledge]] path = str(FIX), format = "perplexity"; [[sink]] main
    #   (hindsight, base_url, bank)
    # assert main(["run", "--sink", "nope", "--config", cfg]) == 2
    # capsys lines == ["run: unknown --sink 'nope'; defined: main"]
    # main(["stats", "--db", db]) first line startswith "count=0 "      (nothing read in)

def test_the_routing_rule_names_both_places_of_the_tags(tmp_path, capsys):
    # no [[sink]]; main(["sync", "--db", db, "--provider", "hindsight", "--bank", "k",
    #   "--base-url", "http://x", "--include-untagged"]) == 2
    # capsys lines == ["sink '(flags)': include_untagged needs a tags filter (tags in [[sink]] or "
    #                  "--tags)"]
```

Run: `python3 -m pytest -q tests/test_imports.py tests/test_cli.py -k "never_loads_the_cli or sink_selection_before or both_places"`
Expected: `test_the_wiring_never_loads_the_cli` PASS (heute richtig; Mutation in Step 5), die anderen
FAIL (`run` liest erst ein; der alte Text).

- [ ] **Step 3: Implement** (a)–(d) wie unter **Interfaces**; die Tests, die den alten Text der
  Routing-Regel festhalten (`test_resolve_routing_include_untagged_needs_filter`, der Fall
  `(flags)` in `test_a_missing_value_names_the_flags_only_where_the_command_has_them`), bekommen den
  neuen.

- [ ] **Step 4: Run** `python3 -m pytest -q tests/test_cli.py tests/test_config.py tests/test_imports.py`
  → PASS.

- [ ] **Step 5: Mutationen,** je einzeln, danach zurücknehmen:
  1. Ans Ende von `spine/wiring.py` `import spine.cli  # noqa` setzen →
     `test_the_wiring_never_loads_the_cli` FAIL (gibt es dabei einen Kreis, scheitert
     `test_every_module_imports_first`; notieren, welcher).
  2. In `_cmd_run` die Auswahl erst nach `_ingest_entries` prüfen →
     `test_run_checks_the_sink_selection_before_it_reads_anything_in` FAIL (`count=4`).

- [ ] **Step 6: Ganze Suite grün, Commit**
  `fix: minors of stage 3 (run checks the sink selection first, the routing rule names --tags, wiring never loads the CLI)`
  (`git add` die geänderten Dateien einzeln)

---

### Task 10: Gemeinsame Test-Helfer (Review §4)

**Files:**
- Create: `tests/cli_helpers.py`, `tests/conftest.py`
- Modify: `tests/helpers.py`, `tests/wiki_helpers.py`, `tests/enrich_helpers.py` (nur falls ein
  Helfer der Anreicherung doppelt ist) und die Testmodule, die die Kopien tragen (Liste aus Step 1)

**Interfaces:**
- Consumes: Tasks 1–9 (die Tests, wie sie danach stehen).
- Produces (`tests/helpers.py`):

```python
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

def make_event(document_id: str, content: str, prev: str | None = None, *, role: str = "user",
               ts: str | None = None, meta: dict | None = None, source: str = "perplexity",
               ingested_at: str = "2026-11-11T00:00:00+00:00") -> Event:
    """An event as a normalizer would give it, finalized: ts_source "original" with a ts,
    "ingest" without; meta {} by default."""

class FakeResponse:
    """What urlopen returns in a test: `status` (200), usable in `with`, `read()` -> `body`."""
    def __init__(self, status: int = 200, body: bytes = b"") -> None: ...

def capture_posts(monkeypatch, module) -> list[dict]:
    """Patch `module.urllib.request.urlopen`; every request is recorded as {"url", "method",
    "auth", "ctype", "body" (the parsed JSON), "timeout"} and answered with FakeResponse()."""

# The texts of spine.enrich.llm, spelled out once so a change of them fails the tests.
REPAIR = "Your reply was not valid: {error}. Reply with the corrected JSON object only."
LENGTH_ERROR = "output cut off (finish_reason=length); raise [enrich] max_output_tokens"
```

- Produces (`tests/conftest.py`): die Fixture `loopback` (wörtlich aus `tests/test_wiki_remote.py`).
- Produces (`tests/wiki_helpers.py`): `Wiki` (bisher `_Wiki` in `tests/test_sink_wiki.py`),
  `Server`, `unauthorized` (bisher `_Server`, `_unauthorized` in `tests/test_wiki_remote.py`),
  `section` (aus `tests/test_wiki_report.py`), `user_messages`, `PROMOTE`, `HEADINGS`, `TODAY` und die
  Fixture-Namen `BASE`, `GROW`, `LORA` (Dateinamen) mit `FIX` – alles, was ein anderes Modul heute
  aus `test_sink_wiki`, `test_wiki_remote` oder `test_wiki_report` importiert.
- Produces (`tests/cli_helpers.py`, Namen ohne Unterstrich): alles, was `tests/test_cli_wiki.py` aus
  `tests.test_cli` importiert (nach Stufe 3 etwa `BASE`, `FIX`, `LORA` als volle Pfade, `ONE_SINK`,
  `NoDeleteSink`, `delete_setup`, `enrich_block`, `log_state`, `runs`, `toml`), dazu `WIKI` (gleich in
  `test_cli_wiki.py` und `test_cli_enrich.py`), `chat_files(repo)`, `text(path)` (gleich in
  `test_cli_wiki.py` und `test_cli_approvals.py`), `hindsight_posts(monkeypatch) -> list[dict]` (die
  `items` aller Posts; auf `capture_posts`; ersetzt `_hindsight_posts` in `test_cli.py` und
  `test_cli_enrich.py`), `enrich_now(db, areas, *document_ids)` (ohne IDs jeder Chat; ersetzt
  `_enrich_all` und `_enrich_now`).
- Was wohin zieht, sonst: die drei gleichen `_ev(doc, content, prev=None)` (`test_export`,
  `test_import`, `test_log_deletions`) werden `make_event`; die übrigen Event-Fabriken
  (`test_branches`, `test_sink_render`, `test_sink_radar`, `test_delete`, `test_enrich_enricher`,
  `test_log_autoincrement`, `test_log_immutability`, `_turn` in `test_sink_preconditions`) rufen
  `make_event` direkt, werden ein `partial(make_event, …)` mit ihren Werten oder – wenn ihre
  Aufrufe die Argumente anders ordnen (`test_delete`: `ts` an dritter Stelle) – ein Einzeiler
  `def _ev(…): return make_event(…)`; jeder Aufruf behält seine Werte genau (`ingested_at`, `ts`,
  `meta`, `source`: davon hängen IDs ab, die Tests festhalten). `_chain` (`test_log_append`) und die
  RawEvent-Builder bleiben. Die `posted`-Fixtures in `test_sink_hindsight.py` und `test_sink_radar.py`
  werden zwei Zeilen auf `capture_posts`; `_Ok`/`_Resp` (`test_cli`, `test_cli_enrich`,
  `test_sink_radar`, `test_sink_runner`) und `_Resp`/`_JsonResp` in `test_sink_hindsight.py` werden
  `FakeResponse` (mit `body` für `read()`), ebenso die zwei `fake_urlopen` in `test_sink_runner.py`;
  `_Resp` in `test_enrich_llm.py` bleibt (es trägt die geparste Antwort des LLM, kein HTTP-Status).
  Die drei `_needs_git` (`test_cli_approvals`, `test_cli_enrich`, `test_cli_wiki`) und die fünf
  gleichen `pytestmark` werden `needs_git` (`pytestmark = needs_git`). `REPAIR`/`LENGTH_ERROR` in `test_enrich_enricher`,
  `test_enrich_llm`, `test_wiki_split`, `test_wiki_synth` und der ausgeschriebene Text in
  `test_wiki_pages` kommen aus `tests.helpers`.
- Konstanten (Fixture-Pfade, `_AUTHOR`, `_CORRECTION`, `VALID`, `TEMPLATE` …) bleiben je Modul, außer
  ein anderes Modul importiert sie. Helfer, die sich in der Sache unterscheiden (die `_ssot` der
  Anreicherung, `_enrich` in `test_cli_approvals`, `_config` in `test_cli_enrich`), bleiben.

- [ ] **Step 1: Die Zahl der Tests notieren** (`python3 -m pytest -q` und
  `python3 -m pytest -q --co | tail -1`) und das Inventar ziehen:

```bash
python3 - <<'EOF'
import ast, collections, copy, pathlib
defs = collections.defaultdict(list)
for path in sorted(pathlib.Path("tests").glob("test_*.py")):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and ((node.module or "").startswith("tests.test_")
                or node.module == "tests" and any(a.name.startswith("test_") for a in node.names)):
            print("cross import:", path.name, node.module, [a.name for a in node.names])
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("test_"):
            blank = copy.deepcopy(node); blank.name = "_"
            defs[ast.dump(blank)].append(f"{path.name}:{node.lineno} {node.name}")
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) and not isinstance(node.value, ast.Constant):
            defs[ast.dump(node.value)].append(f"{path.name}:{node.lineno} {node.targets[0].id}")
for where in defs.values():
    if len({w.split(":")[0] for w in where}) > 1:
        print(" | ".join(where))
EOF
```

  Beim Planen (370e443) nannte es fünf `cross import`-Zeilen (`test_sink_wiki_home`,
  `test_sink_wiki_remote` ×4) und an Funktionen/Klassen: `_Ok`/`_Resp` ×4, `_needs_git` ×3 plus
  fünf `pytestmark`, `_chat_files`, `_text` ×2, `_ev` ×3, die `_text` der vier Normalizer-Tests
  (lesen je ihr eigenes `FIX`: bleiben). Nicht gleich, aber fast (Hand-Liste): `_hindsight_posts`
  ×2, `_enrich_all`/`_enrich_now`, die `posted`-Fixtures ×2. Nach Stufe 3 kommen die Importe von
  `tests/test_cli_wiki.py` aus `tests.test_cli` dazu.

- [ ] **Step 2: Die Helfer anlegen** wie unter **Interfaces**, je Gruppe: Helfer schreiben, Aufrufer
  umstellen, `python3 -m pytest -q <die betroffenen Dateien>`. Reihenfolge: `needs_git`,
  `FakeResponse`/`capture_posts`, `REPAIR`/`LENGTH_ERROR`, `make_event`, `tests/conftest.py`,
  `tests/wiki_helpers.py`, `tests/cli_helpers.py`.

- [ ] **Step 3: Nichts verloren**

Run: `python3 -m pytest -q --co | tail -1`
Expected: dieselbe Zahl wie in Step 1 (es zieht kein Test um, keiner fällt weg).

Run: das Inventar aus Step 1 noch einmal
Expected: keine `cross import`-Zeile; keine Zeile mit einer Funktion oder Klasse außer den `_text`
der Normalizer-Tests; übrig sind Konstanten (Fixture-Pfade, `VALID`/`AI`, `TEMPLATE`, `RENAMED` …)
und `pytestmark = needs_git` ×5 (dieselbe Zuweisung, gewollt).

Run: `git grep -n -e "def _needs_git" -e "_needs_git = " -e "class _Ok" -e "def _hindsight_posts" -e "^loopback = " -e "Your reply was not valid" -e "output cut off (finish_reason=length)" -- tests`
Expected: nur `tests/helpers.py` (die zwei Texte).

- [ ] **Step 4: Mutation** – in `tests/helpers.py` ein Wort in `REPAIR` ändern → die Tests der
  Reparatur-Runde in `tests/test_enrich_llm.py` und `tests/test_wiki_synth.py` FAIL; zurücknehmen.

- [ ] **Step 5: Zeit messen** (`python3 -m pytest -q`, Zahl und Sekunden) für den Bericht.

- [ ] **Step 6: Ganze Suite grün, Commit**
  `test: shared helpers for events, urlopen fakes, git, the wiki and the CLI; no test module imports another`
  (`git add tests/helpers.py tests/wiki_helpers.py tests/cli_helpers.py tests/conftest.py` und jede
  geänderte Testdatei einzeln; `tests/enrich_helpers.py` nur, falls geändert)

---

### Task 11: Doppelte Tests zusammenlegen, Stores schließen, Testlücken (Review §4, Ledger)

**Files:**
- Modify: `tests/conftest.py` (`close_after`), `tests/test_sink_runner.py`,
  `tests/test_enrich_runner.py`, `tests/test_cli.py`, `tests/test_ingest.py`,
  `tests/test_ingest_idempotency.py`, `tests/test_ingest_chatgpt.py`,
  `tests/test_ingest_claude_chat.py`, `tests/test_ingest_claude_code.py`,
  `tests/test_ingest_hermes.py`, `tests/test_schema_hash.py`, `tests/test_wiki_synth.py`,
  `tests/test_config.py`; `spine/cli.py` (`_cmd_sync` schließt seine Stores, eigener Commit)

**Interfaces:**
- Consumes: Task 10 (`tests/conftest.py`, `tests/helpers.py`, `tests/cli_helpers.py`).
- Produces (`tests/conftest.py`):

```python
@pytest.fixture
def close_after():
    """close_after(store) returns the store and closes it when the test ends (anything with
    close(): EventLog, CursorStore, EnrichStore, ApprovalStore, RunLog), last opened first."""
```

- Produces (`tests/test_sink_runner.py`): ein Builder statt `_runner`, `_enriched_runner`,
  `_manual`:

```python
def _runner(db, log, sink, close_after, *, enriched: bool = False, manual: str | None = None,
            **kw) -> SinkRunner:
    """A SinkRunner (provider "hindsight") over `log` and a CursorStore of `db`; `enriched`: it
    waits for a current enrichment and reads the areas from an EnrichStore of `db`; `manual`:
    approval = "manual" for the sink of that name (an ApprovalGate over an ApprovalStore of
    `db`). Every store it opens is closed after the test."""
```

  `_one_doc` und `_two_docs` bleiben. Jedes andere `CursorStore(db)`, `EnrichStore(db)`,
  `ApprovalStore(db)` in einem Test wird `close_after(…)`; `tests/test_enrich_runner.py` ebenso
  (`_ssot` bekommt `close_after`).
- Produces (`spine/cli.py`): `_cmd_sync` öffnet `EventLog`, `CursorStore`, `EnrichStore` und
  `ApprovalStore` in einem `ExitStack` (`closing`), wie `_with_manual_sink` es tut; sie schließen
  sich auch, wenn ein Builder wirft (die 4 ResourceWarnings unter `tests/test_cli.py`).

- [ ] **Step 1: Die Zahlen notieren:** `python3 -m pytest -q` (Zahl, Sekunden),
  `python3 -m pytest -q --co | tail -1`, und
  `python3 -m pytest -q -W always::ResourceWarning tests/test_sink_runner.py tests/test_enrich_runner.py tests/test_cli.py`
  (auf 8e71ec7: 55 + 18 + 4 Warnungen) sowie die ganze Suite mit `-W always::ResourceWarning`
  (103).

- [ ] **Step 2: Die Testlücken schließen** (zuerst, damit sie gegen den unveränderten Rest laufen)

```python
# tests/test_config.py
def test_a_relative_knowledge_path_is_kept_as_given(tmp_path):
    # [[knowledge]] path = "rel/dir", format = "perplexity"
    # assert load_config(p).knowledge == [KnowledgeEntry(path="rel/dir", format="perplexity")]

# tests/test_cli.py (CLI-Teil "delete")
def test_delete_names_an_untouched_sink_whose_config_would_not_resolve(tmp_path, monkeypatch,
                                                                       capsys):
    # [[sink]] main: hindsight, base_url, bank; [[sink]] team: hindsight, base_url, NO bank
    # ingest BASE; wiring.build_sink → a FakeSink that can delete
    # assert main(["delete", doc, "--yes", "--sink", "main", "--config", cfg]) == 0
    # last line == "not touched: team — re-run without --sink to delete there too"
```

  Mutationen, je danach zurück: `[[knowledge]] path` an den Ordner der Konfiguration hängen
  (`_anchor`) → der erste FAIL; in `wiring.untouched_deleting_sinks` Sinks überspringen, deren
  Auflösung scheitert → der zweite FAIL.

- [ ] **Step 3: Die Stores von `_cmd_sync` schließen** (`spine/cli.py`, wie unter **Interfaces**).
  Vorher und nachher `python3 -m pytest -q -W always::ResourceWarning tests/test_cli.py` (vorher
  4 Warnungen, nachher keine); das ist der Nachweis (kein eigener Test). Commit für sich:
  `fix(cli): sync closes its stores when a sink cannot be built`
  (`git add spine/cli.py`).

- [ ] **Step 4: `close_after` und der Runner-Builder** wie unter **Interfaces**; dann

Run: `python3 -m pytest -q -W always::ResourceWarning tests/test_sink_runner.py tests/test_enrich_runner.py tests/test_cli.py`
Expected: PASS ohne „warnings“ in der Schlusszeile. Bleibt eine, ihre Herkunft mit
`python3 -X tracemalloc=25 -W always::ResourceWarning -m pytest -q <datei>` finden: Liegt sie in
spine (ein Store, der auf einem Fehlerweg offen bleibt), dort mit `contextlib.closing` schließen und
im Bericht nennen; liegt sie im Test, `close_after`.

- [ ] **Step 5: Doppelte Tests zusammenlegen** – je Zeile: den überlebenden Test zuerst so ändern, wie
  angegeben, dann die anderen löschen.

| entfällt | überlebt (deckt es) |
|---|---|
| `test_cli_ingest_then_stats` in `test_ingest_chatgpt.py`, `test_ingest_claude_chat.py`, `test_ingest_claude_code.py`, `test_ingest_hermes.py`; der heutige in `test_cli.py` | `test_cli_ingest_then_stats[source]` in `tests/test_cli.py`, parametrisiert über (perplexity BASE, chatgpt `linear.json`, claude-chat `linear.json`, claude-code `linear.jsonl`, hermes `session_export_multi.jsonl`): rc 0, `n_new=4` in der Ausgabe, die erste Zeile von `stats` genau `count=4 max_offset=4 sources={'<source>': 4}` |
| `test_cli_ingest_single_still_works` (`test_cli.py`) | `test_cli_ingest_then_stats[perplexity]` (derselbe Befehl, strengere Asserts) |
| `test_reingest_same_file_is_noop` (`test_ingest_chatgpt.py`, `test_ingest_claude_chat.py`, `test_ingest_idempotency.py`), `test_reingest_is_noop` (`test_ingest_claude_code.py`, `test_ingest_hermes.py`) | `test_reingest_is_a_no_op[source]` in `tests/test_ingest_idempotency.py` über dieselben fünf Dateien: `(s1.n_new, s2.n_new, s2.n_duplicate) == (4, 0, 4)` (`test_perplexity_ingest_is_idempotent_regardless_of_date` bleibt: anderes `now`) |
| `test_ingest_dir_still_globs_md_for_perplexity` (`test_ingest.py`) | `test_ingest_directory_processes_all_md` (derselbe Aufruf, dieselbe Zahl) |
| `test_root_prev_id_none_is_stable` (`test_schema_hash.py`) | `test_hash_is_deterministic_and_64_hex` |
| `test_cli_export`, `test_cli_export_then_import_roundtrip` (`test_cli.py`) | `test_cli_export_import_report_events_and_deleted`, erweitert um `len(dump.read_text().splitlines()) == 4` und nach dem Import `stats` → `count=4` |
| – (nur umbenannt) | `test_tally_sums_tokens_over_calls` (`test_wiki_synth.py`) → `test_fold_adds_every_batch_to_the_given_tally` |

  Vor jedem Löschen die Asserts beider Seiten vergleichen; prüft der wegfallende etwas, das der
  überlebende nicht prüft, kommt es in den überlebenden.

- [ ] **Step 6: Run** `python3 -m pytest -q` → PASS; `python3 -m pytest -q --co | tail -1` und die
  Sekunden notieren. Erwartet: drei Testfälle weniger (−1 ingest_single, −1 dir_still_globs, −1
  hash, −2 export, +2 Lücken), die Testfunktionen deutlich weniger (Bericht: vorher/nachher).

- [ ] **Step 7: Nachsuchen**

Run: `git grep -n -e "def test_cli_ingest_then_stats" -e "def test_reingest" -- tests`
Expected: je genau eine Zeile (`tests/test_cli.py`, `tests/test_ingest_idempotency.py`).

- [ ] **Step 8: Ganze Suite grün, Commit**
  `test: merge duplicate tests, close the stores of the runner tests, pin a relative knowledge path and an untouched sink that would not resolve`
  (`git add` jede geänderte Datei einzeln)

---

### Task 12: Abschlusstest gegen `~/m1-gate` und Forgejo (Entscheidungen 5 und 6)

Den Lauf führt ein Subagent aus (Ruling des Controllers). Er gibt an den Controller zurück und hält
an, statt weiterzumachen, wenn
- ein Befehl einen Traceback zeigt;
- die Kosten das Budget überschreiten: mehr als 14 LLM-Aufrufe oder mehr als 100K Input-Tokens in
  Summe (nach jedem Schritt mit LLM zusammenzählen);
- der Laufordner oder der Forgejo-Zweig schon existiert (kein Ausweichen auf einen anderen Namen).

**Regeln für jeden Schritt:**
- Laufordner `R=~/m1-gate/abschluss-stufe4`, nie einen alten wiederverwenden. In `~/m1-gate` wird nur
  gelesen und kopiert; nichts Bestehendes wird verändert, auch nicht `m3.db-wal`/`-shm` (Step 2 liest
  `m3.db` unveränderlich).
- Jeder Befehl beginnt mit `. ~/m1-gate/abschluss-stufe4/env.sh &&` (setzt `WT`, `W`, `R`, `B`,
  `PYTHONPATH=$R/code`, `SSL_CERT_FILE=/etc/ssl/cert.pem`, wechselt nach `$R`, definiert `run`).
  `run <name> <befehl…>` schreibt die Ausgabe nach `logs/<name>.log`, druckt `rc=<rc>` und die letzten
  25 Zeilen.
- **Nie einen Token oder `api_key` ausgeben:** `spine.toml` wird nie mit `cat` gezeigt; Token-Dateien
  werden nur über `$(cat …)` in Dateien oder Header gelesen.
- **Kosten:** Nie `--enrich`, nie `spine enrich` ohne IDs, nie `spine wiki regen --all`, nie
  `spine wiki relabel` (rund 386 Chats sind nicht angereichert). Erwartet 10–14 LLM-Aufrufe.
- Weicht ein Ergebnis ab, wird es im Ergebnis-Abschnitt als Befund notiert und erst untersucht,
  dann weitergemacht; ein Traceback ist immer ein Befund.

- [ ] **Step 1: Ganze Suite grün** – `python3 -m pytest -q` im Worktree; Zahl notieren.

- [ ] **Step 2: Laufordner, Code, Daten**

```bash
R=$HOME/m1-gate/abschluss-stufe4; B=abschluss-stufe4-$(date +%Y%m%d-%H%M)
if [ -e "$R" ]; then echo "$R exists: stop and hand back to the controller"; exit 1; fi
mkdir -p "$R/logs" "$R/code" "$R/neg" && chmod 700 "$R" && cat > "$R/env.sh" <<EOF
export WT=/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/spine-refactoring-9ab656
export W=$HOME/m1-gate R=$R B=$B
export PYTHONPATH=$R/code SSL_CERT_FILE=/etc/ssl/cert.pem
cd "$R"
run() { name=\$1; shift; "\$@" > "logs/\$name.log" 2>&1; rc=\$?; echo "rc=\$rc"; tail -n 25 "logs/\$name.log"; }
EOF
. "$R/env.sh" && git -C "$WT" archive HEAD | tar -x -C code && git -C "$WT" rev-parse --short HEAD > code-rev
. "$R/env.sh" && python3 -c 'import spine; print(spine.__file__)'      # → $R/code/spine/__init__.py
. "$R/env.sh" && sqlite3 "file:$W/m3.db?immutable=1" ".backup '$R/ab.db'" && cp "$W/areas.txt" .
. "$R/env.sh" && git clone -q --no-hardlinks "$W/wiki3" home && cp "$W/wiki3/_meta/topics.toml" home/_meta/ && git -C home remote remove origin
. "$R/env.sh" && git init -q -b "$B" side && git -C side remote add origin https://git.example.com/Karl/testing-pipeline.git
```

  Hilfsskripte in `$R` (nicht im Repo):
  - `fj.py` nach dem Muster von `$W/forgecheck.py` (Token aus `$W/.forgejo-token`, nie ausgegeben,
    in Fehlertexten ersetzt), Repo `Karl/testing-pipeline`, Befehle: `branch NAME` (Status; bei 200
    die ID und die Nachricht des Kopf-Commits), `tree REF` (alle Dateipfade des Kopf-Commits von REF,
    sortiert), `grep PATH TEXT REF` (ob die Datei auf REF den Text enthält: `yes`/`no`),
    `edit PATH SENTENCE BRANCH` (hängt SENTENCE als eigene Zeile ans Ende der Datei und committet über
    die API auf BRANCH, Nachricht `colleague: edit PATH`; **verweigert**, wenn BRANCH nicht `$B` ist),
    `commits REF` (die letzten fünf Commit-Nachrichten). Der Token steht nie in einer Ausgabe; in
    Fehlertexten wird er ersetzt, wie `forgecheck.py` es tut.
  - `pick.py <db> [n=3]`: die nicht aktuellen Chats mit 2.000–8.000 Zeichen Inhalt, je Quelle der
    kleinste zuerst, dann die kleinsten übrigen; druckt `document_id`, Quelle, Zeichen, Titel.
  - `pick_topic.py <wiki>`: aus `_meta/pages/**/*.json` die Seite mit den wenigsten `sources`
    (mindestens 2) und leerem `split_into`; druckt Thema und Zahl.
  - `size.py <db> <id…>`: je ID die Zeichen des Inhalts, aufsteigend sortiert (für G1–G3).
  - `lockcheck.py`: startet einen Kindprozess, der `lock.db` mit `BEGIN IMMEDIATE` 12 s lang sperrt
    (Python `time.sleep`, kein Shell-`sleep`), wartet 1 s, ruft
    `python3 -m spine ingest "$WT/tests/fixtures/perplexity" --source perplexity --db lock.db`, druckt
    rc, Ausgabe und Sekunden und wartet auf das Kind.
  - Kopien von `$W/teamcheck.py` und `$W/m3check.py` (bei `m3check.py` die `sys.path`-Zeile
    entfernen: der Code kommt über `PYTHONPATH`); `$W/grow.py` wird so benutzt. Scheitert ein Import
    eines dieser Skripte (ein Name hat sich seit dem Tor geändert), die Kopie in `$R` anpassen und es
    notieren.

  Konfigurationen (`chmod 600`; der `[enrich]`-Block wörtlich aus `$W/m3.toml`, ohne ihn anzuzeigen):

```bash
. ~/m1-gate/abschluss-stufe4/env.sh && { printf 'db = "ab.db"\nauthor = "tcgoellnitz"\n\n'; sed -n '/^\[enrich\]/,/^$/p' "$W/m3.toml"; cat <<EOF
[[knowledge]]
path = "/Users/me/PycharmProjects/knowledge-pipeline/knowledge/claude-code"
format = "claude-code"

[[sink]]
name = "home"
provider = "wiki"
repo = "home"
home = true

[[sink]]
name = "side"
provider = "wiki"
repo = "side"
forge = "forgejo"
web_url = "https://git.example.com/Karl/testing-pipeline"
branch = "$B"
token_file = "$W/.forgejo-token"
tags = ["garden"]
approval = "manual"
with_author = true
maintain_pages = false
EOF
} > spine.toml && chmod 600 spine.toml
. ~/m1-gate/abschluss-stufe4/env.sh && { printf 'db = "ab.db"\n\n'; sed -n '/^\[enrich\]/,/^$/p' "$W/m3.toml"; printf '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "home"\nmaintain_pages = false\n'; } > check.toml && chmod 600 check.toml
. ~/m1-gate/abschluss-stufe4/env.sh && python3 fj.py branch "$B"      # → 404 (frischer Zweig)
```

  Bestanden: `spine.__file__` liegt unter `$R/code`, `fj.py branch` meldet 404 (sonst anhalten und
  zurückgeben).

- [ ] **Step 3: `stats` und `docs`**
  - `run 03-stats python3 -m spine stats --config spine.toml` → rc 0, erste Zeile
    `count=15090 max_offset=15138 sources={'chatgpt': 297, 'claude-chat': 4334, 'claude-code': 4813, 'hermes': 3223, 'perplexity': 2423}`.
  - `run 03-docs python3 -m spine docs --config spine.toml --source perplexity` und
    `wc -l < logs/03-docs.log` → 346; ebenso `--source chatgpt` → 40.

- [ ] **Step 4: Konfigurationsfehler und `--db`** – je eine kleine Datei unter `neg/`, je
  `run 04-<fall> python3 -m spine stats --config neg/<fall>.toml`; erwartet rc 2 und **genau eine**
  Zeile (Texte wie in `tests/test_config.py`; weicht der Text ab, gilt der Code, die Abweichung wird
  notiert):

| Fall (`neg/<fall>.toml`) | Inhalt (je ein `[[sink]]` mit `name = "a"`, wo nicht anders genannt) | erwartete Zeile |
|---|---|---|
| `no-provider` | `bank = "k"` | `config error: [[sink]] 'a' needs a provider; valid: hindsight, radar, wiki` |
| `unknown-provider` | `provider = "bogus"` | `config error: [[sink]] 'a': unknown provider 'bogus'; valid: hindsight, radar, wiki` |
| `radar-author` | `provider = "radar"`, `base_url = "http://x"`, `bank = "k"`, `with_author = true` | `config error: [[sink]] 'a': not taken by provider 'radar': with_author; valid: …` (Liste notieren) |
| `wiki-no-repo` | `provider = "wiki"` | `config error: [[sink]] 'a': provider 'wiki' needs repo` |
| `empty-api-key` | `provider = "hindsight"`, `base_url = "http://x"`, `bank = "k"`, `api_key = ""` | `config error: [[sink]] 'a': api_key must be a non-empty string` |
| `side-outside-home` | `own`: `provider = "wiki"`, `repo = "home"`, `home = true`, `tags = ["ai"]`; `team`: `provider = "wiki"`, `repo = "side"`, `tags = ["garden"]` | `config error: [[sink]] 'team': areas garden not in the home wiki 'own' (tags ai)` |

  Dazu mit `spine.toml`:
  - `run 04-provider python3 -m spine sync --config spine.toml --provider hindsight` → rc 2,
    `sync: --provider applies only without a [[sink]] in spine.toml (every [[sink]] names its provider)`;
    `git -C home rev-parse HEAD` unverändert.
  - `run 04-override python3 -m spine sync --config spine.toml --sink home --bank x` → rc 2,
    `sink 'home': provider 'wiki' does not take --bank`.
  - `run 04-db-file python3 -m spine stats --db areas.txt` → rc 2,
    `cannot use the database areas.txt: file is not a database`; `run 04-db-folder python3 -m spine
    sync --db logs` → rc 2, `cannot use the database logs: is a folder`.
  - Schreibgeschützt: `cp ab.db ro.db && chmod 444 ro.db`;
    `run 04-ro python3 -m spine sync --config check.toml --db ro.db` → rc 2, genau eine Zeile
    `cannot use the database ro.db: attempt to write a readonly database`.
  - Gesperrt: `run 04-lockdb python3 -m spine ingest "$WT/tests/fixtures/perplexity" --source perplexity --db lock.db`
    (legt `lock.db` an), dann `python3 lockcheck.py | tee logs/04-locked.log` → nach rund 5 s rc 2,
    genau eine Zeile `cannot use the database lock.db: database is locked`.

- [ ] **Step 5: Echte Exporte einlesen**
  - `run 05-cc python3 -m spine ingest /Users/me/PycharmProjects/knowledge-pipeline/knowledge/claude-code --source claude-code --db ingest.db`
    → rc 0, `TOTAL n_files=936 n_new=4813 n_duplicate=302 n_deleted=0 n_skipped=876 n_rejected=0`
    (Stand beim Planen; der Korpus kann gewachsen sein: bestanden ist rc 0, `n_rejected=0`,
    `n_new > 0`). Zweiter Lauf `run 05-cc2 …` → rc 0, `n_new=0`, `n_duplicate` = alle Events.
  - Abgelehnte Dateien (Kopien unter `$R`): `cp -R "$WT/tests/fixtures/perplexity" bad-pplx` und eine
    Latin-1-Datei `printf '# \xc4rger\n' > bad-pplx/latin1.md` → `run 05-latin1 python3 -m spine
    ingest bad-pplx --source perplexity --db bad.db` → rc 2, eine Zeile
    `    REJECTED …/latin1.md: UnicodeDecodeError: …`, die übrigen Dateien eingelesen.
  - `mkdir -p bad-cc/locked && cp "$WT/tests/fixtures/claude_code/linear.jsonl" bad-cc/ && cp "$WT/tests/fixtures/claude_code/forks.jsonl" bad-cc/locked/ && chmod 000 bad-cc/locked`
    → `run 05-locked python3 -m spine ingest bad-cc --source claude-code --db bad.db` → rc 2,
    `    REJECTED $R/bad-cc/locked: cannot read …: [Errno 13] Permission denied: …`; danach
    `chmod 755 bad-cc/locked`.
  - `chmod 444 bad-pplx` → `run 05-search python3 -m spine ingest bad-pplx --source perplexity --db bad2.db`
    → rc 2, jede Datei `REJECTED …: cannot read …: [Errno 13] …`; danach `chmod 755 bad-pplx`.

- [ ] **Step 6: Export, Import, V1-Dump**
  - `run 06-export python3 -m spine export m3.jsonl --db ab.db` → `exported events=15090 deleted=2 -> m3.jsonl`.
  - `run 06-import python3 -m spine import m3.jsonl --db rt.db` → `imported events=15090 deleted=2 -> rt.db`;
    `python3 -m spine stats --db rt.db | head -1` → `count=15090 max_offset=15090 sources={…}` mit
    denselben Zahlen je Quelle wie Step 3; ein zweiter Import → `imported events=0 deleted=2`.
  - `run 06-v1 python3 -m spine import "$W/v1.jsonl" --db v1.db` → `imported events=15138 deleted=0`.
  - `chmod 600 m3.jsonl && python3 -m spine export m3.jsonl --db ab.db && stat -f %Lp m3.jsonl` → `600`.
  - `ln -s m3.jsonl latest.jsonl && python3 -m spine export latest.jsonl --db ab.db && test -L latest.jsonl && test latest.jsonl -ef m3.jsonl && [ "$(wc -l < m3.jsonl)" -eq 15092 ] && echo link-kept`
    → `link-kept` (15090 Events und 2 Löschsätze).
  - `run 06-dot python3 -m spine export . --db ab.db` → rc 2,
    `export failed: cannot write .: [Errno 21] Is a directory: '.'`; kein `*.tmp` in `$R`.

- [ ] **Step 7: Kein Byte anders (ohne LLM)** – `run 07-check python3 -m spine sync --config check.toml`
  → rc 0, `new_events=15090 conversations=734 items=348 deferred=386 excluded=0 failed=0
  unapproved=0`, `finish: chats_new=0 chats_rewritten=0 chats_unchanged=348 committed=False`;
  `git -C home status --short` → nur `?? _meta/topics.toml`; `git -C home rev-parse --short HEAD` →
  `6f3fa7c`. Eine neu geschriebene Chat-Datei ist ein Befund (`git -C home diff`; Ursache nennen: Code
  dieses Zweigs oder eine spätere Anreicherung in `m3.db`).

- [ ] **Step 8: `run` mit Seitenschritt, ohne LLM** – `run 08-run python3 -m spine run --config spine.toml --sink home`
  → rc 0; die Zeile `  [claude-code] …: n_files=936 n_new=0 …`, dann für `home`
  `new_events=0 conversations=386 items=0 deferred=386 …`, die Warnung
  `386 conversation(s) wait for a current enrichment and none were pushed — run `spine enrich` (or `run --enrich`).`
  und `finish: … page_calls=0 page_repairs=0 … pages_failed=0 …`. `page_calls > 0` ist ein Befund
  (welche Themen, welcher Grund in `home/_meta/review.md`).

- [ ] **Step 9: Stichprobe anreichern (3 LLM-Aufrufe)** – `python3 pick.py ab.db 3 | tee logs/09-pick.log`;
  dann `run 09-enrich python3 -m spine enrich <id1> <id2> <id3> --config spine.toml` → rc 0,
  `total=3 enriched=3 skipped=0 failed=0 left=0 …`, je Chat `-> enriched parts=1 repairs=… in=… out=…`.
  Tokens notieren.

- [ ] **Step 10: Hauptwiki mit Seiten** – `run 10-home python3 -m spine sync --config spine.toml --sink home`
  → rc 0, `items=3`, `finish: chats_new=3 …`, `pages_failed=0`, `committed=True`; `page_calls` und
  Tokens notieren (erwartet ≤ 4: nur Seiten der Themen der drei Chats).

- [ ] **Step 11: Nebenwiki, noch nichts freigegeben** – `run 11-side python3 -m spine sync --config spine.toml --sink side`
  → rc 0, `conversations=734 items=0`, `unapproved=N` (N > 0), `excluded=…`, `deferred=383` mit der
  Warnung zur Anreicherung, die Zeile `  N conversation(s) await approval: spine approvals --sink side`;
  kein Commit (`git -C side rev-parse -q --verify HEAD` → rc 1), `python3 fj.py branch "$B"` → 404.
  - `run 11-list python3 -m spine approvals --config spine.toml --sink side` → N Zeilen
    `<id>  <source>  <ts>  <n>  new  <title>` und `N open for side`.
  - G1, G2, G3 sind die drei **kleinsten** offenen Chats:
    `python3 size.py ab.db $(awk '{print $1}' logs/11-list.log | grep ':') | head -3 | tee logs/11-g.log`
    (G1 der kleinste).
  - `run 11-show python3 -m spine approvals --config spine.toml --sink side --show <G1>` → die Datei
    der Hauptwiki mit `author: "tcgoellnitz"` und den `topics` der Anreicherung.

- [ ] **Step 12: Freigeben, erster Push auf Forgejo**
  - `run 12-approve python3 -m spine approve <G1> <G2> --config spine.toml --sink side` →
    `approved <G1>  <title>`, `approved <G2>  <title>`, `next sync delivers 2 chat(s) to side`;
    `run 12-reject python3 -m spine reject <G3> --config spine.toml --sink side` → rc 0.
  - `run 12-sync python3 -m spine sync --config spine.toml --sink side` → rc 0, `items=2`,
    `finish: chats_new=2 … committed=True pushed=…`, kein `PUBLISH FAILED`.
  - Über die Forge: `python3 fj.py branch "$B"` → 200, Nachricht
    `spine: 2 new, 0 rewritten, 0 synced chats`; `python3 fj.py tree "$B"` gleich
    `git -C side ls-files` (genau die zwei Chat-Dateien); `python3 fj.py grep <Pfad von G1>
    'author: "tcgoellnitz"' "$B"` → `yes`; G3 fehlt im Baum.
  - `python3 teamcheck.py side tcgoellnitz=home=ab.db=garden` → 0 Befunde (byte-gleich bis auf
    `author`/`topics`, `topics` = Labels der Anreicherung).

- [ ] **Step 13: Holen und Abgleich mit der Hauptwiki**
  - Ein anderer Nutzer ändert die Kopie auf Forgejo: `python3 fj.py edit <Pfad von G1> "Nachtrag eines anderen Nutzers (Abschlusstest)." "$B"`.
    `run 13-pull python3 -m spine sync --config spine.toml --sink side` → rc 0, `chats_synced=1`,
    gepusht. Forge: `fj.py commits "$B"` zeigt `colleague: edit …` und danach den Commit von spine;
    `fj.py grep <Pfad von G1> "Nachtrag eines anderen Nutzers" "$B"` → `no` (die Kopie folgt der Hauptwiki).
  - Eine Korrektur in der Hauptwiki zieht nach: an die Datei von G1 in `home` eine Zeile
    `Korrektur im Abschlusstest.` anhängen, `git -C home commit -qam "Korrektur im Abschlusstest"`;
    `run 13-correct python3 -m spine sync --config spine.toml --sink side` → `chats_synced=1`,
    `page_calls` erscheint nicht (keine Seiten); Forge: `fj.py grep <Pfad von G1> "Korrektur im Abschlusstest." "$B"` → `yes`.
    Ein zweiter Lauf → `chats_synced=0`, kein neuer Kopf-Commit (`fj.py branch`).
  - `python3 teamcheck.py side tcgoellnitz=home=ab.db=garden` → 0 Befunde.

- [ ] **Step 14: Ein gewachsener Chat wartet (R7 live; 1–3 LLM-Aufrufe)**
  - `python3 "$W/grow.py" ab.db <G1> | tee logs/14-grow.log` → `appended 2` und
    `fingerprint <alt> -> <neu>` (die ersten 12 Zeichen; `<neu>` notieren).
  - `run 14-show1 python3 -m spine approvals --config spine.toml --sink side --show <G1>` →
    `(waiting for the enrichment: <G1>: the stored enrichment is not current)`.
  - `run 14-enrich python3 -m spine enrich <G1> --config spine.toml` → `enriched=1 failed=0`. Gibt
    die neue Anreicherung G1 kein `garden` mehr, ist G1 für `side` `excluded`: als Befund notieren und
    den Schritt mit G2 wiederholen (G2 ist dann in Step 16 durch G1 zu ersetzen).
  - `run 14-side python3 -m spine sync --config spine.toml --sink side` → rc 0, `deferred` ≥ 1,
    `items=0`, die Warnung
    `1 conversation(s) wait for the home wiki (no chat file there for their current state): run `spine sync` with the home wiki first.`
    (neben der Warnung zur Anreicherung der übrigen Chats).
  - `run 14-show2 … approvals --sink side --show <G1>` →
    `(waiting for the home wiki: <G1>: the home wiki's chat file is of an older state of the chat)`.
  - `run 14-approve python3 -m spine approve <G1> --config spine.toml --sink side` →
    `approved <G1>  <title>  (waits for the home wiki)`, `next sync delivers 0 chat(s) to side`.
  - `run 14-both python3 -m spine sync --config spine.toml` → Hauptwiki zuerst: `chats_rewritten=1`
    (Seiten des Themas von G1 neu, `page_calls` notieren); `side`: `chats_rewritten=1`, gepusht.
    Forge: `fj.py grep <Pfad von G1> 'content_fingerprint: "<neu>' "$B"` → `yes` (wie im Tor von
    „Mehrere Wikis“). Ob `K-4711` in der Zusammenfassung steht, hängt am LLM: nur notieren.

- [ ] **Step 15: Seitenschritt für ein Thema (1–2 LLM-Aufrufe), Prüfungen der Wiki**
  - `python3 pick_topic.py home | tee logs/15-topic.log`; `run 15-regen python3 -m spine wiki regen --config spine.toml --sink home <thema>`
    → rc 0, `page_calls ≥ 1`, `pages_failed=0`, ein neuer Commit in `home`.
  - `run 15-kp sh -c 'cd ~/PycharmProjects/knowledge-proxy && uv run --no-sync kp validate "$R/home"'`
    → 0 Fehler (Warnungen wie in M3a erlaubt; Zahl notieren). Scheitert es, weil die Umgebung des
    anderen Repos fehlt, „übersprungen“ notieren und weitermachen (keine Abhängigkeiten nachziehen).
  - `run 15-m3check python3 m3check.py home logs/m3check.md logs/m3sample.md` → 0 Befunde.

- [ ] **Step 16: `delete --sink`**
  - `run 16-preview python3 -m spine delete <G2> --config spine.toml --sink side` → rc 2, Zeilen
    `document: <G2>`, `title: …`, `events: …`, `branches: …`, `sinks: side`,
    `re-run with --yes to delete`.
  - `run 16-side python3 -m spine delete <G2> --yes --config spine.toml --sink side` → rc 0,
    `<G2>: events_purged=<n> branches=<m>`, `  side: deleted`,
    `not touched: home — re-run without --sink to delete there too`. Forge: `fj.py tree "$B"` ohne die
    Datei von G2; in `home` liegt sie noch.
  - `run 16-all python3 -m spine delete <G2> --yes --config spine.toml` → rc 0,
    `<G2>: events_purged=0 branches=<m>`, `  home: deleted`, `  side: deleted`; die Datei fehlt in
    `home` (`git -C home log -1` = `spine: delete 1 chat file(s)`). `spine docs --config spine.toml
    --match <Teil der ID>` → leer; `spine stats` → `count` um `<n>` kleiner.

- [ ] **Step 17: Ruhe** – `run 17-sync1 python3 -m spine sync --config spine.toml`, dann
  `run 17-sync2 …` noch einmal. Erwartet im zweiten Lauf: `home` `items=0`, `page_calls=0`,
  `committed=False`; `side` `items=0`, `chats_synced=0`, kein neuer Kopf-Commit auf Forgejo
  (`fj.py branch "$B"` wie nach dem ersten). `spine stats --config spine.toml` → `last_run: sync … rc=0`.
  Der Laufeintrag hat für jeden Sink die ganzen Zählwerte:
  `python3 -c "from spine.runlog import RunLog; r = RunLog('ab.db').last()[0]; print(sorted(r.details['sinks']['side']))"`
  → enthält `failed`, `finish`, `warnings`.

- [ ] **Step 18: Keine Geheimnisse, keine Tracebacks**

```bash
. ~/m1-gate/abschluss-stufe4/env.sh && for t in "$W/.llm-token" "$W/.forgejo-token" "$W/.token"; do grep -rlF -f "$t" logs home side home/.git/config side/.git/config --exclude-dir=.git; done; echo "scan done"
. ~/m1-gate/abschluss-stufe4/env.sh && python3 -c "import tomllib; print(tomllib.load(open('spine.toml', 'rb'))['enrich']['api_key'])" > .key && grep -rlF -f .key logs home side --exclude-dir=.git; rm -f .key; echo "key scan done"
. ~/m1-gate/abschluss-stufe4/env.sh && sqlite3 ab.db "select details from runs" | grep -cF -f "$W/.forgejo-token"   # → 0
. ~/m1-gate/abschluss-stufe4/env.sh && grep -rl "Traceback" logs; echo "traceback scan done"
```

  Bestanden: nur die Zeilen `scan done`/`key scan done`/`traceback scan done` und `0`.

- [ ] **Step 19: Ergebnis festhalten** – die Tabelle unten ausfüllen (Ergebnis je Schritt, LLM-Aufrufe
  und Tokens, Befunde, Abweichungen), dazu die Links für den Nutzer: der Zweig
  `https://git.example.com/Karl/testing-pipeline/src/branch/<B>`. `$R` bleibt liegen (enthält in
  `spine.toml` den `api_key`, Modus 600); der Zweig auf Forgejo bleibt für den Nutzer zum Ansehen
  (löschbar im Web). Commit:
  `git add docs/superpowers/plans/2026-11-13-spine-review-stufe4-rest-und-abschlusstest.md` und
  `git commit -m "docs(plan): Abschlusstest der Stufe 4 gegen echte Daten und Forgejo" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

**Ergebnis (Lauf am 2026-11-14 gegen `3764ad2`; Forgejo-Zweig `abschluss-stufe4-20261114-0507`)**

| Schritt | Ergebnis | bestanden | LLM-Aufrufe (Input / Output) |
|---|---|---|---|
| 1 Suite | `python3 -m pytest -q` im Worktree: `1340 passed in 123.38s` | ja | – |
| 2 Aufbau, Zweig frisch | `$R` neu, Code `3764ad2`, `spine.__file__` unter `$R/code`; `ab.db` per `.backup` aus `m3.db?immutable=1`; `home` = Klon von `wiki3` (HEAD `6f3fa7c`, `topics.toml` kopiert, ohne `origin`); `side` = `git init -b $B` mit `origin` Forgejo; `spine.toml`/`check.toml` Modus 600; `fj.py branch $B` → `404 … branch does not exist` | ja | – |
| 3 stats/docs | `03-stats` rc 0, erste Zeile genau `count=15090 max_offset=15138 sources={'chatgpt': 297, 'claude-chat': 4334, 'claude-code': 4813, 'hermes': 3223, 'perplexity': 2423}`; `docs --source perplexity` rc 0, 346 Zeilen; `--source chatgpt` rc 0, 40 Zeilen | ja | – |
| 4 Konfigurationsfehler, Datenbank (Text, Ordner, schreibgeschützt, gesperrt) | alle 6 `neg/*.toml` rc 2 mit genau einer Zeile, Texte wörtlich wie erwartet (radar-author: `…; valid: api_key, approval, bank, base_url, include_untagged, name, provider, tags, timeout`); `04-provider` rc 2 `sync: --provider applies only without a [[sink]] in spine.toml (every [[sink]] names its provider)`, `home` HEAD unverändert `6f3fa7c`; `04-override` rc 2 `sink 'home': provider 'wiki' does not take --bank`; `04-db-file` rc 2 `cannot use the database areas.txt: file is not a database`; `04-db-folder` rc 2 `cannot use the database logs: is a folder`; `04-ro` rc 2, eine Zeile `cannot use the database ro.db: attempt to write a readonly database`; `04-lockdb` rc 0 (10 neu, 8 Duplikate); `04-locked` rc 2, eine Zeile `cannot use the database lock.db: database is locked` nach 5.6 s, Kind rc 0 | ja | – |
| 5 echte Exporte, Ablehnungen | `05-cc` rc 0 `TOTAL n_files=936 n_new=4813 n_duplicate=302 n_deleted=0 n_skipped=876 n_rejected=0` (genau der Planstand); `05-cc2` rc 0 `n_new=0 n_duplicate=5115` (= alle Events); `05-latin1` rc 2, `    REJECTED bad-pplx/latin1.md: UnicodeDecodeError: 'utf-8' codec can't decode byte 0xc4 …`, übrige Dateien eingelesen (`n_new=10 n_duplicate=8 n_rejected=1`); `05-locked` rc 2, `    REJECTED bad-cc/locked: cannot read bad-cc/locked: [Errno 13] Permission denied: 'bad-cc/locked'` (linear.jsonl eingelesen, `n_new=4`); `05-search` rc 2, alle 5 Dateien `REJECTED …: cannot read …: [Errno 13] Permission denied: …` | ja (Pfadform s. Befund 2) | – |
| 6 Export/Import, V1, Modus, Symlink, Ordner | `exported events=15090 deleted=2 -> m3.jsonl`; `imported events=15090 deleted=2 -> rt.db`; `stats --db rt.db` → `count=15090 max_offset=15090` mit denselben Zahlen je Quelle wie Step 3; zweiter Import `imported events=0 deleted=2`; `06-v1` `imported events=15138 deleted=0 -> v1.db`; Modus nach Export `600`; Symlink: `link-kept` (15092 Zeilen); `06-dot` rc 2 `export failed: cannot write .: [Errno 21] Is a directory: '.'`, kein `*.tmp` in `$R` | ja | – |
| 7 kein Byte anders | `07-check` rc 0 `new_events=15090 conversations=734 items=348 deferred=386 excluded=0 failed=0 unapproved=0`, `finish: chats_new=0 chats_rewritten=0 chats_unchanged=348 committed=False`; `git -C home status --short` → nur `?? _meta/topics.toml`; HEAD `6f3fa7c` | ja | – |
| 8 `run` mit Seitenschritt | `08-run` rc 0; `[claude-code] …: n_files=936 n_new=0 n_duplicate=5115 …`; `home`: `new_events=0 conversations=386 items=0 deferred=386 excluded=0 failed=0 unapproved=0`, `finish: … pages_failed=0 splits=0 page_calls=0 page_repairs=0 … committed=True`; Warnung `386 conversation(s) wait for a current enrichment and none were pushed — run `spine enrich` (or `run --enrich`).` | ja (`committed=True`: Befund 3) | – |
| 9 Stichprobe anreichern | `pick.py`: `perplexity:a8470c88…` (2014 Z.), `chatgpt:fa9bb04f…` (2200 Z.), `perplexity:d0462374…` (2023 Z.) – nur chatgpt und perplexity haben nicht aktuelle Chats mit 2.000–8.000 Zeichen (14 bzw. 189); `09-enrich` rc 0 `total=3 enriched=3 skipped=0 failed=0 left=0 split=0 repaired=0`, je Chat `-> enriched parts=1 repairs=0 in=2386/2434/2309 out=583/950/376`. Areas: homelab; ai+homelab; keine | ja | 3 (7.129 / 1.909) |
| 10 Hauptwiki mit Seiten | `10-home` rc 0 `items=3 deferred=383`, `finish: chats_new=3 … pages_rebuilt=3 pages_failed=0 page_calls=3 page_repairs=0 page_input_tokens=31496 page_output_tokens=8625 committed=True` (Seiten `ai/rag` 14 Chats, `homelab/docker` 4, `homelab/launchd` 13, je „rebuild late chat“); Commit `8ff4dcd` | ja | 3 (31.496 / 8.625) |
| 11 Nebenwiki ohne Freigabe | `11-side` rc 0 `new_events=15090 conversations=734 items=0 deferred=383 excluded=332 failed=0 unapproved=19`, `  19 conversation(s) await approval: spine approvals --sink side`, Warnung zur Anreicherung (383); kein Commit in `side` (`rev-parse -q --verify HEAD` rc 1); Forge 404. `11-list`: 19 Zeilen `<id>  <source>  <ts>  <n>  new  <title>` und `19 open for side`. G1 = `claude-chat:117dcb777e9829693303e68e0a110159` (1316 Z., „Johannisbeere identifizieren“), G2 = `claude-chat:4cc88a7d260cba625b043e8645c98022` (4607, „Topfgrößen für Kräuter“), G3 = `claude-chat:9be7f2e7ed4d00264d27037d316189cb` (4670, „Kulturheidelbeere identifizieren und pflegen“). `11-show G1` rc 0: Datei mit `author: "tcgoellnitz"`, `areas: ["garden"]`, `topics: ["garden/johannisbeere"]` | ja | – |
| 12 Freigabe, Push, Prüfung über Forgejo | `12-approve` rc 0: `approved <G1>  Johannisbeere identifizieren`, `approved <G2>  Topfgrößen für Kräuter`, `next sync delivers 2 chat(s) to side`; `12-reject` rc 0 `rejected <G3>: removed from side`; `12-sync` rc 0 `conversations=385 items=2 deferred=383`, `finish: chats_new=2 … chats_synced=0 committed=True pushed=abschluss-stufe4-20261114-0507`, kein `PUBLISH FAILED`. Forge: `branch` 200 `d731258…` `spine: 2 new, 0 rewritten, 0 synced chats`; `tree` = `git -C side ls-files` = `chats/2026/claude-chat-117dcb77.md`, `chats/2026/claude-chat-4cc88a7d.md`; `grep … 'author: "tcgoellnitz"'` → `yes`; G3 fehlt. `teamcheck.py` → `chat files by author: {'tcgoellnitz': 2}; findings: 0` | ja | – |
| 13 Holen, Abgleich, Korrektur | `fj.py edit` → 200, Commit `b48b656` `colleague: edit chats/2026/claude-chat-117dcb77.md`; `13-pull` rc 0 `chats_synced=1 committed=True pushed=…`; Forge-Commits: `698c992 spine: 0 new, 0 rewritten, 1 synced chats` nach `b48b656 colleague: edit …`; `grep "Nachtrag eines Kollegen"` → `no`. Korrektur in `home` (Commit `8d3b02c`), `13-correct` rc 0 `chats_synced=1`, kein `page_calls`; Forge `grep "Korrektur im Abschlusstest."` → `yes` (Kopf `2e855ae`). Zweiter Lauf `13-correct2`: `chats_synced=0 committed=False`, Kopf bleibt `2e855ae`. `teamcheck.py` → 0 Befunde | ja | – |
| 14 gewachsener Chat wartet | `grow.py` → `appended 2`, `fingerprint 61dbe47860ab -> df021082d302`; `14-show1` → `(waiting for the enrichment: <G1>: the stored enrichment is not current)`; `14-enrich` rc 0 `enriched=1 failed=0` (`in=2190 out=805`), G1 bleibt `garden` (neue Labels `garden/plant-care`, `garden/blueberries`); `14-side` rc 0 `new_events=2 conversations=384 items=0 deferred=384`, beide Warnungen (383 Anreicherung; `1 conversation(s) wait for the home wiki (no chat file there for their current state): run `spine sync` with the home wiki first.`); `14-show2` → `(waiting for the home wiki: <G1>: the home wiki's chat file is of an older state of the chat)`; `14-approve` → `approved <G1>  Johannisbeere identifizieren  (waits for the home wiki)`, `next sync delivers 0 chat(s) to side`; `14-both` rc 0: `home` zuerst `chats_rewritten=1 … pages_rebuilt=2 page_calls=2 page_input_tokens=10773 page_output_tokens=4727 pages_failed=0` (Seiten `garden/blueberries`, `garden/plant-care`, je 5 Chats), `side` `chats_rewritten=1 committed=True pushed=…`. Forge: `content_fingerprint: "df021082d302` → `yes`; `K-4711` steht in der Zusammenfassung (`yes`) | ja | 3 (12.963 / 5.532: Anreicherung 2.190 / 805, Seiten 10.773 / 4.727) |
| 15 regen, `kp validate`, `m3check` | `pick_topic.py` → `ai/hermes-agent/config/web-search-and-networking 3`; `15-regen` rc 0 `page …: rebuild command (3 chats)`, `pages_rebuilt=1 pages_failed=0 page_calls=1 page_repairs=0 page_input_tokens=4228 page_output_tokens=1905 committed=True`, neuer Commit `ab59b22`; `15-kp` (`uv run --no-sync`) rc 0 `0 errors, 4 warnings, 0 infos` (PLACEHOLDER in `chats/2026/claude-chat-715a0c3e.md` ×2, `chats/2026/hermes-30b0921f.md`, `pages/ai/openwebui.md`; dieselbe Zahl wie ein früherer Lauf im Tor); `15-m3check` rc 0 `pages=75 problems=0 statements=1376` | ja | 1 (4.228 / 1.905) |
| 16 `delete --sink` | `16-preview` rc 2: `document: <G2>`, `title: Topfgrößen für Kräuter`, `events: 8`, `branches: 1`, `sinks: side`, `re-run with --yes to delete`; `16-side` rc 0 `<G2>: events_purged=8 branches=1`, `  side: deleted`, `not touched: home — re-run without --sink to delete there too`; Forge-Baum nur noch G1 (Kopf `fee0439` `spine: delete 1 chat file(s)`), in `home` liegt die Datei noch; `16-all` rc 0 `<G2>: events_purged=0 branches=1`, `  home: deleted`, `  side: deleted`; Datei fehlt in `home`, `git -C home log -1` = `spine: delete 1 chat file(s)`; Forge-Kopf unverändert `fee0439`; `docs --match 4cc88a7d` leer (rc 0); `stats` `count` 15092 → 15084 (−8) | ja | – (keine) |
| 17 Ruhe | `17-sync1` rc 0 (`home` `page_calls=0`, `committed=True`: abgeleitete Dateien nach dem Löschen – `README.md`, `_meta/mapping.toml`, `chats/2026/README.md`; `side` `committed=False`); `17-sync2` rc 0: `home` `items=0 … page_calls=0 … committed=False`; `side` `items=0`, `chats_synced=0 committed=False`; Forge-Kopf vor und nach beiden Läufen `fee0439`; `stats` → `last_run: sync 2026-11-14T04:15:51.112064+00:00 rc=0`; Laufeintrag `side` (und `home`): `['failed', 'finish', 'finish_error', 'n_conversations', 'n_deferred', 'n_excluded', 'n_failed', 'n_items', 'n_new_events', 'n_unapproved', 'warnings']` | ja | – (keine) |
| 18 Geheimnisse, Tracebacks | Ausgabe genau `scan done`, `key scan done`, `0`, `traceback scan done` (nach dem Bericht noch einmal wiederholt: gleich) | ja | – |

**LLM gesamt:** 10 Aufrufe (Budget 14), 55.816 Input-Tokens (Budget 100K), 17.971 Output-Tokens.
4 Anreicherungen (Step 9: 3, Step 14: 1) mit 9.319 / 2.714 Tokens, 6 Seitenaufrufe (Step 10: 3,
Step 14: 2, Step 15: 1) mit 46.497 / 15.257 Tokens; keine Reparaturrunde, kein Fehlschlag.

**Forgejo:** Zweig `abschluss-stufe4-20261114-0507` (vor dem Lauf 404), Commits in Reihenfolge:
`d731258` spine: 2 new, 0 rewritten, 0 synced chats → `b48b656` colleague: edit
chats/2026/claude-chat-117dcb77.md (über die API, `fj.py edit`) → `698c992` spine: 0 new, 0
rewritten, 1 synced chats → `2e855ae` spine: 0 new, 0 rewritten, 1 synced chats → `185db3e` spine:
0 new, 1 rewritten, 0 synced chats → `fee0439` spine: delete 1 chat file(s). Endstand: eine Datei,
`chats/2026/claude-chat-117dcb77.md` (G1). Nichts anderes auf der Forge angefasst.

**Liegen geblieben:** `$R` = `~/m1-gate/abschluss-stufe4` (enthält in `spine.toml`
und `check.toml` den `api_key`, Modus 600; Ordner 700) mit `ab.db`, `home` (HEAD `0a03c32`),
`side`, Hilfsskripten und Logs; der Forgejo-Zweig oben (im Web löschbar).

**Abschluss der Stufe (zur Information):** Die Suite lief zusätzlich aus einem fremden
Arbeitsverzeichnis (Scratchpad statt `mktemp -d`): `python3 -m pytest -q "$WT/tests"` →
`1340 passed in 124.97s` (im Worktree, Step 1: `1340 passed in 123.38s`).

**Befunde und Abweichungen**

Kein Traceback, kein abweichender rc, keine fehlgeschlagene Prüfung. Beobachtungen:

1. **Duplikate verbrauchen Offsets (vorbestehend, nicht aus diesem Zweig).** `EventLog.append`
   nutzt `INSERT OR IGNORE` auf einer `AUTOINCREMENT`-Tabelle; SQLite zählt die Sequenz auch für
   ignorierte Zeilen hoch. Nach dem `spine run` in Step 8 (5115 Duplikate aus `[[knowledge]]`)
   springt `max_offset` von 15138 auf 20253, die zwei Events aus `grow.py` bekommen 20254/20255;
   in `ingest.db` steht `sqlite_sequence` nach zwei Läufen bei 10230 für 4813 Events. Für die
   Cursor harmlos (sie vergleichen nur `>`), aber `stats` zeigt ein mit jedem erneuten Einlesen
   wachsendes `max_offset`. Die Zeile stammt laut `git log -S` von vor dieser Überarbeitung
   (`7b666e8`). Kein Fehlschlag eines Schritts; ob es so bleiben soll, entscheidet der Nutzer.
2. **Pfadform in REJECTED-Zeilen.** Der Brief erwartete `REJECTED $R/bad-cc/locked: …`; der Code
   druckt den Pfad so, wie er übergeben wurde (`bad-cc/locked`, relativ, weil der Befehl in `$R`
   mit relativem Pfad lief). Inhaltlich wie erwartet.
3. **Step 8 committet `SCHEMA.md`.** `committed=True` bei 0 geschriebenen Seiten: der Commit
   `5f6eddd` aktualisiert die abgeleitete `SCHEMA.md` auf den Text des neuen Codes (`author`,
   Kopien aus einer anderen Wiki). Erwartbar, weil `wiki3` mit älterem Code erzeugt wurde;
   `page_calls=0` wie verlangt.
4. **Step 14:** Die neue Anreicherung von G1 behält `garden`, die Labels wechseln von
   `garden/johannisbeere` zu `garden/plant-care`, `garden/blueberries` (Kandidaten 91 → 90). Die
   in Step 13 angehängte Korrekturzeile in `home` ist mit dem Neuschreiben der Chat-Datei weg
   (gewollt: der Chat hat sich geändert). G2 musste nicht ersetzt werden.
5. **Step 11:** `excluded=332` (Chats ohne `garden`), `unapproved=19`, `deferred=383`
   (Summe 734).
6. **Schreibgeschützte Datenbank:** SQLite legt neben `ro.db` (444) `ro.db-wal`/`-shm` an, weil der
   Ordner beschreibbar ist (Verhalten von SQLite im WAL-Modus, Meldung trotzdem genau eine Zeile).
7. **Budgetschutz (zusätzlich zum Brief):** Vor Step 8, 10, 14 und 17 lief der Seitenschritt je
   einmal als Trockenlauf auf einer Kopie im Scratchpad mit einem nicht erreichbaren LLM-Endpunkt
   (`127.0.0.1:9`, Dummy-Schlüssel), um die geplanten Seitenaufrufe vorher zu sehen (0 / 3 / 2 /
   0, so dann auch real). Kein LLM-Aufruf, nichts in `$R` oder `~/m1-gate` verändert.
8. **`~/m1-gate` unverändert:** `m3.db`, `-wal`, `-shm`, `m3.toml`, `areas.txt`, `v1.jsonl`
   behalten ihre Zeitstempel (13.11. und früher); `wiki3` HEAD `6f3fa7c`. Nur die mtime des
   Ordners `wiki3/.git` änderte sich durch mein abschließendes Prüf-`git status` (Index-Lock),
   keine Datei darin.
9. **Hilfsskripte:** `teamcheck.py` und `m3check.py` (ohne die `sys.path`-Zeile) liefen ohne
   Anpassung; alle Importe (`spine.enrich.store`, `spine.wiki.chatfile`, `spine.wiki.pagefile`,
   `spine.log`, `spine.schema`, `spine.runlog`) bestehen unverändert. `size.py` liest die
   Datenbank nur lesend (`mode=ro`); `pick.py` nutzt `EventLog`/`EnrichStore` auf `ab.db`.


---

### Abschluss der Stufe

- [ ] Run: `python3 -m pytest -q` und `W=$(pwd); (cd "$(mktemp -d)" && python3 -m pytest -q "$W/tests")`
  → beide ohne Fehlschlag; Zahl und Sekunden mit dem Stand vor Stufe 4 vergleichen.
- [ ] Dem Controller berichten, was sich für den Nutzer ändert: Eine Datenbank, die der Befehl nicht
  nutzen kann (Ordner, keine SQLite-Datei, schreibgeschützt, gesperrt), ist eine Zeile
  `cannot use the database <db>: …` mit rc 2, und der Lauf steht mit rc 2 im Protokoll;
  `spine run` prüft die Auswahl der Sinks vor dem Einlesen; `export` schreibt durch einen Symlink und behält den Modus; `ingest` lehnt
  unlesbare Unterordner (claude-code) und Dateien in nicht durchsuchbaren Ordnern ab (rc 2); die
  Wiki meldet `page_repairs`; das Laufprotokoll eines Sinks hat immer `failed`, `warnings`, `finish`.
  Dazu das Ergebnis des Abschlusstests und der Link auf den Forgejo-Zweig. Merge nach `v2/develop`
  und Push nur mit OK des Nutzers (Entscheidung 4).
