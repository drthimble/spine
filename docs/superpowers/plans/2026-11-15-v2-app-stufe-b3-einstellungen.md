# Lokale App, Stufe B3 (Einstellungen): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein neuer Nutzer richtet eine Instanz über die Oberfläche ein: Quellen (mit Upload),
Sprachmodell, Bereiche, die eigene Wiki mit Forgejo, Hindsight. Je Abschnitt prüft ein Knopf
„Prüfen“ über `spine check`. Ist nichts konfiguriert, öffnet die App die Einstellungen.

**Architecture:** `spine_app/config_edit.py` (ohne Flask) schreibt `spine.toml` nach Spec §5.4:
mit `tomlkit` frisch lesen, ändern, als `spine.toml.new` im selben Ordner von
`spine.config.load_config` prüfen lassen, dann `os.replace`. Geheimnisse gehen als Dateien unter
`secrets/` und erscheinen nie. `spine_app/queries/settings.py` liest, was die Formulare vorfüllen
(roh per `tomllib`, damit auch eine vom Kern abgelehnte Datei angezeigt wird). `web` bekommt eine
Seite `/settings` mit einem Formular je Abschnitt. „Prüfen“ und „Arbeitskopie anlegen“ laufen als
Job über den `Runner` aus B2 (`spine check …`, `spine wiki init …`).

**Tech Stack:** Python ≥ 3.11, Flask, Jinja2, htmx (aus B2), `tomlkit`, pytest.

**Spec:** `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`, §5.4, §5.7,
§5.8, §5.11 (Formulare nur POST mit eigenem Ursprung).

## Global Constraints

- Kern `spine/` unverändert stdlib-only; `queries`, `actions`, `settings`, `config_edit` ohne Flask.
- Gültig ist, was `load_config` annimmt; die App prüft die Pipeline-Konfiguration nicht ein
  zweites Mal (nur `[app]`, das sie selbst besitzt, und Formfelder wie Namen).
- Kein Geheimnis in `spine.toml`, Seite, Log, Meldung oder Adresse. Ein Geheimnis wird nie
  zurück an den Browser geschickt, auch nicht als `value` eines Feldes; die Seite zeigt nur
  „gesetzt“ bzw. „nicht gesetzt“.
- Geheimnis-Dateien: `secrets/<name>`, POSIX-Modus `0600`; in `spine.toml` relativ als
  `api_key_file = "secrets/<name>"` bzw. `token_file = "secrets/<name>"`.
- Handänderungen in anderen Abschnitten bleiben samt Kommentaren und Reihenfolge erhalten.
- Wikis nur mit Forge (`forge = "forgejo"`), Arbeitskopie per `spine wiki init`.
- Oberfläche deutsch, Code und `docs/app.md` englisch. Pre-v1: keine Migrations-Shims.
- `tomlkit` kommt in das Extra `app`; der Kern bleibt ohne Pakete.
- Tests: `uv run --extra app --with pytest python -m pytest -q` und `python3 -m pytest -q` grün.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Rulings dieses Plans

- **Stand nach B1/B2:** `spine check [--ssot] [--sources] [--enrich] [--sink NAME]…` gibt je
  Prüfung eine Zeile aus, sobald sie fertig ist; `load_config` lehnt ein `base_url` mit
  Zugangsdaten, ohne Schema oder mit ungültigem Host ab (die Formulare zeigen diese Meldung);
  der `Runner`, `_run.html` und die festen Fehler-Codes aus B2 werden wiederverwendet;
  `MAX_CONTENT_LENGTH` steht noch auf 64 KB.
- **Kaputte `spine.toml`** (kein UTF-8, kein TOML, unbrauchbares `[app]`): `read_app_settings`
  gibt die Vorgaben mit `error` zurück, die App startet, die Einstellungen zeigen die Meldung und
  den Pfad. Ein Roh-Editor der Datei kommt nicht (er zeigte von Hand eingetragene Geheimnisse);
  ist die Datei kein TOML, sind die Formulare gesperrt, bis sie von Hand repariert ist.
- **Upload:** Die Datei muss zum Suchmuster des Formats passen (`files_glob`, etwa
  `claude-export*.json`), sonst Meldung mit dem Muster. Gleicher Name → Zusatz `-1`, `-2`, … vor
  der Endung. Höchstgröße `MAX_CONTENT_LENGTH = 512 * 1024 * 1024`.
- **Geheimnis „gesetzt“:** Ein Geheimnis gilt als gesetzt, wenn `spine.toml` auf eine
  vorhandene, nicht leere Datei zeigt (`…_file`) oder eine Umgebungsvariable nennt (`…_env`,
  Handarbeit), **oder** wenn die Datei, die das Formular schreiben würde (`secrets/<name>`),
  schon existiert und nicht leer ist. Ein leeres Feld lässt ein gesetztes Geheimnis unverändert
  und trägt im letzten Fall `…_file = "secrets/<name>"` ein. So kann man die Datei auch von Hand
  ablegen, ohne den Wert in den Browser zu tippen.
- **Namen** von Sinks im Formular: `[a-z0-9][a-z0-9-]{0,39}`; sie stecken in Dateinamen unter
  `secrets/`.
- **Eine Wiki** im Formular (die eigene, `home`); weitere Wikis bleiben Handarbeit.
- **Startlogik:** `/` leitet auf `/settings` um, wenn `load_config` die Datei ablehnt oder sie
  kein `[[knowledge]]` hat.

## Review Focus

1. **Ein Formular mit einem Fehler** (Kern lehnt ab): `spine.toml` bleibt bytegleich, kein
   `spine.toml.new` bleibt liegen, die Meldung des Kerns steht am Formular, die Eingaben (außer
   Geheimnissen) sind noch da. Test in Task 1 und je Abschnitt.
2. **Eine Hand-bearbeitete `spine.toml` mit Kommentaren** und einem Abschnitt, den kein Formular
   kennt: Nach dem Speichern eines Formulars sind beide unverändert. Test in Task 1.
3. **Das Geheimnis taucht nirgends auf:** nicht in der Antwort auf das Speichern, nicht beim
   erneuten Laden, nicht in `spine.toml`, nicht in `logs/`. Test je Abschnitt mit Geheimnis.
4. **Ein Upload mit bösem Namen** (`../../x.json`, Name passt nicht zum Muster, gleicher Name
   zweimal): landet nie außerhalb des Quellordners, überschreibt nichts. Test in Task 2.
5. **Eine fremde Seite schickt ein Formular** (kein eigener `Origin`): 403 mit deutscher Seite,
   nichts geschrieben. Test in Task 2.

---

### Task 1: `config_edit` (Schreiben über den Kern), Geheimnis-Dateien, Rückfall bei kaputter Datei

**Files:**
- Create: `spine_app/config_edit.py`
- Modify: `spine_app/settings.py`, `spine_app/launcher.py`, `pyproject.toml` (Extra `app`:
  `tomlkit>=0.12`), `tests/test_imports.py` falls es die Extras des App-Pakets auflistet
- Test: `tests/test_app_config_edit.py` (neu), Tests von `read_app_settings` und Launcher

**Interfaces:**

```python
class ConfigRejected(Exception): ...    # the core's (or [app]'s) message, for the form

def edit_config(config_path: Path, change: Callable[[tomlkit.TOMLDocument], None]) -> None: ...
def write_secret(instance: Instance, name: str, value: str) -> str: ...  # "secrets/<name>"
def write_text_file(path: Path, text: str) -> None: ...   # atomic (temp + os.replace)
```

- `edit_config`: Datei frisch mit `tomlkit.parse` lesen (fehlt sie: leeres Dokument), `change`
  anwenden, als `spine.toml.new` im selben Ordner schreiben, `load_config(new)` und
  `read_app_settings(new)` (dessen `error`) prüfen; Ablehnung → `.new` löschen,
  `ConfigRejected(<Meldung>)`; sonst `os.replace(new, config_path)`. Eine Datei, die `tomlkit`
  nicht lesen kann → `ConfigRejected` mit dessen Meldung, nichts geschrieben.
- `write_secret`: `value.strip()` darf nicht leer sein (`ValueError`), schreibt
  `secrets/<name>` mit `os.open(..., O_WRONLY|O_CREAT|O_TRUNC, 0o600)` plus `os.chmod(0o600)` auf
  POSIX, Inhalt `value + "\n"`.
- `settings.read_app_settings` wirft nicht mehr: `AppSettings(..., error: str | None = None)`;
  bei einem Fehler die Vorgaben mit `error`. `[app]` kennt `port` und `enrich_batch` (B2).
  `launcher.main` schreibt `error` ins Log und auf stderr und startet trotzdem.

- [ ] **Step 1: Tests:**
  - `test_edit_keeps_comments_and_unknown_sections`
  - `test_rejected_edit_leaves_the_file_and_no_new_file` (bytegleich, kein `spine.toml.new`)
  - `test_relative_paths_resolve_in_the_same_folder` (ein `token_file = "secrets/x"` wird
    während der Prüfung relativ zur Instanz gefunden)
  - `test_unparsable_file_is_rejected_unchanged`
  - `test_write_secret_mode_0600_and_value` (Modus nur auf POSIX), `test_write_secret_refuses_empty`
  - `test_read_app_settings_falls_back_with_error` (kein TOML, kein UTF-8, unbekannter Schlüssel)
  - Launcher: kaputte `spine.toml` → Start geht weiter, Meldung im Log
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Commit** `feat(app): config_edit writes spine.toml through the core's check; secrets as 0600 files`

---

### Task 2: Seite „Einstellungen“, Startlogik, deutsche 403-Seite, Quellen mit Upload, „Prüfen“

**Files:**
- Create: `spine_app/queries/settings.py`, `spine_app/web/settings_routes.py` (eigener Blueprint
  `settings`), `spine_app/web/templates/settings.html`, `spine_app/web/templates/forbidden.html`
- Modify: `spine_app/actions.py` (`start_command`), `spine_app/web/__init__.py`
  (Blueprint, `errorhandler(403)`, `MAX_CONTENT_LENGTH`), `spine_app/web/routes.py`
  (Startlogik), `spine_app/web/templates/base.html` (Navigation „Einstellungen“),
  `spine_app/web/static/app.css`, `docs/app.md`
- Test: `tests/test_app_settings_web.py` (neu), `tests/test_app_web.py`

**Interfaces:**
- Consumes: `edit_config`, `ConfigRejected` (Task 1); `Runner`, `Busy`, `_run.html` (B2).
- Produces in `actions.py`: `start_command(runner: Runner, title: str, argv: Sequence[str]) -> Job`
  (ein Schritt).
- Produces in `queries/settings.py`:

```python
@dataclass(frozen=True)
class SettingsView:
    config_error: str | None      # load_config's message, or that the file is no TOML/UTF-8
    editable: bool                # tomllib could parse it
    sources: tuple[SourceForm, ...]
    enrich: EnrichForm | None
    areas_text: str               # the area file's text, "" without one
    wiki: WikiForm | None         # the home wiki
    hindsight: tuple[HindsightForm, ...]
    batch: int

def read_settings(instance: Instance) -> SettingsView: ...
```

  Die `*Form`-Dataclasses tragen die Felder der Abschnitte und für jedes Geheimnis nur
  `key_set: bool` bzw. `key_env: str | None` (eine Umgebungsvariable aus Handarbeit), nie den
  Wert. `SourceForm`: `index`, `path`, `format`, `exists`, `files` (Anzahl nach `files_glob`),
  `upload_dir: bool` (Ordner vorhanden).
- Routen (Blueprint `settings`, alle Änderungen POST mit 303 auf `/settings#<abschnitt>`; eine
  Ablehnung rendert die Seite mit 422, der Meldung am Abschnitt und den Eingaben):
  - `GET /settings`
  - `POST /settings/sources/add` (`format` aus `NORMALIZERS`, `path`; leerer `path` bei
    `claude-chat` → `knowledge/claude-chat`, der Ordner wird angelegt; `~` wird aufgelöst)
  - `POST /settings/sources/<int:index>/remove`
  - `POST /settings/sources/<int:index>/upload` (Datei in den Ordner der Quelle, Rulings)
  - `POST /settings/check/<part>` mit `part` ∈ `sources`, `enrich`, `sink-<name>` →
    `start_command(runner, "Prüfen: …", ["check", "--sources" | "--enrich" | "--sink", name])`,
    303 auf `/settings`; der Lauf erscheint dort im Teilstück aus B2. Das Teilstück fragt
    `GET /run?back=settings` ab; die letzte Abfrage leitet per `HX-Redirect` auf die Seite
    zurück, von der sie kam (feste Liste: `overview` → `/`, `settings` → `/settings`; alles
    andere → `/`), statt immer auf `/`.
  - Fehler beim Start eines Jobs wie in B2 über feste Codes (`?error=busy` usw.), nie freier
    Text aus der Adresse.
- Startlogik: `GET /` → 303 auf `/settings`, wenn `read_overview(...).config_error` gesetzt ist
  oder keine Quelle eingetragen ist.
- 403-Seite: `forbidden.html`, deutsch („Diese Anfrage nimmt die App nicht an“, mit dem Grund
  ohne Technik), Status 403, auch für einen falschen Schlüssel an `/start`.
- Claude Code: Vorschlag des Pfads `~/.claude/projects` (Windows `%USERPROFILE%\.claude\projects`
  gleichbedeutend), Hinweis: Claude Code löscht Verläufe nach `cleanupPeriodDays` (Vorgabe 30
  Tage) in `~/.claude/settings.json`; die App ändert die Datei nicht.

- [ ] **Step 1: Tests:**
  - `test_unconfigured_instance_opens_settings`, `test_configured_instance_opens_overview`
  - `test_add_and_remove_source_round_trip` (danach `load_config` mit dem Eintrag)
  - `test_upload_lands_in_the_source_folder`, `test_upload_name_must_match_the_pattern`,
    `test_upload_never_overwrites` (`-1`), `test_upload_path_traversal_stays_inside`
  - `test_foreign_form_is_refused_in_german` (POST ohne Origin → 403, deutscher Text, Datei
    bytegleich)
  - `test_check_button_runs_spine_check` (Fake-Skript aus B2 zeigt argv `check --sources`)
  - `test_broken_toml_shows_message_and_locks_forms`
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Doku und Commit** `feat(app): settings page with sources and uploads, check buttons, start logic, German 403 page`

---

### Task 3: Sprachmodell und Bereiche

**Files:**
- Modify: `spine_app/web/settings_routes.py`, `spine_app/queries/settings.py`,
  `spine_app/web/templates/settings.html`, `docs/app.md`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- `POST /settings/areas`: Textfeld → `load_areas` auf einer Temp-Datei im Instanz-Ordner prüfen
  (`AreaListError` → Meldung am Feld), dann `write_text_file(<instanz>/areas.txt)`. Kein
  vorgefüllter Inhalt; Hilfe zeigt das Format und das Beispiel aus `areas.txt.example`.
- `POST /settings/enrich`: `base_url`, `model`, `language` (Vorgabe `German`), `api_key`
  (Passwortfeld; leer = unverändert, solange eins gesetzt ist) → `write_secret(..., "llm-api-key",
  …)` vor `edit_config`; `[enrich]` bekommt `areas = "areas.txt"`, `api_key_file =
  "secrets/llm-api-key"` (ein vorhandenes `api_key_env` fällt beim Ersetzen weg). Andere
  Schlüssel in `[enrich]` (Handarbeit) bleiben. Ohne Bereichsdatei lehnt der Kern ab; die Meldung
  nennt das Feld „Bereiche“.
- `POST /settings/enrich/remove` entfernt `[enrich]` (Geheimnis-Datei bleibt).
- `POST /settings/app`: `enrich_batch` (ganze Zahl ≥ 1).

- [ ] **Step 1: Tests:** `test_areas_round_trip_and_invalid_area_is_refused`,
  `test_enrich_saves_with_key_file_and_never_echoes_the_key` (Antwort, `spine.toml`, Seite nach
  Neuladen, `logs/` ohne den Wert; Datei `0600`), `test_enrich_without_areas_is_refused_unchanged`,
  `test_enrich_blank_key_keeps_the_old_one`, `test_enrich_batch_saved`.
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Doku und Commit** `feat(app): settings for the language model and the areas`

---

### Task 4: Wiki (Forgejo) und Hindsight

**Files:**
- Modify: `spine_app/web/settings_routes.py`, `spine_app/queries/settings.py`,
  `spine_app/web/templates/settings.html`, `docs/app.md`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- `POST /settings/wiki`: `name` (Vorgabe `wiki`), `web_url`, `branch` (Vorgabe `main`),
  `language` (leer = wie `[enrich] language`), `token` (Passwortfeld wie oben) →
  `[[sink]] provider = "wiki"`, `forge = "forgejo"`, `repo = "wikis/<name>"`,
  `token_file = "secrets/wiki-<name>-token"`. Weicht `language` vom Deutschen ab: Hinweis, dass
  die mitgelieferte Seitenvorlage deutsche Überschriften hat und `page_template` nötig ist.
- `POST /settings/wiki/init` → `start_command(runner, "Arbeitskopie anlegen",
  ["wiki", "init", "--sink", name])`. Die Seite zeigt, ob `repo` schon existiert.
- `POST /settings/hindsight` (neu oder `original_name` zum Ändern): `name`, `base_url`, `bank`,
  `content` (`chat` | `summary`; `summary` nur wählbar mit Wiki, sonst gesperrt; der Kern prüft
  ohnehin), `approval` (`auto` | `manual`), `with_author` (Kontrollkästchen), `api_key`
  (Passwortfeld, optional) → `api_key_file = "secrets/hindsight-<name>-key"`. Hilfetext nach
  `docs/sinks.md`: eigene Bank `chat`, Team-Bank eher `summary`.
- `POST /settings/hindsight/<name>/remove`.

- [ ] **Step 1: Tests:** `test_wiki_saved_with_forge_and_token_file`,
  `test_wiki_init_button_runs_wiki_init`, `test_wiki_language_hint`,
  `test_hindsight_add_edit_remove`, `test_summary_needs_a_wiki` (ohne Wiki gesperrt; per POST
  erzwungen lehnt der Kern ab, Datei bytegleich), `test_secrets_never_echoed` (Token und Key).
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, beide Suites
- [ ] **Step 5: Doku und Commit** `feat(app): settings for the own wiki (Forgejo, wiki init) and Hindsight banks`
