# GitLab in der App + Bearbeiten-Links — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Die lokale App (`spine_app/`) richtet Wikis auf Forgejo **oder GitLab** ein, ohne eine GitLab-Wiki beim Speichern zu Forgejo zu machen, spricht je Forge von Pull- bzw. Merge-Request und verlinkt eine Zusammenfassung zum Bearbeiten im Repository der Wiki.

**Architecture:** Der Kern kann GitLab (Spec `2026-11-16-v2-gitlab-forge-design.md`). Die App liest die Forge aus `[[sink]] forge` und schreibt die gewählte zurück; Links baut ein kleiner Kern-Helfer aus der Forge-Klasse (ohne Token, ohne Netz) und der Arbeitskopie. Server-gerendertes HTML wie bisher, kein neues JS.

**Tech Stack:** Python 3.13, Flask/Jinja (bestehend), pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-gitlab-forge-design.md` §7 (Frontend-Notizen) — dieser Plan setzt §7 Punkte 1–6 und die Nutzer-Bitte vom 2026-11-16 um („Ich kann mir die Zusammenfassungen anzeigen lassen, aber es fehlt der Link zum Git Repository zum Bearbeiten“).

**Testlauf:** `python3 -m pytest -q -p no:cacheprovider` (nach dem Merge von `v2/develop`: 2056 passed, 23 skipped).

## Global Constraints

- Nutzertexte Deutsch, im Ton der bestehenden App-Texte; Code/Docstrings Englisch im Stil der Dateien (≤100 Zeichen je Zeile).
- Eine bestehende Wiki behält beim Speichern ihre Forge, es sei denn, der Nutzer wählt im Formular ausdrücklich eine andere. Nie stillschweigend `forge = "forgejo"`.
- Gültige Forges = `spine.wiki.forge.FORGES` (Anzeige: `forgejo` → „Forgejo“, `gitlab` → „GitLab“). Fehlermeldungen zur `web_url` kommen aus dem Kern (je Forge) und wiederholen die URL nie.
- Begriff je Forge: `gitlab` → „Merge-Request“, sonst „Pull-Request“.
- Links nur `http`/`https` mit Host (wie `pull_request_link`); Token nie in einem Link, einer Seite oder einem Log.
- `web_url` im Formular ohne `.git` (der Kern hängt es nur zum Klonen an).
- Keine Shims, keine Migrationskommentare. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Bestehende GitLab-Wiki ändern und speichern** (z.B. nur die Sprache): `forge` bleibt `gitlab` in der `spine.toml` → Task 1 (`test_saving_a_gitlab_wiki_keeps_its_forge`).
2. **Forge wechseln mit einer `web_url`, die nur zur alten Forge passt** (Subgruppen-Adresse auf Forgejo): Formular abgelehnt mit der Kern-Meldung der neuen Forge, nichts geschrieben → Task 1.
3. **Ein manipuliertes `forge`-Feld** (`forge=github` im POST): abgelehnt, nichts geschrieben → Task 1.
4. **Chat ohne Datei in der Arbeitskopie** (noch nicht übertragen, Arbeitskopie fehlt, Wiki ohne Forge): kein Link, keine Ausnahme → Task 2.
5. **`web_url` mit `javascript:`-artigem Inhalt per Hand in der `spine.toml`**: kein Link wird gerendert → Task 2.

---

### Task 1: Forge wählen, behalten und benennen

**Files:** `spine_app/queries/settings.py` (`WikiForm.forge`), `spine_app/web/settings_routes.py` (Speichern ~Zeile 445–460, `NO_LOCAL_EDIT`/`NO_LOCAL_INIT`), `spine_app/web/templates/settings.html` (Wiki-Formular ~270–290, Karten ~300–330, Hilfe ~340–355), `spine_app/queries/overview.py` (`SinkInfo` + Builder ~195–205), `spine_app/web/templates/_sink_chips.html`, `spine_app/web/templates/overview.html` (Laufzeile mit Pull-Request), `docs/app.md` (Wiki-Abschnitt ~375–390), Tests in `tests/test_app_settings_web.py`, `tests/test_app_overview.py` (und wo die bestehenden Wiki-Formular-Tests liegen).

**Interfaces (Produces):**
- `WikiForm.forge: str | None` — der Schlüssel aus `[[sink]] forge` (`"forgejo"`, `"gitlab"`, ein unbekannter bleibt sein String), `None` ohne Forge. Alle bisherigen `if wiki.forge`-Stellen bleiben wahr/falsch wie vorher.
- `SinkInfo.forge: str | None` analog.
- Ein Jinja-Helfer/Filter oder Template-Makro `pr_term(forge)` → „Merge-Request“ / „Pull-Request“ und `forge_name(forge)` → „GitLab“ / „Forgejo“ (Ort: wo die App ihre anderen Filter registriert).

- [ ] **Step 1: Failing tests**
  - `test_saving_a_gitlab_wiki_keeps_its_forge`: `spine.toml` mit GitLab-Wiki (`web_url = "https://gitlab.com/g/s/p"`); Formular ohne Änderung der Forge abschicken → `forge = "gitlab"` und `web_url` unverändert in der Datei.
  - `test_wiki_form_offers_the_forges`: Formular zeigt ein `select name="forge"` mit `forgejo` und `gitlab`; bei einer GitLab-Wiki ist `gitlab` gewählt; für eine neue Wiki ist `forgejo` gewählt (Regel R-F1).
  - `test_a_new_gitlab_wiki`: neue Wiki mit `forge=gitlab`, `web_url=https://gitlab.com/g/s/p` → `[[sink]]` mit `forge = "gitlab"`.
  - `test_switching_forge_checks_the_address_by_the_new_forge`: GitLab-Wiki mit Subgruppen-Adresse auf `forgejo` umstellen → abgelehnt, Meldung enthält `http(s)://host/owner/repo`, nicht die URL; Datei unverändert.
  - `test_an_unknown_forge_is_refused`: POST `forge=github` → abgelehnt, Datei unverändert.
  - `test_merge_request_wording_on_gitlab`: Übersicht/Chips und Einstellungen einer GitLab-Wiki mit `mode = "pr_only"` sagen „Merge-Request“, eine Forgejo-Wiki „Pull-Request“; die Laufzeile eines Laufs mit `pull_request` ebenso.
  - `test_wiki_help_names_both_forges`: Hilfe der Wiki-Karte nennt Forgejo und GitLab, für GitLab „Developer“, `api`, `write_repository` und dass der erste Push in ein leeres Projekt einen Maintainer braucht.
- [ ] **Step 2: RED** — die Tests laufen lassen, sie schlagen fehl.
- [ ] **Step 3: Implementieren.** Speichern: `values["forge"]` = gewählte Forge (muss in `FORGES` sein, sonst Ablehnung mit „Unbekannte Forge“); fehlt das Feld (alter Client), bleibt die Forge der bestehenden Wiki, eine neue bekommt `forgejo`. Label „Adresse des Repositorys (web_url)“, Platzhalter „https://gitlab.com/gruppe/projekt“. `NO_LOCAL_EDIT`/`NO_LOCAL_INIT`: „nur mit einer Forge (Forgejo oder GitLab)“. Hilfe-Absätze (Deutsch, knapp): Repository/Projekt leer anlegen (ohne README); Adresse ohne `.git`, bei GitLab mit Subgruppen; Token: Forgejo „Schreibrecht auf das Repository“, GitLab Projekt- oder persönliches Token mit Rolle Developer und Scopes `api` + `write_repository` (`read_api` reicht nicht); GitLab: der erste Push in ein leeres Projekt braucht einen Maintainer (ein Maintainer pusht den ersten Commit oder ein Maintainer-Token für den ersten Lauf), „Prüfen“ sieht das vorher nicht; gitlab.com schützt `main` gegen Developer, Änderungen kommen dann als Merge-Request. Moduswahl-Option „als Pull-Request“ → je Forge. `docs/app.md` entsprechend.
- [ ] **Step 4: GREEN**, dann ganze Suite.
- [ ] **Step 5: Commit** `feat(app): wikis on GitLab: the forge is chosen and kept, merge requests by name`

---

### Task 2: Zum Bearbeiten ins Repository verlinken

**Entfallen (2026-11-16):** gehört zum Entwurf „Zusammenfassung vor der Freigabe lokal bearbeiten“.

**Files:** neu `spine/wiki/links.py` (Kern-Helfer), `spine_app/queries/approvals.py` (`ChatView`, `read_chat`), `spine_app/web/templates/approval.html`, `spine_app/web/templates/settings.html` (Wiki-Karte), `spine_app/queries/overview.py` + `overview.html` (Ziel einer Wiki als Link), `docs/app.md`, Tests `tests/test_wiki_links.py` (neu), `tests/test_app_approvals*.py`/`tests/test_app_web.py` (wo die Chat-Seite getestet wird), `tests/test_app_overview.py`.

**Interfaces (Produces):**
- `spine/wiki/links.py`: `chat_file_links(sink: SinkConfig, config_dir: Path, document_id: str, first_ts: str) -> tuple[str, str] | None` — für eine Wiki mit Forge, deren Arbeitskopie die Datei des Chats hat (`chatfile.find_chat_file`): `(edit_url, history_url)` auf `sink.branch or DEFAULT_BRANCH`, gebaut mit `FORGES[sink.forge](sink.web_url, None)` (kein Token, kein Netz); sonst `None` (keine Forge, keine Arbeitskopie, keine Datei, unbekannte Forge, `ValueError` der Forge). Wie `repo` relativ zur Config aufgelöst wird: wie im übrigen Kern (`config.anchored`/die Stelle, die `repo` schon auflöst — nachsehen, nicht neu erfinden). `first_ts` = der früheste Zeitstempel der Events des Chats, wie `WikiSink` ihn für `chat_paths` nimmt (`spine/sink/wiki.py` ~170).
- `ChatView.edit_links: tuple[str, str] | None` und `ChatView.forge: str | None`.
- `WikiForm.web_link: str | None` / `SinkInfo.target_link: str | None`: `web_url`, wenn `http`/`https` mit Host, sonst `None`.

**Regel R-F2:** Die Links zeigen auf den Zweig der Wiki (wie die Bearbeiten-Links auf den Seiten, `Publisher.links`). Bei `pr_only` oder nach einem Rückfall auf einen Merge-Request liegt die Änderung erst nach dem Merge dort; die Seite sagt das in einem Satz.

**Regel R-F3:** Für einen Hindsight-Sink mit `content = "summary"` (er bekommt die Datei der eigenen Wiki) zeigt die Chat-Seite die Links der **eigenen Wiki**; für andere Sinks keine.

- [ ] **Step 1: Failing tests**
  - `tests/test_wiki_links.py`: GitLab-Wiki mit Arbeitskopie (tmp git repo) und einer Chat-Datei an `chat_paths(...)[0]` → `(".../-/edit/main/<path>", ".../-/commits/main/<path>")`; Forgejo → `_edit/main/…`, `commits/branch/main/…`; ohne Datei → `None`; ohne Arbeitskopie → `None`; ohne Forge → `None`.
  - Chat-Seite einer GitLab-Wiki mit übertragenem Chat: Links „In GitLab bearbeiten“ und „Verlauf“ mit genau diesen URLs; Chat ohne Datei: keine Links, Status 200; Hindsight-`summary`-Sink: Links der eigenen Wiki.
  - Einstellungen/Übersicht: die `web_url` einer Wiki ist ein Link; eine per Hand eingetragene `web_url` mit anderem Schema rendert keinen Link.
- [ ] **Step 2: RED.**
- [ ] **Step 3: Implementieren** wie in Interfaces; Texte: „In GitLab bearbeiten“ / „In Forgejo bearbeiten“ (`forge_name`), „Verlauf“; Hinweis nach R-F2 nur bei `pr_only`. `docs/app.md` ergänzen.
- [ ] **Step 4: GREEN**, dann ganze Suite.
- [ ] **Step 5: Commit** `feat(app): a summary links to its file in the wiki's repository`

---

### Task 3: Abschluss

- [ ] Ganze Suite grün; Spec §7 Punkte 1–6 als erledigt markieren (Status-Satz, Deutsch); App-Start-Rauchtest: `python3 -m spine_app --help` o.ä., falls vorhanden, sonst die Web-Tests.
- [ ] Commit `docs(app): GitLab in the app done`
