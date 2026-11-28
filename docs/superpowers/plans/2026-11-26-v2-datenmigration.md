# Daten von V1 nach V2: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die ganze Chat-Historie aus V1 und den Rohdaten sauber in eine frische V2-Instanz bringen,
geprüft und bereit für den Umzug auf den Mac Mini.

**Architecture:** Zuerst vier kleine Einleser-Fixes im Produktcode (Hermes, ChatGPT, Perplexity),
jeder mit Tests aus nachgebauten Formen und einer Messung über die echten Rohdaten. Dann ein
einmaliges Skript außerhalb des Repos, das eine Migrations-Instanz anlegt, die Rohdaten per
`spine ingest` einliest, den einen fehlenden Chat aus V1 per `spine import` nachholt und einen
Bericht schreibt. Zum Schluss die gepackte Rohdaten-Ablage und eine Anleitung für den Mini.

**Tech Stack:** Python 3.14, Spine V2 (`spine/normalizer/*`, CLI `spine`), SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-11-26-v2-datenmigration-design.md` (freigegeben 2026-11-26)

## Global Constraints

- Branch `claude/spine-v2-data-migration-58ea15` auf `v2/develop`; arbeiten nur im Worktree
  `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/spine-v2-data-migration-58ea15`.
- Tests: `uv run --python 3.14 --extra app --with pytest pytest <pfad>`; die ganze Suite am Ende jedes Fix-Tasks
  (ohne `--extra app --with pytest` werden App-Tests still übersprungen).
- Python aus dem Worktree, Version 3.14 (`uv run --python 3.14 …`; ein `uv run` ohne Version legte
  schon einmal eine `.venv` mit 3.15 an): vor jeder Messung `spine.normalizer.<x>.__file__` enthält
  `.claude/worktrees/`.
- Keine echten Chats im Repo: Fixtures sind nachgebaute, strukturtreue Formen mit erfundenem Text.
- Echte Daten liegen in `knowledge/v1-migration/` im **Hauptcheckout**
  (`/Users/me/PycharmProjects/knowledge-pipeline/knowledge/v1-migration/`); nie verändern,
  verschieben oder löschen. V1-Datenbanken nur als `file:…?mode=ro&immutable=1` öffnen.
- `spine ingest` löscht Uploads nach dem Einlesen: nur auf Kopien, kopiert mit `ditto` (behält NFD-Dateinamen).
- Migrations-Skripte gehören **nicht** ins Repo (vor v1 keine Migrationshilfen); sie liegen unter
  `knowledge/v1-migration/tools/` (von Git ausgeschlossen).
- Perplexity-Datum: `--ingested-at 2025-01-01`.
- Hermes: Sessions mit `source` `cron` **und** `subagent` fallen in beiden Lesern raus. Die Lücke
  2026-10-27 bis 2026-11-09 ist bewusst und wird nie gefüllt.
- Migrations-Instanz: **kein `[[sink]]`**, keine Anreicherung, `[archive]` an.
- Commit-Nachrichten enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Nichts pushen, nichts nach `v2/develop` mergen ohne Wort des Nutzers.

## Review Focus

- Eine Hermes-Nachricht, die nur zufällig mit einem gefilterten Präfix beginnt (z. B. ein Nutzer
  zitiert `[System: …`): Ein Filter darf nur Hermes' eigene Formen treffen. Test in Task 1.
- Eine Steer- oder Origin-Hülle in anderer Form (mehrzeiliges JSON, fehlende Hinweiszeile): bleibt
  unverändert, statt Text zu verlieren. Test in Task 2.
- Eine Hermes-Legacy-Nachricht, die der Nutzer wirklich zweimal gleich geschrieben hat („ok“), aber
  zu einer anderen Zeit: bleibt. Nur gleicher Text **und** gleicher Zeitstempel fallen weg. Test in Task 2.
- Ein ChatGPT-Text mit Markern, aber ohne `content_references` (oder umgekehrt): kein Absturz,
  keine leere Quellenliste. Test in Task 3.
- Ein Perplexity-Export, dessen echte zweite Runde mit `##`/`###` beginnt (Gegenbeispiel
  „mac vlc blueray“): bleibt eine eigene Runde. Test in Task 5.

---

### Task 1: Hermes, gemeinsame Filter (beide Leser)

**Files:**
- Modify: `spine/normalizer/hermes.py` (Konstanten Z. 18-32, `_kept_text` Z. 98-116, `parse` Z. 148-153)
- Modify: `spine/normalizer/hermes_legacy.py` (`_kept_text` Z. 20-31, `parse` Z. 61-66)
- Modify: `docs/sources.md` (Zeilen der beiden Hermes-Formate)
- Test: `tests/test_normalizer_hermes.py`, `tests/test_normalizer_hermes_legacy.py`
- Fixtures: neue Nachrichten/Sessions in `tests/fixtures/hermes/runtime.jsonl` bzw. einer neuen
  `tests/fixtures/hermes_legacy/runtime.jsonl` (erfundener Text, echte Form)

**Interfaces:**
- Produces (in `hermes.py`, von `hermes_legacy.py` importiert):
  - `INJECTED_USER_PREFIXES` um drei Einträge erweitert: `"[System: You edited code in this turn"`,
    `"[IMPORTANT: MCP servers have been reloaded"`, `"[ASYNC DELEGATION BATCH COMPLETE"`.
  - `INJECTED_ANY_ROLE_PREFIXES = ("[CONTEXT COMPACTION",)`: gilt auch für `assistant`.
  - `DROPPED_SESSION_SOURCES = frozenset({"cron", "subagent"})` ersetzt `_CRON`.

- [ ] **Step 1: Failing tests schreiben**
  - `test_dropped_session_sources_cron_and_subagent` (beide Leser): Datei mit einer `telegram`-,
    einer `cron`- und einer `subagent`-Session → nur die `telegram`-Session liefert Events.
    Legacy liest `session["source"]`, offiziell `d["source"]`.
  - `test_new_injected_user_prefixes_dropped` (beide Leser): je eine User-Nachricht mit jedem der
    drei neuen Präfixe → keine Events dafür; die Kette (`parent_key`) springt darüber.
  - `test_compaction_summary_as_assistant_dropped` (beide Leser): Assistant-Nachricht beginnt mit
    `[CONTEXT COMPACTION — REFERENCE ONLY]` → kein Event.
  - `test_prefix_inside_text_kept`: User-Text `"Was heißt [System: You edited code in this turn]?"`
    → bleibt (Präfix nur am Anfang).
- [ ] **Step 2:** `uv run --with pytest pytest tests/test_normalizer_hermes.py tests/test_normalizer_hermes_legacy.py` → die neuen Tests FAIL.
- [ ] **Step 3:** Konstanten wie oben; `_kept_text` beider Leser prüft `INJECTED_ANY_ROLE_PREFIXES`
  für jede Rolle; `parse` beider Leser überspringt Sessions mit `source in DROPPED_SESSION_SOURCES`.
  `docs/sources.md`: Hermes-Zeilen nennen „cron and subagent sessions“ als ausgelassen.
- [ ] **Step 4:** dieselben Tests → PASS; dann ganze Suite → PASS.
- [ ] **Step 5: Messung über echte Daten** (Skript in der Scratch-Ablage, nicht committen): beide
  Leser im Speicher über Kopien von `knowledge/v1-migration/hermes_old_format/` und
  `knowledge/hermes/`. Erwartet: 0 Events mit einem der Präfixe; die 2 Subagent-Sessions fehlen
  (7 Events weniger); die Kompaktierungs-Zusammenfassung in `20260624_064515_3b205a21` fehlt.
- [ ] **Step 6: Commit** `feat(hermes): drop subagent sessions, more runtime notices and compaction summaries`

### Task 2: Hermes, Hüllen und Wiederholungen

**Files:**
- Modify: `spine/normalizer/hermes.py` (`_unwrap_steer` Z. 86-95, `_kept_text`)
- Modify: `spine/normalizer/hermes_legacy.py` (`_kept_text`, `_parse_session` Z. 68-92)
- Modify: `docs/sources.md` (Satz „Where the two readers read a turn differently …“ in der Legacy-Zeile anpassen)
- Test: wie Task 1

**Interfaces:**
- Consumes: Konstanten aus Task 1.
- Produces: `unwrap_user_envelope(text: str) -> str` in `hermes.py` (öffentlich, von Legacy
  importiert): Steer-Hülle wie bisher **oder** nackter Origin-Kopf (Zeile 0 beginnt mit
  `Gateway message origin`, Zeile 1 ein JSON-Objekt, Zeile 2 beginnt mit
  `Do not guess a reply destination`) → Text ab Zeile 3, `strip()`. Jede andere Form unverändert.
  `_unwrap_steer` geht darin auf.

- [ ] **Step 1: Failing tests**
  - `test_legacy_steer_envelope_unwrapped`: Legacy-User-Nachricht in Steer-Hülle (Form wie
    `tests/fixtures/hermes/runtime.jsonl` Nachricht 3) → Inhalt ist nur der Nutzertext.
  - `test_bare_origin_header_unwrapped` (beide Leser): `"Gateway message origin (JSON data, …):\n{…}\nDo not guess a reply destination …\n\nHallo"` → `"Hallo"`.
  - `test_bare_origin_with_multiline_json_kept_unchanged`: JSON über zwei Zeilen → unverändert.
  - `test_legacy_replay_with_same_text_and_timestamp_dropped`: zwei Nachrichten gleicher Rolle,
    gleichem Text, gleichem `timestamp`, dazwischen andere → das zweite Vorkommen fehlt, Kette
    läuft vom ersten weiter.
  - `test_legacy_same_text_other_timestamp_kept`: zweimal `"ok"`, verschiedene Zeitstempel → beide bleiben.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** `unwrap_user_envelope` wie oben; Legacy `_kept_text` ruft es für `user`;
  Legacy `_parse_session` merkt sich `(role, text, timestamp)` jeder **behaltenen** Nachricht und
  überspringt eine Wiederholung. Der offizielle Leser behält seine `message_uid`-Logik.
- [ ] **Step 4:** Tests → PASS; ganze Suite → PASS.
- [ ] **Step 5: Messung über echte Daten:** 0 Events mit `[OUT-OF-BAND USER MESSAGE` oder
  `Gateway message origin` am Anfang (vorher 20 + 6); Session `20260705_191008_b51acf6d` hat 44
  Events weniger; keine andere Session verliert Events außer denen aus Task 1. Liste der
  geänderten Sessions notieren (für den Bericht in Task 7).
- [ ] **Step 6: Commit** `feat(hermes-legacy): unwrap envelopes like the official reader, drop compaction replays`

### Task 3: ChatGPT, Zitat-Marker und Quellen

**Files:**
- Modify: `spine/normalizer/chatgpt.py` (`_text` Z. 15-18; `_parse_conversation` übergibt die Nachricht)
- Modify: `docs/sources.md` (ChatGPT-Zeile: Websuche-Quellen werden als Liste angehängt)
- Test: `tests/test_normalizer_chatgpt.py`; Fixture `tests/fixtures/chatgpt/websearch.json` (neu)

**Interfaces:**
- Produces: `_text(msg: dict) -> str` bleibt die einzige Stelle, die den Inhalt baut.

Die Marker sind Zeichen aus dem Private-Use-Bereich (gemessen im echten Export):
`U+E200 <typ> U+E202 <daten> U+E201` ist ein Marker (`typ` z. B. `cite`, `entity`, `i`);
`U+E203 … U+E204` umschließt eine Hervorhebung; `U+E206` steht allein als Absatzmarke.

- [ ] **Step 1: Failing tests** (Fixture mit erfundenem Text in genau diesen Formen)
  - `test_cite_marker_removed`: `"Fakt. citeturn0search5"` → `"Fakt."`.
  - `test_entity_marker_becomes_name`: `"entity[\"organization\",\"Acme GmbH\",…] baut"` → `"Acme GmbH baut"`.
  - `test_highlight_unwrapped_and_e206_dropped`: `"wichtig"` → `"wichtig"`.
  - `test_sources_appended_from_content_references`: Nachricht mit `grouped_webpages`-Items
    (`title`, `url`) und `sources_footnote`-`sources` → Inhalt endet mit
    `"\n\nSources:\n- [Titel A](https://a.example)\n- [Titel B](https://b.example)"`, jede URL
    einmal, in Reihenfolge des ersten Auftretens.
  - `test_markers_without_references_no_sources_block` und
    `test_references_without_markers_still_list_sources`.
  - `test_no_private_use_chars_left`: über die ganze Fixture kein Zeichen in `U+E000–U+F8FF`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** `_text` entfernt/ersetzt die Marker per Regex, entfernt übrige PUA-Zeichen,
  bereinigt doppelte Leerzeichen vor Satzzeichen, hängt den `Sources:`-Block an. Entity-Daten
  sind JSON; ist es nicht lesbar, fällt der Marker ersatzlos weg.
- [ ] **Step 4:** Tests → PASS; ganze Suite → PASS.
- [ ] **Step 5: Messung über echte Daten** (`knowledge/v1-migration/chatgpt/conversations.json`,
  Kopie): 0 PUA-Zeichen in allen Events; genau die 7 Antworten in 5 Chats ändern ihre ID (plus
  ihre Nachfahren); alle anderen 297-x IDs gleich V1; jede URL aus `grouped_webpages` dieser
  Nachrichten steht im Inhalt.
- [ ] **Step 6: Commit** `feat(chatgpt): strip web-search markers and keep the sources as links`

### Task 4: Perplexity, Zitate mit Leerzeichen in der URL (D2)

**Files:**
- Modify: `spine/normalizer/perplexity.py:13` (`_CITE_DEF_RE`)
- Test: `tests/test_normalizer_helpers.py` (dort stehen die Zitat-Tests; sonst `tests/test_normalizer_parse.py`)

- [ ] **Step 1: Failing test** `test_cite_def_with_space_in_url`: `"[^1_3]: https://ex.example/a b.pdf"`
  → `_extract_citations` liefert `{"1_3": "https://ex.example/a b.pdf"}`, und `_clean_decoration`
  entfernt die Zeile; der Marker `[^1_3]` wird zu `[3](https://ex.example/a b.pdf)`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** `_CITE_DEF_RE` erlaubt den Rest der Zeile als URL (`(.+?)\s*$`).
- [ ] **Step 4:** → PASS; ganze Suite → PASS.
- [ ] **Step 5: Messung:** über Kopien von `knowledge/v1-migration/perplexity/`: 0 Zeilen, die mit
  `: http` beginnen, in Assistant-Inhalten (vorher 27); 25 Zitate mehr in `meta.citations`;
  geänderte Dokumente = die 13 erwarteten.
- [ ] **Step 6: Commit** `fix(perplexity): read citation URLs that contain spaces`

### Task 5: Perplexity, Antworten zerfallen an ihren Trennlinien (D1)

**Files:**
- Modify: `spine/normalizer/perplexity.py` (`_split_rounds` Z. 59-72, `_parse_round` Z. 131-151)
- Test: `tests/test_normalizer_rounds.py`; Fixture(s) in `tests/fixtures/perplexity/` (erfunden, echte Form)

Heute wird ein `---`-Teil nur dann an die vorige Antwort gehängt, wenn er **keine** Überschrift hat.
Ein Abschnitt `---` + `## Security` in einer Antwort wird so zur eigenen Assistant-Runde, und seine
Überschrift wandert nach `meta.topic`. Gemessen: Exporte setzen ans Ende jeder echten Runde den
Trenner `<div align="center">⁂</div>`; 347 von 351 Dateien haben ihn.

Die Regel legt der Bauende an den echten Daten fest. **Abnahme:**
1. In den 10 betroffenen Dateien (Podman vs Rancher, Offering Personal API Keys, Best iPhone AI
   LLM, Compare docker/podman, Open Source Projekte, What is the OpenWebUI API, Formuliere …,
   OpenWebUI File Upload Error, How to Load New Models into ComfyUI, Cross-Compiling libaac)
   hängen die Abschnitte an ihrer Antwort, **mit** ihrer Überschrift im Inhalt.
2. „mac vlc blueray“: die H3-Runde bleibt eine eigene Runde.
3. Über alle 351 Dateien ändert sich die Rundenzahl **nur** in diesen 10 Dateien.

Ausgangspunkt: Ein Teil beginnt eine neue Runde, wenn der Teil davor mit dem ⁂-Trenner endet oder
der Teil mit einer H1 beginnt; sonst wird er angehängt (Überschrift bleibt im Text). Passt das nicht
zur Abnahme, die Regel nachschärfen und den Grund im Docstring von `_split_rounds` festhalten.

- [ ] **Step 1: Failing tests**
  - `test_section_after_hr_stays_in_answer`: Frage (H1), Antwort, `---`, `## Security`, Text,
    ⁂-Trenner → 2 Events; die Antwort enthält `"## Security"`.
  - `test_round_after_star_divider_is_new_round`: zwei H1-Runden mit ⁂ dazwischen → 4 Events.
  - `test_h3_round_after_star_divider_is_new_round` (Gegenbeispiel-Form „mac vlc blueray“).
  - `test_hr_without_heading_still_reattached` (heutiges Verhalten bleibt).
- [ ] **Step 2:** → FAIL (die ersten drei mindestens teils).
- [ ] **Step 3:** Regel umsetzen; `meta.topic` nur noch für Runden, die wirklich mit H2/H3 beginnen.
- [ ] **Step 4:** → PASS; ganze Suite → PASS.
- [ ] **Step 5: Messung** über Kopien aller 351 Dateien: Abnahme 1-3 prüfen; Liste der Dokumente,
  deren `document_id` sich ändert (erwartet: die 5 H2-first-Dateien Podman, Open Source, Offering,
  ComfyUI, OpenWebUI API), mit `source_file` notieren — der Abgleich in Task 7 braucht sie.
- [ ] **Step 6: Commit** `fix(perplexity): keep an answer's own sections in the answer`

### Task 6: Migrations-Skript (außerhalb des Repos)

**Files:**
- Create: `knowledge/v1-migration/tools/migrate.py` (Hauptcheckout, von Git ausgeschlossen)
- Create bei Lauf: `knowledge/v1-migration/work/` (Instanz, Kopien, Bericht)

**Interfaces:**
- `python3.14 migrate.py prepare` → legt `work/` an: `work/inbox/<quelle>/` als `ditto`-Kopien
  (perplexity, chatgpt, claude-chat (nur 11-17 und 11-26), hermes-legacy (12 Dateien),
  hermes (die 2 Teilexporte aus `knowledge/hermes/`)); Claude Code wird **nicht** kopiert, sondern
  direkt gelesen (`knowledge/v1-migration/claude-code/`, nur gelesen). Schreibt `work/spine.toml`:
  `db = "spine.db"`, je Quelle ein `[[sources]]` mit `path`/`format`/`name`, `[archive] path =
  "archive"`, **kein** `[[sink]]`, kein `[enrich]`-Block, der etwas auslöst. Bricht ab, wenn
  `work/` schon existiert. Prüft vorher: keine Session-ID kommt in `hermes` und `hermes-legacy`
  zugleich vor (sonst Abbruch mit Liste).
- Danach die Einlese-Befehle, die `prepare` am Ende ausgibt, mit der Spine-CLI aus dem Worktree:
  `uv run --python 3.14 --project <worktree> spine ingest --config work/spine.toml …` je Quelle
  (`--config` gehört hinter den Unterbefehl); Perplexity mit
  `ingest work/inbox/perplexity --source perplexity --ingested-at 2025-01-01 --config work/spine.toml`.
- `migrate.py gapfill` → liest V1 (`v1/spine.db`, ro) und die Migrations-DB (ro); `document_id`s
  aus V1, die fehlen, minus erwartete Umbenennungen (alle Einträge mit `document_id_before` in
  `tools/expected/perplexity-changed-docs.json`, aus Task 4 und 5, zugeordnet über `meta.source_file`); schreibt deren Events im Dump-Format (`id, source, document_id, prev_id,
  role, content, ts, ts_source, ingested_at, meta, schema_version`; `meta` als Objekt) nach
  `work/v1-luecken.jsonl` in `offset`-Reihenfolge und gibt den `spine import`-Befehl aus. Bricht
  ab, wenn ein Lücken-Chat schon in der Migrations-DB steht. Erwartet: genau 1 Chat (claude-chat,
  `acd57a33…`).
- `migrate.py report` → `work/bericht.md` nach Spec „Migrationsbericht“ (Titel und Zahlen, keine
  Texte), mit den erwarteten Abweichungen aus Tasks 1-5 als „erwartet“ markiert.
- `migrate.py check` → Exit 0 nur wenn: jede V1-`document_id` da ist (Ausnahmen: Umbenennungen);
  kein Chat mehr Blätter als in V1 hat, außer im Bericht erklärt; jede Rohdatei aus `work/inbox`
  im Archiv liegt (`archive/<format>/<sha12>-<name>.xz`) bzw. bei Claude Code gespiegelt ist;
  keine Hermes-Session mit Start zwischen 2026-10-27 und 2026-11-09.

- [ ] **Step 1:** `migrate.py` mit den vier Unterbefehlen schreiben; `prepare` in einen
  Wegwerf-Ordner (`--work /tmp/…` in der Scratch-Ablage) mit je einer Datei pro Quelle ausprobieren.
- [ ] **Step 2:** Probelauf komplett im Wegwerf-Ordner: prepare → ingest → gapfill → import →
  report → check. Erwartet: Exit 0, Bericht ohne unerwartete Warnungen.
- [ ] **Step 3:** Probelauf verwerfen. Kein Commit (nicht im Repo).

### Task 7: Migration ausführen und Bericht vorlegen

**Voraussetzung:** keine. Der Claude-Code-Ordner bleibt, wie er ist (Nutzer, 2026-11-26: ein
völlig aktueller Stand ist nie möglich; neuere Sessions kommen im normalen Betrieb).

- [ ] **Step 1:** `prepare`, alle `ingest`-Befehle, `gapfill`, `spine import work/v1-luecken.jsonl`.
  Jeder Befehl Exit 0; Ausgaben nach `work/lauf.log`.
- [ ] **Step 2:** `report` und `check` → Exit 0.
- [ ] **Step 3: Gegenmessung:** Zahlen je Quelle direkt aus `work/spine.db` neu zählen (nicht
  aus dem Bericht) und mit den Erwartungen vergleichen: Perplexity 346 Chats, ChatGPT 40,
  Claude Chat 287 + 1 aus V1 (+ was 11-26 neu brachte), Claude Code ≥ 199 + neue von heute,
  Hermes 106 Legacy + 3 offiziell. Abweichungen erklären oder als Fehler melden.
- [ ] **Step 4:** Stichprobe in der App: Testinstanz sichern (`spine backup`), Migrations-DB per
  `spine restore --only db` einspielen, je Quelle drei alte Chats ansehen, Testinstanz zurückspielen.
- [ ] **Step 5: Gate.** Bericht und Gegenmessung dem Nutzer vorlegen. Weiter erst nach seinem OK.

### Task 8: Rohdaten-Ablage und Umzugs-Anleitung

**Files:**
- Create: `docs/superpowers/plans/2026-11-26-v2-datenmigration-umzug.md` (Anleitung, Deutsch)

- [ ] **Step 1: Ablage packen:** `knowledge/v1-migration/` **ohne** `work/` und `tools/` als
  `rohdaten-ablage-2026-11-26.tar.xz`; Prüfsumme (sha256) daneben. Mit `tar -tJf` gegenprüfen:
  V1-DB, `claude-chat_old_format/`, `chatgpt/` mit `chat.html` und `.dat`, Claude-Code-Ordner
  samt Subagenten, Perplexity, Hermes-Legacy.
- [ ] **Step 2: Anleitung schreiben** nach Spec „Umzug auf den Mini“, Schritte 1-5, mit den
  konkreten Befehlen: eigene Eingangsordner für V2 auf dem Mini; `spine backup --only db` hier,
  `spine restore --only db --yes` dort; `work/archive/` und die Ablage per `rsync` hinüber;
  `spine.toml` dort mit **neuer** Hindsight-Bank (nicht die V1-Bank `knowledge`), Wiki-Sinks,
  `[archive]`; Anreicherung und Sync in Portionen nachts/Wochenende, Größenordnung rund 1000 Chats.
  Keine Hinweise zur V1-Kompatibilität ins Repo außer dieser Anleitung in `docs/superpowers/`.
- [ ] **Step 3: Commit** `docs(plan): Umzugs-Anleitung fuer die migrierte V2-Datenbank`
- [ ] **Step 4:** Nutzer übergeben: Pfad der Ablage, Prüfsumme, Anleitung. Merge des Branches
  nach `v2/develop` (Fixes aus Tasks 1-5) nur auf sein Wort.
