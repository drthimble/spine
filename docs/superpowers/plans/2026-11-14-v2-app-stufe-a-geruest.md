# Lokale App, Stufe A (Gerüst): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eine lokale App, die man mit `spine-app --config <spine.toml>` startet. Sie öffnet den
Browser auf eine geschützte Übersicht mit den echten Zählwerten der Instanz und läuft, bis man
„Beenden“ wählt. Dazu kommen zwei kleine Änderungen am Kern, die die App voraussetzt.

**Architecture:** Der Kern `spine/` bleibt rein Standardbibliothek. Er bekommt Geheimnisse nur noch
als `…_file`/`…_env` und nimmt eine Tabelle `[app]` ungeprüft an. Die App ist ein eigenes Paket
`spine_app/` in derselben Distribution (Extra `spine[app]`) und hat Schichten, die nichts von HTML
wissen:

- `instance`, `settings`: Instanz-Ordner und App-Einstellungen
- `queries`: lesen über die Klassen des Kerns
- `web`: Flask-Routen und Jinja2-Templates obendrauf, vom `launcher` mit waitress auf `127.0.0.1`
  gestartet

In Stufe A gibt es noch keine Aktionen über die CLI und keine Einrichtung.

**Tech Stack:** Python ≥ 3.11, Flask ≥ 3.0, waitress ≥ 3.0, Jinja2 (mit Flask), sqlite3/tomllib
aus der Standardbibliothek, pytest.

**Spec:** `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`, Stufe A in §7.
Hintergrund: §4.2 (Weg 2), §5.1–§5.6, §5.11, §6 Punkte 1, 2, 8.

## Global Constraints

- `spine/` importiert nur die Standardbibliothek und `spine` selbst. `spine_app/` darf in Stufe A
  zusätzlich nur `flask` und `waitress` importieren, und zwar erst innerhalb von Funktionen
  (`launcher.main`) oder in `spine_app/web/`. `spine_app.instance`, `spine_app.settings`,
  `spine_app.queries` und `spine_app.launcher` müssen sich ohne Flask importieren lassen.
- Der Server lauscht nur auf `127.0.0.1`, nie auf einer anderen Adresse. Es gibt keine Option dafür.
- Keine Frontend-Build-Kette. Stufe A braucht kein JavaScript; htmx kommt erst mit Stufe B.
- Die App schreibt nie in die SSOT-Datei. Sie öffnet `spine.db` nur, wenn die Datei existiert, und
  dann nur über die Klassen des Kerns.
- Kein Geheimnis (App-Geheimnis, Token, `api_key`) erscheint in einer Seite, im Log oder in einer
  Fehlermeldung. Meldungen nennen die Quelle (`api_key_file …`), nie den Wert.
- Code, Docstrings und `docs/*.md` auf Englisch; Texte der Oberfläche auf Deutsch wie im Entwurf.
  Pläne und Specs bleiben deutsch.
- Pre-v1: keine Migrations-Shims und keine Migrationshinweise in Code oder Doku.
- `python -m pytest -q` (Systempython ohne Flask) bleibt grün. Testmodule, die Flask brauchen,
  überspringen sich dort per `pytest.importorskip("flask")`. Die ganze Suite einschließlich App
  läuft mit `uv run --extra app --with pytest python -m pytest -q`.
- Commits mit der Zeile `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; Nachrichten im
  Stil des Repos (`feat(app): …`, `feat(config): …`, `docs: …`).

## Review Focus

1. **Zwei Instanzen auf demselben Rechner** (deine Repo-Instanz und die im Profil): Cookies auf
   `127.0.0.1` gelten für alle Ports. Eine Instanz darf das Cookie der anderen weder überschreiben
   noch annehmen. Deshalb trägt der Cookie-Name die Instanz-ID. Test in Task 5
   (`test_cookie_of_other_instance_is_not_accepted`).
2. **Zweiter Start, während die App läuft,** und **veraltetes `app.json` nach einem Absturz:** Der
   zweite Start öffnet nur den Browser auf die laufende App und startet keinen zweiten Server auf
   einem Ausweichport. Zeigt `app.json` ins Leere oder auf eine fremde App, startet die App normal.
   Tests in Task 6 (`test_main_hands_over_to_running_instance`,
   `test_find_running_ignores_stale_app_json`, `test_find_running_ignores_other_instance`).
3. **Frische Instanz ohne `spine.db`** und **kaputte `spine.db`:** Die Übersicht rendert in beiden
   Fällen. Sie legt keine Datenbank an und wirft keinen 500. Tests in Task 4
   (`test_fresh_instance_has_no_db_and_creates_none`, `test_corrupt_db_reports_error`).
4. **`spine.toml`, die der Kern ablehnt** (Tippfehler, altes direktes `api_key`): Die Übersicht zeigt
   die Meldung des Kerns statt eines Fehlers. Tests in Task 4
   (`test_rejected_config_shows_core_message`) und Task 5 (`test_overview_renders_config_error`).
5. **Das App-Geheimnis landet nicht in Log, Seite oder Adresszeile:** `/start` leitet ohne `key`
   weiter, das Log nennt nur Host und Port. Tests in Task 5 (`test_secret_never_in_rendered_pages`)
   und Task 6 (`test_secret_not_in_log`).

---

### Task 1: Kern: Geheimnisse nur als Datei oder Umgebungsvariable

**Files:**
- Create: `spine/secret.py`
- Modify: `spine/wiki/forge.py` (`_is_token`, `read_token`, Zeilen ~84–118)
- Modify: `spine/config.py` (`SinkConfig`, `EnrichConfig`, `SINK_PROVIDER_KEYS`, `_ENRICH_KEYS`, `_parse_sink`, `[enrich]`-Parser)
- Modify: `spine/wiring.py` (`_resolve`, `llm_client`)
- Modify: `spine.toml.example`, `docs/sinks.md`, `docs/enrichment.md`, `docs/extending.md`
- Test: `tests/test_secret.py` (neu), `tests/test_config.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`; bestehende Tests mit `api_key = "…"` in TOML auf `api_key_file`/`api_key_env` umstellen (`tests/test_sink_hindsight.py`, `tests/test_sink_radar.py`, `tests/test_enrich_llm.py` nur, wo sie TOML laden)

**Interfaces:**
- Produces: `spine.secret.is_secret_word(value: str) -> bool`: eine Zeichenkette aus druckbarem
  ASCII ohne Leerzeichen, nicht leer. Das ist der heutige `_is_token`, verschoben; `forge.py`
  importiert ihn.
- Produces: `spine.secret.read_secret(kind: str, env: str | None, file: str | None) -> str | None`.
  `kind` ist `"token"` oder `"api_key"`. Sind beide gesetzt: `ValueError(f"{kind}_env or {kind}_file, not both")`.
  Sonst gilt das Verhalten des heutigen `read_token`, mit `kind` in den Meldungen. Die Meldung
  „does not hold …“ heißt für token „a token“, für api_key „an api_key“.
- Produces: `spine.wiki.forge.read_token(token_env, token_file)` = `read_secret("token", token_env, token_file)`,
  im Verhalten unverändert. Die bestehenden Tests in `tests/test_wiki_forge.py` bleiben unverändert grün.
- Produces: `SinkConfig.api_key_env: str | None`, `SinkConfig.api_key_file: str | None` (an das
  Verzeichnis der Konfiguration verankert wie `token_file`). `SinkConfig.api_key` bleibt als
  Feld, setzt aber nie `load_config`, nur `wiring._resolve` (der gelesene Wert). Dasselbe gilt für
  `EnrichConfig.api_key_env`, `EnrichConfig.api_key_file` und `EnrichConfig.api_key`.
- Produces: TOML-Schlüssel: `hindsight` und `radar` nehmen `api_key_env` und `api_key_file` statt
  `api_key`, `[enrich]` ebenso. Ein direktes `api_key` ist damit ein unbekannter Schlüssel, ohne
  eigene Meldung (Pre-v1).

- [ ] **Step 1: Tests schreiben**

```python
# tests/test_secret.py
def test_read_secret_api_key_messages(tmp_path, monkeypatch):
    monkeypatch.delenv("SPINE_LLM_KEY", raising=False)
    with pytest.raises(ValueError, match=r"^api_key_env SPINE_LLM_KEY is not set$"):
        read_secret("api_key", "SPINE_LLM_KEY", None)
    path = tmp_path / "llm.key"
    path.write_text(" \n")
    with pytest.raises(ValueError, match=f"^{re.escape(f'the api_key file {str(path)!r} is empty')}$"):
        read_secret("api_key", None, str(path))
    path.write_text("abc def\n")
    with pytest.raises(ValueError) as exc:
        read_secret("api_key", None, str(path))
    assert str(exc.value) == f"the api_key file {str(path)!r} does not hold an api_key (one word of printable ASCII)"
    assert "abc" not in str(exc.value)
    path.write_text("  s3cr3t\n")
    assert read_secret("api_key", None, str(path)) == "s3cr3t"
    with pytest.raises(ValueError, match=r"^api_key_env or api_key_file, not both$"):
        read_secret("api_key", "X", str(path))
```

In `tests/test_config.py`:
- `test_inline_api_key_is_an_unknown_key`: `api_key = "x"` an einem Hindsight-`[[sink]]` →
  `ConfigError` mit `unknown key(s): api_key`; dasselbe in `[enrich]` → `[enrich]: unknown key(s): api_key`.
- `test_api_key_file_is_anchored_to_the_config_dir`: `api_key_file = "secrets/hs.key"` →
  `cfg.sinks["main"].api_key_file == str(tmp_path / "secrets" / "hs.key")` und `.api_key is None`;
  ebenso `[enrich] api_key_file`.
- `test_api_key_env_and_file_together_are_refused`: am Sink →
  `"[[sink]] 'main': api_key_env or api_key_file, not both"`, in `[enrich]` →
  `"[enrich] api_key_env or api_key_file, not both"`.
- `test_wiki_takes_no_api_key_file`: `api_key_file` an einer Wiki → `not taken by provider 'wiki'`.

In `tests/test_cli.py` (Hindsight über `capture_posts`/`hindsight_posts` aus `tests/cli_helpers.py`,
der `Authorization`-Header des abgefangenen Requests):
- `test_sync_sends_the_api_key_from_its_file`: Header == `"Bearer s3cr3t"`.
- `test_sync_names_a_missing_api_key_file_not_the_key`: Datei fehlt → rc 2; die Meldung enthält
  `sink 'main': the api_key file` und den Pfad; der Sink postet nichts.
- `test_api_key_flag_overrides_the_file`: `sync --sink main --api-key flagkey` → Header `"Bearer flagkey"`.

In `tests/test_cli_enrich.py`:
- `test_enrich_names_a_missing_llm_key_file`: `[enrich] api_key_file` fehlt → rc 2, Meldung beginnt
  mit `enrich: the api_key file`. `build_llm_client` wird nicht aufgerufen (der Patch zählt).

- [ ] **Step 2: Tests laufen lassen und Scheitern sehen**

Run: `python -m pytest -q tests/test_secret.py tests/test_config.py tests/test_cli.py tests/test_cli_enrich.py`
Expected: FAIL (`spine.secret` fehlt, unbekannte Schlüssel `api_key_file`).

- [ ] **Step 3: `spine/secret.py` anlegen, `forge.read_token` darauf umstellen**

- [ ] **Step 4: Konfiguration umstellen**

`_parse_sink` und der `[enrich]`-Parser prüfen `api_key_env` und `api_key_file`: Wo angegeben,
müssen es nicht leere Zeichenketten sein, und beide zugleich sind verboten. `api_key_file` wird mit
`_anchor` verankert. Docstrings und die Kommentare an `SINK_PROVIDER_KEYS` und `_ENRICH_KEYS`
werden nachgezogen.

- [ ] **Step 5: Lesen in `wiring` einbauen**

- **`_resolve`:** `api_key` ist das Flag, wenn gegeben, sonst
  `read_secret("api_key", sink.api_key_env, sink.api_key_file)`. Ein `ValueError` wird zu
  `(None, f"sink {name!r}: {exc}")`. Die Prüfung abgelehnter Flags behandelt `--api-key` als
  angenommen, wenn der Provider `api_key_file` nimmt.
- **`llm_client(enrich)`:** liest den Key ebenso und ruft
  `build_llm_client(replace(enrich, api_key=key))`. Ein `ValueError` wird zu `(None, str(exc))`;
  die Aufrufer setzen ihr Präfix wie bisher davor.

- [ ] **Step 6: Bestehende Tests mit direktem `api_key` in TOML umstellen, dann alles laufen lassen**

Run: `python -m pytest -q`
Expected: PASS (die ganze Suite)

- [ ] **Step 7: Doku nachziehen**

- `spine.toml.example`: Jede `api_key`-Zeile wird zu `api_key_file = "secrets/<name>.key"` mit dem
  Hinweis „or api_key_env = "VAR"“. Die Kopfzeile, dass die Datei ein Token enthält, wird zu: sie
  enthält private Pfade, Geheimnisse liegen in eigenen Dateien.
- `docs/sinks.md`, `docs/enrichment.md`, `docs/extending.md`: Wo `api_key` als TOML-Schlüssel
  steht, stehen jetzt `api_key_file`/`api_key_env`, wo nötig mit einem Satz, warum (eine
  `spine.toml` lässt sich so weitergeben).

- [ ] **Step 8: Commit**

```bash
git add spine/secret.py spine/wiki/forge.py spine/config.py spine/wiring.py tests/ spine.toml.example docs/
git commit -m "feat(config): every secret as api_key_file/api_key_env or token_file/token_env; no secret in spine.toml"
```

---

### Task 2: Kern: `[app]` ungeprüft annehmen, Wächter für die Standardbibliothek

**Files:**
- Modify: `spine/config.py` (`_TOP_LEVEL_KEYS`, `load_config`)
- Modify: `spine.toml.example` (kurzer Block zu `[app]` am Ende)
- Test: `tests/test_config.py`, `tests/test_imports.py`

**Interfaces:**
- Produces: `load_config` nimmt `[app]` an und prüft nur, dass es eine Tabelle ist. `Config` bekommt
  kein Feld dafür; der Inhalt gehört `spine_app`.

- [ ] **Step 1: Tests schreiben**

```python
# tests/test_config.py
def test_app_table_is_accepted_unchecked(tmp_path):
    cfg = load_config(toml(tmp_path, '[app]\nport = 1\nanything = "x"\n'))
    assert cfg.sinks == {}

def test_app_must_be_a_table(tmp_path):
    with pytest.raises(ConfigError, match=r"^\[app\] must be a table$"):
        load_config(toml(tmp_path, "app = 3\n"))
```

```python
# tests/test_imports.py
def test_core_imports_only_the_standard_library():
    """Every import of a module under spine/ names the standard library or spine: the core
    installs without packages, also now that spine_app (with Flask) sits next to it."""
```

Der Test geht mit `ast` über alle `spine/**/*.py` und sammelt die Namen aus `Import` und
`ImportFrom` mit `level == 0`. Erlaubt ist der erste Namensteil, wenn er in
`sys.stdlib_module_names` liegt oder `spine` heißt. Die Fehlermeldung listet `datei:zeile modul`.

- [ ] **Step 2: Tests laufen lassen**

Run: `python -m pytest -q tests/test_config.py tests/test_imports.py`
Expected: die beiden `[app]`-Tests FAIL (`unknown key(s): app`); der Wächter PASS (der Kern ist heute sauber).

- [ ] **Step 3: Wächter gegenprüfen**

Vorübergehend `import flask` an den Anfang von `spine/template.py` setzen und
`python -m pytest -q tests/test_imports.py::test_core_imports_only_the_standard_library` laufen lassen.
Expected: FAIL mit `spine/template.py:1 flask` (sowie eine Meldung des Graph-Tests). Die Zeile
wieder entfernen.

- [ ] **Step 4: `"app"` in `_TOP_LEVEL_KEYS`, Typprüfung in `load_config`**

Ein Kommentar am Schlüssel sagt, dass die Tabelle der lokalen App (`spine_app`) gehört und der
Kern ihren Inhalt nicht prüft.

- [ ] **Step 5: Alles laufen lassen**

Run: `python -m pytest -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add spine/config.py spine.toml.example tests/test_config.py tests/test_imports.py
git commit -m "feat(config): accept an [app] table for the local app, unchecked; guard the core's stdlib-only imports"
```

---

### Task 3: App-Gerüst: Paket, Instanz-Ordner, App-Einstellungen

**Files:**
- Modify: `pyproject.toml`, `.gitignore`
- Create: `spine_app/__init__.py` (Docstring: was das Paket ist, die Schichtenregel aus Spec §5.1)
- Create: `spine_app/instance.py`, `spine_app/settings.py`
- Test: `tests/test_app_instance.py`, `tests/test_packaging.py`

**Interfaces:**
- Produces in `pyproject.toml`:
  - `[project.optional-dependencies] app = ["flask>=3.0", "waitress>=3.0"]`
  - `[project.scripts] spine-app = "spine_app.launcher:main"`
  - `[tool.setuptools.package-data] "spine_app.web" = ["templates/*.html", "static/*.css"]`
  - Der Kommentar über `packages.find` nennt nun beide Pakete; das Muster `spine*` erfasst
    `spine_app` schon.
- Produces in `.gitignore`: `.venv/`, sowie `/secrets/`, `/logs/` und `/app.json`, für die App auf
  einer `spine.toml` im Repo-Wurzelordner.
- Produces in `spine_app/instance.py`:
  - `DIR_NAME = "spine"` (Ordnername, bis die App einen Namen hat).
  - `MINIMAL_CONFIG = '# spine.toml of this instance, created by spine-app; see spine.toml.example.\ndb = "spine.db"\n'`
  - `class InstanceError(Exception)`
  - `default_home(*, platform: str = sys.platform, env: Mapping[str, str] = os.environ, user_home: Path | None = None) -> Path`:
    - `darwin`: `user_home / "Library" / "Application Support" / DIR_NAME`
    - `win32`: `Path(env["LOCALAPPDATA"]) / DIR_NAME`, ohne die Variable `user_home / "AppData" / "Local" / DIR_NAME`
    - sonst `Path(env.get("XDG_DATA_HOME") or user_home / ".local" / "share") / DIR_NAME`
  - `@dataclass(frozen=True) class Instance: home: Path; config_path: Path`. Properties:
    `secrets_dir` (`home / "secrets"`), `logs_dir` (`home / "logs"`), `app_json`
    (`home / "app.json"`), `instance_id` (die ersten 12 Hex-Zeichen von
    `sha256(str(home.resolve()).encode())`).
  - `open_instance(config: str | None, *, home: Path | None = None) -> Instance`:
    - Mit `config`: `Path(config).expanduser().resolve()` muss eine Datei sein, sonst
      `InstanceError(f"no spine.toml at {path}")`. `home` ist ihr Ordner.
    - Ohne `config`: `home or default_home()` anlegen und dort `spine.toml` mit `MINIMAL_CONFIG`
      schreiben, wenn sie fehlt. Eine vorhandene bleibt unberührt.
    - In beiden Fällen werden `secrets/` (POSIX: Modus `0o700`) und `logs/` angelegt.
  - `load_or_create_secret(instance: Instance) -> str`: liest `secrets/app.secret`. Fehlt die
    Datei, schreibt die Funktion `secrets.token_urlsafe(32)` hinein, angelegt per `os.open` mit
    `0o600` (POSIX), und gibt den Wert zurück. Leerraum am Rand wird abgeschnitten.
- Produces in `spine_app/settings.py`:
  - `DEFAULT_PORT = 47117`
  - `class AppSettingsError(Exception)`
  - `@dataclass(frozen=True) class AppSettings: port: int = DEFAULT_PORT`
  - `read_app_settings(config_path: Path) -> AppSettings`:
    - Mit `tomllib` gelesen. Fehlt die Datei oder `[app]`, gelten die Vorgaben.
    - Ein TOML-Fehler wird zu `AppSettingsError(f"{config_path}: {exc}")`.
    - Ein unbekannter Schlüssel wird zu `AppSettingsError("[app]: unknown key(s): <k>; valid: port")`.
    - `port` muss ein `int` sein (kein `bool`) von 1024 bis 65535, sonst
      `AppSettingsError("[app] port must be an integer from 1024 to 65535")`.

- [ ] **Step 1: Tests schreiben**

`tests/test_app_instance.py` (ohne Flask, läuft im Systempython):
- `test_default_home_per_platform`: drei Fälle über die Parameter, ohne echte Umgebung:
  - `darwin` → `…/Library/Application Support/spine`
  - `win32` mit `LOCALAPPDATA=C:\L` → `Path("C:\\L") / "spine"`, ohne die Variable → `…/AppData/Local/spine`
  - `linux` mit `XDG_DATA_HOME` → `<xdg>/spine`, ohne → `…/.local/share/spine`
- `test_open_instance_creates_home_and_minimal_config`:
  - `secrets/` und `logs/` existieren, `spine.toml` hat genau `MINIMAL_CONFIG`
  - `spine.config.load_config` nimmt sie an
  - POSIX: `stat.S_IMODE(secrets_dir.stat().st_mode) == 0o700`
- `test_open_instance_keeps_an_existing_config`
- `test_open_instance_with_config_uses_its_folder`: `home == config.parent`; eine fehlende Datei →
  `InstanceError` mit `no spine.toml at`.
- `test_instance_id_is_stable_and_differs_per_home`
- `test_secret_is_created_once_and_private`: Zwei Aufrufe liefern denselben Wert, mindestens 40
  Zeichen; POSIX: Modus der Datei `0o600`.
- `test_read_app_settings`:
  - ohne Datei oder `[app]` → `AppSettings(port=47117)`
  - `port = 8123` → `8123`
  - `port = 80`, `port = "x"`, `port = true` → `AppSettingsError` mit der Meldung oben
  - `[app] foo = 1` → `unknown key(s): foo`
  - kaputtes TOML → `AppSettingsError`, beginnt mit dem Pfad

`tests/test_packaging.py`:
- `test_app_script_and_extra_declared`:
  - `scripts["spine-app"] == "spine_app.launcher:main"`, und der Einstiegspunkt löst sich wie im
    bestehenden Test zu einer aufrufbaren Funktion auf, im Systempython ohne Flask. Das sichert,
    dass `launcher` Flask erst in `main` importiert.
  - Die Namen `flask` und `waitress` stehen in `optional-dependencies["app"]`.
  - `package-data["spine_app.web"]` enthält beide Muster.

- [ ] **Step 2: Tests laufen lassen**

Run: `python -m pytest -q tests/test_app_instance.py tests/test_packaging.py`
Expected: FAIL (`spine_app` fehlt)

- [ ] **Step 3: `pyproject.toml`, `.gitignore`, `spine_app/__init__.py`, `instance.py`, `settings.py` umsetzen**

Der Eintrag `spine-app` zeigt auf ein Modul, das erst Task 6 baut. Damit sich der Einstiegspunkt
schon jetzt auflöst, legt Task 3 `spine_app/launcher.py` als Platzhalter an: `main(argv=None) -> int`
schreibt „not built yet“ auf stderr und gibt `2` zurück. Task 6 ersetzt ihn.

- [ ] **Step 4: Tests laufen lassen**

Run: `python -m pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml .gitignore spine_app/ tests/test_app_instance.py tests/test_packaging.py
git commit -m "feat(app): spine_app package with the instance folder, its secret and the [app] settings"
```

---

### Task 4: Lesen: die Übersicht

**Files:**
- Create: `spine_app/queries/__init__.py`, `spine_app/queries/overview.py`
- Test: `tests/test_app_overview.py` (ohne Flask)

**Interfaces:**
- Consumes: `spine.config.load_config`, `ConfigError`, `home_wiki`; `spine.log.EventLog.document_overview()`;
  `spine.runlog.RunLog.last(1)`.
- Produces in `spine_app/queries/overview.py`:

```python
@dataclass(frozen=True)
class SourceInfo:
    format: str
    path: str            # as written in [[knowledge]]
    resolved: Path       # relative paths against the config file's folder (the CLI runs there, spec §5.3)
    exists: bool

@dataclass(frozen=True)
class SinkInfo:
    name: str
    provider: str
    target: str          # hindsight/radar: "<base_url> · <bank>" (a missing part as "?"); wiki: web_url, else repo
    approval: str
    content: str | None  # hindsight only; None means "chat"

@dataclass(frozen=True)
class RunInfo:
    command: str
    started_at: str
    finished_at: str | None
    rc: int | None
    error: str | None    # details["error"]
    n_warnings: int      # len(details.get("warnings", []))
    @property
    def state(self) -> str: ...   # "unfinished" (finished_at None), "ok" (rc 0), "issues" (otherwise)

@dataclass(frozen=True)
class Overview:
    config_error: str | None = None
    db_path: Path | None = None
    db_missing: bool = False
    db_error: str | None = None
    chats_total: int = 0
    chats_this_week: int = 0
    chats_by_source: dict[str, int] = field(default_factory=dict)
    topics: int | None = None          # page data files of the home wiki; None without one
    last_run: RunInfo | None = None
    sources: tuple[SourceInfo, ...] = ()
    sinks: tuple[SinkInfo, ...] = ()

def read_overview(config_path: Path, *, today: date) -> Overview: ...
```

Regeln für `read_overview`:
- **Konfiguration:** Lehnt `load_config` ab, kommt `Overview(config_error=str(exc))` zurück, sonst
  nichts.
- **Datenbank:** `cfg.db` (vom Kern schon verankert), sonst
  `config_path.parent / "knowledge" / "spine.db"`. Das ist die Vorgabe des Kerns, relativ zum
  Ordner der Konfiguration, in dem die App die CLI startet. Keine Datei → `db_missing=True`, und
  die Datenbank wird **nicht** geöffnet.
- **Lesen:** Sonst öffnen `EventLog` und `RunLog`, jeweils mit `contextlib.closing`. Ein
  `sqlite3.Error` wird zu `db_error=str(exc)`; Quellen und Ziele werden trotzdem gefüllt.
- **Woche:** `chats_this_week` zählt Chats mit `last_ts[:10] >= (today - timedelta(days=6)).isoformat()`.
- **Themen:** `topics` zählt `*.json` in `<repo der eigenen Wiki>/_meta/pages/`. Fehlen eine eigene
  Wiki oder der Ordner, ist es `None`.

- [ ] **Step 1: Tests schreiben**

Die Daten kommen aus dem echten Kern. Eine `spine.toml` mit
`[[knowledge]] path = "<absoluter Pfad zu tests/fixtures/claude_code>" format = "claude-code"`
und `db = "spine.db"`, dann `spine.cli.main(["ingest", "--config", str(cfg)])`.
- `test_overview_counts_chats_and_last_run`:
  - `chats_total` ist gleich der Zahl der Einträge von `EventLog(db).document_overview()` (im Test
    gezählt) und größer als 0
  - `chats_by_source == {"claude-code": chats_total}`
  - `last_run.command == "ingest"`, `last_run.state == "ok"`
- `test_overview_this_week_window`: `today` = das jüngste `last_ts`-Datum → mindestens 1; dasselbe
  plus 30 Tage → `0`.
- `test_fresh_instance_has_no_db_and_creates_none`: `MINIMAL_CONFIG` → `db_missing is True`,
  `chats_total == 0`, und `spine.db` existiert danach **nicht**.
- `test_corrupt_db_reports_error`: `spine.db` mit `b"not a database"` → `db_error` ist gesetzt, keine
  Ausnahme, `sources` ist gefüllt.
- `test_rejected_config_shows_core_message`: `[[sink]] name = "x" provider = "hindsight" aproval = "auto"`
  → `config_error` enthält `unknown key(s): aproval`.
- `test_topics_counts_page_data_of_the_home_wiki`:
  - eine Wiki-`[[sink]]` mit `repo = "wiki"` und zwei Dateien `wiki/_meta/pages/{a,b}.json` → `2`
    (`load_config` verlangt dafür kein `[enrich]`, und der Ordner muss kein git-Repo sein)
  - ohne Wiki → `None`
- `test_sources_and_sinks_are_listed`:
  - `[[knowledge]] path = "knowledge/claude-chat"` wird gegen den Konfig-Ordner aufgelöst,
    `exists` stimmt
  - ein Hindsight-Sink zeigt `target == "http://h:1 · b"`, `content is None`

- [ ] **Step 2: Tests laufen lassen**

Run: `python -m pytest -q tests/test_app_overview.py`
Expected: FAIL (`spine_app.queries` fehlt)

- [ ] **Step 3: `read_overview` und die Dataclasses umsetzen**

- [ ] **Step 4: Tests laufen lassen**

Run: `python -m pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine_app/queries/ tests/test_app_overview.py
git commit -m "feat(app): read the overview through the core (chats, last run, sources, sinks, topics)"
```

---

### Task 5: Web: Seiten und Schutz

**Files:**
- Create: `spine_app/web/__init__.py`, `spine_app/web/security.py`, `spine_app/web/routes.py`
- Create: `spine_app/web/templates/base.html`, `overview.html`, `locked.html`, `bye.html`
- Create: `spine_app/web/static/app.css`
- Test: `tests/test_app_web.py` (oben `flask = pytest.importorskip("flask")`)

**Interfaces:**
- Consumes: `Instance`, `load_or_create_secret` (Task 3); `read_overview`, `Overview` (Task 4).
- Produces: `spine_app.web.create_app(instance: Instance, *, secret: str, port: int, shutdown: Callable[[], None], today: Callable[[], date] = date.today) -> flask.Flask`.
- Produces in `spine_app/web/security.py`:
  - `cookie_name(instance: Instance) -> str` = `f"spine_app_{instance.instance_id}"`
  - `allowed_hosts(port: int) -> frozenset[str]` = `{f"127.0.0.1:{port}", f"localhost:{port}"}`
  - `install_guard(app: flask.Flask, *, secret: str, port: int, cookie: str) -> None`: ein
    `before_request`, der in dieser Reihenfolge prüft:
    1. `request.host` liegt nicht in `allowed_hosts(port)` → 403.
    2. Methode außer GET/HEAD/OPTIONS ohne passenden Ursprung → 403. Passend heißt: `Origin` ist
       gleich `f"http://{request.host}"`; fehlt `Origin`, muss `Referer` mit
       `f"http://{request.host}/"` beginnen.
    3. Endpunkt außerhalb von `{"routes.start", "routes.health", "static"}` und Cookie `cookie`
       nicht gleich `secret` (Vergleich mit `hmac.compare_digest`) → 401 mit `locked.html`.
- Produces in `spine_app/web/routes.py` (Blueprint `routes`):
  - `GET /start?key=…`: Passt der Schlüssel (`hmac.compare_digest`), kommt 303 auf `/` mit
    `Set-Cookie` (`HttpOnly`, `SameSite=Strict`, `Max-Age=31536000`, `Path=/`), sonst 403 ohne
    Cookie.
  - `GET /health`: JSON `{"app": "spine-app", "instance": instance.instance_id}`.
  - `GET /`: `overview.html` mit `read_overview(instance.config_path, today=today())`.
  - `POST /quit`: `bye.html`; `response.call_on_close(shutdown)`, damit erst die Antwort
    rausgeht.

Inhalt der Seiten (Deutsch, nach Ansicht 1 von `docs/superpowers/specs/2026-11-10-v2-mockups/frontend-entwurf.html`):
- **`base.html`:** Seitenleiste mit „Übersicht“ (aktiv) und einem Formular-Knopf „Beenden“
  (`POST /quit`). Weitere Menüpunkte kommen mit späteren Stufen, keine toten Links.
- **`overview.html`:** Kopf „Übersicht“ mit dem heutigen Datum, darunter Karten:
  - „Chats“: `chats_total`, darunter „+N diese Woche“
  - „Themen mit Seite“: `topics`, bei `None` „–“
  - „Letzter Lauf“: Befehl, Zeit; Zustand „läuft oder abgebrochen“ / „ohne Fehler“ / „mit
    Meldungen“, dazu `error` und die Zahl der Warnungen
  - Listen „Quellen“ (Format, Pfad, „fehlt“, wenn nicht vorhanden) und „Ziele“ (Name, Provider,
    Ziel)
  - Ist `config_error` gesetzt, steht nur ein Kasten mit der Meldung und dem Pfad der `spine.toml`.
  - Bei `db_missing` steht „Noch keine Daten eingelesen“ und als Hinweis bis Stufe B die Zeile
    `spine run --config <pfad>`.
  - Bei `db_error` steht ein Kasten mit der Meldung.
- **`locked.html`:** „Bitte über die Verknüpfung öffnen“, ein Satz, warum (Schutz vor fremden
  Seiten).
- **`bye.html`:** „Die App ist beendet. Du kannst den Tab schließen.“
- **`app.css`:** die Regeln aus dem `<style>` des Entwurfs, die diese Seiten brauchen, ohne die
  Entwurfs-Rahmen („Ansicht 1“ usw.). Keine Schriften und Bilder von außen.

- [ ] **Step 1: Tests schreiben**

Fixture: eine Instanz in `tmp_path` (`open_instance`), `secret = load_or_create_secret(inst)`, ein
`shutdown`, das seine Aufrufe zählt,
`app = create_app(inst, secret=secret, port=47117, shutdown=shutdown)`,
`client = app.test_client()`, Basis-URL `http://127.0.0.1:47117`. Ein Helfer
`logged_in(client)` ruft `/start?key=<secret>` auf.
- `test_foreign_host_is_refused`: `Host: evil.example:47117` → 403, auch auf `/health`.
- `test_localhost_host_is_accepted`: `Host: localhost:47117` auf `/health` → 200.
- `test_without_cookie_shows_the_locked_page`: `GET /` → 401, die Seite enthält
  „Bitte über die Verknüpfung öffnen“.
- `test_start_sets_the_cookie_and_redirects_without_the_key`:
  - 303, `Location` endet auf `/` und enthält kein `key`
  - `Set-Cookie` enthält `cookie_name(inst)`, `HttpOnly`, `SameSite=Strict`
  - danach `GET /` → 200
- `test_start_with_a_wrong_key_is_refused`: 403, kein `Set-Cookie`.
- `test_cookie_of_other_instance_is_not_accepted`:
  - zweite Instanz in anderem Ordner → `cookie_name` unterscheidet sich
  - ein Client mit nur deren Cookie (ihr eigener Wert) bekommt auf App A 401
- `test_post_without_origin_is_refused` und `test_post_with_a_foreign_origin_is_refused`: `POST /quit`
  mit gültigem Cookie → 403, `shutdown` nicht aufgerufen.
- `test_quit_with_own_origin_shuts_down_after_the_response`: `Origin: http://127.0.0.1:47117` →
  200, die Seite enthält „beendet“, `shutdown` genau einmal aufgerufen.
- `test_overview_renders_counts`: Instanz mit eingelesener Fixture wie in Task 4 → 200, die Zahl
  `chats_total` und `ingest` stehen in der Seite.
- `test_overview_renders_config_error`: `spine.toml` mit `aproval` → 200, die Meldung des Kerns
  steht in der Seite.
- `test_secret_never_in_rendered_pages`: Weder `/` (eingeloggt) noch die gesperrte Seite noch
  `/health` enthalten das Geheimnis.

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app --with pytest python -m pytest -q tests/test_app_web.py`
Expected: FAIL (`spine_app.web` fehlt)

- [ ] **Step 3: `create_app`, Schutz, Routen, Templates und CSS umsetzen**

`create_app` setzt `MAX_CONTENT_LENGTH = 64 * 1024` und loggt keine Request-URLs.

- [ ] **Step 4: Tests laufen lassen, in beiden Umgebungen**

Run: `uv run --extra app --with pytest python -m pytest -q` → PASS
Run: `python -m pytest -q` → PASS (`tests/test_app_web.py` übersprungen)

- [ ] **Step 5: Commit**

```bash
git add spine_app/web/ tests/test_app_web.py
git commit -m "feat(app): overview page behind host, origin and instance-cookie checks; quit"
```

---

### Task 6: Starter: Port, laufende Instanz, Browser, Beenden

**Files:**
- Modify: `spine_app/launcher.py` (ersetzt den Platzhalter aus Task 3)
- Create: `spine_app/__main__.py` (`raise SystemExit(main())`)
- Create: `docs/app.md`; Modify: `README.md`
- Test: `tests/test_app_launcher.py`: Tests, die waitress brauchen, mit `pytest.importorskip("waitress")`;
  `choose_port`, `find_running` und die Fehlerpfade von `main` laufen ohne.

**Interfaces:**
- Consumes: Task 3 (`open_instance`, `InstanceError`, `load_or_create_secret`, `read_app_settings`,
  `AppSettingsError`), Task 5 (`create_app`).
- Produces in `spine_app/launcher.py`:
  - `main(argv: list[str] | None = None) -> int`: Optionen `--config PATH` und `--no-browser`.
  - `choose_port(preferred: int) -> int`: `preferred`, wenn er sich auf `127.0.0.1` binden lässt,
    sonst ein freier Port vom Betriebssystem (Bind auf Port 0).
  - `find_running(instance: Instance, *, timeout: float = 1.0) -> int | None`: Der Port aus
    `app.json`, wenn `GET http://127.0.0.1:<port>/health` innerhalb von `timeout` mit
    `{"app": "spine-app", "instance": instance.instance_id}` antwortet, sonst `None`. Ein fehlendes
    oder kaputtes `app.json` ergibt ebenfalls `None`.
  - `start_url(port: int, secret: str) -> str` = `f"http://127.0.0.1:{port}/start?key={secret}"`
  - `serve(instance: Instance, *, port: int, secret: str, on_ready: Callable[[int], None]) -> None`:
    - Baut die App mit `create_app` und den Server mit
      `waitress.create_server(app, host="127.0.0.1", port=port, threads=4)`.
    - `shutdown` schließt den Server aus einem eigenen Thread.
    - Schreibt `app.json` (`{"port": effektiver Port, "pid": os.getpid(), "instance": id}`) und
      ruft `on_ready(effektiver Port)`.
    - Läuft bis `/quit`. Danach löscht es `app.json`, wenn darin noch die eigene `pid` steht.
  - `configure_logging(instance: Instance) -> None`: ein `RotatingFileHandler` auf `logs/app.log`
    (1 000 000 Bytes, 3 Sicherungen), Stufe INFO, für den Logger `spine_app` und `waitress`.
- Ablauf von `main`:
  1. Optionen lesen.
  2. `flask` und `waitress` importieren. Fehlt eins: auf stderr
     `spine-app needs the app extra: pip install 'spine[app]'` und `return 2`.
  3. `open_instance` und `read_app_settings`. Bei `InstanceError` oder `AppSettingsError`: Meldung
     auf stderr, `return 2`.
  4. `configure_logging`, dann das Geheimnis.
  5. Antwortet `find_running` mit einem Port: Browser auf `start_url` öffnen (außer
     `--no-browser`), auf stdout `spine-app is already running: http://127.0.0.1:<port>`,
     `return 0`.
  6. Sonst `choose_port(settings.port)`. Weicht der Port ab, steht das auf stdout und im Log.
  7. `serve(…, on_ready=…)`: `on_ready` schreibt `spine-app: http://127.0.0.1:<port>` auf stdout
     und ins Log, ohne `key`, und öffnet den Browser (außer `--no-browser`).
  8. `return 0`.

- [ ] **Step 1: Tests schreiben**

- `test_choose_port_prefers_the_configured_one_when_free` und
  `test_choose_port_falls_back_when_taken`: einen Socket auf einem Port halten → `choose_port(port)`
  liefert einen anderen, bindbaren Port.
- `test_find_running_is_none_without_app_json`
- `test_find_running_ignores_stale_app_json`: `app.json` zeigt auf einen Port, auf dem nichts
  lauscht → `None` (innerhalb des Timeouts).
- `test_find_running_ignores_other_instance`: ein kleiner `http.server` im Thread antwortet auf
  `/health` mit einer anderen Instanz-ID → `None`; mit der eigenen → sein Port.
- `test_main_hands_over_to_running_instance`:
  - ein solcher Server mit passender ID und `app.json`
  - `webbrowser.open` und `launcher.serve` sind per `monkeypatch` ersetzt, `serve` lässt den Test
    scheitern, wenn es aufgerufen wird
  - Ergebnis: `main(["--config", cfg])` → `0`, `webbrowser.open` einmal mit `start_url(<port>, secret)`
- `test_main_without_the_extra_says_how_to_install`: `builtins.__import__` per `monkeypatch` wirft
  bei `flask` einen `ImportError` → rc 2, stderr enthält `spine[app]`.
- `test_main_with_a_missing_config_fails`: `--config <fehlt>` → rc 2, stderr enthält `no spine.toml at`.
- `test_serve_answers_and_quits` (waitress echt):
  - `serve(inst, port=0, secret=s, on_ready=port_box.append)` läuft in einem Thread
  - `GET /health` → 200 mit der ID
  - `app.json` enthält den effektiven Port
  - `GET /start?key=s`, dann `POST /quit` mit `Origin` und dem Cookie → der Thread endet innerhalb
    von 5 s, `app.json` ist weg
- `test_secret_not_in_log`: derselbe Ablauf über einen gemeinsamen Helfer, vorher
  `configure_logging(inst)` und `on_ready` wie in `main` → `logs/app.log` enthält den Port, aber
  nicht das Geheimnis.

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app --with pytest python -m pytest -q tests/test_app_launcher.py`
Expected: FAIL (Platzhalter aus Task 3)

- [ ] **Step 3: `launcher.py` und `__main__.py` umsetzen**

- [ ] **Step 4: Doku**

- **`docs/app.md`** (neu, Englisch):
  - Installation mit dem Extra (`pip install '.[app]'` bzw. `uv run --extra app spine-app`)
  - Start mit und ohne `--config`, wo die Instanz liegt (die drei Pfade aus `default_home`)
  - was die Übersicht zeigt und dass sie nur liest
  - Beenden und zweiter Start
  - der Schutz: nur `127.0.0.1`, Host- und Origin-Prüfung, Instanz-Cookie über `/start`
  - wo das Log liegt
  - dass alles weiter über die CLI geht
- **`README.md`:** ein Absatz mit Verweis auf `docs/app.md`. Der Satz, dass pytest die einzige
  Entwicklungsabhängigkeit ist, wird ergänzt: Die App-Tests brauchen das Extra, Befehl wie unter
  Global Constraints.

- [ ] **Step 5: Tests laufen lassen, in beiden Umgebungen**

Run: `uv run --extra app --with pytest python -m pytest -q` → PASS
Run: `python -m pytest -q` → PASS

- [ ] **Step 6: Commit**

```bash
git add spine_app/launcher.py spine_app/__main__.py tests/test_app_launcher.py docs/app.md README.md
git commit -m "feat(app): spine-app starts on 127.0.0.1, hands over to a running instance, opens the browser, quits"
```

---

### Task 7: Abschluss: Vorführung mit echten Daten

Kein neuer Code; Fehler, die hier auffallen, werden mit Test im zuständigen Modul behoben.

- [ ] **Step 1: Die ganze Suite in beiden Umgebungen**

Run: `uv run --extra app --with pytest python -m pytest -q` und `python -m pytest -q`
Expected: beide PASS

- [ ] **Step 2: Frische Instanz (Bauender)**

In einem Wegwerf-Ordner eine `spine.toml` mit genau `MINIMAL_CONFIG` anlegen, dann
Run: `uv run --extra app spine-app --config <wegwerf>/spine.toml --no-browser`. Das echte Profil
bleibt unberührt; das Anlegen des Profil-Ordners deckt der Test in Task 3 ab.

Prüfen:
- `curl -s http://127.0.0.1:<port>/health` antwortet mit der ID.
- `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:<port>/` liefert `401`.
- Ein zweiter Start meldet „already running“ und endet.
- `POST /quit` ohne `Origin` liefert `403`.

Beenden über den Browser (`/start?key=…` aus `secrets/app.secret` des Wegwerf-Ordners öffnen,
„Beenden“ klicken) → der Prozess endet, `app.json` ist weg.

- [ ] **Step 3: Echte Instanz des Nutzers (Nutzer, mit Claude)**

- **Voraussetzung:** Seine `spine.toml` nutzt nach Task 1 keine direkten `api_key` mehr. Sonst
  zeigt die Übersicht die Ablehnung des Kerns, was zugleich ein guter Test von Review Focus 4 ist.
- **Start:** `uv run --extra app spine-app --config <Pfad zu seiner spine.toml>`; der Browser
  öffnet die Übersicht.
- **Abgleich:** Die Zahl der Chats ist gleich der Zeilenzahl von `spine docs --config …`. Der
  letzte Lauf ist gleich dem neuesten Eintrag des Laufprotokolls. Die Themen sind gleich der Zahl
  der Dateien in `_meta/pages/` der eigenen Wiki. Quellen und Ziele sind gleich der `spine.toml`.
- **Bedienung:** Ein Doppelstart öffnet denselben Tab, „Beenden“ beendet den Prozess.

- [ ] **Step 4: Ergebnis festhalten**

Ein Satz in der Spec (§7, Zeile A) mit Datum und Commit, dass Stufe A gegen echte Daten lief. Dazu
die Übergabe-Notiz im gemeinsamen Notizordner.

```bash
git add docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md
git commit -m "docs(spec): Stufe A der lokalen App gegen echte Daten geprüft"
```
