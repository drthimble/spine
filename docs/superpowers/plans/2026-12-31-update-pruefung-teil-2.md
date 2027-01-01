# Dr.Thimble auf einen Klick aktualisieren (Teil 2): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Klick in Spine lädt das neue Zip, sichert die Daten, installiert alle drei Apps und stellt bei einem Fehler den alten Stand wieder her.

**Architecture:** Spine bereitet alles vor, solange es läuft (laden, prüfen, Pfade sammeln), und schreibt einen Auftrag. Ein Helfer aus einer einzigen Datei, nur Standardbibliothek, läuft losgelöst mit uvs Python: Er beendet die Apps, sichert, ruft den Installer des Zips, prüft und setzt sonst zurück. Jeder Installer legt sich selbst in Spines Instanz ab, damit der Rückweg immer bereitliegt.

**Tech Stack:** Python ≥ 3.14, Standardbibliothek; Flask, Jinja, htmx; POSIX-sh, Windows PowerShell 5.1; uv ≥ 0.13; pytest, ruff.

**Spec:** [2026-12-31-update-pruefung-design.md](../specs/2026-12-31-update-pruefung-design.md), Abschnitte „Aktualisieren“, „Sicherung“, „Sicherheit“. Setzt [Teil 1](2026-12-31-update-pruefung-teil-1.md) voraus. Beide Teile werden nur zusammen veröffentlicht.

## Global Constraints

- Reihenfolge des Helfers: Spine beenden, dann Thalamus und Colliculus, sichern, installieren, prüfen, sonst zurücksetzen. Ohne vollständige Sicherung wird nichts installiert.
- `updates/backup/` ersetzt erst ein geglücktes Update; bis dahin heißt die neue Sicherung `updates/backup-new/`.
- Ohne SHA-256-Summe von GitHub kein Update.
- Der Helfer importiert nichts außer der Standardbibliothek und nichts aus Spine. Er läuft mit `sys._base_executable -I`, nie mit dem Python aus Spines Umgebung.
- Keine Zeitgrenze für den Installer. Bis zu 60 Sekunden warten, bis Spine antwortet.
- `updates/` und alles darin ist nur für das eigene Konto lesbar (0o700, POSIX).
- `install.ps1` und `install.cmd` bleiben ASCII und laufen unter PowerShell 5.1.
- Kein Test berührt echte Instanzen, echte uv-Werkzeuge, das Startmenü oder `~/Applications`.
- Oberfläche in `en.toml` und `de.toml`; Code, Doku, Changelog auf Englisch, keine privaten Beispiele. `base.css` und die anderen gemeinsamen Dateien bleiben unberührt.
- Tests in Spine und Colliculus: `uv run --all-extras pytest -q`, in Thalamus `uv run pytest -q`, in Dr.Thimble `uv run --with pytest pytest -q`; überall `uvx ruff check`. Kein Push ohne das Ja des Nutzers.

## Was vorher getestet wurde (31.12., uv 0.14.0, macOS)

- Eine App vom Shortcut hat nur den kurzen System-PATH. Ein uv von Homebrew findet `install.sh` darin nicht und lüde ein zweites. Darum sucht er auch in den Ordnern von Homebrew (Task 4).
- Ein Fehler am Ende von `uv tool install --force` entfernt die alte App. Die alte Version ließ sich danach **ohne Netz** aus uvs Cache wieder installieren.
- `sys._base_executable` liegt außerhalb der Umgebung und kann `sqlite3`.

## Review Focus

1. Der Rechner geht mitten im Austausch aus: Beim nächsten Start sagt Spine, was war, und nennt den Befehl zurück; ein neues Update ist gesperrt (Task 6, 8).
2. Die neue Version installiert sich, startet aber nicht: Programme **und** Daten sind danach wieder die alten (Task 6).
3. Die Platte ist beim Sichern oder Zurücklegen voll: Das Original bleibt, wie es war (Task 5).
4. Home-Wiki oder Datenbank liegen außerhalb der Instanz, `spine.toml` ist ein Link: Gesichert und zurückgelegt wird das Ziel, der Link bleibt (Task 1, 5).
5. Builds sind gemischt (nur eine App von Hand erneuert). Ein Entwickler-Build bekommt schon in Teil 1 keine Karte; hier geht es um ein Release, in dem eine App ausgetauscht wurde: kein Knopf-Update, das beim Zurücksetzen etwas anderes herstellen würde als vorher (Task 7).

## Formate

**`--backup-list`** (stdout, ein JSON-Objekt, nach ASCII maskiert, rc 0; legt nichts an, auch ohne Instanz):

```json
{"version": 1, "build": "26l30o11", "databases": ["/…/spine.db"], "files": ["/…/spine.toml"], "folders": ["/…/secrets"]}
```

Absolute Pfade, nur was es gibt. `build` ist `null` ohne Build. Fehler: rc 2, Grund auf stderr.

**`updates/`** in Spines Instanz:

| Pfad | Inhalt |
|---|---|
| `installer/` | Dateien des zuletzt installierten Zips, dazu `build.txt` |
| `new/` | geladenes Zip, entpackter Ordner, `plan.json`, `update_helper.py`; nach dem Ende gelöscht |
| `backup-new/`, `backup/` | `manifest.json`, Kopien je App, `installer/`, `update_helper.py`, `RESTORE.txt` |
| `state.json` | Stand und Ergebnis |

**`state.json`:** `status` (`running`, `updated`, `restored`, `aborted`, `failed`), `step` (`quit`, `backup`, `install`, `check`, `restore`), `error`, `from`, `to`, `at`, `restore` (der Befehl zurück als Liste seiner Teile; die Anzeige setzt ihn für das Terminal des Systems zusammen: `shlex.join`, unter Windows `subprocess.list2cmdline`). Der Helfer hält, solange er läuft, die Sperre `updates/helper.lock` (`helper_runs(updates)`). `running` bei freier Sperre heißt unterbrochen: bei `quit` und `backup` wie `aborted`, sonst wie `failed`.

---

### Task 1: Spines Liste (`spine`)

**Files:**
- Create: `spine_app/backup_list.py`
- Modify: `spine_app/launcher.py` (`--backup-list` in der Gruppe von `--quit`)
- Test: `tests/test_app_backup_list.py` (neu)

**Interfaces:**
- Consumes: `spine.backup_config.config_files`, `spine.config.home_wiki`, `spine_app.queries.ssot.load_checked`, `spine_app.version`.
- Produces: `backup_list(instance: Instance) -> dict` (Format oben), `class ListError(Exception)`, `LEFT: frozenset[str]` (Namen im Instanzordner, die bewusst fehlen: `archive`, `knowledge`, `logs`, `updates`, `backup-tmp`, `restore`, `app.json`, `app.lock`).

- [ ] **Step 1: Tests schreiben**

```python
def test_the_list_names_what_an_instance_keeps(complete_instance):
    inst = complete_instance        # home wiki, two wikis, tags, a prompt, a language pack, secrets
    found = backup_list(inst)
    assert found["version"] == 1
    assert found["databases"] == [str(inst.home / "spine.db")]
    assert found["files"][0] == str(inst.config_path)
    assert {Path(p).name for p in found["files"]} >= {"spine.toml", "tags.txt", "prompt.md", "chat.md"}
    assert found["folders"] == [str(inst.home / "secrets"), str(inst.home / "wikis")]


def test_nothing_in_an_instance_is_forgotten(complete_instance):
    inst = complete_instance
    listed = [Path(p) for kind in ("databases", "files", "folders") for p in backup_list(inst)[kind]]
    for entry in inst.home.iterdir():
        name = entry.name.removesuffix("-wal").removesuffix("-shm")
        known = name in LEFT or any(p == entry.with_name(name) or entry in p.parents for p in listed)
        assert known, f"{entry.name}: keep it (backup_list) or leave it out on purpose (LEFT)"
```

Weitere Tests, je mit dieser Aussage:
- `test_a_home_wiki_and_a_database_elsewhere_are_listed`: Beide absoluten Pfade stehen drin, das Wiki in `folders`.
- `test_a_config_that_is_a_link_is_listed_by_its_target`: `files[0]` ist das Ziel.
- `test_an_unusable_config_is_an_error`: `ListError`, denn die Datenbank ist dann unbekannt.
- `test_the_command_prints_one_ascii_json_object_and_creates_nothing`: `launcher.main(["--backup-list"])` ohne Instanz: rc 0, leere Listen, Ordner fehlt weiterhin. Mit einem Ordner `Gärten` bleibt stdout ASCII.

- [ ] **Step 2: Laufen lassen.** Run: `uv run --all-extras pytest -q tests/test_app_backup_list.py`. Expected: FAIL, Modul fehlt.
- [ ] **Step 3: Umsetzen.** Pfade auflösen (`Path.resolve()`). Dateien, die `config_files` als `outside` nennt, gehen als Warnung ins Log.
- [ ] **Step 4: Laufen lassen**, dazu `tests/test_app_launcher.py`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): spine-app --backup-list names what an update must save`

---

### Task 2: Thalamus' Liste (`thalamus`)

**Files:**
- Create: `src/thalamus/app/backup_list.py`
- Modify: `src/thalamus/cli.py`, `src/thalamus/app/launcher.py` (`main(..., backup_list: bool = False)`), `docs/app.md`, `CHANGELOG.md`
- Test: `tests/app/test_backup_list.py` (neu)

**Interfaces:**
- Produces: `thal app --backup-list` (auch als `thalamus app --backup-list`); `backup_list(instance) -> dict`; `LEFT = {"data", "logs", "app.json", "app.lock"}`. Gelistet: `thalamus.db`; `thalamus.toml`; `secrets`.

- [ ] **Step 1: Tests schreiben**: dieselben vier Aussagen wie in Task 1 (Inhalt, nichts vergessen, Link, legt nichts an). „Nichts vergessen“ prüft den Ordner, nachdem der Test des Launchers die App einmal wirklich gestartet und beendet hat. Eine kaputte `thalamus.toml` ist hier **kein** Fehler: Keiner der Pfade hängt an ihr.
- [ ] **Step 2: Laufen lassen.** Run: `uv run pytest -q tests/app/test_backup_list.py`. Expected: FAIL.
- [ ] **Step 3: Umsetzen.** `data/` bleibt draußen: Kopien, Suchindex und Aufrufprotokoll; ein nicht gepushter Commit in `<wiki>.write` würde beim nächsten Schreiben ohnehin verworfen.
- [ ] **Step 4: Alle Tests.** Run: `uv run pytest -q && uvx ruff check`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): thal app --backup-list names what an update must save`

---

### Task 3: Colliculus' Liste (`colliculus`)

Stand am 31.12.: `develop` ist 0456962, gleich dem Server und sauber. Gearbeitet wird in einem eigenen Worktree davon: `git worktree add ../worktrees-colliculus/backup-list -b feature/backup-list origin/develop`; das Haupt-Checkout bleibt unberührt.

**Files:**
- Create: `colliculus_app/backup_list.py`
- Modify: `colliculus_app/cli.py`, `colliculus_app/launcher.py`, Doku und `CHANGELOG.md` wie in Task 2
- Test: `tests/test_app_backup_list.py` (neu)

**Interfaces:**
- Produces: `colli app --backup-list`; `backup_list(instance) -> dict`; `LEFT = {"logs", "app.json", "app.lock"}`. Gelistet: `colliculus.db`; `colliculus.toml`; `secrets`, `taste`. Der Build kommt aus den Metadaten von `drthimble-colliculus`, denn `__version__` hat keinen.

- [ ] **Step 1: Tests** wie in Task 2, dazu: Fehlt `taste/` (nie eine Antwort), steht es nicht in der Liste.
- [ ] **Step 2: Laufen lassen.** Expected: FAIL.
- [ ] **Step 3: Umsetzen.**
- [ ] **Step 4: Alle Tests.** Run: `uv run --all-extras pytest -q && uvx ruff check`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): colli app --backup-list names what an update must save`

---

### Task 4: Der Installer legt sich ab (`drthimble`)

**Files:**
- Modify: `installer/install.sh`, `installer/install.ps1`
- Test: `tests/test_install_sh.py`, `tests/test_install_windows.py`, `tests/test_install_windows_run.py`

**Interfaces:**
- Produces: `<Spines Instanz>/updates/installer/` mit den drei Wheels, drei `*-constraints.txt`, `install.sh`, `install.ps1`, `install.cmd`, `README.txt`, vier Icons, soweit sie im Zip liegen; `build.txt` (Build, eine Zeile).
- Produces: `install.sh` findet ein uv auch in `/opt/homebrew/bin`, `/usr/local/bin` und `/home/linuxbrew/.linuxbrew/bin`, nach den Ordnern des offiziellen Installers. Die drei stehen in einer Variable am Anfang (`uv_more_folders`), die das Kit der Tests durch einen eigenen Ordner ersetzt: Sonst fände ein Test das echte uv dieses Rechners. Windows braucht das nicht: Dort haben Apps den PATH des Kontos.

- [ ] **Step 1: Tests schreiben**

```python
def kept(kit) -> Path:
    base = kit.home / ("Library/Application Support" if sys.platform == "darwin" else ".local/share")
    return base / "spine" / "updates" / "installer"


def test_an_install_keeps_its_own_files_for_the_way_back(kit):
    assert kit.run().returncode == 0
    names = {p.name for p in kept(kit).iterdir()}
    assert {WHEEL, THALAMUS_WHEEL, COLLICULUS_WHEEL, *CONSTRAINTS, "install.sh", "build.txt"} <= names
    assert (kept(kit) / "build.txt").read_text() == f"{BUILD}\n"
    assert stat.S_IMODE(kept(kit).parent.stat().st_mode) == 0o700


def test_the_next_install_replaces_them(kit):
    kit.run()
    (kept(kit) / "drthimble_spine-1.0.0+25a01a00-py3-none-any.whl").write_bytes(b"")
    assert kit.run().returncode == 0
    assert len(list(kept(kit).glob("drthimble_spine-*.whl"))) == 1


def test_the_kept_installer_can_be_run_itself(kit):
    kit.run()
    assert kit.run(script=str(kept(kit) / "install.sh")).returncode == 0
    assert (kept(kit) / WHEEL).is_file()
```

Dazu:
- `test_a_failed_install_keeps_the_former_installer`: uv scheitert, `installer/` ist unverändert.
- `test_an_installer_that_cannot_be_kept_does_not_fail_the_install`: `updates` ist eine Datei: rc 0, eine Zeile mit dem Grund.
- `test_a_uv_from_homebrew_is_found_without_path`: uv nur im Ordner aus `uv_more_folders`, nicht auf PATH: Es wird benutzt, `curl` nicht gerufen. Ein weiterer Test hält die drei echten Ordner fest.
- `test_uninstall_removes_the_kept_installer_and_no_backup`: `installer/` weg, `updates/backup/` bleibt.
- Windows: Textprüfungen wie die vorhandenen; der echte Lauf prüft Inhalt, `build.txt` und nach `-Uninstall` das Fehlen.

- [ ] **Step 2: Laufen lassen.** Run: `uv run --with pytest pytest -q tests/test_install_sh.py`. Expected: FAIL.
- [ ] **Step 3: Umsetzen.** `keep_installer` in `run_install` nach `make_bundle` und **vor** `start_app`; `Save-Installer` an derselben Stelle. Nach `installer.new` kopieren, dann tauschen. Nur die Dateien aus der Liste kopieren, nie den ganzen Ordner: Jemand kann das Zip in „Downloads“ entpackt haben. Läuft das Skript aus `installer/` selbst, nichts tun.
- [ ] **Step 4: Alle Tests.** Run: `uv run --with pytest pytest -q && uvx ruff check`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(installer): keep the installer beside Spine's data for the way back`

---

### Task 5: Sichern und zurücklegen (`spine`)

**Files:**
- Create: `spine_app/update_helper.py`
- Test: `tests/test_app_update_helper.py` (neu)

**Interfaces:**
- Produces:
  - `plan`: dict aus `plan.json` mit `version`, `from` (`{app: build}`), `to`, `updates` (Ordner), `installer` (neuer Ordner), `programs` (`{"spine": …, "thalamus": …, "colliculus": …}`), `lists` (`{app: --backup-list}`)
  - `back_up(plan: dict, folder: Path) -> None`
  - `restore_data(folder: Path) -> None`
  - `class StepFailed(Exception)`

- [ ] **Step 1: Tests schreiben**

```python
def test_a_round_trip_brings_back_every_byte(tmp_path, plan):
    before = snapshot(tmp_path / "data")            # {path: bytes, mode}, links as links
    back_up(plan, tmp_path / "backup")
    spoil(tmp_path / "data")                        # new table, changed toml, a deleted wiki, new files
    restore_data(tmp_path / "backup")
    assert snapshot(tmp_path / "data") == before


def test_a_database_with_an_open_wal_is_copied_whole(tmp_path, plan):
    con = sqlite3.connect(tmp_path / "data" / "spine.db")
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("INSERT INTO chats VALUES ('last')")
    con.commit()                                    # still in the -wal, the connection stays open
    back_up(plan, tmp_path / "backup")
    con.close()
    [copy] = (tmp_path / "backup" / "spine").glob("*spine.db")
    assert ("last",) in sqlite3.connect(copy).execute("SELECT * FROM chats").fetchall()


def test_a_copy_that_fails_leaves_the_data_as_they_were(tmp_path, plan, monkeypatch):
    back_up(plan, tmp_path / "backup")
    spoil(tmp_path / "data")
    spoilt = snapshot(tmp_path / "data")
    monkeypatch.setattr(update_helper, "_copy", full_disk_at_the_third_call)
    with pytest.raises(StepFailed):
        restore_data(tmp_path / "backup")
    assert snapshot(tmp_path / "data") == spoilt


def test_the_helper_needs_nothing_but_the_standard_library():
    tree = ast.parse(Path(update_helper.__file__).read_text(encoding="utf-8"))
    names = {(n.module or "") if isinstance(n, ast.ImportFrom) else a.name
             for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert {name.partition(".")[0] for name in names} <= sys.stdlib_module_names
```

`snapshot` lässt `-wal` und `-shm` aus und vergleicht Datenbanken über `iterdump`. Dazu:
- `test_a_damaged_database_stops_the_backup`: `StepFailed` nennt die Datei.
- `test_a_restore_that_was_cut_off_can_be_run_again`: Reste `*.update-aside` stören nicht, das Ergebnis stimmt.
- `test_wiki_links_and_git_folders_come_back_as_they_were`: Links bleiben Links, `git status` ist leer.
- `test_the_backup_is_the_users_alone` (POSIX).

- [ ] **Step 2: Laufen lassen.** Run: `uv run --all-extras pytest -q tests/test_app_update_helper.py`. Expected: FAIL.
- [ ] **Step 3: Umsetzen**
  - Kopien heißen `<app>/<laufende Nummer>-<Name>`; `manifest.json` ordnet sie Art und Zielpfad zu und wird zuletzt geschrieben: Ohne sie gilt die Sicherung als unvollständig.
  - Datenbanken: SQLites Backup-Funktion, `journal_mode=DELETE`, dann `PRAGMA quick_check`. Ordner: `copytree(symlinks=True)`.
  - Zurücklegen: je Eintrag das Vorhandene (bei Datenbanken samt `-wal`, `-shm`, `-journal`) zu `<Name>.update-aside` umbenennen, dann kopieren. Scheitert ein Eintrag, alle zurückbenennen. Erst am Ende die Reste löschen. Liegt schon ein `.update-aside` von einem abgebrochenen Lauf da, vorher löschen: Maßgeblich ist die Sicherung.
  - Umbenennen unter Windows bis zu 10 Sekunden wiederholen, solange eine Datei noch offen ist.
- [ ] **Step 4: Laufen lassen.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(update): copy the data of all three apps and put them back`

---

### Task 6: Der Ablauf des Helfers (`spine`)

**Files:**
- Modify: `spine_app/update_helper.py`
- Test: `tests/test_app_update_run.py` (neu), `tests/fake_update.py` (neu: falsche Apps und Installer)

**Interfaces:**
- Produces:
  - `main(argv) -> int` mit `update <plan.json>` und `restore <Sicherungsordner>`; rc 0 bei `updated` oder geglücktem `restore`, sonst 1
  - `installer_command(folder: Path) -> list[str]`: `/bin/sh install.sh`, unter Windows `powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1` (nicht `install.cmd`, das auf eine Taste wartet)
  - `WAIT = 60.0`; `helper_runs(updates: Path) -> bool`

- [ ] **Step 1: Tests schreiben**

`fake_update` stellt drei Programme bereit, die `--quit`, `--url` und `--backup-list` beantworten und jeden Aufruf notieren, sowie Installer, die deren Build umschreiben. Per Schalter scheitern sie an einer Stelle.

```python
def test_an_update_that_works(world):
    assert world.run() == 0
    assert world.calls[:3] == ["spine-app --quit", "thalamus app --quit", "colli app --quit"]
    assert world.builds() == {"spine": NEW, "thalamus": NEW, "colliculus": NEW}
    assert world.state()["status"] == "updated"
    assert (world.updates / "backup" / "manifest.json").is_file()
    assert not (world.updates / "backup-new").exists() and not (world.updates / "new").exists()


@pytest.mark.parametrize("fault", ["installer_fails", "installer_removes_the_apps",
                                   "spine_does_not_answer", "one_app_keeps_the_old_build",
                                   "thalamus_does_not_start"])
def test_whatever_fails_the_former_state_is_back(world, fault):
    before = world.snapshot()
    world.fault(fault, spoils_data=True)
    assert world.run() == 1
    assert world.snapshot() == before and set(world.builds().values()) == {OLD}
    assert world.state()["status"] == "restored" and world.state()["error"]
    assert world.spine_runs()
    assert world.former_backup_untouched() and not (world.updates / "backup-new").exists()


@pytest.mark.parametrize("fault, step", [("spine_does_not_quit", "quit"),
                                         ("thalamus_does_not_quit", "quit"),
                                         ("database_is_damaged", "backup")])
def test_nothing_is_installed_without_a_backup(world, fault, step):
    world.fault(fault)
    assert world.run() == 1
    assert "install" not in " ".join(world.calls)
    assert (world.state()["status"], world.state()["step"]) == ("aborted", step)
    assert world.spine_runs()


def test_a_restore_that_fails_too_keeps_the_backup(world):
    world.fault("installer_removes_the_apps")
    world.fault("old_installer_fails")
    assert world.run() == 1
    state = world.state()
    assert state["status"] == "failed" and "restore" in state["restore"]
    assert (world.updates / "backup-new" / "manifest.json").is_file()
    # What the message says to run works once the cause is gone.
    world.clear("old_installer_fails")
    assert subprocess.run(state["restore"], check=False).returncode == 0
    assert set(world.builds().values()) == {OLD} and world.state()["status"] == "restored"
```

Dazu:
- `test_a_second_helper_changes_nothing`: Solange einer läuft, endet der zweite mit rc 1; die Sperre fällt mit dem Prozess.
- `test_a_later_restore_from_backup`: `restore updates/backup` nach einem geglückten Update stellt Programme und Daten her und lässt `backup/` stehen.
- `test_restore_txt_names_the_folder_it_lies_in`: nach dem Umbenennen in `backup/` stimmt der Pfad.

- [ ] **Step 2: Laufen lassen.** Expected: FAIL.
- [ ] **Step 3: Umsetzen**
  - Prüfen: `spine-app --url` alle 0,5 Sekunden bis rc 0 oder `WAIT`; dann `--backup-list` jeder App, `build` gleich `to`.
  - Zurücksetzen: `--quit` für jedes Programm, das es noch gibt; `restore_data`; alter Installer aus `backup-new/installer/`; dieselbe Prüfung mit dem alten Build.
  - Bei `aborted` und wenn Spine nicht läuft: `spine-app` losgelöst starten.
  - Alles, auch die Ausgabe der Installer, nach `logs/update.log`, zu Beginn geleert. `state.json` über Temp-Datei und `os.replace`.
  - Befehl zurück: `"<Python des Helfers>" "<Sicherung>/update_helper.py" restore "<Sicherung>"`. Vor dem Installieren in `state.json` und `RESTORE.txt` schreiben, damit er auch nach einem Stromausfall dasteht.
- [ ] **Step 4: Laufen lassen.** Expected: PASS, auch unter Windows in der CI.
- [ ] **Step 5: Commit** `feat(update): install the new version, or bring the former one back`

---

### Task 7: Vorbereiten in Spine (`spine`)

**Files:**
- Create: `spine_app/update_prepare.py`
- Test: `tests/test_app_update_prepare.py` (neu)

**Interfaces:**
- Consumes: `Release.zip_url`, `Release.sha256`, `Release.size` (Teil 1), `HttpsOnly`, `Runner.hold`, `Companion.find`, `companions._spawn_detached`.
- Produces:
  - `can_update(instance: Instance, build: str, release: Release) -> bool`: Standardinstanz, `release.sha256` da, `installer/build.txt` gleich `build`, kein ungeklärter Fehlschlag, kein laufender Helfer. Ohne Aufruf eines Programms.
  - `read_result(updates: Path) -> Result | None`; `Result(status, step, error, restore, new, old, at)`, `status` wie oben oder `interrupted`; `clear_result(updates: Path)`
  - `class Update` mit `start(release)`, `step: str`, `error: PrepareError | None`; einer je App in `AppState`
  - `class PrepareError(Exception)` mit `code`: `download`, `checksum`, `zip`, `space`, `builds`, `list`, `write`, dazu `detail`

- [ ] **Step 1: Tests schreiben**

Ein nachgestelltes `urlopen` liefert das Zip; `spawn` ist ersetzt und schreibt nur mit.

- `test_everything_is_ready_before_the_helper_starts`: `plan.json` hat alle Felder; `new/update_helper.py` ist byte-gleich mit dem Modul; `new/` enthält alle Dateien aus `update_data.HELPERS`; gestartet wird `[sys._base_executable, "-I", …, "update", …]`; `backup-new/` gibt es noch nicht.
- `test_a_wrong_checksum_stops`, `test_a_download_cut_short_stops`: `checksum` beziehungsweise `download`, kein Helfer, `new/` ist weg.
- `test_a_zip_that_leaves_its_folder_is_refused`, parametrisiert mit `../x`, `/x`, `C:\\x`, `DrThimble-x/../../y`, einem Link-Eintrag und einem zweiten Ordner auf oberster Ebene: `zip`, außerhalb liegt nichts.
- `test_too_little_space_stops`: Bedarf ist das Doppelte der Sicherung plus 200 MB (Zurücklegen braucht beides nebeneinander).
- `test_mixed_builds_stop`: Colliculus trägt einen anderen Build als der abgelegte Installer: `builds`, beide genannt.
- `test_a_run_and_an_update_exclude_each_other`: Während eines Laufs `Busy`; während des Updates ist „Jetzt aktualisieren“ (Chats) abgelehnt.
- `test_the_hold_ends_when_the_helper_gives_up`: Endet der Helfer, während Spine noch läuft, geht die Übersicht wieder normal.
- `test_the_result_of_a_helper_that_died`: `running` bei freier Sperre: `quit` → `aborted`, `install` → `interrupted`; bei gehaltener Sperre → `running`.
- `test_can_update`, parametrisiert über jede der fünf Bedingungen.

- [ ] **Step 2: Laufen lassen.** Expected: FAIL.
- [ ] **Step 3: Umsetzen.** Reihenfolge: Listen und Builds, Platz, dann erst laden; so scheitert das Billige zuerst. In Blöcken laden, höchstens `release.size` Bytes, höchstens 200 MB. Jede `PrepareError` räumt `new/` weg.
- [ ] **Step 4: Laufen lassen.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(update): download and check everything while Spine still runs`

---

### Task 8: Knopf, Wartseite und Ergebnis (`spine`)

**Files:**
- Modify: `spine_app/web/release.py`, `_release.html`, `spine_app/web/state.py`, `static/app.js`, `static/app.css`, `_settings_data.html` (Ort der Sicherung), `en.toml`, `de.toml`
- Create: `spine_app/web/templates/release_update.html`, `_release_step.html`
- Test: `tests/test_app_release.py`

**Interfaces:**
- Produces: `POST /release/update`, `GET /release/progress` (Seite), `GET /release/step` (Teil, htmx jede Sekunde), `POST /release/seen`.

- [ ] **Step 1: Tests schreiben**

- `test_the_button_replaces_the_download`: Mit `can_update` steht das Formular da und der Text `how` nicht; ohne ist es umgekehrt. „Alle Änderungen ↗“ steht immer da.
- `test_the_button_is_locked_during_a_run`: gesperrt, mit Grund im `title`.
- `test_the_card_says_which_apps_stay_off`: Schalter von Thalamus aus: der Satz `stays_off` nennt Thalamus; beide an: kein Satz.
- `test_a_click_leads_to_the_steps`: 303 auf `/release/progress`; der Teil nennt den Schritt; nach dem Start des Helfers trägt er `data-update-wait` und fragt nicht mehr über htmx.
- `test_the_waiting_page_knows_the_way_back_from_the_start`: Der verborgene Block `data-update-stuck` nennt das Protokoll und wo `state.json` den Befehl zurück und die Sicherung nennt. Einen Befehl gibt es erst ab dem Installieren; vorher ist nichts verändert, und das sagt der Block auch.
- `test_a_preparation_that_fails_says_nothing_was_changed`: je `code` ein Text, zurück zur Übersicht.
- `test_the_result_stands_on_the_overview_until_seen`, parametrisiert über `updated`, `restored`, `aborted`, `failed`, `interrupted`: richtige Überschrift, Fehler maskiert, Befehl nur bei den letzten beiden. Nach `POST /release/seen` weg. Bei `failed` und `interrupted` gibt es bis dahin keinen Update-Knopf.
- `test_the_new_spine_waits_for_the_helper`: Steht `state.json` noch auf `running` (der Installer startet Spine, bevor der Helfer fertig geprüft hat), zeigt die Karte `finishing` und fragt jede Sekunde nach, bis das Ergebnis da ist.
- `test_a_foreign_page_cannot_start_an_update`: ohne `OWN` 403.

- [ ] **Step 2: Laufen lassen.** Expected: FAIL.
- [ ] **Step 3: Umsetzen.** `app.js`: Steht `data-update-wait` auf der Seite, jede Sekunde `/health` fragen. War Spine weg und antwortet wieder, zur Übersicht. Nach zehn Minuten ohne Antwort `data-update-stuck` zeigen und weiter fragen. Die Seite lädt dabei nichts nach.

Texte, Abschnitt `[release]` (zusätzlich zu Teil 1):

| Schlüssel | en | de |
|---|---|---|
| `update` | Update Dr.Thimble | Dr.Thimble aktualisieren |
| `effect` | Stops all three apps for a moment. Your data are backed up first. | Beendet kurz alle drei Apps. Deine Daten werden vorher gesichert. |
| `stays_off` | {names} will not start again by itself: its switch in Spine is off. | {names} startet danach nicht von selbst: Der Schalter in Spine ist aus. |
| `waiting` | Dr.Thimble is being updated. Leave this page open; Spine opens again by itself. | Dr.Thimble wird aktualisiert. Lass diese Seite offen; Spine öffnet sich von selbst wieder. |
| `stuck` | This takes longer than it should. The log says why. This command brings the former version back: | Das dauert länger als gedacht. Das Protokoll sagt, warum. Dieser Befehl holt die alte Version zurück: |
| `finishing` | The update is being checked … | Das Update wird noch geprüft … |
| `updated` | Updated to {new}. | Aktualisiert auf {new}. |
| `restored` | The update did not work. The former version is back, with your data as they were. | Das Update hat nicht geklappt. Die alte Version ist wieder da, mit deinen Daten wie zuvor. |
| `aborted` | The update did not start. Nothing was changed. | Das Update hat nicht begonnen. Es wurde nichts verändert. |
| `failed` | The update did not work, and the former version could not be brought back completely. Your backup is safe. This command tries again: | Das Update hat nicht geklappt, und die alte Version ließ sich nicht ganz zurückholen. Deine Sicherung ist unversehrt. Dieser Befehl versucht es noch einmal: |
| `interrupted` | The update was interrupted. This command brings the former version back: | Das Update wurde unterbrochen. Dieser Befehl holt die alte Version zurück: |
| `seen` | OK | OK |

Schritte und Vorbereitungsfehler bekommen je einen Satz im selben Ton unter `[release.steps]` und `[release.errors]`.

- [ ] **Step 4: Alle Tests.** Run: `uv run --all-extras pytest -q -n auto && uvx ruff check`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): update Dr.Thimble with one click`

---

### Task 9: Doku (alle vier Repos)

- [ ] **Step 1: `drthimble`.** `docs/contract.md`: `--backup-list`, `updates/installer/` mit `build.txt`, `SHA-256` aus GitHubs Antwort; der Satz „instance folders, which the installers name and never touch“ bekommt diese Ausnahme. `README.md`: **Update** (Knopf, Zurücksetzen, von Hand ohne Sicherung), **Network**, **Uninstall** (die Sicherung bleibt und enthält Schlüssel). `installer/README.txt`, `CHANGELOG.md`.
- [ ] **Step 2: `spine`.** Neue Seite `docs/update.md`: was gesichert wird und was nicht, wo es liegt, der Weg zurück, „hilft nicht gegen einen Plattendefekt“, Schlüsseldateien außerhalb der Instanz sind nicht dabei. Verweise aus `app.md`, `app-settings.md`, `app-daily-work.md`, `backup.md`, `install.md`, `architecture.md`; `CHANGELOG.md`.
- [ ] **Step 3: Commits** `docs: updating with one click`

---

### Task 10: Echte Durchläufe

- [ ] **Step 1: Windows in der CI (`drthimble`).** `test_install_windows_run.py`: zweites Zip mit höherem Build und den winzigen Wheels, `update_helper.py` aus einem Checkout von Spine (Schritt im Workflow). Einmal gut, einmal mit einem Wheel ohne `entry_points.txt`, danach ist der alte Stand da.
- [ ] **Step 2: macOS von Hand.** Zwei echte Zips aus den Feature-Branches (`build_zip.py --build`, sonst gelten sie als Entwickler-Builds), Wegwerf-`HOME`, eigene Ports für alle drei Apps, eine Kopie nie der echten Instanz, sondern der Demo-Daten (`demo/`). Der Server mit dem Release ist nachgestellt.
  1. Gutes Update: alle drei Builds neu, Chats, Wikis und Tokens unverändert.
  2. Zip, dessen Spine beim Start abstürzt: alter Stand, Meldung auf der Übersicht.
  3. Helfer mitten im Installieren beenden (`kill -9`): Spine von Hand starten, Meldung und Befehl prüfen, Befehl ausführen.
  4. Netz während des Installierens aus: alter Stand aus dem Cache.
- [ ] **Step 3:** Ergebnis der vier Läufe dem Nutzer zeigen. Erst danach fragen, ob nach `develop` gemergt wird.
