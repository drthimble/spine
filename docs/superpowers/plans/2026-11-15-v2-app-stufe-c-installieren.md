# Lokale App, Stufe C (Installieren): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein neuer Nutzer installiert die App selbst aus einem Zip: `sh install.sh` auf macOS,
Doppelklick auf `install.cmd` unter Windows. Danach startet er sie über eine Verknüpfung, und ein
zweiter Doppelklick erzeugt keinen zweiten Server. Update heißt, dasselbe Skript noch einmal
auszuführen; `--uninstall` bzw. `-Uninstall` entfernt die App und lässt den Instanz-Ordner stehen.

**Architecture:** Drei Teile.
- In `spine_app` (nur Standardbibliothek): eine Sperre `<instanz>/app.lock` gegen zwei
  gleichzeitige Starts und `spine-app --quit`, das eine laufende App der Instanz beendet. Der
  Installer braucht das vor Update und Deinstallation; unter Windows sind die Dateien einer
  laufenden App gesperrt.
- Die Installer-Skripte unter `tools/installer/`. Sie rufen nur `git`, `uv` und das installierte
  `spine-app` auf. Logik, die getestet werden muss, steckt in `spine-app`, nicht doppelt in sh und
  PowerShell.
- `tools/build_app_zip.py` baut mit `uv build` das Wheel und packt es mit den Skripten in
  `dist/spine-app-<version>.zip`.

**Tech Stack:** Python ≥ 3.11 (Standardbibliothek: `fcntl`/`msvcrt`, `signal`, `zipfile`), POSIX
`sh`, Windows PowerShell 5.1, cmd, uv ≥ 0.5, pytest.

**Spec:** `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`, §5.9 (Installation,
Verteilung, Update), §5.6 (eine App je Instanz), §7 Zeile C, §8 (Risiken Windows, Proxy, `.app`).
Offene Punkte aus Stufe A: Notiz `lokale-app-stufe-a-abschluss.md` (Lockdatei erst mit Stufe C).

## Global Constraints

- `spine/` bleibt nur Standardbibliothek; `spine_app.instance` und `spine_app.launcher` importieren
  sich weiter ohne Flask (Test `test_app_script_and_extra_declared`).
- Kein Geheimnis (App-Geheimnis, Token, `api_key`) in einer Ausgabe, im Log, in einer Meldung, im
  Installer-Output. Die Start-URL mit dem Schlüssel geht nur an den Browser.
- Keine Build-Kette fürs Frontend, keine neuen Pakete. Der Installer installiert git nicht selbst.
- Stufe B arbeitet parallel. Nicht anfassen: `spine/cli.py`, `spine/wiki/`, `spine_app/web/`,
  `spine_app/actions.py`. `pyproject.toml` nur für `gui-scripts` ändern. In `launcher.py` Änderungen
  auf `main`, `serve` und neue Funktionen begrenzen.
- Code, Docstrings, `docs/*.md`, Installer-Meldungen und die Anleitung im Zip auf Englisch; der
  Plan deutsch.
- Fehler laut: unbekannte Argumente der Skripte, null oder zwei Wheels neben dem Skript, `--quit`
  zusammen mit `--no-browser` sind Fehler mit klarer Meldung, kein stilles Weitermachen.
- Pre-v1: keine Migrations-Shims oder -Hinweise.
- `python3 -m pytest -q` (ohne Flask) bleibt grün; die App-Tests laufen mit
  `uv run --extra app --with pytest python -m pytest -q`.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; nichts mergen oder pushen.

**Namen (vom Bauenden gewählt, Spec §9):** Anzeigename der Verknüpfung `Spine`
(`~/Applications/Spine.app`, Startmenü `Spine.lnk`), Bundle-ID `local.spine.app`, Zip
`spine-app-<version>.zip` mit dem Ordner `spine-app-<version>/`. Wartezeit eines zweiten Starts
`START_TIMEOUT = 20.0` s, Wartezeit von `--quit` `QUIT_TIMEOUT = 10.0` s.

## Review Focus

1. **Zwei schnelle Doppelklicke:** genau ein Server; der zweite Start öffnet den Browser auf den
   ersten und endet mit rc 0. Test in Task 1 (echte Prozesse, gleichzeitig gestartet).
2. **Update, während die App läuft (der Normalfall, die App läuft bis „Beenden“):** Der Installer
   beendet sie vor `uv tool install` und startet danach die neue Fassung. Scheitert das Beenden,
   bricht er ab, bevor er etwas ändert. Tests in Task 2 und Task 3, echt in Task 6.
3. **Ein `app.json` von einem Absturz, dessen pid inzwischen ein fremder Prozess trägt:**
   `--quit` beendet nie einen Prozess, der nicht als App der Instanz antwortet. Test in Task 2.
4. **Leerzeichen in Pfaden** (`HOME=/Users/Max Muster`, Zip entpackt nach `Downloads/spine app/`):
   Installer und Verknüpfung funktionieren. Test in Task 3.
5. **Fehlendes git, fehlendes uv, null oder zwei Wheels, Deinstallieren ohne je gestartete App:**
   klare Meldung bzw. sauberer Ablauf; die Deinstallation legt keinen Instanz-Ordner an. Tests in
   Task 2 und Task 3.

---

### Task 1: Sperre gegen zwei gleichzeitige Starts

**Files:**
- Modify: `spine_app/instance.py` (Eigenschaft `app_lock`, `InstanceLock`, `try_lock`,
  `locate_instance`)
- Modify: `spine_app/launcher.py` (`START_TIMEOUT`, `wait_for_turn`, `main`)
- Modify: `.gitignore` (`/app.lock` neben `/app.json`)
- Test: `tests/test_app_instance.py`, `tests/test_app_launcher.py`

**Interfaces:**
- Produces:
  - `Instance.app_lock -> Path`: `home / "app.lock"`. Die Datei wird nie gelöscht (wer sie löscht,
    während ein anderer sie hält, hebt die Sperre auf).
  - `class InstanceLock`: hält einen Dateideskriptor; `release() -> None` (idempotent), Kontext-
    manager (`__enter__` gibt sich selbst zurück, `__exit__` gibt frei).
  - `try_lock(instance: Instance) -> InstanceLock | None`: öffnet `app_lock` mit
    `os.O_RDWR | os.O_CREAT`, Modus `0o600`, und sperrt exklusiv ohne Warten: POSIX
    `fcntl.flock(fd, LOCK_EX | LOCK_NB)`, Windows `os.lseek(fd, 0, 0)` und
    `msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)`. Hält sie ein anderer (POSIX `BlockingIOError`,
    Windows `PermissionError`), `None`; andere `OSError` steigen auf. Der Deskriptor ist nicht
    vererbbar (Standard von `os.open`, PEP 446), damit Kindprozesse von Stufe B die Sperre nicht
    über das Ende der App hinaus halten. Die Plattformwahl einmal auf Modulebene.
  - `locate_instance(config: str | None, *, home: Path | None = None) -> Instance`: dieselben
    Pfade wie `open_instance`, legt aber nichts an. Mit `config` muss die Datei existieren
    (sonst `InstanceError` wie bei `open_instance`). Task 2 nutzt es für `--quit`.
  - `launcher.wait_for_turn(instance, secret, *, timeout: float = START_TIMEOUT,
    interval: float = 0.2) -> tuple[InstanceLock | None, int | None]`: Schleife bis `timeout`:
    erst `find_running` (gibt einen Port → `(None, port)`), dann `try_lock` (Erfolg →
    `(lock, None)`), sonst `time.sleep(interval)`. Nach Ablauf `(None, None)`. Die Reihenfolge
    deckt beide Fälle: ein anderer Start wird gerade fertig (er antwortet) oder beendet sich gerade
    (er gibt die Sperre frei).
  - `main`: ersetzt den heutigen Aufruf von `find_running` durch `wait_for_turn`; Übergabe wie
    bisher bei einem Port; bei `(None, None)` rc 2 mit
    `spine-app: another start of this instance holds <app_lock> and does not answer within 20 s`.
    Mit der Sperre: Extra prüfen, `choose_port`, `serve` innerhalb von `with lock:`. Die Sperre
    kommt vor `choose_port`, sonst wetteifern zwei Starts um den Port.

- [ ] **Step 1: Failing tests für die Sperre** in `tests/test_app_instance.py`
  - `test_lock_is_exclusive_and_released`: zweimal `try_lock` im selben Prozess → zweites `None`
    (flock gilt je geöffneter Datei); nach `release()` gelingt es wieder; `release()` zweimal ist
    kein Fehler.
  - `test_lock_of_a_crashed_holder_is_free`: ein Kindprozess (`sys.executable -c`) nimmt die Sperre
    und schreibt `locked` auf stdout, dann `sleep`; hier `try_lock` → `None`; Kind mit `kill()`
    beenden → `try_lock` gelingt.
  - `test_locate_instance_creates_nothing`: `locate_instance(None, home=tmp/"x")` → `home` und
    `config_path` wie bei `open_instance`, `tmp/"x"` existiert danach nicht; mit fehlender
    `config` `InstanceError`.
- [ ] **Step 2: Laufen lassen, FAIL** — `python3 -m pytest -q tests/test_app_instance.py`
- [ ] **Step 3: `app_lock`, `InstanceLock`, `try_lock`, `locate_instance` umsetzen**
  (`open_instance` darf `locate_instance` für die Pfade nutzen).
- [ ] **Step 4: PASS** — gleicher Befehl.
- [ ] **Step 5: Failing tests für den Launcher** in `tests/test_app_launcher.py`
  - `test_wait_for_turn_hands_over_once_the_holder_answers`: Sperre im Test halten,
    `launcher.find_running` per monkeypatch beim dritten Aufruf `4711` liefern lassen →
    `(None, 4711)`.
  - `test_wait_for_turn_takes_the_lock_once_the_holder_ends`: Sperre halten, nach dem zweiten
    `find_running`-Aufruf (monkeypatch, das als Nebenwirkung freigibt) → `(lock, None)` mit einer
    echten Sperre.
  - `test_main_gives_up_on_a_silent_holder`: Sperre halten, `START_TIMEOUT` per monkeypatch auf
    0.3 → `main(["--config", …, "--no-browser"])` gibt 2, stderr nennt `app.lock` und
    `does not answer`, kein Geheimnis in stderr.
  - `test_simultaneous_starts_make_one_server` (braucht das Extra, `_needs_the_extra()`): drei
    Prozesse `sys.executable -m spine_app --config <tmp>/spine.toml --no-browser` direkt
    hintereinander per `Popen` starten. Erwartet: genau einer läuft weiter; zwei enden mit rc 0
    und `already running` auf stdout, alle mit demselben Port aus `app.json`. Aufräumen: den
    laufenden über `/quit` beenden, wie es die vorhandenen Tests tun, oder `terminate()`.
- [ ] **Step 6: FAIL** — `uv run --extra app --with pytest python -m pytest -q tests/test_app_launcher.py`
- [ ] **Step 7: `wait_for_turn` und die Änderung in `main` umsetzen;** `/app.lock` in `.gitignore`.
- [ ] **Step 8: PASS** — der Befehl aus Step 6, dann beide Suiten (`python3 -m pytest -q` und
  der `uv run`-Befehl).
- [ ] **Step 9: Commit** — `feat(app): a lock per instance, so that two starts at once make one server`

---

### Task 2: `spine-app --quit` und sauberes Ende auf SIGTERM

**Files:**
- Modify: `spine_app/launcher.py` (`--quit`, `QUIT_TIMEOUT`, `stop_running`, `serve`)
- Modify: `docs/app.md` (Abschnitt „Quitting, and starting again“)
- Test: `tests/test_app_launcher.py`

**Interfaces:**
- Consumes: `try_lock`, `locate_instance`, `Instance.app_lock` aus Task 1; `find_running`.
- Produces:
  - `spine-app --quit [--config PATH]`: rc 0 mit `spine-app is not running` oder
    `spine-app stopped`; rc 2 mit
    `spine-app: the app of <home> did not stop within 10 s` oder einer `InstanceError`-Meldung.
    `--quit` und `--no-browser` schließen sich aus (argparse-Gruppe, rc 2). `--quit` legt nichts
    an: ohne `app.lock` oder ohne `secrets/app.secret` läuft keine App dieser Instanz →
    „not running“ (eine laufende App hat beide angelegt).
  - `stop_running(instance, secret, *, timeout: float = QUIT_TIMEOUT, interval: float = 0.2)
    -> str`: `"not running"`, `"stopped"` oder `"timeout"`.
    1. `try_lock` gelingt → freigeben, `"not running"`.
    2. Bis `timeout`: `find_running` liefert einen Port → die `pid` aus demselben `app.json`
       lesen, nur wenn dort `port` gleich ist; `os.kill(pid, signal.SIGTERM)` genau einmal; dann
       warten, bis `try_lock` gelingt → freigeben, `"stopped"`.
    3. Sonst `"timeout"`. Nie ein Signal an eine pid, deren App nicht mit dem Beweis von
       `find_running` geantwortet hat.
  - `serve`: im Hauptthread einen Handler für `SIGTERM` setzen, der `shutdown()` aufruft (der
    vorhandene Weg von `/quit`); im `finally` den alten Handler zurücksetzen. Außerhalb des
    Hauptthreads (Tests) nichts setzen. So entfernt auch ein Beenden per `--quit` oder Abmeldung
    `app.json` und schreibt `stopped` ins Log. Unter Windows beendet `os.kill` hart
    (TerminateProcess); `app.json` bleibt dann stehen, was `find_running` schon verkraftet.

- [ ] **Step 1: Failing tests**
  - `test_quit_without_an_instance_creates_nothing`: `HOME` bzw. `home` auf einen leeren
    tmp-Ordner (monkeypatch `launcher.default_home` oder `--config` auf eine vorhandene
    `spine.toml` ohne weitere Dateien) → rc 0, `not running`, weder `app.lock` noch `secrets/`
    noch der Default-Ordner angelegt.
  - `test_quit_never_signals_a_foreign_pid`: Instanz mit Geheimnis; ein fremder Kindprozess
    (`sleep`) läuft; `app.json` mit seiner pid und einem Port, auf dem nichts lauscht; Sperre im
    Test gehalten (ein „Start“, der nicht antwortet); `QUIT_TIMEOUT` 0.5 → rc 2,
    `did not stop`, der Kindprozess lebt noch (`poll() is None`).
  - `test_quit_and_no_browser_exclude_each_other`: rc 2 durch argparse.
  - `test_quit_stops_a_running_app` (braucht das Extra): echte App per `Popen` starten, auf
    `app.json` warten; `main(["--quit", "--config", …])` → rc 0, `stopped`; der Prozess endet
    mit rc 0 innerhalb weniger Sekunden; `app.json` ist entfernt; `logs/app.log` enthält
    `stopped`; das Geheimnis steht weder in stdout/stderr noch im Log.
- [ ] **Step 2: FAIL** — `uv run --extra app --with pytest python -m pytest -q tests/test_app_launcher.py -k quit`
- [ ] **Step 3: `--quit`, `stop_running` und den SIGTERM-Handler in `serve` umsetzen.**
- [ ] **Step 4: PASS** — gleicher Befehl, dann beide Suiten.
- [ ] **Step 5: `docs/app.md` ergänzen:** zweiter Start wartet bis 20 s auf einen startenden
  ersten (Sperre `app.lock`, nie löschen, Absturz gibt sie frei), `spine-app --quit` (wofür,
  Rückgabewerte, beendet nur die eigene App), `app.lock` in der Liste der Instanz-Dateien.
- [ ] **Step 6: Commit** — `feat(app): spine-app --quit stops the instance's running app; SIGTERM ends it cleanly`

---

### Task 3: `install.sh` (macOS) und `spine-app` als `gui-scripts`

**Files:**
- Create: `tools/installer/install.sh`
- Modify: `pyproject.toml` (`spine-app` von `[project.scripts]` nach `[project.gui-scripts]`)
- Modify: `tests/test_packaging.py` (`test_app_script_and_extra_declared` liest `gui-scripts`)
- Test: `tests/test_installer_sh.py` (neu)

**Interfaces:**
- Consumes: `spine-app --quit` (Task 2): rc 0 heißt „läuft nicht mehr“.
- Produces: `sh install.sh [--uninstall | --help]`, rc 0 bei Erfolg, rc 1 bei einem Abbruch mit
  Meldung, rc 2 bei falschen Argumenten. Task 5 packt die Datei ins Zip.

Ablauf der Installation, jede Meldung mit Präfix `install.sh: `:
1. Argumente prüfen; das Wheel neben dem Skript finden (`spine-*-py3-none-any.whl`, genau eines,
   sonst Abbruch mit der Zahl und dem Ordner). Der Ordner des Skripts über `dirname "$0"`.
2. git: `command -v git`; auf Darwin zählt `/usr/bin/git` nur mit `xcode-select -p` (sonst ist es
   der Platzhalter, der einen Dialog öffnet). Fehlt es: Abbruch mit
   `git is missing. Install it with: xcode-select --install` und „then run this script again“.
3. uv: `command -v uv`, sonst `$HOME/.local/bin/uv`; sonst
   `curl -LsSf https://astral.sh/uv/install.sh | sh` (offizieller Installer; er trägt
   `~/.local/bin` in die Shell-Profile ein) und danach `$HOME/.local/bin/uv`. Fehlt es dann noch:
   Abbruch mit Hinweis auf Proxy/Netz.
4. `bin=$("$uv" tool dir --bin)`. Gibt es `"$bin/spine-app"`: `"$bin/spine-app" --quit`; rc ≠ 0 →
   Abbruch `Spine is still running and did not stop; quit it with Beenden and run this script
   again`, bevor sich etwas ändert.
5. `"$uv" tool install --force "${wheel}[app]"` (Versuch vom 2026-11-15: `--force` übernimmt
   auch ein neu gebautes Wheel derselben Version).
6. Nur auf Darwin: `~/Applications/Spine.app` ersetzen (`rm -rf`, dann neu):
   - `Contents/Info.plist` mit `CFBundleExecutable=Spine`, `CFBundleIdentifier=local.spine.app`,
     `CFBundleName`/`CFBundleDisplayName=Spine`, `CFBundlePackageType=APPL`,
     `CFBundleShortVersionString`/`CFBundleVersion` = Version aus dem Wheel-Namen,
     `LSUIElement=true`.
   - `Contents/MacOS/Spine` (Modus 755): `#!/bin/sh`, ein Kommentar, und
     `"<bin>/spine-app" </dev/null >/dev/null 2>&1 &` mit dem absoluten Pfad. Das Programm des
     Bündels endet sofort und der Server läuft weiter. Liefe der Server selbst als Programm des
     Bündels, würde LaunchServices einen zweiten Doppelklick nur an das laufende Bündel schicken,
     und der Tab ließe sich nicht wieder öffnen. `LSUIElement` verhindert ein kurzes Dock-Symbol.
   - Anderswo (Linux): keine Verknüpfung, Hinweis „start it with spine-app“.
7. Die App einmal starten: auf Darwin `"$HOME/Applications/Spine.app/Contents/MacOS/Spine"`
   direkt ausführen, nicht über `open`: LaunchServices gäbe ihr die Umgebung der Sitzung statt
   der des Skripts. Anderswo `"$bin/spine-app" … &` wie im Bündel.
8. Abschluss: wo die App liegt, wo die Verknüpfung, wo der Instanz-Ordner
   (`~/Library/Application Support/spine`). Steht `bin` nicht in `PATH`: Hinweis auf
   `uv tool update-shell` für die Befehle `spine` und `spine-app` im Terminal.

`--uninstall`: uv suchen wie in 3, aber nie installieren. Gibt es `spine-app`: `--quit` (Abbruch
wie in 4). Steht `spine` in `"$uv" tool list`: `"$uv" tool uninstall spine`. `Spine.app` entfernen.
Melden, dass der Instanz-Ordner bleibt, mit Pfad. uv selbst bleibt.

- [ ] **Step 1: `gui-scripts` umstellen und `test_packaging.py` anpassen** (`data["project"]["gui-scripts"]["spine-app"]`
  und `"spine-app" not in data["project"].get("scripts", {})`). `python3 -m pytest -q tests/test_packaging.py` → PASS.
- [ ] **Step 2: Failing tests in `tests/test_installer_sh.py`.** Gemeinsamer Aufbau als Fixture:
  ein tmp-Ordner `home` **mit Leerzeichen im Namen** als `HOME`, ein Zip-Ordner **mit Leerzeichen**
  mit Kopie von `install.sh` und einer leeren Datei `spine-0.1.0-py3-none-any.whl`, ein Ordner mit
  Attrappen, `PATH=<attrappen>:/usr/bin:/bin`, Umgebung sonst geleert (kein `XDG_*`, `UV_*`).
  Attrappen (kleine sh-Skripte, die ihren Aufruf an `$HOME/calls.log` anhängen):
  - `uv`: `tool dir --bin` → `$HOME/.local/bin`; `tool install --force X` → legt
    `$HOME/.local/bin/spine-app` an (Attrappe, protokolliert ihre Argumente, rc aus
    `$HOME/quit_rc` falls vorhanden); `tool list` → `spine v0.1.0` wenn installiert;
    `tool uninstall spine` → entfernt sie.
  - `git`: rc 0. Für den Fall „git fehlt“ stattdessen eine `xcode-select`-Attrappe mit rc 1 und
    kein `git` in den Attrappen (dann findet das Skript `/usr/bin/git`).
  - `curl`: gibt ein Skript aus, das eine `uv`-Attrappe nach `$HOME/.local/bin/uv` legt.

  Tests (der Start im Hintergrund protokolliert verzögert: bis 5 s auf die Zeile warten):
  - `test_install_runs_the_steps_in_order`: rc 0; `calls.log` enthält in dieser Reihenfolge
    `uv tool install --force <zip-ordner>/spine-0.1.0-py3-none-any.whl[app]` und den Start
    `spine-app` ohne Argumente; kein `--quit` beim ersten Mal (es gab noch kein `spine-app`).
  - `test_install_makes_an_app_bundle` (nur Darwin): `plutil -lint` auf `Info.plist` gelingt;
    `plutil -extract CFBundleExecutable raw` → `Spine`, `CFBundleShortVersionString` → `0.1.0`;
    `Contents/MacOS/Spine` ist ausführbar und nennt den absoluten Pfad von `spine-app` in
    Anführungszeichen.
  - `test_update_quits_the_running_app_first`: zweimal installieren → beim zweiten steht
    `spine-app --quit` vor `uv tool install`.
  - `test_update_stops_when_the_app_does_not_quit`: zweite Installation mit `quit_rc` = 2 → rc 1,
    Meldung enthält `Beenden`, kein zweites `uv tool install` im Log.
  - `test_missing_git_stops_with_the_one_liner` (Darwin): rc 1, stderr enthält
    `xcode-select --install`, kein `uv`-Aufruf im Log.
  - `test_missing_uv_is_fetched_with_the_official_installer`: keine `uv`-Attrappe in PATH, aber
    `curl` → Log enthält `curl -LsSf https://astral.sh/uv/install.sh`, danach läuft die Installation
    mit `$HOME/.local/bin/uv` durch.
  - `test_wheel_count_must_be_one`: ohne Wheel und mit zwei Wheels je rc 1, Meldung nennt den
    Ordner; nichts im Log.
  - `test_unknown_argument_is_an_error`: `--uninstal` → rc 2, Meldung nennt das Argument.
  - `test_uninstall_removes_app_and_shortcut_keeps_the_instance`: installieren, einen Ordner
    `$HOME/Library/Application Support/spine` mit einer Datei anlegen, `--uninstall` → rc 0; Log
    hat `spine-app --quit` und `uv tool uninstall spine`; `Spine.app` weg; der Instanz-Ordner
    mit Datei steht; die Ausgabe nennt ihn.
  - `test_uninstall_without_install_is_clean`: frischer `HOME` → rc 0, kein `curl` im Log
    (installiert uv nicht), kein Ordner `Library/Application Support/spine` angelegt.
- [ ] **Step 3: FAIL** — `python3 -m pytest -q tests/test_installer_sh.py`
- [ ] **Step 4: `tools/installer/install.sh` schreiben** (POSIX `sh`, `set -eu`, alle Pfade in
  Anführungszeichen, `${wheel}[app]` in geschweiften Klammern; zsh liest `$wheel[app]` als
  Index). `sh -n tools/installer/install.sh` gelingt.
- [ ] **Step 5: PASS** — `python3 -m pytest -q tests/test_installer_sh.py`, dann beide Suiten.
- [ ] **Step 6: Commit** — `feat(install): install.sh for macOS (uv tool, Spine.app, update, --uninstall); spine-app as a gui script`

---

### Task 4: `install.ps1` und `install.cmd` (Windows)

**Files:**
- Create: `tools/installer/install.ps1`, `tools/installer/install.cmd`
- Test: `tests/test_installer_windows.py` (neu)

**Interfaces:**
- Consumes: `spine-app.exe --quit` (Task 2), Ablauf und Meldungen wie `install.sh` (Task 3).
- Produces: Doppelklick auf `install.cmd` installiert; `install.cmd -Uninstall` bzw.
  `install.ps1 -Uninstall` deinstalliert. Task 5 packt beide mit CRLF ins Zip.

`install.cmd` (wenige Zeilen): `@echo off`, `setlocal`,
`powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*`,
den rc merken, `pause` (das Fenster eines Doppelklicks bliebe sonst nicht stehen),
`exit /b <rc>`.

`install.ps1`, lauffähig unter Windows PowerShell 5.1, **nur ASCII** (5.1 liest Skripte ohne BOM
in der ANSI-Codepage), `param([switch]$Uninstall)`, `$ErrorActionPreference = 'Stop'`:
- Eine Hilfsfunktion für native Aufrufe, die nach jedem Aufruf `$LASTEXITCODE` prüft und mit der
  Befehlszeile abbricht (`Stop` greift bei nativen rc nicht). Stderr nativer Programme nie
  umleiten (`2>&1` macht daraus unter 5.1 Fehler-Datensätze, die mit `Stop` abbrechen).
- Wheel neben dem Skript über `$PSScriptRoot`, genau eines.
- git: `Get-Command git -ErrorAction SilentlyContinue`; fehlt es: Abbruch mit
  `git is missing. Install it with: winget install Git.Git`.
- uv: `Get-Command uv`, sonst `$env:USERPROFILE\.local\bin\uv.exe`; sonst TLS 1.2 zuschalten und
  `powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"`
  (offizieller Installer, eigener Prozess), dann den Pfad unter `.local\bin` nehmen.
- `$bin = & $uv tool dir --bin`; `$app = Join-Path $bin 'spine-app.exe'`.
- Vorhandenes `spine-app.exe`: `Start-Process -FilePath $app -ArgumentList '--quit' -Wait
  -PassThru`, `.ExitCode` ≠ 0 → Abbruch mit `Beenden`-Hinweis. (Ein GUI-Programm wartet mit `&`
  nicht und setzt `$LASTEXITCODE` nicht.)
- `& $uv tool install --force ($wheel.FullName + '[app]')` — nicht `"$wheel[app]"`, das indiziert
  in PowerShell.
- Verknüpfung: `[Environment]::GetFolderPath('Programs')` + `Spine.lnk` über
  `New-Object -ComObject WScript.Shell`, `TargetPath = $app`, `WorkingDirectory = $bin`,
  `Description`. `Programs` folgt einer Ordnerumleitung.
- Start: `Start-Process -FilePath $app`.
- Abschluss wie Task 3; Instanz-Ordner `%LOCALAPPDATA%\spine`; PATH-Hinweis auf
  `uv tool update-shell`.
- `-Uninstall`: wie Task 3 (uv nie installieren; `--quit`; `tool uninstall spine`, falls in
  `tool list`; `.lnk` entfernen; Instanz-Ordner nennen und stehen lassen).

- [ ] **Step 1: Failing tests in `tests/test_installer_windows.py`** (prüfen, was ohne Windows
  geht; die Laufzeitprüfung steht in der Windows-Notiz, Task 6):
  - `test_ps1_and_cmd_are_ascii`: beide Dateien `decode("ascii")` ohne Fehler.
  - `test_ps1_never_indexes_the_wheel_path`: kein Treffer für die Regex
    `\$\w+(\.\w+)*\[app\]` innerhalb eines Strings in `install.ps1`.
  - `test_ps1_declares_the_uninstall_switch_and_strict_errors`: enthält
    `[switch]$Uninstall` und `$ErrorActionPreference = 'Stop'`.
  - `test_cmd_starts_the_ps1_with_bypass_and_passes_arguments`: enthält
    `-ExecutionPolicy Bypass -File "%~dp0install.ps1" %*` und `pause`.
  - `test_ps1_parses` (übersprungen ohne `pwsh` in PATH): `pwsh -NoProfile -Command` mit
    `[System.Management.Automation.Language.Parser]::ParseFile(...)` → keine Fehler.
- [ ] **Step 2: FAIL** — `python3 -m pytest -q tests/test_installer_windows.py`
- [ ] **Step 3: Beide Skripte schreiben.**
- [ ] **Step 4: PASS** — gleicher Befehl, dann `python3 -m pytest -q`.
- [ ] **Step 5: Commit** — `feat(install): install.ps1 and install.cmd for Windows (uv tool, Start menu entry, update, -Uninstall)`

---

### Task 5: Zip-Bau und Anleitung

**Files:**
- Create: `tools/build_app_zip.py`, `tools/installer/README.txt`
- Modify: `.gitignore` (`dist/`, `build/`)
- Modify: `docs/app.md` (Abschnitte „Installing“, neu „Installing from the zip“, „Building the
  zip“)
- Test: `tests/test_app_zip.py` (neu)

**Interfaces:**
- Consumes: die vier Dateien unter `tools/installer/` (Tasks 3, 4 und diese).
- Produces (`tools/build_app_zip.py`, nur Standardbibliothek, im Test über
  `importlib.util.spec_from_file_location` geladen):
  - `INSTALLER = ROOT / "tools" / "installer"`
  - `build_wheel(out_dir: Path) -> Path`: `uv build --out-dir <out_dir>` im Repo (erst sdist,
    dann das Wheel aus dem sdist: kein veraltetes `build/lib` gerät hinein); genau ein `*.whl`
    in `out_dir`, sonst `RuntimeError`.
  - `assemble(wheel: Path, dest_dir: Path) -> Path`: Version aus dem Namen
    (`^spine-([^-]+)-py3-none-any\.whl$`, sonst `ValueError`); schreibt
    `dest_dir/spine-app-<version>.zip` (vorhandenes ersetzt) mit dem Ordner
    `spine-app-<version>/` und darin: das Wheel, `install.sh` (LF, Modus 0o755), `install.ps1`
    und `install.cmd` (CRLF, 0o644), `README.txt` (LF, 0o644, `{version}` durch die Version
    ersetzt). Zeilenenden setzt `assemble`, unabhängig davon, wie git die Dateien auscheckt.
  - `main(argv: list[str] | None = None) -> int`: `--out-dir` (Vorgabe `ROOT / "dist"`), baut in
    einem `tempfile.TemporaryDirectory`, gibt den Pfad des Zips aus; fehlt uv
    (`FileNotFoundError`) oder scheitert der Bau: Meldung auf stderr, rc 2.
- `README.txt` (kurz, Englisch): was das ist; macOS: Terminal öffnen, in den Ordner wechseln,
  `sh install.sh` (ein Doppelklick auf ein Skript aus dem Netz scheitert an Gatekeeper); Windows:
  Doppelklick auf `install.cmd`; git vorher (die beiden Einzeiler); Netz zu astral.sh, GitHub,
  PyPI; Update = dasselbe noch einmal mit dem neuen Zip; Deinstallieren; der Instanz-Ordner bleibt
  (beide Pfade).

- [ ] **Step 1: Failing tests in `tests/test_app_zip.py`** (mit einem kleinen gefälschten Wheel in
  `tmp_path`, ohne uv):
  - `test_zip_holds_the_wheel_and_the_scripts`: Name `spine-app-0.1.0.zip`; Einträge genau
    `spine-app-0.1.0/` + {Wheel, `install.sh`, `install.ps1`, `install.cmd`, `README.txt`}; das
    Wheel bytegleich.
  - `test_line_endings_and_modes`: `install.ps1`/`install.cmd` enthalten `\r\n` und kein `\n`
    ohne `\r`; `install.sh`/`README.txt` kein `\r`; `install.sh` hat
    `(external_attr >> 16) & 0o777 == 0o755`.
  - `test_readme_names_the_version`: `0.1.0` steht in `README.txt`, `{version}` nicht.
  - `test_wheel_name_must_match`: `assemble(tmp/"other-1.0-py3-none-any.whl", …)` → `ValueError`.
  - `test_build_reports_a_missing_uv`: `PATH` auf einen leeren Ordner → `main([...])` gibt 2,
    stderr nennt `uv`.
- [ ] **Step 2: FAIL** — `python3 -m pytest -q tests/test_app_zip.py`
- [ ] **Step 3: `build_app_zip.py` und `README.txt` schreiben; `.gitignore` um `dist/` und
  `build/`.**
- [ ] **Step 4: PASS** — gleicher Befehl; dann einmal echt: `python3 tools/build_app_zip.py` →
  `dist/spine-app-0.1.0.zip`; `unzip -l` zeigt die fünf Dateien; `git status` zeigt keine
  Artefakte.
- [ ] **Step 5: `docs/app.md`:** „Installing“ beginnt mit dem Zip für neue Nutzer und verweist für
  die Entwicklung auf `pip install '.[app]'`/`uv run`. Neuer Abschnitt „Installing from the zip“:
  was die Skripte tun (die fünf Schritte), Start über `Spine` in `~/Applications` bzw. im
  Startmenü, Update, Deinstallieren, Netz und Proxy (Ausweg aus Spec §8), git-Einzeiler; unter
  Windows ist `spine-app` ein GUI-Programm ohne Ausgabe im Terminal. Neuer Abschnitt „Building
  the zip“: `python3 tools/build_app_zip.py`, Version aus `pyproject.toml`, vor jeder Auslieferung
  hochzählen.
- [ ] **Step 6: Commit** — `feat(install): tools/build_app_zip.py builds spine-app-<version>.zip with the wheel, the installers and a guide`

---

### Task 6: Echter Durchlauf auf diesem Mac, Notizen, Spec-Vermerk

Kein Code, außer was der Durchlauf an Fehlern findet (dann zurück in den Task, der die Datei
besitzt, mit Test). Durchgeführt vom Koordinator, nicht von einem Subagenten, weil er Rückfragen
und Seiteneffekte auf dem Rechner verantwortet.

Wegwerf-Umgebung für jeden Schritt: `T=<scratchpad>/e2e home` (mit Leerzeichen),
`env -i HOME="$T" PATH=/opt/homebrew/bin:/usr/bin:/bin USER="$USER" TMPDIR="$TMPDIR" LANG=en_US.UTF-8 BROWSER=/usr/bin/true …`.
Kein `XDG_*`, kein `UV_*`; `BROWSER=/usr/bin/true` hält den echten Browser zu.

- [ ] **Step 1: Zip bauen und entpacken:** `python3 tools/build_app_zip.py --out-dir <scratch>/dist`,
  nach `<scratch>/zip ordner/` entpacken.
- [ ] **Step 2: Installieren:** `sh install.sh` in der Wegwerf-Umgebung. Erwartet: rc 0;
  `$T/.local/bin/spine-app`; `$T/Applications/Spine.app` mit gültiger `Info.plist`; die App läuft
  (`$T/Library/Application Support/spine/app.json`, `curl -s 127.0.0.1:<port>/health` antwortet
  mit `spine-app`); nichts unter dem echten `~/Applications`, `~/.local` oder im echten
  Instanz-Ordner geändert (Zeitstempel/Listing vorher und nachher vergleichen).
- [ ] **Step 3: Start über das Bündel:** `--quit`, dann
  `open --env HOME="$T" --env BROWSER=/usr/bin/true "$T/Applications/Spine.app"` → App läuft
  wieder unter `$T`; ein zweites `open` desselben Bündels → weiterhin ein Server (ein Prozess,
  `app.json` unverändert), der zweite Start übergibt (Log). Danach
  `lsregister -u "$T/Applications/Spine.app"`.
- [ ] **Step 4: Update:** `git archive HEAD` in einen Scratch-Ordner entpacken, dort einen
  Marker-Kommentar an `spine_app/__main__.py` anhängen und mit dem `tools/build_app_zip.py` dieser
  Kopie bauen (es baut das Repo, in dem es liegt). `sh install.sh` aus dem neuen Zip, während die
  App läuft → alte App beendet (`stopped` im Log), neue läuft, Marker in der installierten
  Fassung. Das Arbeitsverzeichnis des Zweigs bleibt unberührt.
- [ ] **Step 5: uv fehlt:** zweiter Wegwerf-`HOME`, `PATH=/usr/bin:/bin` → der offizielle
  uv-Installer läuft, Installation gelingt mit `$T2/.local/bin/uv`.
- [ ] **Step 6: Deinstallieren:** `sh install.sh --uninstall` in beiden Umgebungen → App beendet,
  `uv tool list` ohne `spine`, `Spine.app` weg, Instanz-Ordner steht.
- [ ] **Step 7: Windows-Notiz** im Notizordner der Sitzungsgruppe
  (`stufe-c-windows-pruefungen.md`): Kern-Testsuite unter Windows (`PYTHONUTF8`, Pfade, git,
  `fcntl`→`msvcrt`-Sperre), `core.autocrlf` (Arbeitskopien, aber auch: Checkout dieses Repos mit
  CRLF ändert nichts am Zip), ExecutionPolicy (GPO schlägt `-ExecutionPolicy Bypass`),
  SmartScreen/Mark-of-the-Web für `install.cmd` aus einer Mail oder einem Download, `Start-Process -Wait` mit
  dem uv-Trampolin, pythonw ohne Konsole (stdout/stderr `None`), `TerminateProcess` statt
  SIGTERM, Startmenü-Eintrag, Update bei laufender App (gesperrte Dateien), PowerShell-Parser.
- [ ] **Step 8: Spec-Vermerk** in §7 Zeile C: Stand, was auf dem Mac geprüft ist, was unter
  Windows offen ist (Verweis auf die Notiz nicht ins Repo, nur die offenen Punkte in Kurzform).
  Commit `docs(spec): Stufe C der lokalen App auf macOS geprüft; Windows-Prüfungen offen`.
