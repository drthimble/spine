# Sicherung aus drei Teilen – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** `spine backup`/`spine restore` sichern und stellen wieder her: Datenbank, Home-Wiki (Dateistand ohne `.git`) und Konfiguration (`spine.toml` mit den Dateien, die sie nennt, ohne Schlüssel). Beim Sichern wie beim Wiederherstellen werden die Teile gewählt.

**Architektur:** Die Sicherung ist ein Zip mit dem Stempel `backup.json`. Für jeden Teil gibt es ein eigenes Modul neben `spine/backup.py`, das den Teil sammelt, prüft, als Vorschau beschreibt und wiederherstellt. Ein Orchestrierungsmodul prüft zuerst alle gewählten Teile und stellt sie dann in der Reihenfolge config → db → wiki wieder her. Die CLI druckt wie heute Zeilen, die die App 1:1 anzeigt. In der App kommen Haken beim Download und in der Vorschau dazu.

**Tech Stack:** Python 3.12, `zipfile`, `sqlite3`, git über `spine/wiki/git.py`, Flask + Jinja (server-gerendert, wenig JS), TOML-Kataloge `spine_app/i18n/{de,en}.toml`, pytest.

**Spec:** [`docs/superpowers/specs/2026-11-19-v2-sicherung-design.md`](../specs/2026-11-19-v2-sicherung-design.md). Beide Dokumente werden gelesen; der Plan argumentiert von der Spec aus.

## Global Constraints

- Volle Suite: `uv run --extra app --with pytest pytest -q`. Ohne `--with pytest` werden die App-Tests still übersprungen.
- Pre-v1: keine Kompatibilität mit der nackten `.db`, keine Migrationshinweise im Repo. `restore` weist eine nackte `.db` laut ab (`restore.not_a_backup`).
- Das SSOT-Schema bleibt unangetastet: keine neuen Tabellen oder Spalten.
- **Nie ein Remote:** kein Push, kein Klonen, kein Forge-Aufruf in diesem Feature.
- **Nie ein Schlüssel im Zip:** `api_key_file`, `token_file` und `token_env`/`api_key_env` werden nie gelesen oder gepackt.
- Teilnamen genau `db`, `wiki`, `config` (Konstante `PARTS = ("db", "wiki", "config")`). Zip-Namen `spine.db`, `home/<pfad>`, `config/spine.toml`, `config/<pfad>`, Stempel `backup.json` mit `{"format": 1, "created": "<UTC ISO>", "parts": [...], "files": {"wiki": n, "config": n}}`.
- Commit-Texte im Home-Wiki genau `State before restore` und `Restore from backup <created>`.
- Kopien vor dem Ersetzen tragen das Suffix `REPLACED_SUFFIX = ".before-restore"` (aus `spine/backup.py`).
- Download-Name `spine-<JJJJ-MM-TT>.zip`. Das App-Upload heißt `upload.zip`. Die Upload-Grenze bleibt.
- Fehler laut: Ein unbekannter Teilname und ein `--only`-Teil, der nicht im Zip ist, ergeben rc 2, ohne dass sich etwas ändert.
- Codierte Meldungen (`spine.messages`): Jeder neue Code bekommt einen englischen Text im Kern und einen DE/EN-Text unter `core.*` in den Katalogen, wenn die App ihn zeigt. `tests/test_app_i18n.py` prüft, dass beide Kataloge dieselben Schlüssel haben.
- Subagenten: Modell opus, nach jeder Task ein Prüfer (opus), der den Diff liest, bevor die nächste Task beginnt.

## Review Focus

1. **Ein gelöschter Chat steckt im Zip als Chat-Datei** (Sicherung vor dem Löschen, Restore danach). Er darf weder im Dateibaum noch im Restore-Commit auftauchen, auch nicht als Duplikat unter anderem Namen. Test in Task 3: `test_restore_skips_every_chat_file_of_a_deleted_chat`.
2. **Ein Zip aus fremder Hand** (`../x`, `/etc/x`, `C:\x`, ein Symlink-Eintrag, `home/.git/config`). Es wird abgewiesen, bevor irgendetwas geschrieben wird; ein `.git`-Eintrag würde das Repo kapern. Test in Task 1: `test_open_backup_refuses_unsafe_entries` (parametrisiert inkl. `home/.git/config` und `config/../x`).
3. **Konfiguration aus dem Zip nennt einen `db`- oder `repo`-Pfad, den es hier nicht gibt.** Die Vorschau rechnet mit dem neuen Pfad. Fehlt die Arbeitskopie, wird sie angelegt; fehlt die Datenbank, gibt es keine Vorschau „current“. Nichts schreibt an den alten Pfad. Test in Task 5: `test_restore_uses_the_restored_config_for_db_and_wiki`.
4. **Restore wird mittendrin abgebrochen** (SIGTERM der App) nach der Konfiguration, vor der Datenbank. Die Meldung nennt die fertigen Teile, rc 130, und die `.before-restore`-Kopien sind da. Test in Task 5: `test_cancel_after_config_names_the_finished_parts`.
5. **Instanz ohne `spine.toml`, oder mit kaputter.** `backup` ohne `--only` sichert dann nur `db`, und `--only config` ergibt rc 2 mit Grund. `restore` mit dem Teil `config` läuft trotz kaputter oder fehlender aktueller Config, auch mit `--config` auf eine Datei, die es noch nicht gibt (so ruft die App). Tests in Task 4 und Task 5: `test_backup_without_config_saves_the_database_only`, `test_restore_config_into_an_instance_without_one`, `test_restore_config_repairs_a_broken_config`.
6. **Ein weitergegebenes Zip (Fall 4) aus fremder Hand** mit `config/secrets/k`, `config/spine.db` oder `config/wikis/home/.git/hooks/post-commit`. Es wird abgewiesen: Der Teil `config` nimmt nur `spine.toml` und die Dateien, die diese `spine.toml` selbst nennt. Test in Task 2: `test_restore_preview_refuses_config_entries_the_toml_does_not_name`.

Nach der Prüfung des Plans (2026-11-19) festgelegt:
- Die Datenbank aus dem Zip wird in eine eigene Temp-Datei `.<db-name>.restore-zip.<zufall>.tmp` neben der Ziel-DB entpackt (fehlende Ordner werden angelegt) und im `finally` entfernt. `remove_restore_leftovers` fasst sie **nicht** an, denn `restore_database` ruft es selbst auf. Beim App-Start räumt `remove_ssot_copies` Reste dieses Musters weg. Meldungen von `check_backup`/`restore_database` nennen das Zip, nicht die Temp-Datei (neuer Schlüsselwortparameter `shown_as: str | None = None`).
- Abbruch (SIGTERM als KeyboardInterrupt): Der Teil `config` rollt bei `BaseException` zurück. Ab dem Ersetzen des Wiki-Baums ignoriert `_sigterm_interrupts` SIGTERM (`until` gilt dann als erfüllt), sodass git nicht mitten im Commit stirbt. Eine vorhandene `.git/index.lock` weist die Vorschau ab (`restore.wiki_locked`).
- Schlüssel bleiben nicht nur über die Wahl der Schlüssel draußen. Jeder aufgelöste Pfad aus `api_key_file`/`token_file`, dazu `db` und der Archiv-Ordner, ist verboten. Löst eine Quelldatei des Teils `wiki` oder `config` auf einen davon auf (oder liegt darunter), bricht `backup` mit rc 2 ab und nennt die Datei (`backup.secret_in_part`).

---

## Dateistruktur

| Datei | Aufgabe |
|---|---|
| `spine/backup_zip.py` (neu) | Format: `PARTS`, Stempel, sicheres Öffnen (`open_backup`), Schreiben (`write_backup_zip`), Teil-Auswahl (`parse_parts`) |
| `spine/backup_config.py` (neu) | Teil „config“: Dateien sammeln, Zip-TOML prüfen, Vorschau-Hinweise, Wiederherstellen mit `.before-restore` |
| `spine/backup_wiki.py` (neu) | Teil „wiki“: Home-Wiki bestimmen, Dateien sammeln, Vorschau, Wiederherstellen (init, Sicherungs-Commit, Baum ersetzen, gelöschte Chats auslassen, Commit) |
| `spine/backup.py` | DB-Teil bleibt; `restore_database` liest `spine.db` aus einer entpackten Temp-Datei; `remove_restore_leftovers` räumt auch diese weg |
| `spine/backup_run.py` (neu) | Orchestrierung: `make_backup`, `restore_preview_all`, `restore_all`, Zeilen für die CLI |
| `spine/config.py` | `load_config` wird geteilt: `config_from_text(text, path)` |
| `spine/wiki/repo.py` | `commit_everything(repo, message) -> bool` |
| `spine/cli.py` | `backup --only`, `restore --only`, Zeilen |
| `spine_app/web/settings/data.py`, `spine_app/actions.py`, `templates/_settings_data.html`, `templates/restore.html`, `spine_app/i18n/{de,en}.toml` | App |
| `docs/deleting.md`, `docs/app.md`, `docs/sources.md`, `README.md` | Doku |

---

### Task 1: Das Zip-Format

**Files:**
- Create: `spine/backup_zip.py`
- Test: `tests/test_backup_zip.py`

**Interfaces:**
- Produces:
  - `PARTS: tuple[str, ...] = ("db", "wiki", "config")`
  - `FORMAT = 1`
  - `parse_parts(value: str | None) -> tuple[str, ...]`: Aus `"db,config"` wird `("db", "config")` in PARTS-Reihenfolge, ohne Dubletten; `None` → `PARTS`. Ein unbekannter oder leerer Name wirft `BackupError("backup.unknown_part", part=…)`.
  - `class BackupError(CodedError)`
  - `@dataclass(frozen=True) class Stamp: format: int; created: str; parts: tuple[str, ...]; files: dict[str, int]`
  - `write_backup_zip(out: Path, *, created: str, db_file: Path | None, wiki: Sequence[tuple[str, Path]], config: Sequence[tuple[str, Path]]) -> Stamp`: `wiki` und `config` sind Paare (Name im Teil mit `/`, Quelle auf der Platte). Geschrieben wird über `spine.export.write_output` (atomar, Rechte wie heute). Der Stempel ist der erste Eintrag. `parts` enthält einen Teil nur, wenn er geliefert ist (`db_file` nicht None, `wiki`/`config` nicht leer); `config` enthält immer `spine.toml`.
  - `class BackupZip` (Kontextmanager um `zipfile.ZipFile`): `stamp: Stamp`, `names(part: str) -> list[str]` (Namen innerhalb des Teils, ohne Präfix), `read(part: str, name: str) -> bytes`, `extract_db(dest: Path) -> None`.
  - `open_backup(src: Path) -> BackupZip`

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_parts_orders_and_dedups():
    assert parse_parts("config,db,db") == ("db", "config")
    assert parse_parts(None) == PARTS

@pytest.mark.parametrize("value", ["", "db,", "wikis", "DB"])
def test_parse_parts_refuses_unknown(value):
    with pytest.raises(BackupError) as exc:
        parse_parts(value)
    assert exc.value.code == "backup.unknown_part"

def test_round_trip(tmp_path):        # db + 2 wiki files + spine.toml + areas.txt
    stamp = write_backup_zip(out, created="2026-11-19T10:00:00+00:00", db_file=db,
                             wiki=[("chats/a.md", a), ("SCHEMA.md", s)],
                             config=[("spine.toml", t), ("areas.txt", r)])
    assert stamp.parts == ("db", "wiki", "config") and stamp.files == {"wiki": 2, "config": 2}
    with open_backup(out) as z:
        assert z.stamp == stamp
        assert z.names("wiki") == ["SCHEMA.md", "chats/a.md"]      # sorted
        assert z.read("config", "areas.txt") == r.read_bytes()

def test_parts_follow_what_is_given(tmp_path):   # db_file=None, wiki=[] → ("config",)

def test_open_backup_refuses_a_bare_database(tmp_path):     # code "restore.not_a_backup"
def test_open_backup_refuses_a_zip_without_stamp(tmp_path): # code "restore.not_a_backup"
def test_open_backup_refuses_an_unknown_format(tmp_path):   # format 2 → "restore.unknown_format"

@pytest.mark.parametrize("name", ["../x", "/etc/x", "C:/x", "home/../../x", "home/.git/config",
                                  "home/.GIT/config", "home/sub/.git/x", "home/.git./x",
                                  "home/GIT~1/config", "config/../x", "home/a\\..\\..\\x",
                                  "elsewhere/x"])
def test_open_backup_refuses_unsafe_entries(tmp_path, name):   # "restore.unsafe_entry", name in params

def test_open_backup_refuses_a_symlink_entry(tmp_path):  # external_attr S_IFLNK → "restore.unsafe_entry"
@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_backup_zip_is_private(tmp_path):     # mode 0o600, also when an earlier file had 0o644 (spec Teil 2)
def test_open_backup_refuses_entries_the_stamp_does_not_list(tmp_path):  # home/x but "wiki" not in parts
def test_open_backup_refuses_a_stamp_part_without_entries(tmp_path):     # "db" in parts, no spine.db
def test_open_backup_refuses_names_equal_but_for_case(tmp_path):         # home/A.md + home/a.md
def test_open_backup_refuses_too_much_unpacked(tmp_path, monkeypatch):   # MAX_UNPACKED patched small → "restore.too_large"
```

- [ ] **Step 2: Run them, they fail**

Run: `uv run --extra app --with pytest pytest tests/test_backup_zip.py -q`
Expected: FAIL (ModuleNotFoundError `spine.backup_zip`)

- [ ] **Step 3: Implement `spine/backup_zip.py`**

Erlaubt sind nur Einträge `backup.json`, `spine.db`, `home/<rel>` und `config/<rel>`. `<rel>` ist nach `PurePosixPath` relativ, ohne leere, `.`- oder `..`-Teile, ohne `\` und ohne `:`. Kein Teil eines Namens darf, in **jeder** Tiefe, `.git` sein: Geprüft wird `part.casefold().rstrip(". ") == ".git"` oder `re.fullmatch(r"git~\d+", part.casefold())`. Das fängt `.GIT`, `.git.` und den Windows-Kurznamen `GIT~1` ab. Zwei Namen, die sich nur in Groß-/Kleinschreibung unterscheiden, und doppelte Namen werden abgewiesen. Der Stempel und die Einträge müssen zueinander passen: `parts` ⊆ `PARTS`; `db` genau dann, wenn `spine.db` da ist; `config` genau dann, wenn `config/spine.toml` da ist; `wiki` genau dann, wenn `home/…` da ist. Die Summe der entpackten Größen darf höchstens `MAX_UNPACKED = 8 * 1024**3` sein (`restore.too_large`). Wer einen Symlink-Eintrag hat, erkennt man an `(info.external_attr >> 16) & 0o170000 == 0o120000`. `open_backup` prüft alle Einträge, bevor es zurückgibt. `write_backup_zip` setzt die Temp-Datei in seinem `fill` per `os.chmod` auf 0o600 (POSIX). `restore.not_a_backup` (Text: „<path> is no Spine backup (a backup from before 2026-11-19 is a bare .db and is no longer read)“) gilt für `zipfile.BadZipFile` und für einen fehlenden Stempel. Die Codes `restore.not_a_backup`, `restore.unknown_format`, `restore.unsafe_entry` und `backup.unknown_part` werden in `spine.messages.CODES` eingetragen.

- [ ] **Step 4: Run the tests, they pass.** Same command, Expected: PASS
- [ ] **Step 5: Commit** `feat(backup): the zip format with a stamp and safe entries`

---

### Task 2: Teil „config“

Task 2 legt `write_bytes_file` in `spine/wiki/repo.py` an (Signatur unter Task 3, Produces; `write_file` ruft sie auf). Task 3 nutzt sie und `forbidden_paths` aus dieser Task.

**Files:**
- Modify: `spine/config.py` (Aufteilung von `load_config`)
- Create: `spine/backup_config.py`
- Test: `tests/test_backup_config.py`

**Interfaces:**
- Consumes: `BackupZip`, `BackupError` (Task 1)
- Produces:
  - `config_from_text(text: str, path: Path) -> Config` in `spine/config.py`. `load_config(path)` liest die Datei und ruft das auf; alle Pfade werden an `path.resolve().parent` verankert, auch wenn `path` nicht existiert (verankert wird am Elternordner).
  - `NAMED_FILE_KEYS`: die Felder, deren Dateien mitkommen. Aus `EnrichConfig`: `areas`, `prompt`, `merge_prompt`, `thinking_off`. Aus `SinkConfig` (provider `wiki`): `chat_template`, `page_template`, `page_prompt`, `split_prompt`.
  - `@dataclass(frozen=True) class ConfigFiles: files: tuple[tuple[str, Path], ...]; outside: tuple[str, ...]`. `files` beginnt mit `("spine.toml", path)`. `outside` sind die Werte, wie sie in spine.toml stehen.
  - `config_files(cfg: Config, config_path: Path, *, wiki_root: Path | None) -> ConfigFiles`: nur existierende Dateien unter `config_path.parent`, nicht unter `wiki_root`. `wiki_root` wird nur übergeben, wenn der Teil `wiki` in **dieses** Zip kommt; bei `--only config` kommt also auch ein `page_template` unter `wikis/home` mit. Eine fehlende Datei ist weder in `files` noch in `outside`; das zeigt `spine check` ohnehin.
  - `forbidden_paths(cfg: Config) -> frozenset[Path]`: alle aufgelösten `api_key_file`/`token_file`, dazu `db` (mit `-wal`/`-shm`/`-journal`) und der Archiv-Ordner. Task 3 und Task 4 brechen mit `backup.secret_in_part` ab, wenn eine Quelldatei auf einen davon auflöst oder darunter liegt.
  - `allowed_config_names(zip_cfg: Config, config_path: Path) -> frozenset[str]`: `spine.toml` plus die Namen (relativ zu `config_path.parent`, mit `/`) der Dateien, die `zip_cfg` über `NAMED_FILE_KEYS` nennt und die unter dem Ordner liegen.
  - `@dataclass(frozen=True) class ConfigPreview: replaced: tuple[str, ...]; created: tuple[str, ...]; missing_secrets: tuple[str, ...]; missing_sources: tuple[str, ...]; author: str | None; config: Config`
  - `config_restore_preview(z: BackupZip, config_path: Path) -> ConfigPreview`: parst `config/spine.toml` mit `config_from_text(text, config_path)`. Ein `ConfigError` wird zu `BackupError("restore.config_invalid", why=…)`. Jeder `config/`-Eintrag muss in `allowed_config_names` stehen. Sonst, oder wenn ein erlaubter Name auf einen Pfad aus `forbidden_paths(zip_cfg)` auflöst, über einen verlinkten Ordner führt oder einen `.git`-Teil hat, gibt es `BackupError("restore.config_entry", name=…)`, rc 2, nichts geändert. `missing_secrets` nennt je fehlender Datei (`*_file` ohne Datei) oder fehlender Umgebungsvariable (`*_env` nicht gesetzt) einen Eintrag wie `[[sink]] test-install: api_key_file secrets/hindsight-test-install-key`; die Schlüsseldatei wird nur auf Existenz geprüft, nie gelesen. `missing_sources` sind `[[knowledge]] path`-Werte ohne Pfad.
  - `restore_config(z: BackupZip, config_path: Path) -> tuple[str, ...]` gibt die geschriebenen Namen zurück.

- [ ] **Step 1: Write the failing tests**

```python
def test_config_from_text_anchors_to_the_given_path(tmp_path):
    cfg = config_from_text('db = "x.db"\n', tmp_path / "sub" / "spine.toml")
    assert cfg.db == str(tmp_path / "sub" / "x.db")

def test_config_files_takes_named_files_below_the_folder_and_never_secrets(tmp_path):
    # spine.toml: [enrich] areas="areas.txt", api_key_file="secrets/k", prompt="/abs/elsewhere.md";
    # [[sink]] wiki home repo="wikis/home" page_template="wikis/home/_meta/page.md"
    files = config_files(cfg, toml, wiki_root=tmp_path / "wikis" / "home")
    assert [n for n, _ in files.files] == ["spine.toml", "areas.txt"]
    assert files.outside == ("/abs/elsewhere.md",)

def test_restore_preview_refuses_a_config_the_core_rejects(tmp_path):    # code "restore.config_invalid"
@pytest.mark.parametrize("name", ["secrets/k", "spine.db", "wikis/home/.git/hooks/post-commit",
                                  "unnamed.txt"])
def test_restore_preview_refuses_config_entries_the_toml_does_not_name(tmp_path, name):  # "restore.config_entry"
def test_restore_preview_refuses_a_named_file_in_a_linked_folder(tmp_path):  # prompts -> /elsewhere
def test_config_files_refuses_a_named_file_that_is_a_secret(tmp_path):      # areas = "secrets/k" → "backup.secret_in_part"
def test_config_only_takes_a_template_inside_the_wiki(tmp_path):            # wiki_root=None → wikis/home/_meta/page.md included
def test_restore_preview_names_missing_secrets_sources_and_author(tmp_path, monkeypatch):
    # api_key_env="NOPE" unset, token_file="secrets/t" absent, knowledge path "/no/such"
    assert p.missing_secrets == ("[enrich]: api_key_env NOPE", "[[sink]] w: token_file secrets/t")
    assert p.missing_sources == ("/no/such",)
    assert p.author == "someone"
def test_restore_config_keeps_before_restore_copies(tmp_path):
    # existing spine.toml + areas.txt differ from the zip
    assert (tmp_path / "spine.toml.before-restore").read_text() == old_toml
    assert (tmp_path / "areas.txt").read_text() == zip_areas
@pytest.mark.parametrize("exc", [OSError("disk full"), KeyboardInterrupt()])
def test_restore_config_writes_spine_toml_last_and_rolls_back(tmp_path, monkeypatch, exc):
    # writing spine.toml raises → areas.txt is back to its old content, a new file is gone, exc re-raised
def test_restore_config_into_a_folder_without_one(tmp_path):   # created == ("spine.toml", "areas.txt")
```

- [ ] **Step 2: Run, FAIL.** `uv run --extra app --with pytest pytest tests/test_backup_config.py -q`
- [ ] **Step 3: Implement.** Geschrieben wird mit `spine.fsio.replace_atomically(..., follow_symlinks=False)`, `spine.toml` zuletzt. Vor dem Ersetzen einer Datei, die es schon gibt, kommt ihre Kopie per `shutil.copy2` nach `<datei>.before-restore` (eine frühere wird ersetzt). Bei jeder `BaseException` (auch KeyboardInterrupt) werden die bis dahin ersetzten Dateien aus ihren Kopien zurückgeschrieben und die neu angelegten entfernt, dann geht die Ausnahme weiter. Fehlende Ordner (z. B. `prompts/`) werden angelegt, nachdem `refuse_linked(config_path.parent, ziel)` geprüft hat, dass kein Ordner auf dem Weg ein Link ist. Eine Datei, die unter dem Home-Wiki der Zip-Config liegt, wird mit `write_bytes_file(…, repo=<wiki-root>)` geschrieben. Neue Codes kommen nach `CODES`.
- [ ] **Step 4: Run, PASS**, dazu `tests/test_config*.py`, weil `load_config` umgebaut ist.
- [ ] **Step 5: Commit** `feat(backup): the config part, without secrets`

---

### Task 3: Teil „wiki“

**Files:**
- Modify: `spine/wiki/repo.py` (`commit_everything`)
- Create: `spine/backup_wiki.py`
- Test: `tests/test_backup_wiki.py`

**Interfaces:**
- Consumes: `BackupZip` (Task 1); `home_wiki` (`spine/config.py`); `check_repo`, `refuse_linked`, `first_link`, `LinkedFileError`, `write_file` (`spine/wiki/repo.py`); `init_local_wiki` (`spine/wiki/init.py`); `parse_front_matter` (`spine/wiki/chatfile.py`).
- Produces:
  - `commit_everything(repo: Path, message: str) -> bool` in `spine/wiki/repo.py`: `git add -A`, dann ein Commit mit `message`. False, wenn nichts anders ist.
  - Interface, angelegt in Task 2: `write_bytes_file(path: Path, data: bytes, *, repo: Path) -> bool` in `spine/wiki/repo.py`, mit demselben Schutz wie `write_file` (das sie mit `text.encode("utf-8")` aufruft).
  - `backup_home(cfg: Config | None) -> tuple[Path | None, Message | None]`: (Arbeitskopie, None) oder (None, Grund als `Message`, damit die App ihn übersetzt). Codes: `backup.no_home_wiki`, `backup.home_wiki_forge`, `backup.home_wiki_missing`.
  - `wiki_files(repo: Path) -> tuple[tuple[str, Path], ...]`: `git ls-files -z --cached --others --exclude-standard`, ohne Einträge, die es auf der Platte nicht mehr gibt, sortiert. Für jede Datei läuft `refuse_linked(repo, path, name=True)`; ein Symlink wirft `LinkedFileError` mit dem Namen (Entscheidung 5).
  - `@dataclass(frozen=True) class WikiPreview: repo: Path; created_repo: bool; added: int; changed: int; removed: int; uncommitted: bool; skipped_deleted: tuple[str, ...]`
  - `wiki_restore_preview(z: BackupZip, cfg: Config, deleted_ids: frozenset[str]) -> WikiPreview`. Ein Home-Wiki mit Forge, kein Home-Wiki, oder eine Arbeitskopie, die da ist, aber kein Repo-Top ist, ergeben `BackupError("restore.wiki_target", why=…)`.
  - `restore_home_wiki(z: BackupZip, cfg: Config, deleted_ids: frozenset[str], created: str) -> WikiPreview`

- [ ] **Step 1: Write the failing tests** (Fixture: ein lokales Repo per `init_local_wiki` mit `chats/2026/a.md` (Front Matter `chat_id: A`), `SCHEMA.md`, ignoriertem `.cache/x` über `.gitignore` und unversioniertem `notes/n.md`)

```python
def test_wiki_files_takes_tracked_and_untracked_not_ignored(repo):
    assert [n for n, _ in wiki_files(repo)] == [".gitignore", "SCHEMA.md", "chats/2026/a.md", "notes/n.md"]
def test_wiki_files_takes_the_disk_state_of_uncommitted_edits(repo):
def test_wiki_files_aborts_on_a_symlink_naming_it(repo):     # str(exc) names "notes/link.md"
@pytest.mark.parametrize("case,code", [("none", "backup.no_home_wiki"),
                                       ("forge", "backup.home_wiki_forge"),
                                       ("missing", "backup.home_wiki_missing")])
def test_backup_home_says_why_there_is_no_wiki_part(tmp_path, case, code):
def test_restore_into_a_missing_working_copy_makes_one_commit(tmp_path):
    assert git log --oneline == ["Restore from backup 2026-11-19T10:00:00+00:00"]; files equal
def test_restore_over_a_repo_commits_uncommitted_edits_first(repo):
    # log, newest first: "Restore from backup …", "State before restore", …
def test_restore_removes_files_not_in_the_zip_and_keeps_ignored(repo):    # .cache/x stays
def test_restore_skips_every_chat_file_of_a_deleted_chat(repo):
    # zip has chats/2026/a.md and chats/2026/a-2.md, both chat_id A; deleted_ids={"A"}
    # neither file on disk nor in HEAD; preview.skipped_deleted == ("chats/2026/a-2.md", "chats/2026/a.md")
def test_restore_skips_a_deleted_chat_with_broken_front_matter(repo):  # unclosed front matter, "chat_id: A" line
def test_restore_skips_a_numeric_chat_id(repo):                          # chat_id: 123 unquoted, deleted_ids={"123"}
def test_preview_refuses_a_locked_index(repo):                           # .git/index.lock → "restore.wiki_locked"
def test_wiki_files_refuses_a_token_file_inside_the_wiki(repo):         # token_file = wikis/home/tok → "backup.secret_in_part"
def test_restore_without_changes_makes_no_commit(repo):
def test_restore_after_ensure_home_wiki_made_an_empty_repo(tmp_path):  # spec, App-Fall: one Restore commit atop the empty start, deleted chat in no commit
def test_restore_refuses_a_home_wiki_with_forge(tmp_path):              # "restore.wiki_target"
```

- [ ] **Step 2: Run, FAIL.** `uv run --extra app --with pytest pytest tests/test_backup_wiki.py -q`
- [ ] **Step 3: Implement.** Eine Chat-Datei ist ein Name unter `chats/` mit `.md`, außer `README.md`. Sie wird ausgelassen, wenn ihr `chat_id` als `str(...)` in `deleted_ids` steht. Gelesen wird es mit `parse_front_matter` auf dem als UTF-8 dekodierten Inhalt. Scheitert das, greift als Rückfall die erste Zeile `^chat_id:\s*["']?([^"'\n]+?)["']?\s*$` im Text. Nur eine Datei ganz ohne `chat_id` wird geschrieben. Eine Datei, die `wiki_files` erfasst, die aber auf einen Pfad aus `forbidden_paths(cfg)` (Task 2) auflöst, bricht das Sichern mit `backup.secret_in_part` ab. Ablauf, wie Spec Teil 3, Schritt 3.1–3.5:
  1. `init_local_wiki`, falls die Arbeitskopie fehlt.
  2. Hat `git status --porcelain` etwas, dann `commit_everything(repo, "State before restore")`.
  3. Jede Datei aus `wiki_files`, die nicht im Zip steht (nach dem Auslassen), wird entfernt; leere Ordner werden weggeräumt, nie `.git`.
  4. Jede Zip-Datei wird binär mit `write_bytes_file` geschrieben (aus Task 2).
  5. `commit_everything(repo, f"Restore from backup {created}")`.

  Die Identität kommt aus `init_local_wiki`; in einem vorhandenen Repo ohne Identität gibt es einen `WikiRepoError` mit Git-Meldung.
- [ ] **Step 4: Run, PASS.**
- [ ] **Step 5: Commit** `feat(backup): the home wiki part, deleted chats stay deleted`

---

### Task 4: `spine backup [--only …]`

**Files:**
- Create: `spine/backup_run.py`
- Modify: `spine/cli.py` (`_cmd_backup`, Parser `backup`)
- Test: `tests/test_backup.py` (vorhandene Backup-Tests auf Zip umstellen), `tests/test_backup_run.py`

**Interfaces:**
- Consumes: Tasks 1–3; `backup_database` (`spine/backup.py`)
- Produces:
  - `@dataclass(frozen=True) class BackupResult: stamp: Stamp; counts: SsotCounts | None; skipped: tuple[tuple[str, str], ...]; outside: tuple[str, ...]`. `skipped` sind Paare (Teil, Grund).
  - `make_backup(out: Path, *, db: str, cfg: Config | None, config_path: Path | None, parts: tuple[str, ...], explicit: bool) -> BackupResult`. Die Datenbank geht über `backup_database` in eine Temp-Datei `.<out-name>.<zufall>.db.tmp` neben `out`, die im `finally` entfernt wird. `explicit` heißt: `--only` war gegeben.
  - Ohne `--only` wird ein Teil, der fehlt (keine DB, keine Config, kein Home-Wiki), mit einer Zeile übersprungen. Mit `--only` ergibt eine fehlende DB wie heute rc 2 (`_refuse_database`), ebenso eine fehlende Config (`backup.no_config`). Ein fehlendes Home-Wiki wird auch mit `--only` mit einer Zeile übersprungen (Spec Teil 2).

Ausgabe-Zeilen der CLI, eine je Teil, die erste wie heute. `<n>` zählt bei der Konfiguration alle Dateien einschließlich `spine.toml`, gleich `stamp.files["config"]`:
```
backup: <out> chats=<n> events=<n> approvals=<n> bytes=<n>      # bytes: whole zip; without db: "backup: <out> bytes=<n>" and "database: not saved (<reason>)"
home wiki: <n> files                                           # or: "home wiki: not saved (<reason>)"
config: <n> files (spine.toml, areas.txt, …)                   # "config: not saved (outside the folder): <a>, <b>" when outside
```

- [ ] **Step 1: Write the failing tests**

```python
def test_cli_backup_writes_all_three_parts(instance, capsys):   # instance fixture: spine.toml, areas.txt, secrets/k, wikis/home, spine.db
    assert stamp.parts == ("db", "wiki", "config") and "secrets/k" not in every zip name
def test_cli_backup_only_config_has_no_database_and_no_wiki(instance):
    assert not any(n == "spine.db" or n.startswith("home/") for n in zip names)
def test_cli_backup_without_home_wiki_says_why(instance_without_wiki, capsys):
    # rc 0, line "home wiki: not saved (…)", stamp.parts == ("db", "config")
def test_cli_backup_only_wiki_without_home_wiki_is_rc2(instance_without_wiki, capsys):
    # nothing left to save: rc 2 "backup.nothing", no file written
def test_cli_backup_unknown_part_is_rc2(instance, capsys):
def test_backup_without_config_saves_the_database_only(tmp_path, capsys):   # --db only; --only config → rc 2 "backup.no_config"
def test_backup_aborts_on_a_symlink_in_the_home_wiki(instance, capsys):     # rc 2, names the file, no zip written
def test_backup_records_the_parts_in_the_run(instance):   # run summary {"backup": {..., "parts": [...]}}
```

Ein Zip, das am Ende keinen Teil hat (`--only wiki` ohne Home-Wiki), ergibt rc 2 mit `backup.nothing` und wird nicht geschrieben. Gibt es keine Datenbank, gilt `--only db` wie heute als Fehler (`_refuse_database`).

- [ ] **Step 2: Run, FAIL.** `uv run --extra app --with pytest pytest tests/test_backup.py tests/test_backup_run.py -q`
- [ ] **Step 3: Implement** `make_backup` und `_cmd_backup`. Der Parser bekommt `--only` (Hilfe: `comma-separated parts: db,wiki,config (default: all there are)`). `config_path`: `args.config` oder `./spine.toml`, wenn es eine Config gibt. Der Laufeintrag kommt wie heute erst nach dem Zip und nur mit Datenbank (ohne Datenbank gibt es kein Laufprotokoll).
- [ ] **Step 4: Run, PASS**, dann die volle Suite (`tests/test_app_backup.py` fällt hier erwartbar; die App wird in Task 6 nachgezogen, bis dahin dort `xfail` mit Grund „Task 6“).
- [ ] **Step 5: Commit** `feat(backup): spine backup writes a zip of db, home wiki and config, --only`

---

### Task 5: `spine restore [--only …] [--yes]`

**Files:**
- Modify: `spine/backup.py` (DB aus dem Zip), `spine/backup_run.py`, `spine/cli.py` (`_cmd_restore`, `_restore_lines`, Parser)
- Test: `tests/test_backup.py` (Restore-Tests auf Zip), `tests/test_backup_run.py`

**Interfaces:**
- Consumes: Tasks 1–4
- Produces:
  - `@dataclass(frozen=True) class RestorePlan: stamp: Stamp; parts: tuple[str, ...]; not_chosen: tuple[str, ...]; config: ConfigPreview | None; db: RestorePreview | None; wiki: WikiPreview | None; db_path: str; config_path: Path; cfg_after: Config | None`
  - `restore_preview_all(src: Path, *, parts: tuple[str, ...] | None, config_path: Path, db_override: str | None, cfg: Config | None) -> RestorePlan`. Es prüft alles (Spec Teil 3, „Prüfungen“) und ändert nichts. Bei `parts=None` gelten die Teile des Stempels; ein gewählter Teil, der nicht im Stempel steht, wirft `BackupError("restore.part_not_in_backup", part=…)`. `cfg_after` ist mit `config` die `ConfigPreview.config`, sonst `cfg`; daraus kommen `db_path`, das Home-Wiki und die Sinks für `unknown_sinks`. Nur wenn `db` gewählt ist, wird `spine.db` entpackt (Temp-Datei wie unter Review Focus festgelegt) und nach der DB-Vorschau entfernt.
  - `restore_all(src: Path, plan: RestorePlan, *, done: list[str], on_wiki_start: Callable[[], None]) -> RestorePlan`. Es läuft config → db → wiki und hängt jeden fertigen Teil an `done` an, damit der Aufrufer bei Abbruch und Teilerfolg die fertigen Teile nennen kann. Der DB-Teil ruft `restore_database(<temp>, plan.db_path, plan.cfg_after, shown_as=str(src))`. Die gelöschten IDs für den Wiki-Teil kommen aus der Datenbank nach diesem Schritt (`EventLog.deleted_documents`), ohne DB-Teil aus der aktuellen. `created` für den Commit ist `plan.stamp.created`. `on_wiki_start()` wird direkt vor dem Ersetzen des Baums gerufen; die CLI schaltet damit SIGTERM ab (`until` wird wahr).
  - `remove_restore_leftovers` bleibt unverändert. `spine_app/instance.remove_ssot_copies` entfernt zusätzlich `.<db-name>.restore-zip.*.tmp` neben der DB.
  - `main()` in `spine/cli.py`: Für `restore` wird ein `ConfigError` beim Laden der aktuellen Config (auch ein `--config`-Pfad, den es nicht gibt) nicht sofort gemeldet, sondern in `args._config_error` abgelegt (`args._config = None`). `_cmd_restore` meldet ihn mit rc 2, es sei denn, `config` ist unter den Teilen.
  - `record_restore(db, src, plan, *, started_at)` hält `{"restore": {"from", "parts", "chats"?, "events"?, "deleted_again"?, "wiki_files"?, "config_files"?}}` fest. Ohne DB-Teil wird in die vorhandene Datenbank geschrieben, wenn es eine gibt, sonst entfällt der Eintrag.

Zeilen (die App zeigt sie 1:1). Je Teil ein Block mit einem Kopf, die DB-Zeilen von heute unverändert darunter:
```
parts: db, wiki, config            # "not chosen: wiki" as its own line when the stamp has more
--- config ---
replaced: spine.toml, areas.txt    # / "created: …"
missing key: [[sink]] test-install: api_key_file secrets/hindsight-test-install-key — create it before the next run
missing source: /Users/x/.claude/projects
author: tcgoellnitz
--- db ---
backup: chats=… (today's lines)
--- wiki ---
home wiki <repo>: 3 new, 5 changed, 1 removed
uncommitted changes are committed first ("State before restore")
working copy missing: a new repo is made
deleted chats left out: 2
```
Nach `--yes`: `restored <parts> from <file>`, dazu je Teil wie heute der Hinweis auf `.before-restore`. Ein Teilerfolg ergibt `restore stopped after <done>: <why>`, rc 2. Ein Abbruch ergibt `restore cancelled after <done>`, rc 130 (ohne fertigen Teil wie heute `restore cancelled`).

- [ ] **Step 1: Write the failing tests**

```python
def test_restore_round_trip_all_parts(instance, capsys):          # backup, change all three, restore --yes → equal
def test_restore_only_db_leaves_wiki_and_config(instance):
def test_restore_only_a_part_not_in_the_backup_is_rc2_and_changes_nothing(instance):
def test_restore_refuses_a_bare_db(tmp_path, capsys):            # "restore.not_a_backup"
def test_restore_uses_the_restored_config_for_db_and_wiki(tmp_path):   # zip toml: db="other.db", repo="wikis/other"
def test_restore_checks_every_part_before_changing_any(instance):     # invalid zip toml + valid db → nothing changed
def test_partial_success_keeps_what_is_done(instance, monkeypatch):  # wiki write fails → db restored, rc 2, line names "config, db"
def test_cancel_after_config_names_the_finished_parts(instance, monkeypatch):   # KeyboardInterrupt in db step → rc 130
def test_restore_config_into_an_instance_without_one(tmp_path):      # cwd without spine.toml, --only config → ./spine.toml
def test_config_only_backup_into_a_fresh_instance(tmp_path):         # Fall 4: db and wiki untouched, missing keys listed
def test_restore_config_repairs_a_broken_config(instance):          # current spine.toml invalid, --config given → restored
def test_restore_config_with_a_config_path_that_does_not_exist(tmp_path):   # --config new/spine.toml
def test_broken_config_without_the_config_part_is_rc2(instance):     # --only db → the config error, rc 2
def test_cancel_during_the_wiki_step_is_ignored(instance, monkeypatch):     # SIGTERM after on_wiki_start → restore completes, rc 0
def test_the_unzipped_db_is_removed_and_errors_name_the_zip(instance, monkeypatch):
def test_app_start_removes_an_unzipped_db_left_behind(tmp_path):     # remove_ssot_copies
def test_restore_preview_ends_with_the_ask(instance, capsys):         # RESTORE_ASK stays the last line
```

- [ ] **Step 2: Run, FAIL.**
- [ ] **Step 3: Implement.** `_cmd_restore` behält Signale, Codes und `RESTORE_ASK` wie heute. Neu ist der Parser-Schalter `--only`. `config_path` ist `args.config` oder `Path(DEFAULT_CONFIG)`, auch wenn die Datei noch fehlt.
- [ ] **Step 4: Run, PASS**, dann die volle Suite (App-Tests weiter `xfail` bis Task 6).
- [ ] **Step 5: Commit** `feat(backup): spine restore of chosen parts, config before db before wiki`

---

### Task 6: App – Karte „Sicherung“ und Vorschau mit Haken

Zwei Prüfschritte. Der Prüfer liest nach **6a** (Download mit Haken, Upload `.zip`, Texte der Karte) und nach **6b** (Vorschau mit Haken, Route `repreview`, Bestätigen mit Teilen, `restore_plan`), jeweils mit eigenem Commit.

**Files:**
- Modify: `spine_app/web/settings/data.py`, `spine_app/actions.py` (`restore_plan`), `spine_app/web/templates/_settings_data.html`, `spine_app/web/templates/restore.html`, `spine_app/web/static/app.js`, `spine_app/i18n/de.toml`, `spine_app/i18n/en.toml`, `spine_app/instance.py` (Kommentar und Name der Upload-Datei)
- Test: `tests/test_app_backup.py` (das `xfail` aus Task 4/5 entfernen)

Aus der Spec zusätzlich:
- `restore.html` zeigt alle drei Teile. Ein Teil, der nicht im Stempel steht, ist `disabled` und mit `settings.restore.not_in_backup` beschriftet.
- `settings.restore.missing` nennt zusätzlich, dass Chat-Dateien von Chats, die seit der Sicherung eingelesen wurden, auch im Home-Wiki fehlen, bis der nächste Lauf sie schreibt.
- Nach einem Restore mit Konfiguration zeigt die Seite Einstellungen, was der Kern an der neuen Config bemängelt. Die App lädt die Config ohnehin bei jeder Anfrage (`data.py` `page_context`), deshalb gibt es nur einen Test dafür.
- Nennt die wiederhergestellte Config ein Home-Wiki ohne Arbeitskopie, legt der Restore es an (Task 3). `ensure_home_wiki` beim nächsten App-Start findet es dann vor. Test: kein zweites Repo, kein Fehler.

**Interfaces:**
- Consumes: CLI aus Task 4/5 (`backup <out> --only …`, `restore <file> [--only …] [--yes]`, Zeilenformat)
- Produces:
  - `restore_plan(path: Path, parts: tuple[str, ...]) -> Plan`, Schritt `("restore", str(path), "--only", ",".join(parts), "--yes")`
  - `RESTORE_FILE = "upload.zip"`
  - Route `POST /settings/restore/preview` (`data.repreview`): Formfelder `parts` (mehrfach) und `fingerprint`. Sie zeigt die Vorschau für das schon hochgeladene Zip neu, mit `--only`. Einen veralteten Fingerprint weist sie mit `STALE_PREVIEW` ab.
  - `confirm_restore` liest `parts` aus dem Formular. Ohne Teil gibt es 422 mit `settings.restore.no_part`.

Template:
- Karte: ein Formular „Herunterladen“ mit drei Checkboxen `name="parts"` (`db`, `wiki`, `config`), alle `checked`. `wiki` ist `disabled` mit dem Grund aus `backup_home(cfg)` als `.d`-Text, wenn es keinen Teil gibt.
- `restore.html`: drei Checkboxen. Die App liest den Stempel über `open_backup`, um die Haken zu setzen; die Vorschau selbst bleibt die CLI-Ausgabe. Die Teile im Stempel sind angehakt wie in der Vorschau, die anderen ausgegraut. Darunter der Knopf „Vorschau aktualisieren“ (`formaction` zu `data.repreview`). `app.js` schickt das Formular bei `change` einer Checkbox mit `data-repreview` ab: progressive enhancement, ohne JS bleibt der Knopf. „Endgültig wiederherstellen“ schickt die angezeigten Teile als versteckte Felder, sodass genau das wiederhergestellt wird, was die Vorschau zeigte.

Texte (DE/EN; Spec Teil 4):
- `settings.data.backup_state` = „Datenbank, Home-Wiki und Konfiguration“ / "database, home wiki and configuration"
- `settings.data.backup_text` = „Sichert die gewählten Teile in ein Zip. Nicht dabei: Schlüssel, andere Wikis und Rohdaten.“ / "Saves the chosen parts in one zip. Not included: keys, other wikis and raw data."
- `settings.data.parts.db`/`.wiki`/`.config` = „Datenbank (SSOT)“ / „Home-Wiki“ / „Konfiguration (spine.toml)“
- `settings.data.parts.config_hint` = „Nur mit Konfiguration enthält die Sicherung keine Chats und lässt sich als Vorlage weitergeben.“ / "With the configuration alone the backup holds no chats and can be passed on as a template."
- `settings.data.file_html`: `spine-&lt;Datum&gt;.zip`
- `settings.restore.replaced`: bisher nur Datenbank, jetzt „Was ersetzt wird, bleibt daneben als …{suffix} liegen (nur das letzte).“
- `settings.restore.repreview` = „Vorschau aktualisieren“ / "Update preview"
- `settings.restore.no_part` = „Kein Teil gewählt.“ / "No part chosen."
- `settings.restore.not_in_backup` = „nicht in der Sicherung“ / "not in the backup"

- [ ] **Step 1: Write the failing tests**

```python
def test_download_is_a_zip_with_the_ticked_parts(client, inst):      # parts=["config"] → zip without spine.db
def test_download_without_a_tick_is_refused(client, inst):            # 422, no_part text
def test_wiki_tick_is_greyed_without_a_home_wiki(client, inst_no_wiki):
def test_upload_takes_a_zip_and_shows_ticks_for_its_parts(client, inst):
def test_repreview_runs_the_preview_with_the_ticked_parts(client, inst):   # argv contains "--only","db"
def test_confirm_restores_exactly_the_previewed_parts(client, inst, runner):  # restore_plan argv
def test_confirm_without_parts_is_refused(client, inst):
def test_a_bare_db_upload_is_refused_at_the_card(client, inst):      # core text not_a_backup at card
def test_parts_not_in_the_backup_are_greyed(client, inst):           # config-only zip → db, wiki disabled
def test_settings_show_the_core_complaint_after_a_config_restore(client, inst):
def test_restored_home_wiki_is_found_by_ensure_home_wiki(inst):
```
Die vorhandenen Tests (Sperren während eines Jobs, Fingerprint, Cancel, Upload-Grenze) bleiben und werden auf `.zip` umgestellt.

- [ ] **Step 2: Run, FAIL.** `uv run --extra app --with pytest pytest tests/test_app_backup.py tests/test_app_i18n.py -q`
- [ ] **Step 3: Implement 6a**, Tests der Karte grün, Prüfer, Commit `feat(app): the backup card downloads a zip of the ticked parts`.
- [ ] **Step 4: Implement 6b**, alle Tests grün, volle Suite ohne `xfail` aus Task 4/5, Prüfer.
- [ ] **Step 5: Commit** `feat(app): the restore preview chooses the parts`

---

### Task 7: Karte „Rohdaten archivieren“

**Files:**
- Modify: `spine_app/i18n/de.toml`, `spine_app/i18n/en.toml`, `docs/sources.md`, `docs/app.md`, ggf. Tests, die die alten Texte erwarten (`grep -rn "Rohdaten\|Raw data\|Keep all raw" tests/`)

Texte genau wie in der Tabelle der Spec, Teil 4 (`settings.sources.archive`, `.keep`, `.archive_help`, `.help`, `run.sections.archive`). `chats.delete_page.stays_sources` übernimmt den neuen Namen: „… und das Archiv von „Rohdaten archivieren“ ([archive]) bleiben …“ / EN entsprechend.

- [ ] **Step 1:** Die Tests, die alte Texte prüfen, auf die neuen umstellen; laufen lassen, FAIL.
- [ ] **Step 2:** Kataloge und Doku ändern.
- [ ] **Step 3:** `uv run --extra app --with pytest pytest tests/test_app_i18n.py tests/test_app_settings_web.py -q`, PASS.
- [ ] **Step 4: Commit** `feat(app): "Archive raw data" says what it is for`

---

### Task 8: Doku

**Files:**
- Modify: `docs/deleting.md` (Fall 1 Schritt für Schritt aus der Spec, englisch wie die übrige Doku), `docs/app.md` (Karte „Sicherung“: Haken, Vorschau, Fälle 3 und 4), `README.md` und jede weitere Stelle, die `spine backup`/`restore` beschreibt (`grep -rn "spine backup\|spine restore\|\.before-restore" README.md docs/*.md`).

- [ ] **Step 1:** Mit grep alle Stellen finden und anpassen: `.db` wird zu `.zip`, dazu die Teile, `--only` und was nie im Zip ist.
- [ ] **Step 2:** Prüfen, dass jedes CLI-Beispiel in der Doku mit der Hilfe übereinstimmt: `uv run spine backup --help`, `uv run spine restore --help`.
- [ ] **Step 3: Commit** `docs: backup of db, home wiki and config; purging a chat from the wiki history`

---

### Abschluss

- [ ] Volle Suite: `uv run --extra app --with pytest pytest -q`, grün.
- [ ] Ein echter Rundlauf mit einer Kopie der App-Instanz (`~/Library/Application Support/spine` → Scratchpad, mit `--config` auf die Kopie):
  1. `spine backup x.zip` – das Zip darf kein `secrets/` enthalten (`unzip -l`).
  2. `wikis/home` der Kopie löschen.
  3. `spine restore x.zip --yes`.
  4. `git log` zeigt einen einzigen Commit.
- [ ] Ein Prüfer (opus) liest den ganzen Branch gegen die Spec, danach Merge nach `v2/develop` (nur lokal; gepusht wird nur auf Zusage).
