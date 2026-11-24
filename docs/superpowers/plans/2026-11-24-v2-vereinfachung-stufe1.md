# Vereinfachung Stufe 1 – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Die fünf Punkte K1, K2, K3, K5 und K6 aus dem Komplexitäts-Review umsetzen: weniger
Code bei gleichem Verhalten für den normalen Gebrauch.

**Architektur:** Die Punkte sind reine Rückbauten und Umbauten ohne neue Funktion. Behalten wird,
was eine von `spine backup` gemachte Sicherung zum Wiederherstellen braucht. Wegfallen soll:
- die Härtung gegen präparierte Zips (K1);
- die Abbruch-, Wettlauf- und Rollback-Maschinerie beim Wiederherstellen samt den Teil-Häkchen
  der Wiederherstellungsseite (K2);
- das Beenden der App per Signal an die PID mitsamt dem Windows-Job-Object (K3);
- der doppelte Parser der Lauf-Details mit seinen Typprüfungen (K5);
- die Fehler-Tupel in der Verdrahtung (K6).

**Tech Stack:** Python 3.11+, SQLite, git, Flask + waitress (Extra `app`), pytest.

**Spec:** [`docs/superpowers/reviews/2026-11-24-v2-komplexitaet.md`](../reviews/2026-11-24-v2-komplexitaet.md),
Abschnitte K1, K2, K3, K5 und K6 sowie „Entscheidungen“. K4 und K12 entfallen.

## Global Constraints

- **Worktree:** `.claude/worktrees/project-complexity-review-d4792b`, Branch
  `claude/v2-komplexitaets-review`. Dort editieren und dort prüfen, nie im Haupt-Checkout. Kein Push.
- **Volle Suite:** `uv run --extra app --with pytest pytest -q`. Ohne `--with pytest` werden die
  App-Tests still übersprungen.
- **Vor v1:** keine Shims, keine Migrationshinweise, keine Kommentare der Art „früher …“.
  Gestrichenes Verhalten verschwindet samt seinen Tests und seiner Doku.
- **Unverändert bleiben:** das SSOT-Schema (`events`, Trigger, Hash-Kette) und die Symlink-Sperre
  der Wiki (`wiki/repo.py`, `refuse_linked`, `write_bytes_file`).
- **Meldungen:** Ein Code, der nirgends mehr ausgelöst wird, verschwindet aus `spine/messages.py`
  und aus `spine_app/i18n/en.toml` und `de.toml` (`tests/test_app_i18n.py`). Neue Meldungen der
  App stehen in beiden Katalogen.
- **Stil:** Code, Docstrings und Doku auf Englisch. Doku-Zeilen höchstens 100 Zeichen. Docstrings
  erzählen nur noch, was der Code jetzt tut.
- **Commits:** Jede Task endet grün mit einem Commit, dessen letzte Zeile
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` ist.
- **Arbeitsweise:** Subagenten auf Opus, nach jeder Task ein Prüfer (Opus).
- **Tests bei Rückbauten:** Tests eines gestrichenen Verhaltens werden gelöscht, nicht umgebogen.
  Jede Task nennt die neuen Tests, die das neue Verhalten festnageln.

## Review Focus

1. **Eine von `spine backup` gemachte Sicherung wird weiter vollständig wiederhergestellt:** jede
   Kombination der Teile, mit Löschliste und `.before-restore`. Die bestehenden Rundlauf-Tests in
   `test_backup_run.py` und `test_app_backup.py` bleiben grün (Task 1 und 2).
2. **Eine laufende Wiederherstellung lässt sich nicht abbrechen:** weder mit „Abbrechen“ in der App
   noch mit „Beenden“, `spine-app --quit`, SIGTERM oder Ctrl-C. Ein Abbruch mitten im Tausch ließe
   die SSOT fehlen (Task 2 und 3).
3. **Ein Name mit `..`, absolut oder mit Laufwerk im Zip wird weiter abgelehnt:** Gegen solche
   Namen bleibt die Prüfung (Task 1).
4. **`spine-app --quit` beendet eine laufende App über HTTP:** auch während eines Jobs, der dann
   abgebrochen wird, außer einer Wiederherstellung. Ein `app.json`, dessen Port keine App dieser
   Instanz beantwortet, bekommt keine Anfrage (Task 4).
5. **Lauf-Details älterer Läufe ohne einen Schlüssel** zeigen weiter „fehlt“ statt eines 500. Nur
   ein Wert vom falschen Typ, den der Kern nie schreibt, darf scheitern (Task 5).

---

### Task 1: K1 – die Wiederherstellung vertraut dem Zip

**Files:**
- Modify: `spine/backup_zip.py`, `spine/backup_config.py`, `spine/backup_wiki.py`,
  `spine/messages.py`, `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`, `docs/architecture.md`
  (Absatz „The backup is `spine backup`…“), `docs/app.md` (Abschnitt Backup und Restore)
- Test: `tests/test_backup_zip.py`, `tests/test_backup_config.py`, `tests/test_backup_wiki.py`,
  `tests/test_backup_run.py`, `tests/test_cli*.py` (End-to-End-Tests der gestrichenen Codes)

**Interfaces:**
- Produces: `open_backup(src) -> BackupZip` und `plain_relative(rel) -> bool` bleiben mit
  gleicher Signatur. `first_unsafe_name` bleibt nur, wenn die Backup-Seite es noch braucht
  (`backup_config`/`backup_wiki` beim Sichern), sonst wird es entfernt.

Was bleibt in `open_backup`:
- Kein Zip oder kein Stempel ergibt `restore.not_a_backup`, ein anderes `format`
  `restore.unknown_format`.
- Der Stempel ist ein JSON-Objekt mit `format` (int), `created` (str) und `parts` (Liste von
  Teilen aus `PARTS`). Sonst `restore.bad_stamp`.
- Jeder Eintrag ist `backup.json`, `spine.db`, `home/<rel>` oder `config/<rel>` mit
  `plain_relative(rel)`. Sonst `restore.unsafe_entry`.
- Ein Teil des Stempels ohne Einträge (oder umgekehrt) ist `restore.bad_stamp`. `config/` ohne
  `config/spine.toml` ebenso.

Was wegfällt in `open_backup`:
- `MAX_UNPACKED` samt `restore.too_large`, `_MAX_STAMP` und die Prüfung der Zähler `files`.
  `Stamp.files` bleibt, solange `record_restore` und die Vorschau es lesen; der Stempel schreibt es
  weiter, gelesen wird es ohne Prüfung.
- Die Prüfung auf Symlink, verschlüsselte Einträge und Kompression (`_COMPRESSIONS`, `_S_IFLNK`).
  Ein solcher Eintrag scheitert beim Lesen als `restore.unreadable`.
- Doppelte Namen nur in Groß-/Kleinschreibung (`casefold`) und `_is_iso_time`.

Weitere Vereinfachungen:
- `is_git_name` wird zu einem einfachen `part == ".git"` innerhalb von `plain_relative`.
- `backup_config.config_restore_preview` prüft nur noch `config_from_text` (`restore.config_invalid`).
  Die übrigen Einträge schreibt es unter den Ordner der Config, über `_write`, das `refuse_linked`
  behält. Es wegfallen: `allowed_config_names` (falls nur hier benutzt), `is_git_name`,
  `is_forbidden` mit `forbidden_paths` der Zip- und der aktuellen Config, `_linked` und
  `restore.config_entry`, falls der Code danach ungenutzt ist.
- `backup_wiki._plan` behält `refuse_linked` (`restore.wiki_entry`, Invariante) und die Prüfung
  „von git gesehen, aber keine Datei“. Es wegfallen: `is_forbidden`/`forbidden_paths` beim
  Wiederherstellen und `_in_the_way`.
- `forbidden_paths` und `is_forbidden` bleiben für das Sichern, falls `config_files` sie benutzt.

- [ ] **Step 1:** Tests der gestrichenen Ablehnungen löschen, unter anderem:
  - in `test_backup_zip.py`: Zip-Bombe, verschlüsselt, Kompression, Symlink-Eintrag, `GIT~1`,
    `.git.`, Groß-/Kleinschreibung, Zähler im Stempel, `created` ohne ISO-Zeit;
  - in `test_backup_config.py`: Eintrag, den die `spine.toml` nicht nennt, Eintrag auf einem
    Schlüssel, in einer Wiki, in `.git`;
  - in `test_backup_wiki.py`: verbotener Pfad, `_in_the_way`;
  - die End-to-End-Tests dieser Codes.

  Behalten und, falls nötig, neu schreiben:
  - `test_open_backup_refuses_a_name_outside_its_part` mit `home/../x`, `/abs`, `config/c:x`,
    `home/.git/config` → `restore.unsafe_entry`;
  - `test_restore_config_writes_an_unnamed_file_below_the_folder`: ein Eintrag `config/notes.txt`,
    den die `spine.toml` nicht nennt, landet unter dem Ordner der Config;
  - `test_restore_wiki_refuses_a_linked_file`: bleibt.
- [ ] **Step 2:** Die neuen Tests laufen lassen:
  `uv run --extra app --with pytest pytest -q tests/test_backup_zip.py tests/test_backup_config.py`.
  Erwartet: FAIL nur für `test_restore_config_writes_an_unnamed_file_below_the_folder`.
- [ ] **Step 3:** Die oben genannten Prüfungen in `backup_zip.py`, `backup_config.py` und
  `backup_wiki.py` streichen. Ungenutzte Codes aus `messages.py` und beiden Katalogen nehmen.
  Docstrings kürzen, die Modul-Docstrings ohne „from anyone's hand“. Die Doku anpassen.
- [ ] **Step 4:** Volle Suite. Erwartet: PASS.
- [ ] **Step 5:** Commit `refactor(backup): a restore trusts the backup zip`.

### Task 2: K2 Kern – Wiederherstellen ohne Abbruch, Wettlauf und Rollback

**Files:**
- Modify: `spine/backup.py`, `spine/backup_run.py`, `spine/backup_wiki.py`, `spine/cli.py`
  (`_cmd_restore`, `_sigterm_interrupts`, `_stopped`, `_record_partial`), `spine/messages.py`,
  beide Kataloge, `spine_app/instance.py` (`remove_ssot_copies`), `docs/app.md`
  (Abschnitt „Cancel of a running restore“), `docs/architecture.md`
- Test: `tests/test_backup.py`, `tests/test_backup_run.py`, `tests/test_cli*.py`,
  `tests/test_app_instance.py`

**Interfaces:**
- Produces: `restore_database(src, db, cfg, *, shown_as=None) -> RestorePreview` (gleiche
  Signatur), `backup_database(db, out) -> SsotCounts` (ohne `in_steps`),
  `restore_all(src, plan, *, done: list[str]) -> RestorePlan` (ohne `on_wiki_start`),
  `restore_home_wiki(z, cfg, deleted_ids, created) -> WikiPreview` (ohne `on_start`).

`restore_database` danach, in dieser Reihenfolge:
1. `check_backup`, `_current`, `_preview`.
2. `<db>.restore-tmp` samt Nebendateien entfernen (`_discard`), dann `backup_database(src, tmp)` in
   einem Schritt.
3. Den Modus von `db` übernehmen und `_catch_up_deletions(tmp, current)`.
4. Mit vorhandener `db`: `_checkpoint(db)`, die Nebendateien von `old` entfernen, `db` samt
   Nebendateien nach `old` verschieben. Ohne `db`: deren verwaiste Nebendateien entfernen.
5. `os.replace(tmp, db)`.

Fehlerbehandlung:
- Scheitert etwas vor Schritt 4, wird `tmp` entfernt und der Fehler geht weiter.
- Scheitert `os.replace(tmp, db)`, nachdem `db` verschoben ist, wird `old` (samt Nebendateien)
  einmal zurückgeschoben und der Fehler geht weiter. Kein Fall „auch das Zurückschieben
  scheitert“ und keine Prüfung der Inode.

Was wegfällt:
- `RESTORE_STEP_PAGES`, `_between_steps`, `_is_file`, `_roll_back`;
- `remove_restore_leftovers` mit der `realpath`- und Temp-Datei-Suche;
- `restore.copy_removed`.

`_cmd_restore` danach:
- Mit `--yes` werden SIGINT und SIGTERM für die Dauer von `restore_all` ignoriert
  (`signal.SIG_IGN`, danach der vorige Handler). Das gilt nur im Hauptthread, wie bisher.
- Es gibt kein `KeyboardInterrupt`-Zweig, kein rc 130, kein `too_late`/`wiki_started` und kein
  „restore cancelled“.
- Behalten werden: `done`, die Zeile `restore stopped after <done>: <why>` und `_record_partial`
  mit rc 2 (laut scheitern; der Nutzer muss wissen, was schon zurück ist).

`remove_ssot_copies` danach:
- entfernt weiter `backup_dir` und `restore_dir`;
- entfernt neben der SSOT der Config nur noch `<db>.restore-tmp` (mit `-wal`, `-shm`, `-journal`)
  und `.<db-name>.restore-zip.*.tmp` (Kopien mit gelöschten Chats).

- [ ] **Step 1:** Tests löschen, unter anderem:
  - in `test_backup.py`: in Schritten kopieren, abbrechen zwischen den Schritten, Rollback, wenn
    das Zurückschieben scheitert, `copy_removed`, Überbleibsel samt Temp-Dateien, Inode-Fälle;
  - in `test_backup_run.py` und den CLI-Tests: Abbrechen, rc 130, `on_wiki_start`.

  Neu:
  - `test_restore_yes_ignores_sigterm_and_sigint` (CLI im Hauptthread):
    - einen Hook in `restore_all` per monkeypatch so umbauen, dass er `signal.getsignal` für
      SIGTERM und SIGINT aufzeichnet;
    - `assert` beide sind `signal.SIG_IGN`;
    - nach dem Befehl sind die vorigen Handler zurück.
  - `test_restore_database_moves_the_database_back_when_the_swap_fails`:
    - `os.replace` per monkeypatch beim Aufruf `(tmp, db)` mit `OSError` scheitern lassen;
    - danach ist `db` die alte Datei (gleicher Inhalt), `tmp` ist weg, und der `OSError` geht
      weiter.
  - `test_restore_database_overwrites_a_leftover_copy`: ein vorhandenes `<db>.restore-tmp` mit
    Müll stört nicht.
- [ ] **Step 2:** Die neuen Tests laufen lassen. Erwartet: FAIL für den Signal-Test.
- [ ] **Step 3:** Die Änderungen oben umsetzen und `on_start`/`on_wiki_start` aus `backup_wiki`
  und `backup_run` entfernen. Ungenutzte Codes streichen. Die Doku sagt: Eine Wiederherstellung
  lässt sich nicht abbrechen, sie dauert Sekunden.
- [ ] **Step 4:** Volle Suite. Erwartet: PASS.
- [ ] **Step 5:** Commit `refactor(restore): no cancel, race or rollback machinery`.

### Task 3: K2 App – Wiederherstellung ohne Teile-Wahl, nicht abbrechbar

**Files:**
- Modify: `spine_app/actions.py` (`Job`, `Runner.start`, `Runner.cancel`, `Runner.hold`,
  `restore_plan`), `spine_app/web/settings/data.py`, `spine_app/web/run_panel.py`,
  `spine_app/web/templates/_run.html`, `spine_app/web/templates/restore.html`,
  `spine_app/web/static/app.js`, beide Kataloge, `docs/app.md`
- Test: `tests/test_app_backup.py`, `tests/test_app_actions.py`, `tests/test_app_web.py`

**Interfaces:**
- Consumes: Task 2. `spine restore … --yes` ignoriert SIGTERM.
- Produces:
  - `Runner.start(title: str, plan: Plan, *, cancellable: bool = True) -> Job`;
  - `Job.cancellable: bool`;
  - `Runner.cancel()` tut nichts für einen Job mit `cancellable=False`;
  - `Runner.hold(what)` ohne `beside_job`;
  - `restore_plan(path: Path) -> Plan`: ein Schritt `("restore", str(path), "--yes")`, danach wird
    `path` entfernt;
  - die Route `repreview` und `upload_fingerprint` gibt es nicht mehr.

Ablauf danach:
- Upload → `_show_preview(path)` zeigt die Vorschau aller Teile im Zip, ohne Häkchen und ohne
  „Vorschau aktualisieren“.
- „Jetzt wiederherstellen“ startet `restore_plan(path)` mit `cancellable=False`.
- Lehnt der Kern einen Teil ab, steht das auf der Vorschauseite, ohne „Jetzt wiederherstellen“.
  Der Text sagt, dass `spine restore --only` einzelne Teile wiederherstellt.
- Eine Bestätigung, die abgelehnt wird, weil ein Job läuft, ergibt 422 mit dem Busy-Text. Die Datei
  bleibt; „Abbrechen“ auf der Vorschau oder der nächste App-Start entfernt sie.
- Das Lauf-Panel zeigt für einen Job mit `cancellable=False` keinen „Abbrechen“-Knopf.
- `POST /run/cancel` und `POST /quit` mit `cancel=1` lassen ihn laufen.
- Die Häkchen beim **Sichern** bleiben.

- [ ] **Step 1:** Tests löschen:
  - Häkchen und Teile beim Wiederherstellen, `repreview`;
  - veralteter Fingerabdruck und zweiter Tab;
  - verworfener Upload unter `beside_job`;
  - Abbrechen einer Wiederherstellung.

  Neu:
  - `test_a_restore_job_has_no_cancel_button`: Nach „Jetzt wiederherstellen“ enthält `GET /run`
    keinen Knopf mit `action` zu `run.cancel`.
  - `test_cancel_leaves_a_restore_running`: Ein Runner mit einem Befehl, der schläft, und
    `cancellable=False`. `runner.cancel()` ändert nichts, der Job endet mit `state == "done"`.
  - `test_confirm_restores_every_part_of_the_zip`: Das Formular ohne `parts` startet
    `restore <file> --yes` ohne `--only`.
- [ ] **Step 2:** Die neuen Tests laufen lassen. Erwartet: FAIL.
- [ ] **Step 3:** Die Änderungen umsetzen. In `app.js` den Teil für die Vorschau entfernen. Nicht
  mehr benutzte Katalogschlüssel streichen (`test_no_unused_key`). Den Modul-Docstring von
  `data.py` auf den neuen Ablauf kürzen.
- [ ] **Step 4:** Volle Suite. Erwartet: PASS.
- [ ] **Step 5:** Commit `refactor(app): a restore restores the whole zip and cannot be cancelled`.

### Task 4: K3 – `spine-app --quit` über HTTP, ohne `winjob`

**Files:**
- Modify: `spine_app/launcher.py` (`stop_running`, `_pid_of`, Modul- und `serve`-Docstring),
  `spine_app/actions.py` (`_JOB_OBJECT`, `_app_job`, `_tie_to_app`, Modul-Docstring),
  `tools/installer/install.ps1` (Kommentare zu Job Object und TerminateProcess),
  `docs/architecture.md` (Zeile zu `winjob.py`), `docs/app.md`
- Delete: `spine_app/winjob.py`, `tests/test_app_winjob.py`, `tests/app_fake_kernel32.py`
- Test: `tests/test_app_launcher.py`, `tests/test_app_actions.py`

**Interfaces:**
- Produces: `stop_running(instance, secret, *, timeout=QUIT_TIMEOUT, interval=0.2) -> str` mit
  gleicher Signatur und den gleichen Ergebnissen `"not running"`, `"stopped"` und `"timeout"`.
- Neu ist `_request_quit(port: int, secret: str) -> None` in `launcher.py`. Es nutzt
  `http.client` auf `127.0.0.1:<port>`:
  - `GET /start?key=<secret>` liefert das Cookie aus `Set-Cookie` (Name und Wert), ohne der
    Umleitung zu folgen;
  - danach `POST /quit` mit `Cookie`, `Origin: http://127.0.0.1:<port>`, `Content-Type:
    application/x-www-form-urlencoded` und Rumpf `cancel=1`;
  - ein `OSError` oder `http.client.HTTPException` wird verschluckt, die folgenden Runden von
    `try_lock` entscheiden.

Was sich ändert:
- `stop_running` ruft `_request_quit` statt `os.kill`, sobald `find_running` die App bewiesen hat.
  Das geschieht einmal.
- `app.json` behält `pid` für `_remove_own_app_json`; `_pid_of` fällt weg.
- `_stop_on_signals` bleibt für SIGTERM und SIGHUP (Abmelden, kill).

- [ ] **Step 1:** Tests löschen:
  - die `os.kill`-Fälle von `stop_running`;
  - `_pid_of`;
  - die Job-Object-Tests;
  - `_tie_to_app`.

  Neu:
  - `test_quit_stops_a_running_app_over_http`: eine echte App (wie die bestehenden
    Launcher-Tests); danach `stop_running(...) == "stopped"`, und der Lock ist frei.
  - `test_quit_cancels_a_running_job`: Während ein Job schläft, beendet `--quit` die App, und der
    Job ist `cancelled`.
  - `test_quit_sends_nothing_without_the_proof`: Ein `app.json` mit einem Port, auf dem kein Server
    der Instanz läuft (`find_running` ist None). `_request_quit` wird nie aufgerufen (monkeypatch),
    das Ergebnis ist `"timeout"` bei gehaltenem Lock.
- [ ] **Step 2:** Die neuen Tests laufen lassen. Erwartet: FAIL für die ersten beiden.
- [ ] **Step 3:** Umsetzen, `winjob` und alle Verweise löschen
  (`grep -rn winjob spine_app tests tools docs` ist danach leer, außer in `docs/superpowers/`).
- [ ] **Step 4:** Volle Suite. Erwartet: PASS.
- [ ] **Step 5:** Commit `refactor(app): --quit asks the app over HTTP; no Windows Job Object`.

### Task 5: K5 – ein Leser für die Lauf-Details

**Files:**
- Modify: `spine_app/queries/overview.py`, `spine_app/actions.py` (`Progress`, `update_progress`,
  `_enrich_summary`, `_count`, `_failures`, `_limit`), `spine_app/web/run_panel.py`
  (`job_outcome` falls betroffen)
- Test: `tests/test_app_overview.py`, `tests/test_app_actions.py`

**Interfaces:**
- Produces in `queries/overview.py`: `failed_chats(failed: list | None, messages) -> tuple[tuple[str,
  str], ...]` mit `(document_id, reason)`, jeder Chat einmal mit dem letzten Grund, in der
  Reihenfolge des ersten Scheiterns, der Grund mit `recorded_text`.
- `_failures` der Übersicht setzt die Titel darauf; `actions.update_progress` benutzt
  `failed_chats` direkt.
- `Progress` bleibt mit gleichen Feldern (das Lauf-Panel ist unverändert).

Was sich ändert:
- Alle Leser der `details` lesen mit `.get(key)` oder `.get(key) or {}`/`or []` für Schlüssel,
  die ältere Läufe nicht haben.
- Die `isinstance`- und `bool`-Prüfungen für Werte, die nur der Kern schreibt, fallen weg: `_dict`,
  `_count`, `_filled`, `_text`, `_held_by`, `_seconds` bis auf das Parsen der Zeit, `_limit` bis
  auf „kein `--limit`“.
- `_enrich_summary` und `actions._failures` sowie `_count` fallen zugunsten der gemeinsamen
  Funktion weg.

- [ ] **Step 1:** Tests löschen, die „von Hand bearbeitete Zeilen“ mit falschen Typen füttern.
  Unter anderem `test_app_overview.py:126,199,227,236,386,394,681` und `test_app_actions.py:848`;
  die Zeilennummern sind die des Reviews, nach Namen suchen.

  Neu bzw. behalten:
  - `test_an_older_run_without_enrich_shows_no_counts`: `details` ohne `"enrich"` ergibt
    `RunInfo.enriched is None`;
  - `test_failed_chats_keeps_the_last_reason_in_first_order`: `[["a","x"],["b","y"],["a","z"]]`
    ergibt `(("a","z"),("b","y"))`.
- [ ] **Step 2:** Die neuen Tests laufen lassen. Erwartet: FAIL, `failed_chats` fehlt.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** Volle Suite. Erwartet: PASS.
- [ ] **Step 5:** Commit `refactor(app): one reader of the run details`.

### Task 6: K6 – Ausnahme statt Fehler-Tupel in der Verdrahtung

**Files:**
- Modify: `spine/wiring.py`, `spine/cli.py`, `spine/check.py`, `spine/approval_view.py`, und
  `spine_app/`, falls es `wiring` aufruft (`grep -rn "wiring\." spine_app`)
- Test: keine neuen Verhaltenstests. Die bestehenden Tests sind das Netz: Ausgabe, rc und Laufeintrag
  bleiben Zeichen für Zeichen gleich. Nur die 4 Tests, die `wiring` direkt aufrufen, werden auf
  `pytest.raises(SinkSetupError)` umgestellt.

**Interfaces:**
- Produces in `spine/wiring.py`: `class SinkSetupError(Exception)`. `str(exc)` ist der Text, so wie
  er heute als zweites Tupel-Element zurückkommt. Ist es eine codierte Meldung (`coded(...)`,
  `CodedText`), bleibt sie es: Der Text wird unverändert getragen, sodass `say(...)` die
  JSON-Zeile wie bisher druckt.
- Jede Funktion in `wiring.py`, die heute `(wert, fehler)` oder `(…, fehler)` zurückgibt, gibt nur
  den Wert bzw. die verbleibenden Werte zurück und wirft `SinkSetupError`. Betroffen sind unter
  anderem `select_sinks`, `select_named_sinks`, `wiki_sink`, `page_wiki`, `_resolve`,
  `check_home`, `_prepare_wiki_forge`, `_prepare_wiki`, `pack_of`, `keyed_enrich`,
  `enrich_prompts`, `preconditions_for`, `sink_for`, `prepared_sink_for`, `gate_for` und
  `runner_for`.
- `wiki_forge` gibt heute `(Forge, str | None)` zurück. Prüfen, ob das zweite Element ein Fehler
  oder ein Hinweis ist: Nur Fehler werden zur Ausnahme.
- Die Aufrufer fangen `SinkSetupError` einmal je Sink bzw. Befehl, genau an der Stelle, an der sie
  heute `if error is not None:` prüfen.

- [ ] **Step 1:** Volle Suite als Basis notieren (Anzahl passed).
- [ ] **Step 2:** `SinkSetupError` einführen und die Funktionen von innen nach außen umstellen:
  zuerst `_resolve` und `_prepare_*`, dann `sink_for`, `prepared_sink_for`, `gate_for`,
  `runner_for`, dann die Auswahl-Funktionen. Die Docstring-Klauseln „the error message, not yet
  printed“ werden zu „raises SinkSetupError“.
- [ ] **Step 3:** Volle Suite. Erwartet: PASS mit derselben Anzahl wie in Step 1.
  `grep -c "error is not None" spine/cli.py` ist deutlich kleiner; Rest nur für Fehler, die nicht
  aus `wiring` kommen.
- [ ] **Step 4:** Commit `refactor(wiring): raise SinkSetupError instead of returning error tuples`.

### Task 7: Abschluss

- [ ] **Step 1:** Volle Suite. Zeilen vorher und nachher zählen:
  `git diff --stat v2/develop -- spine spine_app tests docs tools`.
- [ ] **Step 2:** Rundgang gegen eine Kopie, nur lesend auf echten Daten. `knowledge/spine.db`
  wird nicht verändert:
  - mit einer Kopie der SSOT und einer temporären Config `spine backup` und `spine restore --yes`
    in einen temporären Ordner;
  - `spine stats` vorher und nachher gleich;
  - in der App eine Sicherung hochladen, die Vorschau ansehen und „Jetzt wiederherstellen“
    klicken; kein „Abbrechen“ sichtbar;
  - `spine-app --quit` beendet die App.
- [ ] **Step 3:** Im Review-Dokument unter „Entscheidungen“ eine Zeile ergänzen: Stufe 1
  umgesetzt, mit Commit-Spanne und Zeilenbilanz.
- [ ] **Step 4:** Commit `docs(review): Stufe 1 done`.
