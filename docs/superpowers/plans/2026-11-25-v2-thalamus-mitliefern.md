# Thalamus mitliefern – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Das Spine-Zip enthält Thalamus, der Installer installiert beide, ein Schalter in den
Einstellungen startet Thalamus mit Spine, und eine Karte auf der Übersicht öffnet ihn.

**Architektur:** Ein neues Modul `spine_app/thalamus.py` kapselt den Aufruf-Vertrag (`thalamus app
--include … --no-browser`, `--url`, `--quit`) und das Finden der Datei. Einstellungen, Start der App
und Übersicht rufen nur dieses Modul. Thalamus läuft losgelöst, nie im `Runner`.

**Tech Stack:** Python 3.14, Flask + Jinja2, sh und PowerShell für die Installer, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-v2-thalamus-mitliefern-design.md`

## Global Constraints

- Vertrag (Thalamus `v2/develop` `src/thalamus/cli.py:33-47`): `thalamus app --include PATH --no-browser`
  startet und blockiert (Server); `thalamus app --url` gibt Exit 0 und die Start-URL auf stdout, Exit 1
  wenn keiner läuft; `thalamus app --quit` stoppt und wartet. Spine schreibt nie die Thalamus-Config.
- `[app] thalamus`: Bool, Vorgabe `false`; geschrieben wird der Schlüssel nur, wenn er `true` ist
  (wie `_set_batch` in `web/settings/processing.py:191-203` Vorgaben weglässt).
- Die Datei `thalamus` (Windows `thalamus.exe`) liegt im selben Ordner wie die eigene
  `spine-app`-Datei: `Path(sys.argv[0]).absolute().parent`, **ohne** `resolve()` (uv legt dort
  Verweise auf die Umgebungen ab). Sonst `shutil.which("thalamus")`, sonst nicht installiert.
- Losgelöster Start: POSIX `start_new_session=True`; Windows `CREATE_NO_WINDOW |
  CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB` (ohne Breakaway nochmal, wenn der Job es
  verweigert), **kein** `DETACHED_PROCESS` (`thalamus.exe` ist uvs Konsolen-Starter; sein
  python.exe bekäme sonst ein sichtbares eigenes Konsolenfenster, dessen Schließen Thalamus
  beendet); stdin `DEVNULL`, stdout+stderr angehängt an `<instanz>/logs/thalamus.log`.
- Beenden von Spine beendet Thalamus nie.
- Kein Zip ohne Thalamus: `--thalamus PATH` ist Pflicht beim Zip-Bau.
- Windows ist „gebaut, nicht erprobt“; die Doku sagt das.
- Texte Deutsch und Englisch (`spine_app/i18n/{de,en}.toml`); `tests/test_app_i18n.py` muss grün bleiben.
- Volle Suite: `uv run --extra app --with pytest pytest -q`.

## Review Focus

1. `thalamus app --url` hängt: Die Übersicht wartet höchstens `STATUS_TIMEOUT = 3.0` s und zeigt dann
   „läuft nicht“ (Task 3, Test `test_status_times_out`).
2. Thalamus scheitert beim Start (Port belegt): Einstellungen bzw. Karte zeigen die letzten Zeilen aus
   `thalamus.log`, Spine läuft normal weiter (Task 3 `test_start_failure_returns_the_log_tail`, Task 5).
3. Schalter an, während Thalamus schon läuft (von Hand gestartet): kein zweiter Start (Task 3
   `test_ensure_running_does_not_start_twice`).
4. Spine wird beendet: Thalamus läuft weiter, er ist kein Kind des `Runner` (Task 4
   `test_quitting_spine_leaves_thalamus_running`).
5. `spine-app` liegt als Verweis im bin-Ordner: Die Suche nutzt den Ordner des Verweises, nicht sein
   Ziel (Task 3 `test_find_uses_the_link_folder`).

---

### Task 1: Zip mit Thalamus-Wheel

**Files:**
- Modify: `tools/build_app_zip.py` (`_WHEEL_NAME` :26, `build_wheel` :41-51, `assemble` :68-101, `main` :104-128, Docstring :1-9)
- Modify: `tools/installer/README.txt` (Platzhalter `{thalamus_version}`, ein Absatz zu Thalamus)
- Modify: `docs/app.md` („Building the zip“ :64-75, Zip-Inhalt :23-24)
- Test: `tests/test_app_zip.py`

**Interfaces:**
- Produces: `build_wheel(out_dir: Path, project: Path = ROOT) -> Path` (baut mit `uv build --out-dir …` in `project`, erst sdist, dann Wheel); `_THALAMUS_WHEEL = re.compile(r"^thalamus-([^-]+)-py3-none-any\.whl$")`;
  `assemble(wheel: Path, thalamus_wheel: Path, dest_dir: Path) -> Path` (beide Wheels in den Ordner
  `spine-app-<v>/`; README bekommt `{version}` und `{thalamus_version}`); `main` mit
  `--thalamus PATH` (Pflicht; kein Verzeichnis oder dort kein `pyproject.toml` mit `name = "thalamus"`
  → Meldung auf stderr, rc 2).

- [ ] **Step 1: Failing tests** in `tests/test_app_zip.py`: `FILES` um `thalamus-0.1.0-py3-none-any.whl`
  erweitern; `test_readme_names_both_versions` (README enthält Spine- und Thalamus-Version);
  `test_thalamus_is_required` (`main(["--out-dir", …])` ohne `--thalamus` → rc 2, argparse-Meldung);
  `test_thalamus_path_must_be_a_thalamus_checkout` (Ordner ohne passendes `pyproject.toml` → rc 2,
  stderr nennt den Pfad); `test_main_builds_both_wheels` (Stub-uv aus `_WRITE_WHEELS` erweitern: zwei
  Aufrufe, `$PWD` einmal ROOT und einmal der Thalamus-Ordner).
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_app_zip.py -q` → FAIL
- [ ] **Step 3:** Implementieren wie in den Interfaces; beide Projekte sdist-first (`uv build --out-dir`), damit kein veraltetes `build/lib` ins Wheel gerät.
- [ ] **Step 4:** Run wie Step 2 → PASS; dann echter Bau: `git -C ~/PycharmProjects/knowledge-proxy worktree add <scratchpad>/thalamus v2/develop` und
  `python3 tools/build_app_zip.py --thalamus <scratchpad>/thalamus --out-dir <scratchpad>/dist` → ein Zip mit beiden Wheels (`unzip -l`).
  Den Worktree danach entfernen.
- [ ] **Step 5: Commit** `feat(zip): ship the Thalamus wheel next to Spine's`

### Task 2: Installer installieren, aktualisieren und entfernen Thalamus

**Files:**
- Modify: `tools/installer/install.sh` (`find_wheel` :48-62, neu `find_thalamus_wheel`, `quit_app` :119-128, `install_app` :141-152, `run_install` :222-247, `run_uninstall` :250-266, Usage :11-23)
- Modify: `tools/installer/install.ps1` (`Find-Wheel` :118-127, `Install-Spine` :284-327, `Uninstall-Spine` :330-347, Usage :20-33); ASCII bleibt
- Modify: `docs/app.md` (Installing :21-62)
- Test: `tests/test_installer_sh.py`, `tests/test_installer_windows.py`

**Interfaces:**
- install.sh: `find_thalamus_wheel` setzt `thalamus_wheel` (genau ein `thalamus-*-py3-none-any.whl`,
  sonst `die "found N wheels (thalamus-*-py3-none-any.whl) in … expected exactly one"`);
  `quit_thalamus` ruft `"$bin/thalamus" app --quit`, wenn ausführbar, und übergeht jeden Exit-Code;
  `install_thalamus` = `UV_PYTHON_PREFERENCE=only-managed "$uv" tool install --force --python '3.14' "$thalamus_wheel"`.
  Reihenfolge in `run_install`: … `quit_app`, `quit_thalamus`, `install_app`, `install_thalamus`, … .
  Deinstallieren: `quit_thalamus`, dann `uv tool uninstall thalamus`, wenn `uv tool list` `^thalamus ` zeigt.
- install.ps1: `Find-ThalamusWheel`; `Stop-Thalamus` mit `Start-Process -FilePath $thalamus -ArgumentList
  'app','--quit' -WorkingDirectory $Bin -Wait -PassThru -WindowStyle Hidden`, Exit-Code übergangen;
  zweiter `Invoke-Native … @('tool','install','--force','--python','3.14',$thalamusWheel.FullName) $installHint`
  innerhalb desselben `UV_PYTHON_PREFERENCE`-Blocks; Deinstallieren analog zu Spine.
- `install.cmd` bleibt unverändert.

- [ ] **Step 1: Failing tests**: `test_installer_sh.py` — `kit`-Fixture legt ein Thalamus-Wheel und einen
  `thalamus`-Stub an (loggt Aufrufe, Exit-Code aus `$HOME/thalamus_quit_rc`); uv-Stub bekommt Zweige für
  `tool install … thalamus-*.whl` (legt `thalamus` in bin) und `tool uninstall thalamus`. Tests:
  `test_install_installs_thalamus_after_spine` (Aufrufreihenfolge), `test_python_pin` (jetzt zwei
  Treffer, beide `3.14`), `test_update_quits_thalamus_first`, `test_failing_thalamus_quit_does_not_stop_the_install`
  (rc 1), `test_thalamus_wheel_count` (0 und 2 Wheels → `found N`, keine Aufrufe), `test_uninstall_removes_thalamus`.
  `test_installer_windows.py`: die Zähl-Regeln (zwei `tool install`-Zeilen mit `$installHint`, `'--quit'`
  nur mit `Start-Process … -Wait -PassThru`, `tool uninstall thalamus` vorhanden, `--python '3.14'` je Aufruf) anpassen.
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_installer_sh.py tests/test_installer_windows.py -q` → FAIL
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Run wie Step 2 → PASS
- [ ] **Step 5: Commit** `feat(installer): install, update and remove Thalamus with Spine`

### Task 3: `[app] thalamus` und das Modul `spine_app/thalamus.py`

**Files:**
- Modify: `spine_app/app_table.py` (`_APP_KEYS` :24, `AppSettings` :27-37, `app_settings_of` :66-90)
- Create: `spine_app/thalamus.py`
- Modify: `spine_app/i18n/{en,de}.toml` (`[app_table] thalamus`)
- Modify: `spine.toml.example:269-274` (`# thalamus = false` mit einem Satz)
- Test: `tests/test_app_instance.py` (`[app]`-Tests :226-311), neu `tests/test_app_thalamus.py`, neu `tests/app_fake_thalamus.py`

**Interfaces:**
- `AppSettings.thalamus: bool = False`; ein Nicht-Bool → `KeyedText("app_table.thalamus", …)`.
- `spine_app/thalamus.py`:
  - `STATUS_TIMEOUT = 3.0`, `START_TIMEOUT = 20.0`, `QUIT_TIMEOUT = 30.0`, `LOG_NAME = "thalamus.log"`
  - `find_thalamus(argv0: str | None = None) -> Path | None`
  - `running_url(exe: Path) -> str | None` (`app --url`; Exit 0 → stdout ohne Leerraum, sonst None; Zeitüberschreitung → None)
  - `start(exe: Path, config_path: Path, logs_dir: Path) -> str` (losgelöst starten, alle 0,25 s
    `running_url` bis `START_TIMEOUT`; gibt die URL zurück oder wirft `ThalamusError(tail)` mit den
    letzten 20 Zeilen aus `thalamus.log`)
  - `ensure_running(exe: Path, config_path: Path, logs_dir: Path) -> str` (läuft er, dessen URL; sonst `start`)
  - `stop(exe: Path) -> None` (läuft keiner (`running_url` None), nichts tun; sonst `app --quit`;
    Exit ≠ 0 → `ThalamusError(ausgabe)`)
  - `class ThalamusError(Exception)`
- Fake für Tests: `tests/app_fake_thalamus.py`, ein Python-Skript, das `app --include … --no-browser`
  (schreibt `running.json` mit URL neben sich und schläft, bis `quit` erscheint), `app --url` (liest
  `running.json`), `app --quit` (legt `quit` an, wartet, bis `running.json` weg ist) nachspielt;
  Szenario über `fake_thalamus.json` (`fail_start`, `hang_url`).

- [ ] **Step 1: Failing tests** in `tests/test_app_thalamus.py`: `test_find_next_to_argv0`,
  `test_find_uses_the_link_folder` (spine-app als Symlink in einem bin-Ordner, Ziel woanders; thalamus
  nur im bin-Ordner → gefunden), `test_find_falls_back_to_path`, `test_not_installed_is_none`,
  `test_status_times_out` (`hang_url` → None in < 4 s), `test_start_returns_the_url`,
  `test_start_failure_returns_the_log_tail` (`fail_start` → `ThalamusError` mit der Zeile aus dem Log),
  `test_ensure_running_does_not_start_twice` (läuft schon → kein zweiter Prozess), `test_stop`.
  In `tests/test_app_instance.py`: `valid:` nennt `thalamus`; `test_thalamus_must_be_a_bool`.
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_app_thalamus.py tests/test_app_instance.py -q` → FAIL
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Run wie Step 2 → PASS
- [ ] **Step 5: Commit** `feat(app): [app] thalamus and the calls of Thalamus' app contract`

### Task 4: Schalter in den Einstellungen und Start mit Spine

**Files:**
- Modify: `spine_app/web/settings/data.py` (neue Route `POST /settings/thalamus`, `page_context` :81-90)
- Modify: `spine_app/web/templates/_settings_data.html` (neue Karte `thalamus` vor „Instance“ :47)
- Modify: `spine_app/web/settings/__init__.py` (`SECTIONS` :71, `DONE` :72-79)
- Modify: `spine_app/launcher.py` (`serve` nach `ensure_home_wiki` :343-349)
- Modify: `spine_app/i18n/{en,de}.toml`, `docs/app.md` (Settings :351-388, Starting :117-123, Data & instance :646-731)
- Test: `tests/test_app_settings_web.py`, `tests/test_app_launcher.py`

**Interfaces:**
- Consumes: Task 3 (`find_thalamus`, `ensure_running`, `stop`, `ThalamusError`, `AppSettings.thalamus`).
- Route `save_thalamus()`: `on = "on" in flask.request.form`; über `_edit("thalamus", change, {})`
  `[app] thalamus` setzen (an: `true`; aus: Schlüssel entfernen, leeres `[app]` entfernen); danach an →
  `ensure_running`, aus → `stop`; ein `ThalamusError` → `saved("thalamus", error=…)` mit dem Text.
  Ist Thalamus nicht installiert, ist das Formular `disabled` und zeigt den Hinweis
  „Thalamus ist nicht installiert; installiere Spine mit dem Installer aus dem Zip neu.“
- Karten-Text (de): Titel „Thalamus“, Satz: „Thalamus lässt Claude Desktop und Claude Code deine Wikis
  und Banken lesen. Ist der Schalter an, startet er mit Spine; die Karte auf der Übersicht öffnet ihn.“
- `serve`: liest `read_app_settings(instance.config_path).thalamus`; wenn an und gefunden: ein Daemon-Thread
  ruft `ensure_running(exe, instance.config_path, instance.logs_dir)`; Fehler gehen nach `log.warning`.
  Der Start der App wartet nicht darauf.

- [ ] **Step 1: Failing tests**: `test_thalamus_switch_on_writes_and_starts` (Fake über monkeypatch von
  `spine_app.thalamus.find_thalamus` auf ein Skript, das `app_fake_thalamus.py` aufruft; nach POST
  `{"on":"on"}` steht `thalamus = true` in `[app]` und `running_url` gibt eine URL),
  `test_thalamus_switch_off_removes_the_key_and_stops`, `test_thalamus_start_error_is_shown`,
  `test_switch_disabled_when_not_installed`; in `tests/test_app_launcher.py`:
  `test_serve_starts_thalamus_when_switched_on` (Muster wie
  `test_serve_sets_up_the_home_wiki_before_it_is_ready` :821-846, `ensure_running` gemonkeypatcht),
  `test_serve_starts_when_thalamus_fails`, `test_quitting_spine_leaves_thalamus_running` (echter Fake,
  App per `--quit` beendet, danach `running_url` noch gesetzt; am Ende Fake stoppen).
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_app_settings_web.py -k thalamus tests/test_app_launcher.py -k thalamus -q` → FAIL
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Run wie Step 2, dann die volle Suite → PASS
- [ ] **Step 5: Commit** `feat(app): a settings switch starts Thalamus with Spine`

### Task 5: Karte „Agenten-Zugang“ auf der Übersicht

**Files:**
- Modify: `spine_app/web/overview.py` (`page` :42-63; neue Routen `POST /thalamus/start`, `POST /thalamus/stop`)
- Modify: `spine_app/web/templates/overview.html` (`<div class="cols">` :139-158: dritte Karte)
- Modify: `spine_app/i18n/{en,de}.toml`, `docs/app.md` (Overview :164-217, Labels :150-162)
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: Task 3, Task 4 (Schalter).
- `page()` liest `thalamus` aus den App-Einstellungen; nur wenn an: `exe = find_thalamus()`,
  `url = running_url(exe) if exe else None` und übergibt `thalamus = {"installed": bool, "url": str|None}`
  ans Template; aus → keine Karte, kein Aufruf.
- Karte `card(t("overview.thalamus"), card="thalamus")`: läuft → Link „Thalamus öffnen ↗“
  (`href=url`, `target="_blank" rel="noreferrer"`) und Knopf „Stoppen“; läuft nicht → Knopf „Starten“;
  nicht installiert → Hinweis wie in Task 4. Fehler von Start/Stopp über `?thalamus_error=` mit dem
  Text aus `ThalamusError` als Hinweis in der Karte.
- Satz in der Karte (de): „Claude Desktop und Claude Code lesen über Thalamus deine Wikis und Banken.“

- [ ] **Step 1: Failing tests**: `test_no_thalamus_card_when_switched_off` (kein `[data-card=thalamus]`,
  `running_url` nie aufgerufen), `test_thalamus_card_running` (Link mit `target=_blank`, Knopf Stoppen),
  `test_thalamus_card_not_running` (Knopf Starten), `test_thalamus_card_not_installed`,
  `test_start_and_stop_from_the_card` (Fake), `test_start_error_shows_in_the_card`.
- [ ] **Step 2:** Run `uv run --extra app --with pytest pytest tests/test_app_web.py -k thalamus -q` → FAIL
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Run die volle Suite → PASS
- [ ] **Step 5: Im Browser prüfen**: Thalamus aus dem Scratchpad-Worktree (`v2/develop`) mit
  `uv tool install --force --python 3.14 <wheel>` installieren, App aus dem Worktree mit einer
  Test-Instanz starten, Schalter an → Karte „läuft“, „Thalamus öffnen“ öffnet die Thalamus-Seite in
  einem neuen Tab, Stoppen/Starten, Schalter aus. Danach `uv tool uninstall thalamus`, falls vorher
  nicht installiert.
- [ ] **Step 6: Commit** `feat(app): an overview card opens, starts and stops Thalamus`
