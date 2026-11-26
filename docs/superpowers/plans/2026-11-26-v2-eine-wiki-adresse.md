# Spine: eine Wiki-Adresse — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `[wikis.<n>]` verliert `repo_url`; Spine klont, holt und pusht `web_url + ".git"`, abgeleitet von einer
Funktion; SSH entfällt; das Wiki-Formular der App hat ein Adressfeld.

**Architecture:** `clone_url(web_url)` in `spine/wiki/forge.py` (wie Thalamus' `clone_url` in
`src/thalamus/core/connections.py`). `load_config` (`_parse_forge`) leitet daraus das interne Feld
`SinkConfig.clone_url` ab; alles Weitere (Sink-Bau, `spine wiki init`, `spine check`, Publisher, `check_origin`) liest
dieses Feld. Tests, die lokal klonen, ersetzen `spine.config.clone_url` per Monkeypatch (eine Naht).

**Tech Stack:** Python 3, pytest, Starlette/Jinja (spine_app), TOML-Kataloge de/en.

**Spec:** knowledge-proxy, Branch `claude/v2-interface-feedback-aaf809`,
`docs/superpowers/specs/2026-11-26-plan-20-oberflaeche-runde-2-design.md` §5.1 (gemeinsamer Vertrag) und §5.5 (Spine).

## Global Constraints

- Klon-Adresse = `web_url + ".git"`, für Forgejo und GitLab gleich; `check_origin` vergleicht weiter exakt.
- Kein Übergang, keine Warnung, keine Migration für `repo_url`: in `spine.toml` ist es danach ein unbekannter
  Schlüssel wie jeder andere (`config.connection_keys`).
- `web_url` bleibt auch in Tests eine Forge-Adresse; kein `file://` in `web_url`, kein versteckter Test-Schlüssel.
- SSH entfällt: kein `GIT_SSH_COMMAND`, keine `SSH_OPTIONS`, keine scp-/`ssh://`-Prüfung. Lokale Wikis ohne Forge
  bleiben wie sie sind.
- Formularfeld: „Adresse des Repositorys (https)“ / “Repository address (https)”, mit Hinweis, dass Spine von ihr
  klont und die Links auf die Seiten bildet. Kein Feld „Klon-URL“ mehr.
- Doku englisch, Plan deutsch; schlanker Code.

## Entscheidungen (Spec §7, dem Plan überlassen)

- **Tests ersetzen die Ableitung** per `monkeypatch.setattr("spine.config.clone_url", …)`; Fixture
  `clone_from` in `tests/conftest.py` (nimmt einen Pfad oder eine URL, liefert für jede `web_url` dieselbe).
- **Abweichende Remote-Adresse:** Spine stellt nichts um; die Meldung nennt die erwartete Adresse (sie trägt keine
  Zugangsdaten mehr, `parse_web_url` lässt keine zu) und den Befehl:
  `wiki repo <repo>: origin is not <clone_url>, the clone URL of its wiki connection; clone it (spine wiki init)`
  und in `init_wiki`: `wiki repo <repo> exists but is not a clone of <full_name> (its origin must be <clone_url>)`.
  Die tatsächliche `origin` wird weiter nie genannt (kann Zugangsdaten tragen).
- Internes Feld heißt `clone_url` (SinkConfig, `Publisher(clone_url=…)`, `Publisher.clone_url`,
  `init_wiki(repo, clone_url, …)`, `check_origin(repo, clone_url)`), damit kein `repo_url` mehr im Code steht, das es
  in der Config nicht gibt.

## Review Focus

- Alte `spine.toml` mit `repo_url` → `load_config` lehnt mit `config.connection_keys` ab, `repo_url` unter den
  unbekannten Schlüsseln (Test in Task 1).
- `origin` auf die alte ssh- oder `.git`-lose Adresse → `check_origin` lehnt ab und nennt `web_url + ".git"`
  (Test in Task 1).
- `web_url` mit `.git` oder `/` am Ende → weiter abgelehnt, sonst entstünde `….git.git` (bestehende Tests der Forges;
  in Task 1 prüfen, dass sie bleiben).
- Ein vom Nutzer gesetztes `GIT_SSH_COMMAND` → Spine fasst es nicht an und setzt selbst keins (Test in Task 2).
- Formular einer alten Verbindung mit `repo_url` → bleibt in der Datei, der Kern meldet den unbekannten Schlüssel;
  gewollt (keine Migration), kein Test.

---

### Task 1: Kern — `clone_url`, Config ohne `repo_url`

**Files:**
- Modify: `spine/wiki/forge.py` (neue Funktion), `spine/config.py` (Feld, Schlüssel, `check_repo_url`/`_SCP_URL`
  weg, `_parse_wiki_connection`, `_parse_forge`, Docstrings), `spine/messages.py` (`config.repo_url*` weg),
  `spine_app/i18n/de.toml`, `en.toml` (dieselben Fehlertexte weg), `spine/sink/__init__.py`, `spine/cli.py`,
  `spine/check.py`, `spine/wiki/publish.py`, `spine/wiki/init.py`, `spine/wiki/remote.py`
- Test: `tests/conftest.py` (Fixture), `tests/test_config.py`, `tests/test_config_messages.py`, `tests/test_cli_wiki.py`,
  `tests/test_check.py`, `tests/test_sink_wiki_remote.py`, `tests/test_wiki_init.py`, `tests/test_wiki_remote.py`,
  `tests/test_wiki_forge*.py`; Config-Texte mit `repo_url` in den übrigen Tests (`test_backup_*`, `test_app_*`,
  `test_cli_enrich.py`) verlieren die Zeile.

**Interfaces:**
- Produces: `spine.wiki.forge.clone_url(web_url: str) -> str` (= `f"{web_url}.git"`); `SinkConfig.clone_url: str | None`
  (None ohne Forge); `Publisher(..., clone_url: str, ...)`, Property `clone_url`;
  `init_wiki(repo, clone_url, forge, branch, token, *, token_source="")`; `check_origin(repo, clone_url)`.

- [ ] **Step 1: Failing tests**
  - `test_clone_url_appends_git`: `clone_url("https://git.example.org/me/wiki") == "https://git.example.org/me/wiki.git"`,
    `clone_url("https://gitlab.com/team/sub/docs") == "https://gitlab.com/team/sub/docs.git"`.
  - `test_config`: eine Verbindung ohne `repo_url` lädt, `sink.clone_url == web_url + ".git"`; eine mit `repo_url`
    → `ConfigError` `config.connection_keys`, Meldung enthält `repo_url`. Die bisherigen `repo_url`-Tests
    (Pflicht, Formen, Zugangsdaten) entfallen.
  - `test_wiki_remote`/`test_wiki_init`: `check_origin` mit origin = ssh-Form oder ohne `.git` → Meldung
    `wiki repo {repo}: origin is not {url}, the clone URL of its wiki connection; clone it (spine wiki init)`.
- [ ] **Step 2: Laufen lassen, FAIL erwartet** — `rtk proxy uv run pytest tests/test_config.py tests/test_wiki_remote.py tests/test_wiki_init.py -q`
- [ ] **Step 3: Umsetzen** wie unter Interfaces; `_parse_forge` setzt `"clone_url": clone_url(connection["web_url"])`
  (`clone_url` per `from spine.wiki.forge import … clone_url` in `spine/config.py`, die Monkeypatch-Naht).
- [ ] **Step 4: Tests umstellen**: Fixture `clone_from(monkeypatch)` → `def use(target: Path | str)` setzt
  `spine.config.clone_url` auf `lambda web_url: target.as_uri() if Path else target`; `_wiki_on_forge`,
  `_init_setup`, `_ForgeWiki`, `_forge_wiki` schreiben kein `repo_url` mehr und nutzen sie. Meldungstexte anpassen.
- [ ] **Step 5: Ganze Suite** — `rtk proxy uv run pytest -q -x` → grün.
- [ ] **Step 6: Commit** `feat(wiki): one address — clone web_url + ".git", no repo_url`

### Task 2: SSH aus `spine/wiki/git.py`

**Files:** Modify `spine/wiki/git.py` (`SSH_OPTIONS`, `GIT_SSH_COMMAND`, Kommentare/Docstring); Test
`tests/test_wiki_git.py` (oder wo `auth_env` getestet wird).

- [ ] **Step 1: Failing test** `test_auth_env_sets_no_ssh_command`: `"GIT_SSH_COMMAND" not in auth_env(None)`;
  bestehende SSH-Tests entfernen.
- [ ] **Step 2: FAIL** prüfen. **Step 3:** SSH-Teil streichen. **Step 4:** Suite grün.
- [ ] **Step 5: Commit** `refactor(wiki): drop ssh from git's environment`

### Task 3: App — ein Adressfeld

**Files:** Modify `spine_app/web/settings/sinks.py` (`_wiki_form`, `_WikiInput`: `repo_url` weg),
`spine_app/web/templates/_settings_sinks.html` (Feld weg, Hinweis zu `web_url`), `spine_app/queries/settings.py`
(`WikiForm.repo_url`, `shown_repo_url`, Import `check_repo_url` weg), `spine_app/i18n/de.toml`, `en.toml`.
Test: `tests/test_app_settings_web.py`, `tests/test_app_config_edit.py`, `tests/test_app_settings_tags.py`.

- [ ] **Step 1: Failing tests**: Formular zeigt kein `name="repo_url"`; Label „Adresse des Repositorys (https)“ und der
  Hinweis (id `web-url-help-<form.at>`, per `also` am Feld); Speichern schreibt in `[wikis.<n>]` nur
  `forge`, `web_url`, `branch` (kein `repo_url`) und die gespeicherte Datei lädt.
- [ ] **Step 2: FAIL.** **Step 3: Umsetzen.** Texte:
  - de `web_url = "Adresse des Repositorys (https)"`, `web_url_hint = "Die Adresse des Repositorys im Browser, z. B. https://git.example.org/ich/wiki; von ihr klont Spine, und daraus bildet es die Links auf die Seiten."`
  - en `web_url = "Repository address (https)"`, `web_url_hint = "The repository's address in the browser, e.g. https://git.example.org/me/wiki; Spine clones from it and builds the links to the pages from it."`
  - `repo_url`, `repo_url_placeholder` entfallen in beiden Katalogen.
- [ ] **Step 4:** Suite grün. **Step 5: Commit** `feat(app): the wiki form has one address field`

### Task 4: Beispieldatei und Doku

**Files:** `spine.toml.example`, `docs/wiki.md`, `docs/sinks.md`, `docs/app.md`, `docs/extending.md`.

- [ ] `repo_url`-Zeilen und SSH-Erwähnungen raus; ein Satz: Spine klont `web_url + ".git"`, origin muss genau das
  sein; Klonen von Hand: `git clone <web_url>.git`. Low-speed-Satz ohne ssh.
- [ ] `rtk proxy grep -rn "repo_url\|ssh" spine spine_app docs/*.md spine.toml.example README.md` → nur noch
  gewollte Treffer (keine).
- [ ] Suite grün (Tests, die `spine.toml.example` laden). **Commit** `docs: one wiki address`
