# Lokale App, Stufe B2 (Läufe in der App): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die App startet Läufe selbst. „Jetzt aktualisieren“ ruft `spine run --enrich --limit N`
in Portionen im Kindprozess auf, zeigt die Ausgabe live, lässt sich anhalten und abbrechen, und
die Übersicht zeigt danach das Ergebnis aus dem Laufprotokoll. Das Cookie bekommt einen Wert je
Start.

**Architecture:** Neues Modul `spine_app/actions.py` (ohne Flask): ein `Runner` je App startet
`<python> -m spine … --config <spine.toml>` als Kindprozess, ein Lesethread schreibt jede Zeile in
einen Puffer und in eine Logdatei unter `logs/`. Ein Lauf („Job“) besteht aus Schritten; welcher
Schritt folgt, entscheidet eine Plan-Funktion nach dem Laufprotokoll des vorigen (Portionen).
`web` bekommt POST-Routen zum Starten, Anhalten und Abbrechen und eine GET-Route für das
Teilstück, das htmx jede Sekunde abfragt, solange ein Lauf läuft.

**Tech Stack:** Python ≥ 3.11, Flask, waitress, Jinja2, htmx 2.0.4 als einzelne Datei, pytest.

**Spec:** `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`, §5.3 (Handeln),
§5.6 (Beenden während eines Laufs), §5.7 (Übersicht, „wartet“), §5.11 (Cookie je Start).

## Global Constraints

- Kern `spine/` unverändert stdlib-only; `queries`, `actions`, `settings` importieren kein Flask.
- Jede Aktion ist ein CLI-Befehl: Die App ruft `spine` im Kindprozess auf und schreibt nie selbst
  in die SSOT. Gelesen wird nur schreibgeschützt (`readonly=True`).
- Kindprozess: `[sys.executable, "-m", "spine", *argv, "--config", str(config_path)]`, `cwd` =
  Ordner der `spine.toml`, Umgebung `os.environ` plus `PYTHONUTF8=1` und `PYTHONUNBUFFERED=1`,
  `stdin=DEVNULL`, stderr in stdout; unter Windows `creationflags=subprocess.CREATE_NO_WINDOW`.
- Ein Lauf zur Zeit je App.
- Kein Geheimnis in Ausgabe, Log, Seite oder Cookie; das Cookie trägt nicht mehr das Geheimnis.
- htmx 2.0.4 als `spine_app/web/static/htmx.min.js`, unverändert; keine Build-Kette, kein CDN.
- Oberfläche deutsch, Code, Docstrings und `docs/app.md` englisch.
- Pre-v1: keine Migrations-Shims.
- Tests: `uv run --extra app --with pytest python -m pytest -q` und `python3 -m pytest -q` grün.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Rulings dieses Plans (gegen die Spec abgewogen)

- **Ohne `[[sink]]`** ist „Jetzt aktualisieren“ `spine ingest` (ein Schritt): `run` ohne Sink
  scheitert im Sync an fehlendem `provider`. Die Anreicherung holt der erste Lauf mit Sink nach.
- **„Anhalten“** setzt nur ein Merkmal: Die laufende Portion endet regulär, keine weitere startet.
  **„Abbrechen“** beendet den Kindprozess samt seinen Kindern (etwa `git clone` aus
  `spine wiki init`): Der Kindprozess startet in einer eigenen Prozessgruppe (POSIX
  `start_new_session=True`, Abbruch per `os.killpg(…, SIGTERM)`, nach 10 s `SIGKILL`; Windows
  `CREATE_NEW_PROCESS_GROUP`, Abbruch per `terminate`, nach 10 s `kill`). Sein Lauf bleibt im
  Laufprotokoll unvollendet (Spec §5.3).
- **Dauerhaft scheiternde neueste Chats:** Sind die N neuesten Kandidaten alle dauerhaft
  fehlerhaft, endet schon die erste Portion mit `n_enriched = 0`, und die App hört auf (Spec §5.3).
  Das ist gewollt; die Ausgabe nennt die gescheiterten Chats, `spine enrich` holt den Rest nach.
- **Zuordnung Schritt → Laufprotokoll:** vor dem Schritt die höchste `run_id`, danach der erste
  Eintrag mit größerer `run_id` und `command == argv[0]`. Gleichzeitige Läufe im Terminal sind
  Nicht-Ziel (§2).
- **Fortschritt:** „x von y angereichert“ mit x = Summe `n_enriched` der Portionen und
  y = x + `n_left` der letzten Portion.
- **Polling:** Das Teilstück wird ganz ersetzt (letzte 200 Zeilen); sieht eine Abfrage den Lauf
  beendet, antwortet sie mit `HX-Refresh: true`, die Seite lädt neu und zeigt das Ergebnis.

## Review Focus

1. **Der Tab ist zu, der Lauf läuft weiter:** Beim nächsten Öffnen zeigt die Übersicht den
   laufenden Lauf mit seiner Ausgabe (Puffer im Prozess, nicht in der Sitzung). Test in Task 4.
2. **Eine Portion scheitert vor der Anreicherung** (kaputte `spine.toml`, fehlender Schlüssel):
   keine Endlosschleife, genau ein Schritt, Meldung sichtbar. Test in Task 2.
3. **Ausgabe, die kein UTF-8 ist, oder eine sehr lange Ausgabe:** kein Absturz des Lesethreads,
   der Puffer bleibt begrenzt, die Logdatei vollständig. Test in Task 1.
4. **„Beenden“ während eines Laufs:** Rückfrage; mit „abbrechen und beenden“ bleibt kein
   verwaister Kindprozess. Test in Task 4.
5. **Ein Cookie aus einem früheren Start** öffnet nichts mehr, und der Wert des Cookies ist nie das
   Geheimnis aus `secrets/app.secret`. Test in Task 3.

---

### Task 1: `actions.Runner` (Kindprozess, Puffer, Log, ein Lauf zur Zeit)

**Files:**
- Create: `spine_app/actions.py`
- Modify: `spine_app/queries/overview.py` (Pfad der SSOT als eigene Funktion)
- Test: `tests/test_app_actions.py` (neu), `tests/app_fake_spine.py` (neu, Hilfsskript)

**Interfaces:**
- Produces in `spine_app/queries/overview.py`:
  `ssot_path(cfg: Config, config_path: Path) -> Path` (`cfg.db`, sonst
  `config_path.parent / "knowledge" / "spine.db"`); `read_overview` nutzt sie.
- Produces in `spine_app/actions.py`:

```python
SPINE = (sys.executable, "-m", "spine")
BUFFER_LINES = 2000          # lines kept in memory per job
LOG_KEEP = 50                # run-*.log files kept in logs/
STOP_GRACE = 10.0            # seconds between terminate and kill

class Busy(Exception): ...   # a job is running

@dataclass(frozen=True)
class Step:
    argv: tuple[str, ...]    # without --config
    rc: int | None           # None: cancelled
    run: RunRecord | None    # the run record this step wrote, if any

Plan = Callable[["Job"], Sequence[str] | None]   # the next step's argv, or None: done

class Job:
    id: int; title: str; state: str   # "running" | "done" | "cancelled"
    started_at: str; finished_at: str | None    # ISO, UTC
    log_path: Path; steps: list[Step]; stop_requested: bool
    rc: int | None                    # max of the steps' rc once done; None while running/cancelled
    def tail(self, n: int) -> list[str]: ...    # the last n lines of the buffer

class Runner:
    def __init__(self, config_path: Path, logs_dir: Path, *,
                 command: Sequence[str] = SPINE) -> None: ...
    def start(self, title: str, plan: Plan) -> Job: ...   # Busy while a job runs
    def current(self) -> Job | None: ...   # the running job, else the last one
    def stop(self) -> None: ...      # no further step; the running one ends regularly
    def cancel(self) -> None: ...    # terminate the child now (kill after STOP_GRACE)
    def shutdown(self) -> None: ...  # cancel and join the worker (at the app's end)
```

- Der Worker-Thread ruft vor jedem Schritt `plan(job)` (nicht bei `stop_requested`), startet den
  Kindprozess (Global Constraints), liest Zeilen mit `encoding="utf-8", errors="replace"` in einen
  `deque(maxlen=BUFFER_LINES)` und in die Logdatei. Logdatei:
  `logs/run-<YYYYmmdd-HHMMSS>-<id>.log` (Ortszeit), je Schritt eine Kopfzeile
  `$ spine <argv…>` und am Ende `rc=<rc>`. Beim Start eines Jobs bleiben die neuesten `LOG_KEEP`
  Dateien `run-*.log`, ältere werden gelöscht.
- Das Laufprotokoll liest der Runner schreibgeschützt (`RunLog(path, readonly=True)`, Pfad über
  `load_config` + `ssot_path`); eine fehlende Datei, eine fehlende Tabelle oder eine kaputte
  `spine.toml` ergeben `run=None`, nie einen Absturz.
- Ein Fehler beim Start des Kindprozesses (`OSError`) wird eine Zeile im Puffer, `rc=2`, der Job
  endet.

- [ ] **Step 1: Tests schreiben.** `tests/app_fake_spine.py` ist ein Skript, das `-m spine` ersetzt
  (`command=(sys.executable, str(FAKE))`): Es liest `--config`, gibt `argv`, `cwd` und
  `PYTHONUTF8` aus und folgt einer Szenario-Datei `fake.json` neben der `spine.toml`
  (Zeilen ausgeben, schlafen, rc, optional einen Eintrag ins Laufprotokoll per
  `RunLog(db).start/finish` mit `details`). Tests:
  - `test_child_runs_in_the_config_folder_with_utf8`: Ausgabe zeigt `cwd` = Ordner der
    `spine.toml`, `PYTHONUTF8=1`, argv endet mit `--config <pfad>`.
  - `test_output_reaches_buffer_and_log`: Zeilen in `tail()` und in der Logdatei samt Kopfzeile
    und `rc=`.
  - `test_one_job_at_a_time`: zweites `start` während eines Laufs → `Busy`.
  - `test_plan_runs_steps_until_none` und `test_stop_ends_after_the_running_step`.
  - `test_cancel_terminates_the_child`: der Kindprozess lebt danach nicht mehr, `state ==
    "cancelled"`, `rc is None`.
  - `test_cancel_also_ends_grandchildren` (POSIX): das Fake-Skript startet ein `sleep`-Enkelkind
    und gibt dessen PID aus; nach `cancel()` lebt es nicht mehr.
  - `test_step_gets_its_run_record`: `step.run.details` ist das, was das Skript schrieb; ohne
    SSOT-Datei `run is None`.
  - `test_undecodable_and_long_output`: Bytes `b"\xff\xfe"` und 5000 Zeilen → kein Absturz,
    `len(tail(10**6)) == BUFFER_LINES`, Logdatei hat alle Zeilen.
  - `test_missing_program_is_a_failed_step`: `command=("/nonexistent",)` → `rc == 2`, Zeile im
    Puffer.
  - `test_old_logs_are_pruned`.
- [ ] **Step 2: Scheitern sehen:** `uv run --extra app --with pytest python -m pytest -q tests/test_app_actions.py`
- [ ] **Step 3: Umsetzen** (`threading.Lock` um Job-Zustand und Puffer; `Popen` im Worker).
- [ ] **Step 4: Beide Suites laufen lassen**
- [ ] **Step 5: Commit** `feat(app): actions.Runner runs spine as a child, one job at a time, into a buffer and logs/`

---

### Task 2: Portionen („Jetzt aktualisieren“) und `[app] enrich_batch`

**Files:**
- Modify: `spine_app/actions.py`, `spine_app/settings.py`
- Test: `tests/test_app_actions.py`, `tests/test_app_instance.py` oder der vorhandene Test von
  `read_app_settings`

**Interfaces:**
- Consumes: `Runner`, `Job`, `Step` aus Task 1.
- Produces in `settings.py`: `DEFAULT_ENRICH_BATCH = 25`; `AppSettings.enrich_batch: int`;
  `[app] enrich_batch` eine ganze Zahl ≥ 1, sonst
  `AppSettingsError("[app] enrich_batch must be a positive integer")`.
- Produces in `actions.py`:

```python
class ActionError(Exception): ...   # the action cannot start; message for the page

def update_plan(*, enrich: bool, sinks: bool, batch: int) -> Plan: ...
def update_progress(job: Job) -> tuple[int, int] | None: ...   # (x, y) "x von y angereichert"
def start_update(runner: Runner, config_path: Path, batch: int) -> Job: ...
```

- `update_plan`:
  - ohne Sinks: `["ingest"]`, dann `None`;
  - ohne `[enrich]`: `["run"]`, dann `None`;
  - sonst `["run", "--enrich", "--limit", str(batch)]`, weiter, solange der letzte Schritt ein
    `run` mit `details["enrich"]` hat, dessen `n_left > 0` und `n_enriched > 0` ist; sonst
    `None`.
- `update_progress`: `None` ohne einen Schritt mit `details["enrich"]`, sonst (x, y) wie in den
  Rulings.
- `start_update` lädt die Konfiguration (`load_config`; `ConfigError`, `OSError`,
  `UnicodeDecodeError` → `ActionError` mit der Meldung) und verlangt mindestens ein
  `[[knowledge]]` (`ActionError("spine.toml has no [[knowledge]] source yet")`); Titel
  `"Jetzt aktualisieren"`; `Busy` geht weiter.

- [ ] **Step 1: Tests schreiben** (Fake-Skript aus Task 1 schreibt je Aufruf den nächsten
  Eintrag einer Liste von `enrich`-Werten ins Laufprotokoll):
  - `test_update_runs_portions_until_nothing_is_left`: `n_left` 50→25→0 bei batch 25 → drei
    Schritte, jeder mit `--enrich --limit 25`; `update_progress == (75, 75)`.
  - `test_update_stops_on_a_portion_without_progress`: `n_enriched == 0`, `n_left == 3` → ein
    Schritt.
  - `test_update_stops_when_a_portion_failed_before_enriching`: Eintrag ohne `enrich`, rc 2 →
    ein Schritt, `job.rc == 2`.
  - `test_update_without_enrich_is_one_run` und `test_update_without_sinks_is_ingest`.
  - `test_stop_lets_the_portion_finish`: `stop()` während Schritt 1 → genau ein Schritt mit rc,
    `state == "done"`.
  - `test_start_update_refuses_a_broken_config_and_no_source`.
  - Settings: `enrich_batch` Vorgabe 25, `0`, `true`, `"5"` abgelehnt.
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Commit** `feat(app): "Jetzt aktualisieren" runs run --enrich --limit N in portions until nothing is left`

---

### Task 3: Cookie-Wert je Start

**Files:**
- Modify: `spine_app/web/__init__.py`, `spine_app/web/routes.py`, `spine_app/web/security.py`
- Modify: `docs/app.md` (Abschnitt „Protection“)
- Test: `tests/test_app_web.py`

**Interfaces:**
- Produces: `create_app(instance, *, secret, port, shutdown, today=date.today,
  runner: Runner | None = None, launch_token: str | None = None)`; ohne `launch_token`
  `secrets.token_urlsafe(32)`. (`runner` gebraucht ab Task 4; ohne ihn
  `Runner(instance.config_path, instance.logs_dir)`.)
- `/start?key=<secret>` setzt das Cookie auf `launch_token`; der Guard vergleicht das Cookie mit
  `launch_token` (`install_guard(app, *, token, cookie)`), nie mit dem Geheimnis. `/start` prüft
  weiter das Geheimnis.

- [ ] **Step 1: Tests:** `test_cookie_value_is_not_the_secret`;
  `test_cookie_of_an_earlier_start_is_refused` (zweites `create_app` derselben Instanz, altes
  Cookie → 401); vorhandene Tests, die das Cookie direkt auf das Geheimnis setzen, holen es über
  `/start`.
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Doku** (docs/app.md: Wert je Start, ein abgeflossener Wert gilt bis zum Beenden;
  Lesezeichen nach einem Start mit `--no-browser` landen auf der gesperrten Seite) **und Commit**
  `feat(app): a cookie value per start; the secret is in no cookie any more`

---

### Task 4: Läufe in der Oberfläche (htmx, Starten, Anhalten, Abbrechen, Beenden)

**Files:**
- Create: `spine_app/web/static/htmx.min.js` (Kopie der geprüften Datei, siehe Step 1),
  `spine_app/web/templates/_run.html`, `spine_app/web/templates/quit_running.html`
- Modify: `spine_app/web/routes.py`, `spine_app/web/templates/base.html`,
  `spine_app/web/templates/overview.html`, `spine_app/web/static/app.css`,
  `spine_app/launcher.py` (`serve` legt den `Runner` an, `finally: runner.shutdown()`),
  `pyproject.toml` (Paketdaten `static/*.js`), `docs/app.md`
- Test: `tests/test_app_web.py`, `tests/test_app_launcher.py`, `tests/test_packaging.py`

**Interfaces:**
- Consumes: `Runner`, `start_update`, `update_progress`, `ActionError`, `Busy`;
  `read_app_settings(...).enrich_batch`.
- Routen:
  - `POST /update` → `start_update`; `ActionError`/`Busy` als Meldung (`flask.flash` braucht
    eine Sitzung: stattdessen 303 auf `/?error=<code>` mit festen Codes `busy`, `config`,
    `nosource`; die Seite zeigt den deutschen Text, nie freien Text aus der Adresse).
  - `POST /run/stop`, `POST /run/cancel` → 303 auf `/`.
  - `GET /run` → `_run.html`; ist der Job nicht mehr `running`, mit Kopfzeile
    `HX-Refresh: true`.
  - `POST /quit`: läuft ein Job und fehlt `cancel=1` → `quit_running.html` (Knöpfe „Lauf
    abbrechen und beenden“, `cancel=1`, und „Weiterlaufen lassen“, Link auf `/`); mit `cancel=1`
    erst `runner.cancel()`, dann wie bisher.
- `_run.html`: Titel, Zustand (läuft / fertig / abgebrochen; „hält nach dieser Portion an“ bei
  `stop_requested`), „x von y angereichert“, die letzten 200 Zeilen in `<pre>`; solange
  `running` mit `hx-get="/run" hx-trigger="every 1s" hx-swap="outerHTML"` und den Knöpfen
  „Anhalten“ (nur mit `--enrich`) und „Abbrechen“.
- Übersicht: Knopf „Jetzt aktualisieren“ (gesperrt, solange ein Job läuft, die `spine.toml`
  abgelehnt ist oder keine Quelle hat), darunter klein der entsprechende Befehl
  (`spine run --enrich --limit N` bzw. `spine run` / `spine ingest`); der Hinweis
  `run_command` aus Stufe A entfällt.

- [ ] **Step 1: htmx übernehmen:** die Datei
  `/private/tmp/claude-501/-Users-me-PycharmProjects-knowledge-pipeline--claude-worktrees-upbeat-meninsky-9ef79a/a73efc7f-0afb-4666-8554-47265983cdfa/scratchpad/htmx/x/package/dist/htmx.min.js`
  (aus `htmx.org-2.0.4.tgz` der npm-Registry, sha512 gegen `dist.integrity` geprüft; sha256 der
  Datei `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447`) unverändert nach
  `spine_app/web/static/htmx.min.js`; in `base.html` per `<script src=… defer>`.
- [ ] **Step 2: Tests** (Runner mit Fake-Skript aus Task 1):
  - `test_update_starts_a_job_and_redirects`, `test_update_while_running_shows_busy`,
    `test_update_with_broken_config_shows_config`.
  - `test_run_partial_polls_while_running_and_refreshes_when_done`: Teilstück mit
    `hx-trigger`, danach ohne und mit `HX-Refresh: true`.
  - `test_running_job_survives_a_new_page_load` (Review Focus 1).
  - `test_stop_and_cancel_need_the_own_origin` (POST ohne Origin → 403).
  - `test_quit_during_a_run_asks_first` und `test_quit_with_cancel_leaves_no_child`.
  - `test_output_is_escaped` (`<script>` in der Ausgabe erscheint escaped).
  - `test_htmx_is_vendored`: sha256 der Datei wie oben; `tests/test_packaging.py`: das Wheel
    enthält `spine_app/web/static/htmx.min.js`.
  - Launcher: `serve` ruft `runner.shutdown()` auch nach Ctrl-C.
- [ ] **Step 3–4:** umsetzen, beide Suites
- [ ] **Step 5: Doku und Commit** `feat(app): "Jetzt aktualisieren" with live output (htmx polling), stop, cancel, quit asks during a run`

---

### Task 5: Ergebnis des Laufs in der Übersicht

**Files:**
- Modify: `spine_app/queries/overview.py`, `spine_app/web/templates/overview.html`, `docs/app.md`
- Test: `tests/test_app_overview.py`, `tests/test_app_web.py`

**Interfaces:**
- Produces: `RunInfo` bekommt `enriched: int | None`, `left: int | None` (aus
  `details["enrich"]`) und `sinks: tuple[SinkRunInfo, ...]`:

```python
@dataclass(frozen=True)
class SinkRunInfo:
    name: str
    delivered: int        # n_conversations - n_failed
    waiting: int          # n_deferred
    unapproved: int       # n_unapproved
    failed: int           # n_failed
    error: str | None     # details["sinks"][name]["error"] or ["finish_error"]
```

- Übersicht, Karte „Letzter Lauf“: „x angereichert, y offen“ (wenn vorhanden) und je Sink
  „n übertragen · m wartet · k ohne Freigabe · j Fehler“ (nur Werte > 0; `wartet` grau, nicht
  rot, Spec §5.7), der Fehlertext eines Sinks rot.

- [ ] **Step 1: Tests:** `test_last_run_carries_enrich_and_sink_counts`,
  `test_deferred_shows_as_waiting_not_error`, `test_sink_error_is_shown`; ein Laufprotokoll ohne
  diese Schlüssel (älterer Lauf) → `None`/leer, kein Fehler.
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Doku und Commit** `feat(app): the overview shows the last run's enrichment and per-sink counts`
