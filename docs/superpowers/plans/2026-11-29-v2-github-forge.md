# GitHub als dritte Forge, jede Forge in eigener Datei — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Wiki mit `forge = "github"` holt, veröffentlicht (direkt oder als Pull Request, mit Rückfall bei
geschütztem Branch), setzt Links und Anker und wird von `spine check` und der App so behandelt wie eines auf
Forgejo oder GitLab.

**Architecture:** `spine/wiki/forge.py` behält nur das Gemeinsame (Protokoll, Fehler, `_RestForge`, Token,
Konstanten, Hilfsfunktionen). Je Forge eine Datei im neuen Paket `spine/wiki/forges/` (`forgejo.py`,
`gitlab.py`, `github.py`); `forges/__init__.py` hält die eine Registry `FORGES`. Alles Forge-Eigene hängt an der
Klasse: `NAME` (Anzeigename), `ANCHORS` (Name der Anker-Regel für `wiki-schema.toml`), `slug`, `PULL_TERM`
(`"pull_request"` oder `"merge_request"`), Adressen, API. App und `pagefile` fragen nur die Klasse.

**Tech Stack:** Python 3.13 stdlib (`urllib`, `re`), pytest. Kein neues Paket.

**Spec:** Entscheidungen unten (Gespräch vom 2026-11-29); Thalamus' Gegenstück:
`thalamus/docs/superpowers/plans/2026-11-29-plan-22-forges-gitlab-github.md`.

**Testlauf:** `python3 -m pytest -q -p no:cacheprovider` aus dem Worktree-Root; vor Task 1 die Baseline notieren.

## Entscheidungen (die Spec)

1. Alle drei Forges sind für den Nutzer funktional gleich; Forge-Eigenes steht in der Datei der Forge.
2. GitHub: github.com (API `https://api.github.com/repos/<owner>/<repo>`) und GitHub Enterprise Server
   (`<scheme>://<host>/api/v3/repos/<owner>/<repo>`); Adresse `http(s)://host/owner/repo` wie Forgejo.
3. Rückfall auf einen Pull Request: GitHub nennt bei einem Branch kein „darf pushen“. `branch_rights` liefert
   `(protected, not protected and <Push-Recht aufs Repo>)`. Lehnt GitHub den Push ab und ist der Branch
   geschützt, geht der Stand als PR (bestehende Logik `rights == (True, False)` in `publish.py`). `spine check`
   meldet einen geschützten Branch als „protected: changes go as pull requests“. Die Abfrage der Schutzregeln
   selbst (`/protection`, Admin-Recht, bei privaten Repos ohne Pro 403) wird nicht benutzt.
4. Anker-Regel `"github"` als eigene Regel (heute gleich der von gitlab.com).
5. Live-Test gegen `https://github.com/example-user/test` (Token `~/.config/forge-dev/github-token`); für den
   Rückfall macht der Nutzer das Repo kurz öffentlich und schützt `main`.

## Global Constraints

- Token nur im Header: Forgejo `Authorization: token <t>`, GitLab `PRIVATE-TOKEN: <t>`, GitHub
  `Authorization: Bearer <t>`; git weiter `Authorization: Basic base64("spine:" + token)` (GitHub nimmt einen
  beliebigen Nutzernamen beim PAT — im Live-Test bestätigen). Keinem Redirect folgen.
- Jeder API-Fehler ist `ForgeError` mit Präfix `"GitHub API"` wie bei den anderen.
- Forgejo und GitLab bleiben byte-gleich (Links, Anker, Meldungen); bestehende Tests nur mit neuen Imports.
- Pre-v1: keine Shims; `spine.wiki.forge.FORGES` und `spine.wiki.anchors.gitlab_slug` gibt es danach nicht mehr.
- Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Leeres GitHub-Repo:** GitHub nennt kein `empty`. `GET {api}/commits?per_page=1` mit 409 ⇒ leer, 2xx ⇒
   nicht leer → Task 2 (`test_github_repository_empty`, `test_github_repository_not_empty`).
2. **Branch `spine/<name>` mit `/`:** `GET {api}/branches/spine/wiki` (GitHub nimmt `/` im Pfad) und
   `find_pull` mit `head=<owner>:spine/wiki` (urlencodet) → Task 2 (`test_github_branch_with_slash`,
   `test_github_find_pull_query`).
3. **PR aus einem Fork mit gleichem Branch-Namen** zählt nicht → Task 2 (`test_github_find_pull_ignores_fork`,
   über `_same_repo`).
4. **Ohne Token** (öffentliches Repo): `repository()` ⇒ `(empty, False)` ohne Fehler, obwohl `permissions`
   fehlt; `branch_rights` eines ungeschützten Branch ⇒ `(False, True)` → Task 2
   (`test_github_without_token`).
5. **Altes `wiki-schema.toml` eines GitLab-Wikis** bleibt `anchors = "gitlab"`; ein GitHub-Wiki bekommt
   `"github"` → Task 1/2 (`test_render_wiki_schema_per_forge`).

---

### Task 1: Paket `forges/` (reines Umziehen)

**Files:**
- Create: `spine/wiki/forges/__init__.py`, `spine/wiki/forges/forgejo.py`, `spine/wiki/forges/gitlab.py`
- Modify: `spine/wiki/forge.py` (Klassen und `FORGES` raus; `_ref`, `_same_repo`, `_integer`, `_field` bleiben
  hier, ohne führenden `_`, weil sie jetzt importiert werden), `spine/wiki/anchors.py` (nur noch `Slug`, `slug`,
  `numbered`), `spine/wiki/pagefile.py`, `spine/config.py`, `spine/wiring.py`,
  `spine_app/web/settings/sinks.py`, `spine_app/web/filters.py`
- Test: `tests/test_wiki_forge.py`, `tests/test_wiki_forge_gitlab.py`, `tests/test_wiki_pagefile.py`,
  `tests/test_sink_wiki_remote.py`, `tests/test_check.py`, `tests/test_cli_wiki.py`, `tests/test_wiki_init.py`,
  `tests/wiki_helpers.py` (nur Imports)

**Interfaces:**
- Produces:
  - `spine.wiki.forges.FORGES: dict[str, type[_RestForge]]` (`"forgejo"`, `"gitlab"`).
  - Jede Klasse: `NAME`, `ANCHORS: str` (`"forgejo"`, `"gitlab"`), `slug` (staticmethod),
    `PULL_TERM: str` (`"pull_request"`, GitLab `"merge_request"`).
  - `spine.wiki.forges.gitlab.gitlab_slug` (aus `anchors.py` hierher), `anchors.numbered(base, seen) -> str`
    (bisher `_numbered`).
  - `pagefile.render_wiki_schema(forge)`: `FORGES[forge].ANCHORS` mit Forge, sonst `"forgejo"`.
  - `filters.forge_name(key)`: `FORGES[key].NAME` (unbekannt: der Schlüssel); `filters.pr_term(forge)`:
    `t(f"format.{FORGES[forge].PULL_TERM}")`, ohne/unbekannte Forge `format.pull_request`.

- [ ] **Step 1:** In `tests/test_wiki_forge.py` `test_forges_registry` anpassen:
  `from spine.wiki.forges import FORGES`, `FORGES == {"forgejo": ForgejoForge, "gitlab": GitLabForge}`;
  neu `test_forge_class_parts`: `(ForgejoForge.NAME, ForgejoForge.ANCHORS, ForgejoForge.PULL_TERM) ==
  ("Forgejo", "forgejo", "pull_request")`, GitLab `("GitLab", "gitlab", "merge_request")`. Alle anderen Tests
  nur Imports umstellen.
- [ ] **Step 2:** `python3 -m pytest -q -p no:cacheprovider tests/test_wiki_forge.py` → FAIL.
- [ ] **Step 3:** Umziehen. `FORGE_NAMES` in `filters.py` entfällt; `pr_term` und `forge_name` wie oben.
- [ ] **Step 4:** Ganzer Testlauf → PASS, Zahl = Baseline + neue Tests; `ruff check .` sauber.
- [ ] **Step 5:** Commit `refactor(wiki): jede Forge in eigener Datei unter spine/wiki/forges/`.

### Task 2: `GitHubForge`

**Files:**
- Create: `spine/wiki/forges/github.py`
- Modify: `spine/wiki/forges/__init__.py`
- Test: `tests/test_wiki_forge_github.py`, `tests/test_wiki_pagefile.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `_RestForge`, `ForgeError`, `RepositoryNotFound`, `ref`, `same_repo` aus `spine/wiki/forge.py`;
  `anchors.numbered`.
- Produces: `GitHubForge` mit `NAME = "GitHub"`, `ANCHORS = "github"`, `PULL_TERM = "pull_request"`,
  `slug = staticmethod(github_slug)`; `github_slug(heading, seen) -> str`.

- [ ] **Step 1: Tests** (`RecordingTransport` aus `tests/test_wiki_forge.py` wiederverwenden;
  `WEB = "https://github.com/example-user/wiki"`, `API = "https://api.github.com/repos/example-user/wiki"`):
  - `test_github_parse_web_url`: github.com ⇒ `(API, "example-user/wiki")`; `https://ghe.example/o/r` ⇒
    `("https://ghe.example/api/v3/repos/o/r", "o/r")`; `https://github.com:8443/o/r` ⇒ Enterprise-Form;
    `.git`, `/` am Ende, drei Teile, Credentials ⇒ `ValueError` ohne den Wert.
  - `test_github_links`: `edit_url("main", "pages/a b.md") == WEB + "/edit/main/pages/a%20b.md"`,
    `history_url(...) == WEB + "/commits/main/pages/a%20b.md"`.
  - `test_github_slug`: wie GitLab (`"fragen--antworten"`, `"version-35"`, `"einaus"`, `"größe-und-ü"`,
    `"a---b"`, Dubletten `-1`).
  - `test_github_auth_header`: Header `Authorization: Bearer TOKEN` (über `_auth_header`).
  - `test_github_repository_not_empty`: GET API `{"permissions": {"push": True}}`, GET
    `API + "/commits?per_page=1"` 200 `[...]` ⇒ `(False, True)`.
  - `test_github_repository_empty`: commits 409 ⇒ `(True, …)`.
  - `test_github_repository_not_found`: 404 ⇒ `RepositoryNotFound`.
  - `test_github_repository_without_permissions`: mit Token, ohne `permissions` ⇒ `ForgeError`.
  - `test_github_branch_rights`: `{"protected": True}` ⇒ `(True, False)` ohne weiteren Aufruf;
    `{"protected": False}` + Repo `push: True` ⇒ `(False, True)`; `push: False` ⇒ `(False, False)`;
    fehlendes `protected` ⇒ `ForgeError`; 404 wie Basis.
  - `test_github_branch_with_slash`: URL `API + "/branches/spine/wiki"`.
  - `test_github_find_pull_query`: GET `API + "/pulls?state=open&head=example-user%3Aspine%2Fwiki&base=main&per_page=100"`;
    Treffer ⇒ `html_url`; `test_github_find_pull_ignores_fork` ⇒ `None`.
  - `test_github_open_pull`: POST `API + "/pulls"` `{"head", "base", "title", "body"}` ⇒ `html_url`.
  - `test_github_without_token`: siehe Review Focus 4.
  - `test_render_wiki_schema_per_forge`: `"github"` ⇒ `anchors = "github"`, `"gitlab"` ⇒ `"gitlab"`, `None`
    ⇒ `"forgejo"`.
  - `test_config.py::test_config_github_web_url`: `forge = "github"` mit gültiger/ungültiger Adresse.
- [ ] **Step 2:** `python3 -m pytest -q -p no:cacheprovider tests/test_wiki_forge_github.py` → FAIL.
- [ ] **Step 3:** Umsetzen. `repository()`: GET API (404 ⇒ `_not_found()`); `push` aus `permissions.push`,
  mit Token Pflicht-Boolean, ohne Token `False`; `empty` über `commits?per_page=1` (409 ⇒ True, sonst `_check`,
  dann False). `branch_rights()` überschreibt die Basis: 404 wie dort; `protected` Pflicht-Boolean; geschützt ⇒
  `(True, False)`; sonst `(False, self.repository()[1] if self._token else True)`. `_branch_url`: `quote(branch)`
  (`/` bleibt); `_branches_url`: `?per_page=100`. Zusätzliche Header `Accept: application/vnd.github+json`
  und `X-GitHub-Api-Version: 2022-11-28`: dafür bekommt `_RestForge` ein Klassenattribut
  `_EXTRA_HEADERS: tuple[tuple[str, str], ...] = ()`, das `_http` setzt (der `Accept`-Header ersetzt dann den
  allgemeinen). In `FORGES` eintragen.
- [ ] **Step 4:** Ganzer Testlauf → PASS.
- [ ] **Step 5:** Commit `feat(wiki): GitHub als dritte Forge`.

### Task 3: App, `spine check` und Doku

**Files:**
- Modify: `spine_app/i18n/de.toml`, `spine_app/i18n/en.toml`, `docs/wiki-forges.md`, `docs/sinks.md`,
  `docs/wiki.md`, `docs/wiki-sharing.md`, `docs/app-settings.md`, `docs/architecture.md`, `docs/extending.md`,
  `README.md`, `spine.toml.example`, `spine/check.py` (nur Docstring „GETs … on GitHub“)
- Test: `tests/test_app_settings_sinks.py`, `tests/test_app_i18n.py`, `tests/test_check.py`

- [ ] **Step 1: Tests**
  - `test_app_settings_sinks.py::test_wiki_form_offers_github`: Auswahl enthält `("github", "GitHub")`;
    Speichern mit `forge=github`, `web_url=https://github.com/you/wiki` schreibt `[wikis.<name>]` richtig.
  - `test_check.py::test_check_github_protected_branch`: `FORGES["github"]` mit gemocktem Transport,
    `protected: True` ⇒ `ok`, „main is protected: changes go as pull requests“.
- [ ] **Step 2:** Die beiden Tests → FAIL.
- [ ] **Step 3:** Texte: jedes „Forgejo oder GitLab“ / „Forgejo or GitLab“ wird „Forgejo, GitLab oder GitHub“
  (`grep -rn -i 'forgejo' spine_app/i18n docs/*.md README.md spine.toml.example`). `more_token_html`: GitHub
  „Fine-grained Token, nur dieses Repository, Contents und Pull requests: Read and write“; neu
  `more_github_html`: Branch-Schutz gibt es bei privaten Repos nur mit Pro/Team; ein Admin pusht auch in einen
  geschützten Branch, sofern „Do not allow bypassing“ aus ist. `web_url_placeholder` bleibt.
  `docs/wiki-forges.md`: Titel „A forge (Forgejo, GitLab, GitHub)“, Abschnitt GitHub unter „Connecting a
  forge“ mit Token und Rückfall-Regel (Entscheidung 3); `docs/extending.md`: „Eine Forge hinzufügen“ — eine
  Datei in `spine/wiki/forges/`, ein Eintrag in `FORGES`; die Anker-Regel braucht Thalamus' Gegenstück.
- [ ] **Step 4:** Ganzer Testlauf → PASS; `ruff check .` sauber.
- [ ] **Step 5:** Commit `docs: GitHub als Forge in App und Doku`.

### Task 4: Live gegen GitHub

Keine Code-Änderung, außer ein Fehler zeigt sich (dann Test + Fix, eigener Commit).

- [ ] **Step 1:** Instanz im Scratchpad: `spine.toml` mit `[wikis.gh]`
  (`web_url = "https://github.com/example-user/test"`, `forge = "github"`,
  `token_file = "<home>/.config/forge-dev/github-token"`) und `[sinks.gh]` (`provider = "wiki"`, `wiki = "gh"`).
- [ ] **Step 2:** `spine wiki init --sink gh` und `spine check` → „can push to main“.
- [ ] **Step 3:** Ein `spine run` mit einem kleinen Chat ⇒ Commit landet auf `main` (`pushed=main`).
- [ ] **Step 4:** `mode = "pr_only"` ⇒ PR von `spine/gh` nach `main`; zweiter Lauf ⇒ `updated`.
- [ ] **Step 5:** Nutzer macht das Repo öffentlich und schützt `main` (PR-Pflicht, „Do not allow bypassing“).
  `mode = "direct_write"` ⇒ `NOTE: push to main refused (protected branch); opened pull request …`. Danach
  Nutzer: Schutz weg, Repo wieder privat; PRs schließen.
- [ ] **Step 6:** Ergebnis in `docs/wiki-forges.md` („tried against github.com, 2026-11-29“).
