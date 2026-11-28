# App: Chats-Seite und Sicherung der SSOT — Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die App sichert und ersetzt die ganze SSOT mit einer einzigen Sicherung, und eine neue
Seite **Chats** zeigt alle Chats mit ihren Zusammenfassungen, lässt sie korrigieren und Chats
löschen, auch teilweise, wenn ein Ziel nicht erreichbar ist.

**Architecture:** Der Kern bekommt `spine backup` / `spine restore` (`spine/backup.py`) und ein
`spine delete` für mehrere Chats, das die SSOT erst räumt, wenn jedes löschende Ziel gelöscht hat.
Die App liest nur (Queries) und startet Befehle des Kerns, abgewartet (`run_spine`) oder als Job
(`start_command`). Neue Blueprint `chats`, neue Karte „Sicherung“ in den Einstellungen.

**Tech Stack:** Python ≥ 3.11, Kern nur Standardbibliothek (`sqlite3.Connection.backup`). App:
Flask, Jinja, htmx. Tests: pytest; App-Tests mit `uv run --extra app --with pytest pytest`
(ohne `--with pytest` werden die App-Tests still übersprungen).

**Spec:** `docs/superpowers/specs/2026-11-17-v2-app-chats-und-sicherung-design.md`

## Global Constraints

- Der Kern (`spine/`) nutzt nur die Standardbibliothek. Keine neuen Abhängigkeiten.
- Das Schema der SSOT (`events`, `deleted_documents` in `spine/log.py`) bleibt unverändert.
- Die App schreibt die SSOT nie selbst; sie startet Befehle des Kerns.
- Höchstens 200 Chats pro Löschauftrag (wie `approvals_routes.MAX_IDS`).
- Die ersetzte Datenbank heißt `<db>.vor-wiederherstellung` (eine frühere wird überschrieben).
- Der Download heißt `spine-<JJJJ-MM-TT>.db`.
- Kein Migrations-Code und keine Migrations-Hinweise im Repo (Pre-v1).
- Code, Kommentare und englische Doku englisch; Texte in der App deutsch.
- Kein `git add -A`; jede Datei einzeln. Echte Daten unter `knowledge/` nie committen.
- Tests: Kern `uv run --with pytest pytest tests/<datei> -q`; App `uv run --extra app --with
  pytest pytest tests/<datei> -q`; am Ende die ganze Suite mit `--extra app --with pytest`.

## Review Focus

1. **Eine JSONL-Datei statt einer Sicherung** (Export mit Backup verwechselt): `restore` lehnt sie
   ab mit „not a SQLite database“, nichts wird ersetzt. → Task 2.
2. **Restore über eine Datenbank mit nicht eingecheckter WAL**: Danach zeigt `spine.db` genau den
   Stand der Sicherung; keine alte `-wal`/`-shm` gerät an die neue Datei. → Task 2.
3. **`spine delete` mit einer unbekannten ID unter mehreren**: Nichts wird angefasst, rc 2, die ID
   wird genannt (alle IDs werden vor dem ersten Löschen geprüft). → Task 3.
4. **Filter der Chats-Seite mit Umlauten und anderer Groß-/Kleinschreibung** („ÄRZTIN“ findet
   „Ärztin“ in einer Zusammenfassung): Vergleich per `casefold`. → Task 6.
5. **Upload über 512 MB auf der Sicherungskarte**: Die Karte „Sicherung“ zeigt die deutsche
   Meldung, nicht die Quellen-Karte (der 413-Handler in `settings_routes.py:578` zeigt heute
   immer „sources“). → Task 5.

---

### Task 1: Kern, `spine backup`

**Files:**
- Create: `spine/backup.py`
- Modify: `spine/export.py` (Temp-Datei/Modus/Ersetzen herausziehen), `spine/cli.py`
- Test: `tests/test_backup.py`

**Interfaces:**
- Produces:
  - `spine/export.py: replace_atomically(out_path: str | Path, fill: Callable[[Path], None]) -> None`
    — der bisherige Temp-Datei-, Modus- und `os.replace`-Teil von `export_jsonl`, unverändert im
    Verhalten (Symlink-Ziel wird ersetzt, Modus einer früheren Datei bleibt, `_NO_MODES`).
    `export_jsonl` nutzt ihn.
  - `spine/backup.py: @dataclass(frozen=True) class SsotCounts: chats: int; events: int;
    approvals: int; newest_ts: str | None`
  - `spine/backup.py: ssot_counts(db: str | Path) -> SsotCounts` (schreibgeschützt geöffnet;
    eine fehlende Tabelle zählt 0)
  - `spine/backup.py: backup_database(db: str | Path, out: str | Path) -> SsotCounts` — kopiert per
    `sqlite3.Connection.backup` in die Temp-Datei von `replace_atomically`.
  - CLI: `spine backup <out>`; Ausgabe `backup: <out> chats=<n> events=<n> approvals=<n>
    bytes=<n>`, rc 0.

- [ ] **Step 1: Failing tests** in `tests/test_backup.py`:
  - `test_backup_copies_every_table`: SSOT mit 2 Chats (Fixtures wie `tests/test_delete.py`), einer
    Freigabe (`ApprovalStore`), einer Anreicherung (`put_enrichment`), einem Cursor; nach
    `backup_database` hat die Kopie in `events`, `approvals`, `enrichments`, `sink_cursors`,
    `deleted_documents`, `runs` dieselben Zeilen.
  - `test_backup_refuses_the_database_itself` (auch über einen Symlink): CLI rc 2, Meldung
    `backup failed: <out> is the database <db>`, Datei unverändert.
  - `test_backup_without_database`: rc 2, `backup failed: no database at <db>`, keine Datei
    angelegt.
  - `test_backup_records_a_finished_run`: nach `main(["backup", out, "--db", db])` hat die Quelle
    einen `runs`-Eintrag `command="backup"` mit `rc=0` und `finished_at`; die Kopie hat **keinen**
    unfertigen `backup`-Eintrag.
  - Die bestehenden Tests in `tests/test_export.py` (Modus, Symlink, Temp-Datei) laufen
    unverändert grün; sie sichern `replace_atomically` ab.
- [ ] **Step 2:** Tests laufen lassen → FAIL (`spine.backup` fehlt).
- [ ] **Step 3:** `replace_atomically` aus `export_jsonl` ziehen; `spine/backup.py` schreiben;
  `_cmd_backup` in `spine/cli.py` mit denselben Prüfungen wie `_cmd_export` (`os.path.isfile`,
  `os.path.samefile`). `backup` kommt **nicht** in `_RECORDED_COMMANDS`: `_cmd_backup` schreibt
  nach der Kopie selbst einen Eintrag (`RunLog.start` + `finish` mit `details={"backup": {"out":
  …, "chats": …, "events": …}}`), damit die Kopie keinen unfertigen Lauf enthält.
- [ ] **Step 4:** Tests → PASS; `tests/test_export.py` → PASS.
- [ ] **Step 5: Commit** `feat(backup): spine backup copies the whole SSOT file`

### Task 2: Kern, `spine restore` und Docs

**Files:**
- Modify: `spine/backup.py`, `spine/cli.py`, `README.md`, `docs/architecture.md`
- Test: `tests/test_backup.py`

**Interfaces:**
- Consumes: `ssot_counts`, `SsotCounts`, `replace_atomically` (Task 1); `refuse_v1_database`
  (`spine/delete.py`).
- Produces:
  - `@dataclass(frozen=True) class RestorePreview: backup: SsotCounts; current: SsotCounts | None;
    current_error: str | None; redelete: tuple[str, ...]; only_current: tuple[str, ...];
    unknown_sinks: tuple[str, ...]`
    — `current` None und `current_error` gesetzt, wenn die aktuelle DB fehlt („missing“) oder
    nicht lesbar ist (Text des Fehlers); `redelete` = IDs der aktuellen Löschliste, die in der
    Sicherung nicht gelistet sind; `only_current` = Chats mit Events nur in der aktuellen DB;
    `unknown_sinks` = Sink-Namen aus `approvals.sink` und `provider/namespace` aus `sink_cursors`
    der Sicherung, die keinem `[[sink]]` der Config entsprechen (ohne Config: leer).
  - `class RestoreRefused(Exception)` mit dem Grund als Text.
  - `check_backup(src: str | Path, db: str | Path) -> None` — wirft `RestoreRefused`: nicht
    vorhanden; dieselbe Datei wie `db` (`samefile`); keine SQLite-Datenbank; `PRAGMA
    integrity_check` ≠ `ok`; keine Tabelle `events`; V1-Trigger.
  - `restore_preview(src, db, cfg: Config | None) -> RestorePreview`
  - `restore_database(src, db, cfg: Config | None, *, now: str) -> RestorePreview` — Ablauf wie in der Spec (Teil 1):
    Kopie per Backup-Funktion in `<db>.restore-tmp`, Löschliste nachziehen (für jede ID in
    `redelete`: `mark_deleted` mit `branch_ids` und `deleted_at` der aktuellen Liste,
    `purge_document`, `EnrichStore.forget`, `ApprovalStore.forget`), alte DB per `PRAGMA
    wal_checkpoint(TRUNCATE)` (wenn lesbar) und Schließen aller Verbindungen nach
    `<db>.vor-wiederherstellung` (dazu deren `-wal`/`-shm` entfernen oder mitbewegen, nie neben
    der neuen `spine.db` lassen), Kopie per `os.replace` nach `db`, Laufeintrag `command="restore"`
    in der neuen DB. Gibt die Vorschau zurück, nach der gehandelt wurde.
  - CLI: `spine restore <file> [--yes]`; ohne `--yes` Vorschau, rc 2. Nicht in
    `_RECORDED_COMMANDS`.
- Vorschau-Text (englisch, Zeilen in dieser Reihenfolge; die App zeigt ihn wörtlich):
  `backup: chats=… events=… approvals=… newest=…` / `current: …` oder `current: none (<grund>) —
  chats deleted since the backup are not known and come back; delete them again by hand` /
  `deleted again: <n> (<ids>)` / `only in the current database: <n> chats (<ids>) — gone from the
  SSOT afterwards; they come back only if their source files are still there` / `unknown sinks:
  <names> — is this a backup of another instance?` / `re-run with --yes to restore`. Leere Listen
  lassen ihre Zeile weg.

- [ ] **Step 1: Failing tests:**
  - `test_restore_preview_changes_nothing`: rc 2, `spine.db` byte-gleich.
  - `test_restore_replaces_and_keeps_the_old_database`: nach `--yes` hat `spine.db` die Events der
    Sicherung, `<db>.vor-wiederherstellung` die der alten, ein zweiter Restore überschreibt sie.
  - `test_restore_deletes_again_what_was_deleted_since`: Sicherung mit Chat A; danach
    `delete_document(A)` in der aktuellen DB; Restore → A hat in der neuen DB keine Events, steht
    mit denselben `branch_ids`/`deleted_at` auf der Löschliste, keine Anreicherung, keine Freigabe.
  - `test_restore_without_current_database_warns`: aktuelle DB fehlt → `--yes` klappt, Vorschau
    enthält `current: none (missing)`.
  - `test_restore_over_an_unreadable_database`: aktuelle DB ist Müll-Bytes → Restore klappt, der
    Müll liegt als `.vor-wiederherstellung`.
  - `test_restore_refuses_a_jsonl_dump` (Review Focus 1): Datei aus `spine export` → rc 2,
    `restore failed: … not a SQLite database`, nichts ersetzt.
  - `test_restore_refuses_v1_and_missing_events_table` und `…_the_database_itself`.
  - `test_restore_with_uncheckpointed_wal` (Review Focus 2): aktuelle DB mit offener Verbindung,
    die nach dem letzten Checkpoint schrieb (`PRAGMA wal_autocheckpoint=0`); nach Restore liefert
    eine frische `EventLog(db)` genau die Events der Sicherung, und neben `db` liegt keine `-wal`
    der alten Datei mit Inhalt.
  - `test_restore_names_unknown_sinks_and_only_current_chats`.
  - `test_restore_records_its_run_in_the_new_database`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementieren wie in den Interfaces.
- [ ] **Step 4:** → PASS.
- [ ] **Step 5: Docs:** README Zeilen 104–105: `export`/`import` als Reparatur und Umzug
  („not a backup: no approvals, enrichments, sink cursors“), darüber `spine backup` / `spine
  restore` als die Sicherung. `docs/architecture.md`: Absatz zu `backup`/`restore` beim Abschnitt
  über `export` (ca. Zeile 594), mit dem Nachziehen der Löschliste.
- [ ] **Step 6: Commit** `feat(backup): spine restore replaces the SSOT and deletes again what was
  deleted since`

### Task 3: Kern, `spine delete` für mehrere Chats, teilweises Löschen, `--ssot-only`

**Files:**
- Modify: `spine/delete.py`, `spine/cli.py` (`_cmd_delete`, `_preview_delete`, Parser),
  `spine/runlog.py`, `docs/architecture.md` (Absatz zu `spine delete`), README falls dort erwähnt
- Test: `tests/test_delete.py`, `tests/test_cli.py` (dort die bestehenden `spine delete`-Tests ab
  ca. Zeile 1270), `tests/test_runlog.py` bzw. die bestehende Datei der RunLog-Tests

**Interfaces:**
- Produces:
  - `delete_document(document_id, *, log, sinks, deleted_at, enrichments=None, approvals=None,
    every_sink: bool = True) -> DeleteReport` — Events, Anreicherung und Freigaben werden nur
    entfernt, wenn `every_sink` und kein Ziel `failed` meldet; sonst bleibt der Chat mit Events
    auf der Löschliste.
  - `DeleteReport` bekommt `purged: bool` (`n_events_purged` ist 0, wenn nicht).
  - `RunLog.last(n: int = 1, command: str | None = None) -> list[RunRecord]` — mit `command` nur
    Läufe dieses Befehls, neueste zuerst.
  - CLI: `spine delete <id…> [--yes] [--sink NAME]… [--ssot-only]`. `--sink` wiederholbar
    (`action="append"`); `wiring.select_sinks` bekommt dafür eine Liste — bei anderen Befehlen
    bleibt es ein Name (kleiner Wrapper, keine Änderung ihres Verhaltens). `--ssot-only` nur ohne
    `[[sink]]` erlaubt (sonst rc 2: `delete: --ssot-only is only for an instance without
    [[sink]]`), und ohne `[[sink]]` ist es Pflicht (bisherige Meldung plus Hinweis auf den
    Schalter).
  - Laufdetails: `{"delete": {"chats": [{"document_id": …, "purged": bool, "sinks": {name:
    status}, "pending": [names]}]}}` — `pending` = gescheiterte plus nicht angefasste löschende
    Ziele (`wiring.untouched_deleting_sinks`). Die App liest genau diese Form.
  - Vorschau ohne `--yes`, je Chat wie bisher (`document`, `title`, `already deleted…`, `events`,
    `branches`), einmal am Ende `sinks: …`. Ein Ziel, das nicht gebaut werden kann, macht die
    Vorschau nicht kaputt: `sinks:` nennt es als `<name> (cannot be reached: <grund>)`. Mit
    `--yes` ohne `--sink` bleibt ein nicht baubares Ziel ein Fehler vor jedem Löschen (wie heute).
- Ablauf mit `--yes`: alle IDs prüfen (`branch_ids_to_delete`, unbekannte → rc 2, nichts
  angefasst), Ziele einmal pullen, dann je Chat `delete_document(..., every_sink=not
  untouched)`. rc 2, wenn ein Chat nicht vollständig gelöscht wurde, mit der Zeile `re-run to
  finish: <ids>`.

- [ ] **Step 1: Failing tests** (`tests/test_delete.py`):
  - `test_a_failing_sink_keeps_the_events_on_the_delete_list`: FakeSink, der beim Löschen wirft →
    `purged` False, Events da, `is_deleted` True, Anreicherung und Freigabe noch da.
  - `test_a_rerun_after_the_failure_purges`: zweiter Lauf mit funktionierendem Sink → `purged`.
  - `test_not_every_sink_keeps_the_events`: `every_sink=False` → nichts entfernt.
  - `test_sync_and_enrich_skip_a_listed_chat_with_events`: nach teilweisem Löschen liefert
    `SinkRunner.sync` den Chat nicht, `EnrichRunner` wählt ihn nicht, `approval_view.list_chats`
    listet ihn nicht.
  - CLI: `test_delete_several_chats_in_one_run` (Laufdetails in der Form oben),
    `test_delete_unknown_id_among_several_touches_nothing` (Review Focus 3),
    `test_delete_with_two_sinks_flags`, `test_preview_names_an_unreachable_sink` (Hindsight-Sink mit
    `api_key_file = "no-such-key"` wie `KEYED` in `tests/test_app_approvals.py`),
    `test_ssot_only_without_sinks` und `test_ssot_only_refused_with_sinks`.
  - `RunLog`: `test_last_filters_by_command`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Implementieren. Bestehende Tests, die das alte Verhalten festhalten (Events trotz
  Fehler entfernt), anpassen — das alte Verhalten ist jetzt falsch.
- [ ] **Step 4:** `tests/test_delete.py`, CLI-Tests → PASS.
- [ ] **Step 5: Commit** `feat(delete): several chats per run; the SSOT is purged only once every
  sink deleted`

### Task 4: App, Karte „Sicherung“ — Herunterladen

**Files:**
- Modify: `spine_app/web/settings_routes.py`, `spine_app/web/templates/settings.html`,
  `spine_app/queries/settings.py` (falls die Karte Daten braucht)
- Test: `tests/test_app_backup.py` (neu)

**Interfaces:**
- Produces: Route `POST /settings/backup` → `run_spine(config_path, ("backup", <tmp>),
  timeout=600)`; bei rc 0 `flask.send_file(tmp, as_attachment=True,
  download_name=f"spine-{date.today():%Y-%m-%d}.db")`, Temp-Datei unter `instance.home /
  "backup-tmp"` wird per `response.call_on_close` entfernt; bei rc ≠ 0 die Karte mit der Ausgabe
  (422). Gesperrt, solange ein Job läuft (Meldung `JOB_ERRORS["busy"]`).
- Karte `id="backup"`, Titel „Sicherung“, Text: „Sichert die ganze SSOT: Chats, Freigaben,
  Anreicherungen und den Stand der Ziele. Nicht dabei: spine.toml, Schlüssel und die Wikis.“

- [ ] **Step 1: Failing tests** mit echtem Kern (`command=(sys.executable, "-m", "spine")`, wie
  die Tests, die echte Läufe brauchen): `test_download_is_a_copy_of_the_ssot` (Antwort ist eine
  SQLite-Datei mit den Events der Instanz, Dateiname `spine-<heute>.db`, Temp-Ordner danach leer),
  `test_download_locked_while_a_job_runs`, `test_card_says_what_is_saved`.
- [ ] **Step 2:** → FAIL. **Step 3:** implementieren. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `feat(app): download a backup of the SSOT from the settings`

### Task 5: App, Karte „Sicherung“ — Wiederherstellen

**Files:**
- Modify: `spine_app/web/settings_routes.py`, `spine_app/web/templates/settings.html`,
  `spine_app/actions.py`
- Create: `spine_app/web/templates/restore.html` (Bestätigungsseite)
- Test: `tests/test_app_backup.py`

**Interfaces:**
- Consumes: `spine restore` (Task 2).
- Produces:
  - `POST /settings/restore` (Upload-Feld `file`): speichert nach `instance.home / "restore" /
    "upload.db"` (eine frühere wird ersetzt), `run_spine(("restore", <datei>), timeout=120)`;
    rc 2 mit Zeile `re-run with --yes to restore` → `restore.html` mit der Vorschau wörtlich und
    dem Knopf **Endgültig wiederherstellen**; jede andere Ausgabe (Ablehnung) → Karte mit der
    Meldung, Datei entfernt.
  - `POST /settings/restore/confirm` → `runner.start("Wiederherstellen", restore_plan(path))`.
  - `spine_app/actions.py: restore_plan(path: Path) -> Plan` — erster Schritt `("restore",
    str(path), "--yes")`; danach (Schritte vorhanden) entfernt er `path` und endet (`None`).
  - 413-Handler: unterscheidet nach `flask.request.path`; für `/settings/restore` rendert er die
    Karte `backup` mit „Die Datei ist zu groß: Die App nimmt höchstens 512 MB an.“
- Hinweis auf der Bestätigungsseite (deutsch): „Die aktuelle Datenbank wird ersetzt und bleibt als
  spine.db.vor-wiederherstellung liegen (nur die letzte).“

- [ ] **Step 1: Failing tests:** `test_restore_shows_the_preview_then_restores` (echter Kern:
  Sicherung herunterladen, einen Chat ingesten, hochladen → Vorschau nennt den Chat unter „only in
  the current database“; bestätigen → nach Jobende hat die SSOT die Chats der Sicherung,
  `upload.db` ist weg), `test_restore_refusal_is_shown_on_the_card` (JSONL-Datei hochladen),
  `test_too_large_upload_shows_on_the_backup_card` (Review Focus 5; `MAX_CONTENT_LENGTH` im Test
  klein setzen), `test_restore_locked_while_a_job_runs`.
- [ ] **Step 2:** → FAIL. **Step 3:** implementieren. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `feat(app): restore the SSOT from an uploaded backup`

### Task 6: App, Seite „Chats“ — Liste, Filter, Ansehen, Korrigieren

**Files:**
- Create: `spine_app/queries/chats.py`, `spine_app/web/chats_routes.py`,
  `spine_app/web/templates/chats.html`, `spine_app/web/templates/chat.html`,
  `spine_app/web/templates/_summary_edit.html` (aus `approval.html` herausgezogen und dort
  eingebunden)
- Modify: `spine_app/web/__init__.py` (Blueprint registrieren), `spine_app/web/templates/base.html`
  (Navigation), `spine_app/web/static/app.css` falls nötig
- Test: `tests/test_app_chats.py` (neu; Fixtures wie `tests/test_app_approvals.py`)

**Interfaces:**
- Produces (`spine_app/queries/chats.py`):
  - `@dataclass(frozen=True) class ChatRow: document_id: str; source: str; title: str;
    enrich_title: str | None; last_ts: str; has_summary: bool; pending: tuple[str, ...] | None`
    — `pending` None für einen normalen Chat, sonst die Ziele, die ihn noch haben (unvollständig
    gelöscht).
  - `@dataclass(frozen=True) class ChatsView: config_error: str | None = None; db_missing: bool =
    False; db_error: str | None = None; rows: tuple[ChatRow, ...] = (); listed: int = 0`
  - `read_chats(config_path: Path, *, match: str | None = None) -> ChatsView` — Chats aus
    `EventLog(readonly=True).document_overview()`, Anreicherungstitel aus `EnrichStore`,
    Zusammenfassung aus `chatfile.home_chat_file` der eigenen Wiki (ohne eigene Wiki:
    `has_summary` False). `match` (casefold) trifft Titel, Anreicherungstitel, ID oder
    `chat_file_body`. Unvollständig gelöscht = `log.is_deleted(id)` und Events vorhanden;
    `pending` aus dem neuesten `delete`-Lauf (`RunLog.last(n=…, command="delete")`), der die ID in
    `details["delete"]["chats"]` führt (ohne solchen Lauf: leeres Tupel). Höchstens `MAX_ROWS`
    (200, wie die Freigaben) Zeilen, `listed` = alle Treffer.
  - `@dataclass(frozen=True) class ChatPage: config_error: str | None = None; missing: str | None
    = None; row: ChatRow | None = None; editable: Editable | None = None; transcript: tuple[tuple[str,
    str], ...] = ()` — `transcript` = `(role, content)` der Events des Hauptzweigs in Reihenfolge.
  - `read_chat_page(config_path: Path, document_id: str) -> ChatPage` — `editable` wird ohne
    Sink-Namen gebaut (`approval_view.editable` verlangt einen manuellen Sink): `Editable(body=
    chat_file_body(text), fingerprint=read_front_matter(text)["content_fingerprint"])` aus
    `home_chat_file`; None ohne eigene Wiki oder ohne aktuelle Chat-Datei.
- Routen (`chats_routes.blueprint(instance, *, runner)`): `GET /chats` (`?match=`), `GET
  /chats/chat?id=`, `POST /chats/edit` (wie `approvals_routes.edit`, aber geprüft wird nur, dass
  der Chat existiert und nicht gelöscht ist; dann `run_spine(("wiki", "edit", id,
  "--fingerprint", fp, "--file", "-"), stdin=body)`).
- Navigation: **Chats** zwischen **Freigaben** und **Einstellungen**, `nav == "chats"`.

- [ ] **Step 1: Failing tests:** `test_lists_every_chat_without_manual_sink` (nur AUTO-Sink),
  `test_shows_enrichment_title_and_summary_flag`, `test_filter_finds_text_in_summary` und
  `test_filter_ignores_case_and_umlauts` (Review Focus 4), `test_at_most_200_rows`,
  `test_chat_page_shows_transcript_folded`, `test_edit_saves_via_wiki_edit` (Fake-Spine mit
  `echo_stdin`), `test_navigation_has_chats`, `test_incomplete_deletion_is_marked_with_pending_sinks`
  (Laufeintrag per `RunLog` geschrieben, Chat per `mark_deleted` gelistet, Events da).
- [ ] **Step 2:** → FAIL. **Step 3:** implementieren; `approval.html` nutzt danach
  `_summary_edit.html`, `tests/test_app_approvals.py` bleibt grün. **Step 4:** → PASS.
- [ ] **Step 5: Commit** `feat(app): a Chats page listing every chat with its summary`

### Task 7: App, Löschen auf der Seite „Chats“ und Docs

**Files:**
- Modify: `spine_app/web/chats_routes.py`, `spine_app/queries/chats.py`,
  `spine_app/web/templates/chats.html`, `spine_app/web/templates/chat.html`, `docs/app.md`
- Create: `spine_app/web/templates/chats_delete.html`
- Test: `tests/test_app_chats.py`

**Interfaces:**
- Consumes: `spine delete` (Task 3), `ChatsView`/`read_chats` (Task 6).
- Produces:
  - `spine_app/queries/chats.py: @dataclass(frozen=True) class DeleteTarget: name: str;
    can_delete: bool; error: str | None` und `delete_targets(config_path: Path) ->
    tuple[DeleteTarget, ...]` — je `[[sink]]` per `wiring.sink_for` gebaut, ohne Netz;
    `error` = Grund, wenn es nicht gebaut werden kann.
  - `deletable(config_path: Path) -> frozenset[str]` — IDs mit Events in der SSOT (auch die
    unvollständig gelöschten).
  - `POST /chats/delete` (Formular `id`…): leer → `none`, > 200 → `toomany`, nicht ⊆ `deletable` →
    `stale` (Fehlercodes und Texte wie `approvals_routes.ERRORS`); sonst `run_spine(("delete",
    *ids), timeout=60)` und `chats_delete.html` mit der Vorschau wörtlich, den Zielen aus
    `delete_targets` und den Grenzen aus der Spec (Teil 4, vier Punkte, deutsch).
  - Knöpfe auf `chats_delete.html`: **Endgültig löschen** (alle Ziele erreichbar) bzw. **Aus den
    erreichbaren Zielen löschen** (mindestens eins nicht erreichbar) → `POST /chats/delete/confirm`
    mit den IDs; die Route prüft wie oben und startet `start_command(runner, "Löschen", ("delete",
    *ids, "--yes", *sink_args))` — `sink_args` = `--sink <name>` je erreichbarem Ziel, wenn eins
    fehlt; `("--ssot-only",)` ohne `[[sink]]`; sonst leer. Danach zurück auf `/chats` mit dem
    Lauf-Panel (`run_context`).
  - Auf `chat.html` ein Knopf **Löschen …** (ein Chat), in `chats.html` **Ausgewählte löschen …**;
    beide gesperrt, solange ein Job läuft.
- `docs/app.md`: Abschnitt „Chats“ (Liste, Filter, Korrigieren, Löschen, unvollständig gelöscht,
  Grenzen) und „Sicherung“; im Abschnitt „Everything else: the CLI“ `spine delete` streichen,
  `export`/`import` als Reparatur und Umzug lassen.

- [ ] **Step 1: Failing tests:** `test_delete_shows_preview_and_limits` (Fake-Spine: rc 2 mit
  Vorschau-Zeilen), `test_confirm_starts_delete_yes_with_every_id`,
  `test_unreachable_sink_offers_partial_delete_with_sink_flags` (KEYED-Sink),
  `test_instance_without_sinks_uses_ssot_only`, `test_none_toomany_stale_start_nothing`,
  `test_delete_locked_while_a_job_runs`, und mit echtem Kern
  `test_deleted_chat_leaves_the_list` (HOME-Wiki-Fixture: Chat ist danach weder in der Liste noch
  als Datei in der Wiki).
- [ ] **Step 2:** → FAIL. **Step 3:** implementieren. **Step 4:** → PASS.
- [ ] **Step 5:** Ganze Suite: `uv run --extra app --with pytest pytest -q` → alles grün.
- [ ] **Step 6: Commit** `feat(app): delete chats from the Chats page, also from the reachable
  sinks only`
