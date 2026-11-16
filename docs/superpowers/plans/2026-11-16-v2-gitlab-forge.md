# GitLab als zweite Forge — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Wiki-`[[sink]]` mit `forge = "gitlab"` holt, veröffentlicht, stellt Merge Requests und setzt Links und Anker auf gitlab.com (und self-hosted GitLab im Host-Root) so wie heute mit Forgejo, inklusive Subgruppen.

**Architecture:** Neue Klasse `GitLabForge` neben `ForgejoForge` in `spine/wiki/forge.py`, beide auf einem geteilten HTTP-Unterbau. Adress-Prüfung und Anker-Regel hängen als Klassen-Attribute an der Forge-Klasse (`FORGES[name].parse_web_url`, `.slug`), damit Config und Wikis ohne Forge keine Instanz brauchen. Origin-Abgleich vergleicht den ganzen Projektpfad statt `owner/repo`.

**Tech Stack:** Python 3.13 stdlib (`urllib`, `re`), pytest. Kein neues Paket.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-gitlab-forge-design.md`

**Testlauf:** `python3 -m pytest -q -p no:cacheprovider` aus dem Worktree-Root (Baseline 2026-11-16: 1911 passed, 22 skipped).

## Global Constraints

- Nur `spine/`, `tests/`, `docs/`, `spine.toml.example`. **`spine_app/` wird nicht angefasst** (Frontend läuft parallel in einem anderen Branch; Notizen in Spec §7).
- Das Token nur in einem Request-Header (GitLab: `PRIVATE-TOKEN: <token>`, Forgejo unverändert `Authorization: token <token>`), nie in URL, Meldung, Log; keinem Redirect folgen; Token in zitierten Antworten geschwärzt (`<token>`).
- Jeder API-Fehler ist `ForgeError` mit Methode, Pfad (ohne Host), Status und Antwort-Auszug; Präfix `"Forgejo API"` bzw. `"GitLab API"`.
- Forgejo-Verhalten bleibt byte-gleich: Links, Anker, Meldungstexte, Adress-Regeln, Origin-Prüfung. Die bestehenden Forgejo-Tests bleiben inhaltlich unverändert (nur Aufrufstellen dürfen umziehen).
- GitLab-Adressen: `http(s)://host/<teil>/<teil>[/<teil>…]`, mindestens zwei Teile, Zeichen `[A-Za-z0-9_.-]`, kein Teil `.`, `..` oder `-`, kein `.git` am Ende, keine Credentials, kein `/` am Ende, kein Unterpfad-GitLab.
- GitLab-API-Basis: `<scheme>://<host>/api/v4/projects/<quote(full_name, safe="")>`; Branch-Namen in Pfaden `quote(branch, safe="")`.
- Push-Recht GitLab = effektive Rolle ≥ 30 (Developer) aus `GET /user` + `GET /projects/:id/members/all/:user_id`.
- Pre-v1: keine Kompatibilitäts-Shims, keine Migrationskommentare.
- Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Branch `spine/<name>` mit `/`** gegen die GitLab-API: muss als `spine%2F<name>` im Pfad bzw. Query landen, sonst 404 und ein zweiter MR je Lauf → Task 2 (`test_gitlab_branch_with_slash_is_encoded`, `test_gitlab_find_pull_encodes_branches`).
2. **Origin per SSH für ein Subgruppen-Projekt** (`git@gitlab.com:g/s/p.git`, `ssh://git@gitlab.com:22/g/s/p.git`) muss als `g/s/p` passen; `g2/s/p` darf nicht passen → Task 3 (`test_check_origin_subgroup_forms`).
3. **Falsche Forge-Adresse:** Forgejo mit drei Pfadteilen bleibt abgelehnt, GitLab mit einem Teil oder mit `/-/` wird abgelehnt — mit der Config-Meldung, ohne die URL zu wiederholen → Task 1 + 2 (`test_forgejo_web_url_rules_unchanged`, `test_gitlab_parse_web_url`), Task 5 (`test_config_gitlab_web_url`).
4. **Überschriften mit `&`, `.`, `/`, Umlauten und Dubletten** auf GitLab: Inhaltsverzeichnis-Link und `validate_page` müssen dieselbe Regel nehmen, sonst gilt eine gültige Seite als ungültig (alte Seite bleibt stehen) → Task 4 (`test_gitlab_contents_and_validation_agree`).
5. **Mitglied mit Rolle aus der Obergruppe / ohne Mitgliedschaft:** `members/all` liefert die vererbte Rolle; 404 dort heißt „kein Mitglied“ → `False`, kein Fehler → Task 2 (`test_gitlab_repository_push_from_inherited_role`, `test_gitlab_repository_not_a_member`).

---

### Task 1: Geteilter HTTP-Unterbau und Adress-Prüfung je Forge-Klasse (reines Refactoring)

**Files:**
- Modify: `spine/wiki/forge.py`
- Modify: `spine/config.py:278-287` (`_parse_forge`), Kommentar `:469`
- Test: `tests/test_wiki_forge.py`, `tests/test_config.py`

**Interfaces:**
- Produces:
  - Basisklasse `_RestForge` (Name frei, privat) mit `__init__(self, web_url: str, token: str | None, *, transport: Transport | None = None)`, das `parse_web_url` der Klasse aufruft, Token prüft (`is_secret_word`), `self._api`, `self._web`, `self.full_name` setzt; geteilt: `_check`, `_excerpt`, `_html_url`-artige Helfer, `_http`, `_send`, `_NoRedirect`, `_parse`.
  - Klassen-Attribute je Forge: `NAME: str` (`"Forgejo"`, für `"<NAME> API <METHOD> <path>"`), `_auth_header(token) -> tuple[str, str]`.
  - `ForgejoForge.parse_web_url(web_url: str) -> tuple[str, str]` als `staticmethod`: `(api_base, full_name)`; `ValueError` mit der bisherigen Meldung. Das modulweite `parse_web_url` entfällt.
  - `FORGES: dict[str, type]` — jede Klasse hat `parse_web_url` (static) und, ab Task 4, `slug` (static).
  - `config._parse_forge` ruft `FORGES[forge].parse_web_url(web_url)`; ohne gültiges `forge` wird `web_url` nicht geparst (die Fehler „unknown forge“ / „forge and web_url go together“ greifen).
- Consumes: nichts.

- [ ] **Step 1: Tests umstellen und ergänzen**
  - In `tests/test_wiki_forge.py` `parse_web_url(...)` → `ForgejoForge.parse_web_url(...)`; die erwarteten Werte werden `(API, "o/r")`-Paare statt `(API, WEB)` (zweites Element ist jetzt `full_name`). Alle anderen Forgejo-Tests unverändert.
  - Neu `test_forgejo_web_url_rules_unchanged`: `ForgejoForge.parse_web_url("https://h/g/s/p")` → `ValueError`; Meldung enthält `"http(s)://host/owner/repo"` und nicht `"g/s/p"`.
  - Neu `test_error_prefix_names_the_forge`: ein 500 auf `repository()` → Meldung beginnt mit `"Forgejo API GET /api/v1/repos/"`.
  - In `tests/test_config.py`: `test_config_web_url_without_forge` — `[[sink]]` wiki mit `web_url` aber ohne `forge` → `ConfigError` mit `"forge and web_url go together"`.

- [ ] **Step 2: Laufen lassen** — `python3 -m pytest -q -p no:cacheprovider tests/test_wiki_forge.py tests/test_config.py` → FAIL (`ForgejoForge.parse_web_url` fehlt; der Config-Test kann schon grün sein — dann ist er nur Absicherung).

- [ ] **Step 3: Umbauen** wie in Interfaces. `_where(method, url)` bekommt den Forge-Namen (`f"{name} API {method} {path}{?query}"`). Docstrings, die „Forgejo“ nur als Beispiel nennen, bleiben; der Modul-Docstring und der Kommentar über `FORGES` verlieren „GitLab follows with project 2“ erst in Task 2.

- [ ] **Step 4: Ganze Suite** — `python3 -m pytest -q -p no:cacheprovider` → alles grün (1911+neue passed).

- [ ] **Step 5: Commit** — `refactor(forge): share the HTTP base; each forge class parses its own web_url`

---

### Task 2: `GitLabForge`

**Files:**
- Modify: `spine/wiki/forge.py` (Klasse + `FORGES["gitlab"]`, Modul-Docstring)
- Create: `tests/test_wiki_forge_gitlab.py` (Muster: `_Transport` aus `tests/test_wiki_forge.py` — zeichnet `(method, url, body)` auf, gibt vorbereitete `(status, data)` zurück; ggf. in `tests/wiki_helpers.py` teilen)

**Interfaces:**
- Consumes: Basisklasse, `NAME`, `_auth_header`, `parse_web_url`-Konvention aus Task 1.
- Produces: `GitLabForge(web_url: str, token: str | None, *, transport: Transport | None = None)` mit allen `Forge`-Methoden; `GitLabForge.parse_web_url(web_url) -> tuple[str, str]` (static); `FORGES == {"forgejo": ForgejoForge, "gitlab": GitLabForge}`.

Konstanten in den Tests: `WEB = "https://gitlab.example/g/s/p"`, `API = "https://gitlab.example/api/v4/projects/g%2Fs%2Fp"`, `TOKEN = "glpat-abc123"`.

- [ ] **Step 1: Failing tests schreiben** (jeder Test prüft auch die aufgezeichneten URLs):
  - `test_gitlab_parse_web_url`: `WEB` → `(API, "g/s/p")`; `"http://h:8080/a/b"` → `("http://h:8080/api/v4/projects/a%2Fb", "a/b")`; `ValueError` für `"https://h/p"`, `"https://h/g/-/p"`, `"https://h/g/p.git"`, `"https://h/g/p/"`, `"https://u:pw@h/g/p"`, `"ssh://h/g/p"`, `"https://h/g/../p"`; Meldung wiederholt die URL nie.
  - `test_gitlab_links`: `edit_url("main", "chats/2026/a b.md") == WEB + "/-/edit/main/chats/2026/a%20b.md"`; `history_url("spine/w", "x.md") == WEB + "/-/commits/spine/w/x.md"`.
  - `test_gitlab_sends_private_token_header`: mit Default-Transport und gepatchtem `_OPENER.open` (wie die bestehenden Forgejo-Netztests) trägt der Request `PRIVATE-TOKEN: glpat-abc123` als unredirected header und kein `Authorization`; ohne Token keinen der beiden.
  - `test_gitlab_repository_push_from_inherited_role`: Antworten `GET API` → `200 {"empty_repo": False}`, `GET .../api/v4/user` → `200 {"id": 7}`, `GET API/members/all/7` → `200 {"access_level": 30}` ⇒ `(False, True)`; mit `access_level: 20` ⇒ `(False, False)`.
  - `test_gitlab_repository_not_a_member`: `members/all/7` → 404 ⇒ `(…, False)`, kein Fehler.
  - `test_gitlab_repository_without_token`: nur ein Request (`GET API`) ⇒ `(empty_repo, False)`.
  - `test_gitlab_repository_not_found`: 404 → `RepositoryNotFound`; Text mit Token wie Forgejos („…to this token (HTTP 404: it does not exist, or the token has no access)“), ohne Token mit „set token_env or token_file“; `"g/s/p"` im Text.
  - `test_gitlab_repository_bad_shape`: `{"empty_repo": "no"}` → `ForgeError` mit `"empty_repo"`.
  - `test_gitlab_has_branch`: 200 → True, 404 → False, 500 → `ForgeError`.
  - `test_gitlab_branch_with_slash_is_encoded`: `has_branch("spine/w")` fragt `API + "/repository/branches/spine%2Fw"`.
  - `test_gitlab_branches`: URL `API + "/repository/branches?per_page=100"`, Antwort-Namen als Liste; Nicht-Liste → `ForgeError`.
  - `test_gitlab_branch_rights`: `{"protected": True, "can_push": False}` ⇒ `(True, False)`; fehlende Booleans → `ForgeError` mit `"protected"` und `"can_push"`; 404 mit Token ⇒ `(False, <push aus repository()>)`; 404 ohne Token ⇒ `(False, True)`.
  - `test_gitlab_find_pull_encodes_branches`: `find_pull("spine/w", "main")` fragt `API + "/merge_requests?state=opened&source_branch=spine%2Fw&target_branch=main&per_page=100"`; gibt `web_url` des ersten MR mit `source_project_id == target_project_id` zurück; ein MR mit verschiedenen IDs (Fork) → `None`; leere Liste → `None`.
  - `test_gitlab_open_pull`: `open_pull("spine/w", "main", "t", "b")` sendet `POST API + "/merge_requests"` mit Body genau `{"source_branch": "spine/w", "target_branch": "main", "title": "t", "description": "b"}`; 201 mit `web_url` ⇒ diese URL; Antwort ohne `web_url` → `ForgeError`.
  - `test_gitlab_errors_never_show_the_token`: 401 mit Body, der das Token enthält → Meldung beginnt mit `"GitLab API GET /api/v4/projects/g%2Fs%2Fp"`, enthält `"HTTP 401"` und `"<token>"`, nicht `TOKEN`.
  - `test_gitlab_redirect_is_refused`: ein 301 im Default-Transport → `ForgeError` mit `"not followed (check web_url)"`.
  - `test_forges_registry` (bestehend in `test_wiki_forge.py`) auf beide Einträge erweitern.

- [ ] **Step 2: Laufen lassen** — `python3 -m pytest -q -p no:cacheprovider tests/test_wiki_forge_gitlab.py` → FAIL (`GitLabForge` fehlt).

- [ ] **Step 3: `GitLabForge` implementieren** nach Spec §5.2. `NAME = "GitLab"`, `_auth_header = ("PRIVATE-TOKEN", token)`. Die User-URL ist `<scheme>://<host>/api/v4/user` (aus `self._api` abgeleitet). Query-Strings mit `urllib.parse.urlencode` (ergibt `%2F` für `/`). `find_pull` liest eine Seite (`per_page=100`); die Filter liegen beim Server. `FORGES["gitlab"] = GitLabForge`; Modul-Docstring und Kommentar über `FORGES` nennen beide Forges.

- [ ] **Step 4: Laufen lassen** — dieselbe Datei grün, dann die ganze Suite grün.

- [ ] **Step 5: Commit** — `feat(forge): add GitLab (gitlab.com and self-hosted, subgroups)`

---

### Task 3: Origin-Abgleich und `wiki init` für Subgruppen

**Files:**
- Modify: `spine/wiki/remote.py:88-122` (`check_origin`, `_repository_of`)
- Modify: `spine/wiki/init.py:51` (`full_name`)
- Test: bestehende Datei mit den `check_origin`/`_repository_of`-Tests (per `grep -rn "check_origin\|_repository_of" tests` finden), `tests/test_cli_wiki.py` für `wiki init`

**Interfaces:**
- Consumes: `full_name` mit beliebig vielen Teilen (Task 2).
- Produces: `_repository_of(url: str, depth: int = 2) -> str` — die letzten `depth` Pfadteile, `.git` am letzten Teil ab, alles bis `@` verworfen wie bisher. `check_origin(repo, full_name)` ruft es mit `depth = full_name.count("/") + 1`. `init_wiki` nimmt `full_name = urllib.parse.urlsplit(web_url).path.strip("/")` (die Config hat `web_url` je Forge geprüft).

- [ ] **Step 1: Failing tests**
  - `test_check_origin_subgroup_forms`: Bare-Repo-Klone mit origin `https://gitlab.com/g/s/p.git`, `git@gitlab.com:g/s/p.git`, `ssh://git@gitlab.com:22/G/S/P` passen zu `full_name="g/s/p"`; `https://gitlab.com/g2/s/p.git` → `WikiRepoError` mit `"origin is g2/s/p but web_url names g/s/p"`.
  - `test_repository_of_depth`: `_repository_of("https://h/a/b/c.git", 3) == "a/b/c"`, `_repository_of("https://h/a/b/c.git") == "b/c"` (Default unverändert).
  - In `tests/test_cli_wiki.py` (Muster der bestehenden `wiki init`-Tests mit lokalem Bare-Repo als `origin` und gepatchter `clone_url`): `wiki init` einer GitLab-Wiki mit `web_url = "https://gitlab.example/g/s/p"`; ein zweiter Aufruf sagt `present` (der Origin-Abgleich nimmt `g/s/p`).

- [ ] **Step 2: Laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren** wie in Interfaces.
- [ ] **Step 4: Ganze Suite** grün.
- [ ] **Step 5: Commit** — `fix(wiki): compare a forge repository's whole path with origin (GitLab subgroups)`

---

### Task 4: Überschriften-Anker je Forge

**Files:**
- Modify: `spine/wiki/pagefile.py` (`slug`, neues `gitlab_slug`, `PageContext`, `render_page`, `_contents`, `validate_page`, Modul-Docstring Zeile 8)
- Modify: `spine/wiki/pages.py:79-97,144-152,414-422` (`update_pages`, `_Step`)
- Modify: `spine/sink/wiki.py:120-130,345-352` (Regel bestimmen und durchreichen)
- Modify: `spine/wiki/forge.py` (`slug` an `Forge`-Protocol und an beiden Klassen)
- Modify: `tests/wiki_helpers.py` (`FakeForge.slug`)
- Test: `tests/test_wiki_pagefile.py` (bzw. die Datei mit den `slug`/`validate_page`-Tests), `tests/test_sink_wiki.py`

**Interfaces:**
- Consumes: `FORGES`-Klassen (Task 1/2).
- Produces:
  - `Slug = Callable[[str, dict[str, int]], str]` in `pagefile.py`.
  - `gitlab_slug(heading: str, seen: dict[str, int]) -> str`: kleinschreiben, alles außer `\w`, `-` und Leerzeichen entfernen, jedes Leerzeichen → `-`, Dubletten `-1`, `-2` wie `slug`.
  - `PageContext.slug: Slug = slug` (neues letztes Feld); `render_page` → `_contents(body, ctx.slug)`.
  - `validate_page(text, headings, exists, page, *, slug: Slug = slug)`.
  - `update_pages(..., edit_url=None, slug: Slug = pagefile.slug)`; `_Step` speichert und reicht an `PageContext` und `validate_page`.
  - `Forge`-Protocol: `slug: Slug` (Klassen-Attribut, `staticmethod`); `ForgejoForge.slug = pagefile.slug`, `GitLabForge.slug = gitlab_slug`; `FakeForge.slug = staticmethod(slug)`.
  - `WikiSink`: Regel = `publisher.forge.slug` mit Publisher, sonst `pagefile.slug`; an `update_pages(..., slug=…)`.
  - Falls `forge.py` → `pagefile.py` einen Import-Zyklus erzeugt: beide Slug-Funktionen in ein neues `spine/wiki/anchors.py` legen und von beiden importieren.

- [ ] **Step 1: Failing tests**
  - `test_gitlab_slug`: `"Fragen & Antworten"` → `"fragen--antworten"`; `"Version 3.5"` → `"version-35"`; `"Ein/Aus"` → `"einaus"`; `"Größe und Ü"` → `"größe-und-ü"`; `"a - b"` → `"a---b"`; zweimal `"A b"` mit demselben `seen` → `"a-b"`, `"a-b-1"`.
  - `test_forgejo_slug_unchanged`: `slug("Fragen & Antworten", {}) == "fragen-antworten"`, `slug("Version 3.5", {}) == "version-3-5"`.
  - `test_gitlab_contents_and_validation_agree`: eine Seite mit `## Fragen & Antworten` und `## Version 3.5`, gerendert mit `PageContext(..., slug=gitlab_slug)`: der Inhalts-Link ist `(#fragen--antworten)` bzw. `(#version-35)`, und `validate_page(text, …, slug=gitlab_slug)` hat keinen Befund `anchor … not found`; dieselbe Seite mit `slug=pagefile.slug` validiert → Befund (Kreuzprobe, dass der Parameter wirkt).
  - In `tests/test_sink_wiki.py`: ein Lauf mit einer `FakeForge`, deren `slug` `gitlab_slug` ist, schreibt eine Seite, deren Inhaltszeile die GitLab-Anker trägt (Muster der bestehenden Seiten-Tests mit `FakeChatClient`).

- [ ] **Step 2: Laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren** wie in Interfaces.
- [ ] **Step 4: Ganze Suite** grün.
- [ ] **Step 5: Commit** — `feat(wiki): heading anchors follow the forge (GitLab keeps every hyphen)`

---

### Task 5: Config, Doku, Beispiel

**Files:**
- Modify: `spine.toml.example:140-190`, `docs/wiki.md` (Abschnitt `## A forge (Forgejo)` + alle Links `#a-forge-forgejo`, Zeile ~1035), `docs/extending.md:368-440`, `docs/architecture.md:285-310`, `docs/sinks.md:160-170,280-290`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: alles Vorige.
- Produces: keine Code-Schnittstellen.

- [ ] **Step 1: Failing test** `test_config_gitlab_web_url`: `forge = "gitlab"` mit `web_url = "https://gitlab.com/g/s/p"` lädt (`SinkConfig.forge == "gitlab"`); `forge = "gitlab"` mit `"https://gitlab.com/p"` → `ConfigError` mit `"web_url must be"` und ohne die URL; `forge = "forgejo"` mit `"https://h/g/s/p"` → `ConfigError`; `forge = "github"` → `"unknown forge 'github'; valid: forgejo, gitlab"`. Die Meldung „must be the repository's address …“ soll je Forge die richtige Form nennen (GitLab: `http(s)://host/group[/subgroup…]/project`).
- [ ] **Step 2: Laufen lassen** → FAIL (mindestens die Meldung je Forge).
- [ ] **Step 3: Implementieren:** `_parse_forge` übernimmt die `ValueError`-Meldung der Forge-Klasse (die nennt die URL nie). Doku:
  - `docs/wiki.md`: Abschnitt heißt `## A forge (Forgejo, GitLab)`; alle Links darauf (`grep -rn "a-forge-forgejo" docs spine README.md`) auf den neuen Anker `#a-forge-forgejo-gitlab`. Inhalt laut Spec §5.5: GitLab-Token (Personal Access Token oder Projekt-Access-Token, Rolle Developer, Maintainer für direktes Schreiben in einen geschützten `main`; Scopes: vorläufig `api` + `write_repository`, in Task 6 bestätigt), Subgruppen ja, GitLab unter Unterpfad nein, „Merge Request“, gitlab.com schützt `main` gegen Developer → MR, Anker-Regel je Forge in einem Satz. Zeile ~1035 („GitLab as a forge“ unter offenen Punkten) streichen.
  - `docs/extending.md`: „GitLab follows with project 2“ ersetzen; Protocol-Block um `slug` und `parse_web_url` ergänzen; Absatz „a forge whose repositories have other addresses…“ durch die jetzige Lösung ersetzen; `FORGES`-Zeile ist jetzt real.
  - `docs/architecture.md`, `docs/sinks.md`: GitLab neben Forgejo nennen; die 404-Bemerkung gilt für beide.
  - `spine.toml.example`: Kommentarzeile `# forge = "gitlab"  # GitLab (gitlab.com or self-hosted; subgroups ok)` und ein `web_url`-Beispiel mit Subgruppe.
- [ ] **Step 4: Ganze Suite** grün; `grep -rn "follows with project 2\|a-forge-forgejo)" docs spine` → keine Treffer.
- [ ] **Step 5: Commit** — `docs(wiki): GitLab as a forge; config names the address form per forge`

---

### Task 6: Echter Test gegen gitlab.com (mit dem Nutzer)

Kein Code außer Doku-Korrekturen. Der Nutzer führt Befehle mit Token selbst aus oder legt das Token in eine Datei; das Token erscheint nie im Chat.

- [ ] **Step 1: Nutzer bereitet vor:** auf gitlab.com ein leeres Projekt (ohne README) **in einer Subgruppe**; ein Personal Access Token mit `api` + `write_repository` in einer Datei, z.B. `<instanz>/secrets/gitlab-test-token` (nicht im Repo). Adresse des Projekts an den Executor.
- [ ] **Step 2: Test-Instanz:** eigene `spine.toml` im Scratch-Ordner mit einem Wiki-`[[sink]]` (`forge = "gitlab"`, `web_url`, `token_file`, `repo = "wikis/gitlab-test"`), `db` auf eine Kopie mit wenigen Chats (Nutzer fragen, welche SSOT-Kopie).
- [ ] **Step 3: Prüfen, Ergebnis je Punkt notieren:**
  - `spine check` vor `wiki init` → „the forge is ready: g/s/p empty, the token can push“.
  - `spine wiki init` → `cloned`; zweiter Aufruf `present`.
  - Lauf mit `direct_write` (leeres Projekt: erster Push legt `main` an). Danach `main` in GitLab geschützt lassen und Token-Nutzer nur Developer → nächster Lauf fällt auf MR zurück; ein dritter Lauf findet den offenen MR (kein zweiter).
  - `mode = "pr_only"` → Push auf `spine/<name>`, MR-URL im Bericht.
  - Im Browser: ein Bearbeiten-Link und ein Historien-Link aus `review.md`/einer Seite öffnen das Richtige.
  - Anker: eine Seite mit `## Fragen & Antworten` und `## Version 3.5` (aus einem Lauf mit Seiten, oder von Hand gepusht) — die Inhaltszeilen-Links springen im GitLab-Browser zur Überschrift.
  - Ungeprüfte Punkte aus Spec §4: Status bei Projekt ohne Zugriff (404?), MR-Anlage (201?), nötige Token-Scopes (geht es mit `write_repository` + `read_api`? ohne `api` kein MR?).
- [ ] **Step 4: Abweichungen** als eigene Fix-Commits (TDD) beheben; Doku (Scopes, Statuscodes) auf die gemessenen Werte bringen; Spec §4 „Ungeprüft“ auflösen.
- [ ] **Step 5: Commit** — `docs(wiki): GitLab checked against gitlab.com`

---

### Task 7: Abschluss

- [ ] **Step 1:** Ganze Suite grün; `git diff v2/develop --stat -- spine_app` ist leer.
- [ ] **Step 2:** `docs/STATE.md` bzw. der v2-Statusblock: GitLab-Forge gebaut; Verweis auf die Frontend-Notizen (Spec §7) und die knowledge-proxy-Notiz.
- [ ] **Step 3: Commit** — `docs(state): GitLab forge done; frontend notes pending`
