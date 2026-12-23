# Ein Seitenmodell für alle Wikis, Scheibe 1 (Autor, Einstellungen, Thalamus) – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jede Seite jeder Wiki trägt `author` statt `type`; Spine fasst nur seine eigenen Dateien an und liest, ob es
Themenseiten baut, aus `_meta/wiki.toml` im Repo; Thalamus vertraut und filtert je Seite nach dem Autor, prüft
Mensch-Seiten gegen Vorlagen und `stale_after` und lässt Agenten nur Agenten-Seiten schreiben.

**Architecture:** Zwei kleine neue Module je Repo tragen das Modell: `authors` (Art einer Seite aus `author`) und
`settings` (`_meta/wiki.toml`). Spine schreibt den Kopf neu, prüft vor jedem Schreiben und Löschen von Chat-Dateien und
Themenseiten den Besitz und ersetzt `maintain_pages` durch die Einstellungen im Repo; ein Befehl `spine wiki migrate`
stellt bestehende Wikis einmalig um. Thalamus ersetzt Seitentypen (nach Pfad) durch Arten (nach Autor) plus Vorlagen,
senkt das Vertrauen je Seite über den vorhandenen Mechanismus „Item-Trust darf nur herabstufen“ und streicht die
Schreibmodi.

**Tech Stack:** Python ≥ 3.14; spine: Standardbibliothek, Flask/Jinja (App), pytest; thalamus: pydantic, jsonschema,
PyYAML, pytest-asyncio.

**Spec:** `docs/superpowers/specs/2026-12-03-wiki-seitenmodell-design.md` (gleiches Dokument in beiden Repos). Scheibe 1
= Abschnitt „Reihenfolge“, Punkt 1. Freie Ordner, Themenseiten aus allen Quellen und Adoptieren von Themenseiten sind
Scheibe 2; der Wiki-Sink für Fakten ist Scheibe 3.

**Arbeitszweig:** `feature/fakten-abgleich` in beiden Repos (spine-Worktree
`.claude/worktrees/llm-wiki-projects-overview-e0b52f`, thalamus-Worktree `.claude/worktrees/llm-wiki-projects-overview-a88884`).
Tests: spine `uv run --extra app --with pytest pytest -q`, thalamus `uv run pytest -q`; Lint in beiden `uv run ruff check`.

## Global Constraints

- `author` ist genau eine Zeile: ein Name (Mensch), `spine:<name>` (Chat-Datei), `spine` (Themenseite),
  `agent:<client>` (Agenten-Seite). Trenner ist der Doppelpunkt; kein Name enthält einen Doppelpunkt.
- Ohne `author` (oder mit unlesbarem Kopf) gilt eine Seite als Mensch-Seite: Spine fasst sie nicht an.
- Kein `type` mehr im Kopf irgendeiner Seite.
- `_meta/wiki.toml`: `maintainer` (Pflicht), `accepts` (Teilmenge von `["chats", "facts"]`), `pages` (bool), `agents`
  (bool). Spine baut Themenseiten genau dann, wenn `pages` und `maintainer` gleich dem `author` aus `spine.toml` ist.
- Vertrauen in Thalamus: Name → curated, `spine:…`/`spine` → conversational, `agent:…` → unverified,
  `status: draft` → unverified; ohne `author` das `trust` der Wiki aus der Konfiguration. Item-Trust stuft nur herab.
- `stale_after`: ganze Tage oder `never`; ohne gilt `max_age_days` der Wiki (Vorgabe 365).
- Vorlagen liegen in `_templates/<name>.md`; `template: <name>` im Kopf einer Mensch-Seite; Pflichtabschnitte = `##`-Überschriften,
  Pflichtschlüssel = Zeilen `- **Schlüssel**:` der Vorlage.
- Sauber einbauen: `type`, `maintain_pages`, `with_author` am Wiki-Sink, `managed_by`, `mode`, `pr_only`,
  `<wiki>_propose` verschwinden ganz, keine Übergangslogik. Bestehende Wikis stellt nur `spine wiki migrate` um.
- Fakten sind heilig: Nichts in diesem Plan ändert eine Mensch-Seite einer echten Wiki ohne den Menschen; die Umstellung
  der echten Facts-Wiki ist Task 15 und braucht das OK des Users.
- Texte der App und Meldungen zweisprachig (de/en) wie bisher.

## Review Focus

- **Nicht umgestellte Wiki:** Ein Wiki-Sink auf eine Wiki ohne `_meta/wiki.toml` muss mit klarer Meldung („erst
  `spine wiki migrate`/`spine wiki init`“) abbrechen, statt alle Dateien ohne `author` still als fremd zu überspringen.
  Test in Task 5.
- **Kopf von Hand kaputt gemacht:** Eine Spine-Seite mit unlesbarem Front Matter gilt als fremd; Spine schreibt sie
  nicht, listet sie aber in `_meta/review.md`, damit sie nicht unbemerkt veraltet. Test in Task 4.
- **Schreibweise des Autors:** `" spine "` und `"spine:tcgoellnitz "` werden vor dem Vergleich getrimmt; `"Spine"` ist ein
  Mensch (Groß-/Kleinschreibung zählt). Tests in Task 1 (spine) und Task 10 (thalamus).
- **Agent auf fremdem Pfad:** `put`, `edit`, `move` oder `delete` eines Agenten auf eine vorhandene Seite, deren Autor
  kein Agent ist, lehnt den ganzen Änderungssatz ab, ohne etwas zu schreiben; ein `move` auf einen Pfad, an dem schon eine
  fremde Seite liegt, ebenso. Test in Task 13.
- **Gefilterte Seite direkt gelesen:** Ein Client mit `max_trust = "curated"` bekommt eine Spine-Seite einer Misch-Wiki
  weder über `read`, `list`, `search` noch `memory_search_all`; `read` meldet „nicht lesbar mit deinem max_trust“ statt
  „nicht gefunden“. Test in Task 12.

---

## Teil A: Spine

### Task 1: Autoren und Besitz

**Files:**
- Create: `spine/wiki/authors.py`
- Modify: `spine/wiki/repo.py` (neue Funktion neben `write_file`)
- Test: `tests/test_wiki_authors.py`

**Interfaces:**
- Produces:
  - `SPINE: str = "spine"`
  - `Kind = Literal["human", "chat", "topic", "agent"]`
  - `chat_author(name: str) -> str` → `"spine:<name>"`
  - `kind_of(author: object) -> Kind`: kein String, leer → `"human"`; getrimmt `"spine"` → `"topic"`; beginnt mit
    `"spine:"` → `"chat"`; beginnt mit `"agent:"` → `"agent"`; sonst `"human"`.
  - `owned_by_spine(text: str) -> bool`: Front Matter lesbar (`chatfile.parse_front_matter`) und
    `kind_of(front.get("author")) in ("chat", "topic")`; `FrontMatterError` → `False`.
  - `name_problem(name: str) -> str | None`: Grund oder `None`; leer oder mit `:` ist ein Problem.
  - In `repo.py`: `owned(path: Path, *, repo: Path) -> bool`: Datei fehlt → `True`; sonst `owned_by_spine` ihres Texts
    (gelesen mit `read_wiki_file`).

- [ ] **Step 1: Failing tests** in `tests/test_wiki_authors.py`: `kind_of` für `None`, `""`, `"spine"`, `" spine "`,
  `"Spine"` (→ human), `"spine:tcgoellnitz"`, `"spine:tcgoellnitz "`, `"agent:claude"`, `"tcgoellnitz"`, `42`;
  `owned_by_spine` für Kopf mit `author: "spine"`, mit `author: "tcgoellnitz"`, ohne `author`, ohne Front Matter, mit
  kaputter Zeile; `name_problem("tc:x")` nicht `None`, `name_problem("t.c")` ist `None`; `owned` für fehlende Datei
  (`True`), Spine-Datei (`True`), Mensch-Datei (`False`).
- [ ] **Step 2:** `uv run --extra app --with pytest pytest -q tests/test_wiki_authors.py` → FAIL (Modul fehlt).
- [ ] **Step 3:** `spine/wiki/authors.py` und `owned` in `repo.py` implementieren.
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `feat(wiki): authors and ownership of wiki files`.

### Task 2: `_meta/wiki.toml`

**Files:**
- Create: `spine/wiki/settings.py`
- Test: `tests/test_wiki_settings.py`

**Interfaces:**
- Produces:
  - `SETTINGS_FILE = "_meta/wiki.toml"`, `ACCEPTS = ("chats", "facts")`
  - `@dataclass(frozen=True) class WikiSettings: maintainer: str; accepts: tuple[str, ...] = ("chats",); pages: bool = True; agents: bool = False`
  - `class WikiSettingsError(ValueError)` (Meldung beginnt mit `_meta/wiki.toml`)
  - `read_settings(repo: Path) -> WikiSettings | None`: `None`, wenn die Datei fehlt; Fehler bei ungültigem TOML,
    unbekanntem Schlüssel, fehlendem `maintainer`, `name_problem(maintainer)`, einem Wert in `accepts` außerhalb
    `ACCEPTS`, falschem Typ.
  - `dump_settings(settings: WikiSettings) -> str`: die vier Schlüssel in dieser Reihenfolge, mit einer Kommentarzeile
    oben („written by spine; change it in the app or with `spine wiki settings`“).
  - `write_settings(repo: Path, settings: WikiSettings) -> bool` (über `write_file`).
  - `builds_pages(settings: WikiSettings | None, author: str | None) -> bool`: `settings` da, `pages` wahr und
    `maintainer == author`.

- [ ] **Step 1: Failing tests:** Rundreise `dump_settings` → Datei → `read_settings` gleich; fehlende Datei → `None`;
  je ein Fehlerfall von oben mit erwarteter Meldung; `builds_pages` für Maintainer, Nicht-Maintainer, `pages = false`,
  `settings is None`.
- [ ] **Step 2:** Test → FAIL.
- [ ] **Step 3:** Implementieren (`tomllib` zum Lesen).
- [ ] **Step 4:** Test → PASS.
- [ ] **Step 5:** Commit `feat(wiki): _meta/wiki.toml settings`.

### Task 3: Kopf von Chat-Dateien und Themenseiten, Schema, Konfiguration

**Files:**
- Modify: `spine/wiki/chatfile.py` (`render_chat_file`, `set_author`, `_STRINGS`), `spine/wiki/pagefile.py`
  (`render_page` Front Matter, `validate_page`), `spine/wiki/templates/wiki-schema.toml`,
  `spine/wiki/templates/SCHEMA.md`, `spine/sink/wiki.py` (`render_chat`, `_as_copy` um Zeile 162–167),
  `spine/wiring.py` (`_resolve` um Zeile 144–174), `spine/config.py`, `spine/messages.py`
- Test: `tests/test_wiki_chatfile.py`, `tests/test_wiki_pagefile.py`, `tests/test_config.py`,
  `tests/test_config_messages.py`, `tests/test_sink_wiki_home.py`

**Interfaces:**
- Consumes: `chat_author`, `SPINE`, `name_problem` (Task 1).
- Produces:
  - `render_chat_file(e, events, template, *, author: str) -> ChatFile`: Front Matter beginnt mit
    `author: "spine:<author>"`, kein `type`.
  - `render_page(...)`: Front Matter beginnt mit `author: "spine"`, kein `type`.
  - `validate_page`: Befund, wenn `author` nicht `"spine"` ist (statt `type`).
  - `WikiSink.__init__(..., author: str, ...)`: Pflicht, der Name aus `spine.toml`; jede geschriebene oder kopierte
    Chat-Datei trägt `author: "spine:<author>"`, eine Kopie aus der Home-Wiki behält die Zeile der Home-Datei.
  - Konfiguration: `author` in `spine.toml` ist Pflicht, sobald es einen Sink mit `provider = "wiki"` oder `"facts"` gibt,
    und `name_problem(author)` muss `None` sein (neue Meldungen `config.author_missing`, `config.author_invalid`).
    `with_author` an einem Wiki-Sink ist ein Konfigurationsfehler (`config.with_author_wiki`); am Hindsight-Sink bleibt
    es.
  - `wiki-schema.toml` (Vorlage): kein `managed_by`, keine `[types.*]` mit `paths`; stattdessen das Format aus Task 11:
    `[kinds.chat]` (Pflichtschlüssel `author`, `chat_id`, `source`, `chat_date`, `updated`, `content_fingerprint`,
    `tags`, `topics`; `skip_rules = ["PLACEHOLDER"]`) und `[kinds.topic]` (Pflicht `author`, `title`); `ignore` enthält
    `"_meta/**"`, `"_templates/**"`, `"_facts/**"`, `"SCHEMA.md"`, nicht mehr `"notes/**"`. `[frontmatter]` beschreibt
    `author` (String, Pflicht), `stale_after` (Ganzzahl ≥ 1 oder `"never"`), `template` (String).
  - `SCHEMA.md` (Vorlage): beschreibt `author` statt `type`, `notes/` entfällt; Mensch-Seiten dürfen überall außerhalb
    `chats/`, `pages/` und `_…` liegen und werden nie von Spine geschrieben.

- [ ] **Step 1: Failing tests:** gerenderte Chat-Datei hat `author: "spine:tcgoellnitz"` als erste Kopfzeile und kein
  `type`; Themenseite hat `author: "spine"` und kein `type`; `validate_page` meldet eine Seite mit `author: "x"`;
  Konfiguration ohne `author` mit Wiki-Sink → `config.author_missing`; `author = "a:b"` → `config.author_invalid`;
  `with_author = true` am Wiki-Sink → `config.with_author_wiki`; Home-Kopie behält `author` der Home-Datei.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; bestehende Tests, die `type: "chat"`/`type: "topic"` oder `with_author` an Wiki-Sinks
  erwarten, auf das neue Modell umstellen (`tests/wiki_helpers.py` zuerst).
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): author instead of type in chat files and topic pages`.

### Task 4: Spine fasst nur seine Dateien an

**Files:**
- Modify: `spine/sink/wiki.py` (`upsert` ab Zeile 176, `delete` ab 354, `_sync_from_home` ab 472), `spine/wiki/pages.py`
  (`_delete_orphans` ab 370, `_render` ab 392, `_save`), `spine/cli.py` (`wiki rewrite`), `spine/wiki/report.py`
  (`_meta/review.md`)
- Test: `tests/test_sink_wiki.py`, `tests/test_sink_wiki_home.py`, `tests/test_wiki_pages.py`,
  `tests/test_wiki_report.py`

**Interfaces:**
- Consumes: `owned(path, repo=...)` (Task 1).
- Produces: Vor jedem Schreiben und Löschen einer Chat-Datei oder Themenseite fragt Spine `owned`; ist die Datei nicht
  Spines, schreibt/löscht es nichts und sammelt den Pfad. `PagesReport` und der Bericht des Sinks bekommen
  `foreign: tuple[str, ...]`; `_meta/review.md` bekommt einen Abschnitt „Not written: not spine's“ (de: „Nicht
  geschrieben: gehört nicht Spine“) mit diesen Pfaden und dem Hinweis, dass ein Mensch sie adoptiert hat oder ihr Kopf
  unlesbar ist. Eine fremde Themenseite wird in diesem Lauf nicht neu gefaltet (das Thema pausiert bis Scheibe 2).

- [ ] **Step 1: Failing tests:** eine Chat-Datei mit `author: "tcgoellnitz"` bleibt bei `upsert` eines gewachsenen
  Chats, bei `wiki rewrite`, bei `_sync_from_home` und bei `delete` unverändert, und ihr Pfad steht in `review.md`; eine
  Themenseite mit Mensch-Autor wird weder überschrieben noch als verwaist gelöscht; eine Themenseite mit kaputtem Front
  Matter ebenso und steht in `review.md` (Review Focus).
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): never write or delete files that are not spine's`.

### Task 5: Einstellungen im Repo statt `maintain_pages`

**Files:**
- Modify: `spine/config.py` (Feld `maintain_pages`, `DEFAULT_MAINTAIN_PAGES`, `config.page_keys_unused`),
  `spine/wiring.py` (`wiki_sink` um Zeile 104–135, Aufbau des Wiki-Sinks um Zeile 296–350), `spine/cli.py`
  (`wiki`-Befehle um Zeile 830–900, neuer Unterbefehl `settings`), `spine/wiki/init.py`, `spine/check.py`,
  `spine/messages.py`
- Test: `tests/test_cli_wiki.py`, `tests/test_config.py`, `tests/test_sink_wiki.py`, `tests/test_check.py`

**Interfaces:**
- Consumes: `read_settings`, `write_settings`, `builds_pages`, `WikiSettings` (Task 2).
- Produces:
  - `maintain_pages` verschwindet aus `SinkConfig`, `spine.toml` und allen Meldungen; ein Wiki-Sink mit dem Schlüssel ist
    ein Konfigurationsfehler mit Hinweis auf `spine wiki settings --pages`.
  - Beim Aufbau eines Wiki-Sinks liest Spine `read_settings(repo)`. Fehlt die Datei: Fehler
    `wiki.settings_missing` („…: no _meta/wiki.toml; run `spine wiki init` for a new wiki or `spine wiki migrate` for an
    existing one“), der Sink läuft nicht (Review Focus). `PageSetup` gibt es genau dann, wenn
    `builds_pages(settings, cfg.author)`. Steht `"chats"` nicht in `accepts`, liefert der Sink keine Chat-Dateien und
    meldet einmal je Lauf `wiki.chats_not_accepted`.
  - `wiki_sink(cfg, None)` wählt den Wiki-Sink, für den `builds_pages` gilt; die bisherigen Meldungen zu „no wiki maintains
    pages“ sprechen von `pages`/Maintainer.
  - `spine wiki init --sink NAME [--pages yes|no]`: legt nach dem Klonen `_meta/wiki.toml` an, wenn sie fehlt:
    `maintainer = author`, `accepts = ("chats",)`, `pages` wie angegeben (Vorgabe `yes`), `agents = False`; Commit und
    Push wie jede Wiki-Änderung. Eine vorhandene Datei bleibt unverändert und gilt.
  - `spine wiki settings --sink NAME [--maintainer N] [--accepts chats,facts] [--pages yes|no] [--agents yes|no]`: ohne
    Optionen gibt es die Einstellungen aus; mit Optionen schreibt es sie, committet (`spine: wiki settings`) und pusht.
    Ist `author` nicht der eingetragene Maintainer, bricht es mit `wiki.not_maintainer` ab.
  - `spine wiki regen|relabel|edit` verlangen `builds_pages` statt `maintain_pages`.
  - `spine check` meldet je Wiki-Sink fehlende oder ungültige `_meta/wiki.toml` und, wenn diese Instanz nicht Maintainer
    ist, eine Info-Zeile „pages built by <maintainer>“.

- [ ] **Step 1: Failing tests:** Sink ohne `_meta/wiki.toml` → `wiki.settings_missing`, nichts geschrieben;
  Maintainer = author und `pages = true` → Seiten werden gebaut; anderer Maintainer → keine Seiten, Info in `spine check`;
  `accepts = []` → keine Chat-Dateien, Meldung; `wiki init` legt die Datei mit den Vorgaben an und lässt eine vorhandene
  stehen; `wiki settings --pages no` schreibt und committet; als Nicht-Maintainer → `wiki.not_maintainer`;
  `maintain_pages` in `spine.toml` → Konfigurationsfehler.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Tests und Helfer, die `maintain_pages` setzen, auf eine `_meta/wiki.toml` im
  Test-Repo umstellen (ein Helfer `write_wiki_settings(repo, **kw)` in `tests/wiki_helpers.py`).
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): pages and maintainer come from _meta/wiki.toml`.

### Task 6: App: Einstellungen, Home-Wiki, Übersicht

**Files:**
- Modify: `spine_app/home_wiki.py` (`HOME_SINK`), `spine_app/web/settings/sinks.py` (Wiki-Formular um Zeile 650–735,
  Sink-Formular um 741–765, Zeilen 130–190 und 230–275), `spine_app/web/templates/_settings_sinks.html`,
  `spine_app/web/templates/_sink_chips.html`, `spine_app/web/templates/_forms.html`, `spine_app/queries/settings.py`,
  `spine_app/queries/overview.py`, `spine_app/queries/redo.py`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_settings_sinks.py`, `tests/test_app_home_wiki.py`, `tests/test_app_overview.py`,
  `tests/test_app_settings_web.py`, `tests/app_settings_helpers.py`

**Interfaces:**
- Consumes: `read_settings`, `builds_pages` (Task 2), die Befehle aus Task 5.
- Produces:
  - Die App liest Maintainer und `pages` je Wiki aus `_meta/wiki.toml` des Klons (nur lesend), zeigt „Themenseiten:
    ja/nein, Maintainer: <name>“ und ändert `pages`, `accepts`, `agents`, `maintainer` über einen Job
    `spine wiki settings --sink NAME …`, nur wenn der eigene `author` der Maintainer ist (sonst Anzeige ohne Formular).
  - Das Kästchen `with_author` erscheint nur noch an Hindsight-Sinks.
  - Die Home-Wiki wird mit `spine wiki init --sink home --pages no` angelegt; `HOME_SINK` hat kein `maintain_pages`.
  - `overview.py` und `redo.py` bestimmen „diese Wiki baut Seiten“ mit `builds_pages`.
  - Die App verlangt beim Einrichten einer Wiki einen `author`, wenn keiner gesetzt ist (Hinweis mit Link zu den
    allgemeinen Einstellungen), statt erst den Sink scheitern zu lassen.

- [ ] **Step 1: Failing tests:** Wiki-Zeile zeigt Maintainer und `pages` aus der Datei; Formular nur für den Maintainer;
  Absenden startet `spine wiki settings --sink … --pages no`; Hindsight-Sink zeigt `with_author`, Wiki-Sink nicht;
  Home-Wiki-Einrichtung ruft `wiki init … --pages no`; Übersicht zeigt die Seiten-Wiki über `builds_pages`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren, Texte de/en.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(app): wiki settings from the repository`.

### Task 7: Facts-Sink: nur Mensch-Seiten, `template` statt `type`

**Files:**
- Modify: `spine/facts/edits.py` (`PageInfo`, Seitenindex um Zeile 18–66), `spine/facts/llm.py` (Zeile 49),
  `spine/facts/prompts/route.md`
- Test: `tests/test_facts_edits.py`, `tests/test_facts_llm.py`

**Interfaces:**
- Consumes: `kind_of` (Task 1).
- Produces: `PageInfo.template: str` statt `type`; der Seitenindex der Zuordnung enthält nur Seiten mit
  `kind_of(author) == "human"` und lässt `_templates/**` (wie jeden Pfad mit `_`) aus; die Zeile im Prompt heißt
  `template: …`.

- [ ] **Step 1: Failing tests:** Index ohne Seiten mit `author: "spine"`, `"spine:x"`, `"agent:x"`; mit Mensch-Seite und
  Seite ohne `author`; `template` aus dem Kopf; `_templates/fact.md` nicht im Index.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(facts): route to human pages only, template instead of type`.

### Task 8: `spine wiki migrate`

**Files:**
- Create: `spine/wiki/migrate.py`
- Modify: `spine/cli.py` (Unterbefehl `wiki migrate`), `spine/messages.py`
- Test: `tests/test_wiki_migrate.py`

**Interfaces:**
- Consumes: `SPINE`, `chat_author`, `name_problem` (Task 1), `WikiSettings`, `dump_settings` (Task 2), die
  Schema-Vorlage aus Task 3.
- Produces:
  - `migrate(repo: Path, *, as_: Literal["spine", "human", "agent"], name: str, pages: bool) -> dict[str, str]`: die
    neuen Texte je geändertem Pfad (relativ), ohne zu schreiben. Regeln je `.md`-Datei außer `README.md`, `INDEX.md`,
    `SCHEMA.md` und Pfaden mit einem Segment, das mit `_` beginnt:
    - Kopf mit `type: chat` → `author: "spine:<alter author oder name>"` (ein vorhandenes `author` ist der Mensch des
      Chats), `type` entfernt.
    - Kopf mit `type: topic` → `author: "spine"`, `type` entfernt.
    - sonst bei `as_ = "human"` → `author: "<name>"` vorn eingefügt, `type: X` wird `template: X`; bei `as_ = "agent"` →
      `author: "agent:unknown"`; eine Datei, die schon `author` hat, bleibt.
    - nur bei `as_ = "human"` und vorhandener alter `wiki-schema.toml` mit `[types.*]`: `stale_after` aus `max_age_days`
      des Typs der Seite (≥ 3650 → `"never"`, sonst die Zahl; nur wenn der Typ ein eigenes Alter hat);
      `_template.md` → `_templates/<Typ mit paths = ["**"]>.md`, `**/_<typ>_template.md` → `_templates/<typ>.md`, für
      jeden Typ mit `sections`/`keys` ohne Vorlagendatei eine erzeugte `_templates/<typ>.md` (Überschriften als `## `,
      Schlüssel als `- **Schlüssel**: `); die Front Matter einer Vorlage bekommt `stale_after` wie ihre Seiten.
    - `_meta/wiki.toml` mit `maintainer = name`, `accepts` = `("chats",)` für `spine`, `("facts",)` für `human`, `()` für
      `agent`, `pages` wie angegeben, `agents = (as_ == "agent")`; die neue `wiki-schema.toml` aus der Vorlage (bei
      `as_ = "spine"` schreibt sie ohnehin jeder Lauf).
    - Verschobene Dateien erscheinen im Ergebnis als alter Pfad → `""` (löschen) und neuer Pfad → Text.
  - CLI: `spine wiki migrate PATH --as spine|human|agent [--name N] [--pages yes|no] [--commit]`. `--name` Vorgabe:
    `author` aus `spine.toml`. Ohne `--commit`: druckt einen Unified-Diff aller Änderungen und schreibt nichts. Mit
    `--commit`: schreibt, entfernt verschobene Dateien, ein Commit `spine: wiki migrate (<as>)`, kein Push (der Mensch
    pusht nach Sicht). Zweiter Lauf auf einer umgestellten Wiki ändert nichts.

- [ ] **Step 1: Failing tests** mit einem kleinen Fixture-Repo je Art: Spine-Wiki (Chat mit und ohne altes `author`,
  Themenseite), Facts-Wiki (nach dem Vorbild von `facts_test`: Typen `fact`/`recipe`/`plant` mit `max_age_days` 3650
  und 730, `_template.md`, `kitchen/_recipe_template.md`, eine Pflanze mit `sections`/`keys`), Agenten-Wiki. Erwartet:
  die Köpfe wie oben; `recipe` → `stale_after: "never"`, `plant` → `730`; drei Vorlagen unter `_templates/`;
  `_meta/wiki.toml` je Art; Diff ohne `--commit`, keine Datei geändert; zweiter Lauf leer.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Tests → PASS.
- [ ] **Step 5:** Commit `feat(wiki): spine wiki migrate`.

### Task 9: Doku Spine

**Files:**
- Modify: `docs/wiki.md`, `docs/wiki-files.md`, `docs/wiki-pages.md`, `docs/wiki-sharing.md`, `docs/app-settings.md`,
  `docs/architecture.md`, `spine.toml.example`, `README.md` (wo `maintain_pages`, `with_author`, `type`, `notes/`
  vorkommen)

- [ ] **Step 1:** `grep -rn "maintain_pages\|with_author\|type: \"chat\"\|type: \"topic\"\|notes/" docs README.md spine.toml.example`
  abarbeiten: Seitenmodell (Autoren, `_meta/wiki.toml`, Maintainer, `spine wiki settings`, `spine wiki migrate`,
  Adoptieren von Chat-Dateien) beschreiben.
- [ ] **Step 2:** Grep erneut → keine Treffer außer bewusst historischen in `docs/superpowers/`.
- [ ] **Step 3:** Commit `docs: page model, slice 1`.

## Teil B: Thalamus

### Task 10: Autor, Vorlage und Alter im Seitenmodell; Vertrauen je Seite

**Files:**
- Create: `src/thalamus/sources/wiki/authors.py`
- Modify: `src/thalamus/sources/wiki/page.py` (`Page.type` → neue Eigenschaften; `with_author`),
  `src/thalamus/sources/wiki/capabilities.py` (`list_meta`, `_trust`, `search`, `list_pages`),
  `src/thalamus/core/resolve.py` (`_DERIVED_TRUST` für Wikis)
- Test: `tests/sources/wiki/test_page.py`, `tests/sources/wiki/test_capabilities.py`, `tests/core/test_resolve.py`,
  neu `tests/sources/wiki/test_authors.py`

**Interfaces:**
- Produces:
  - `authors.py`: `Kind = Literal["human", "chat", "topic", "agent"]`, `kind_of(author: object) -> Kind` (Regeln wie
    spine Task 1), `page_trust(page: Page) -> dict[str, Any]`: `{"trust": Trust.UNVERIFIED, "trust_reason": "draft"}` bei
    `status: draft`, sonst `agent` → `(UNVERIFIED, "written by an agent")`, `chat`/`topic` →
    `(CONVERSATIONAL, "written by spine")`, `human` → `{}`.
  - `Page.author -> str | None`, `Page.kind -> Kind`, `Page.template -> str | None`,
    `Page.stale_after -> int | Literal["never"] | None` (ungültig → `None`; die Prüfung meldet es über das Schema);
    `Page.type` entfällt.
  - `with_author(text: str, author: str) -> str` in `page.py`, nach dem Muster von `with_updated` (Zeile ersetzen, sonst
    vor dem schließenden `---` einfügen; ohne Front Matter: neuen Kopf `---\nauthor: …\n---\n` voranstellen).
  - `list_meta` liefert `author` statt `type`; Treffer in `search` ebenso.
  - `list_pages(prefix: str, author: str = "")`: Filter genau auf `author`, oder auf den Anfang, wenn der Wert mit `:`
    endet (`"agent:"`); der Parameter des Tools heißt `author`.
  - `_trust(page)` nutzt `page_trust`.
  - Aus Spines Datei abgeleitete Wikis bekommen `trust = "curated"` (Obergrenze; die Seiten stufen sich selbst herab);
    abgeleitete Hindsight-Banken bleiben `conversational`.

- [ ] **Step 1: Failing tests:** `kind_of` wie spine Task 1 (inkl. getrimmt, `"Spine"` → human); `page_trust` für die
  vier Arten und `draft`; `with_author` ersetzt, fügt ein, legt Kopf an; `list_pages(author="spine")` und
  `author="agent:"`; Suchtreffer einer Spine-Seite in einer curated-Wiki trägt `conversational` mit Grund; abgeleitete
  Wiki aus Spines Datei hat `curated`, Bank `conversational`.
- [ ] **Step 2:** `uv run pytest -q tests/sources/wiki tests/core/test_resolve.py` → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): author, template and stale_after per page; trust by author`.

### Task 11: Schema: Arten nach Autor, Vorlagen, `stale_after`

**Files:**
- Create: `src/thalamus/sources/wiki/schema/templates.py`
- Modify: `src/thalamus/sources/wiki/schema/model.py`, `schema/rules.py` (`_rule`, `check_fm`, `check_section`,
  `check_keys`, `overdue`, `check_fresh`, `RULE_CODES`), `schema/validate.py` (Zeile 98–99)
- Test: `tests/sources/wiki/schema/test_model.py`, `test_rules.py`, `test_validate.py`

**Interfaces:**
- Consumes: `Kind`, `Page.kind`, `Page.template`, `Page.stale_after` (Task 10).
- Produces:
  - `KindRule(StrictModel)`: `frontmatter: dict | None = None`, `skip_rules: list[str] = []` (Codes geprüft wie
    bisher).
  - `WikiSchema`: `kinds: dict[Kind, KindRule] = {}` statt `types`; `managed_by` entfällt; `max_age_days` bleibt;
    `frontmatter_schema(kind: Kind)`, `kind_rule(kind: Kind) -> KindRule | None`; `type_for` und `max_age(type)`
    entfallen; ein Schema mit `types` ist ein Fehler mit dem Hinweis auf `spine wiki migrate`.
  - `templates.py`: `@dataclass(frozen=True) class TemplateRule: sections: tuple[str, ...]; keys: tuple[str, ...]`,
    `load_template(root: Path, name: str) -> TemplateRule | None` (liest `_templates/<name>.md`, kein Symlink, Name ohne
    `/`; `##`-Überschriften und `- **Schlüssel**:`-Zeilen; fehlt die Datei → `None`).
  - Regeln: `check_section`/`check_keys` nehmen die Vorlage der Seite (`template` im Kopf); eine Seite mit `template`
    ohne Vorlagendatei bekommt den neuen Code `TEMPLATE` („template <name> not found in _templates/“). `overdue`/
    `check_fresh`: Alter aus `stale_after` (`"never"` → nie überfällig), sonst `max_age_days`. `skip_rules` und
    Front-Matter-Fragmente kommen aus `kinds[page.kind]`.
  - `Repo` (das Objekt, das die Regeln bekommen) hält die geladenen Vorlagen je Name, damit jede Vorlage einmal je Prüfung
    gelesen wird.

- [ ] **Step 1: Failing tests:** Schema mit `[kinds.chat]` lädt, mit `[types.x]` → Fehler mit Hinweis; Seite mit
  `template: recipe` und fehlendem `## Zutaten` → `SECTION`; fehlender Schlüssel → `KEYS`; `template: nope` → `TEMPLATE`;
  `stale_after: "never"` nie `FRESH`; `stale_after: 10` und `updated` vor 11 Tagen → `FRESH`; ohne `stale_after` gilt
  `max_age_days`; `skip_rules` von `[kinds.chat]` gilt für `author: "spine:x"`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Testschemata in `tests/sources/wiki/schema/conftest.py` auf `kinds` umstellen.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): kinds by author, templates and stale_after in the wiki check`.

### Task 12: `max_trust` je Seite

**Files:**
- Modify: `src/thalamus/core/access.py` (`Grant`, `resolve_rights`), `src/thalamus/sources/wiki/capabilities.py`
  (`_envelope`/`_item`, `read`, `list_pages`, `search`, `search_hits`), `src/thalamus/core/search_all.py` (`_chosen`,
  Treffer filtern)
- Test: `tests/core/test_access.py`, `tests/sources/wiki/test_capabilities.py`, `tests/core/test_search_all.py`

**Interfaces:**
- Produces:
  - `Grant.limits: Mapping[str, int]`: je lesbarer Quelle der großzügigste Rang aus allen Bündeln, die sie lesbar machen
    (ohne `max_trust` → `len(Trust)`; eine Quelle, die nur über `write` lesbar ist → `len(Trust)`).
  - `within_grant(source: str, trust: Trust) -> bool` in `access.py`: `GRANT.get()` ist `None` (interner Aufruf) →
    `True`; sonst `trust.rank <= grant.limits.get(source, len(Trust))`.
  - Wiki-Tools lassen Items weg, deren wirksames Vertrauen (`Envelope.effective`) nicht `within_grant` ist; `read` einer
    solchen Seite → `SourceError("<path> is not readable at your max_trust")` (Review Focus).
  - `memory_search_all` lässt Treffer weg, deren wirksames Vertrauen über `max_trust` des Aufrufs oder über dem Limit
    der Quelle liegt.

- [ ] **Step 1: Failing tests:** zwei Bündel mit verschiedenem `max_trust` auf dieselbe Quelle → großzügigstes Limit;
  Client mit `max_trust = curated` sieht in einer curated-Wiki die Mensch-Seite, nicht die Spine-Seite, in `search`,
  `list` und `memory_search_all`; `read` der Spine-Seite → Meldung; ohne `GRANT` (intern) alles sichtbar.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(access): max_trust per wiki page`.

### Task 13: Schreiben nur auf Agenten-Seiten, ohne Schreibmodi

**Files:**
- Create: `src/thalamus/sources/wiki/settings.py`
- Modify: `src/thalamus/sources/wiki/config.py` (`mode`, `WRITE_TOOLS`, `fix_hint`, `_write_mode_rules`),
  `src/thalamus/sources/wiki/__init__.py` (`build`, `WikiCheck`-Aufruf), `src/thalamus/sources/wiki/write.py`
  (`apply_changes`, `_propose`, `_pr_body`, `_schema`, `propose`), `src/thalamus/sources/wiki/capabilities.py`
  (`_write_capability`), `src/thalamus/sources/wiki/check.py`, `src/thalamus/interfaces/web/sources_edit.py`,
  `src/thalamus/interfaces/web/i18n/{de,en}.toml`
- Test: `tests/sources/wiki/test_write.py`, `test_config.py`, `test_check.py`, `test_source.py`,
  `tests/interfaces/web/test_sources_edit.py`, `tests/core/test_registry.py`, `tests/core/test_resolve.py`

**Interfaces:**
- Consumes: `kind_of`, `with_author`, `with_updated` (Task 10).
- Produces:
  - `settings.py`: `agents_allowed(root: Path) -> bool`: liest `_meta/wiki.toml` (kein Symlink), `agents = true` →
    `True`; fehlt oder ungültig → `False`. Andere Schlüssel werden nicht geprüft (Spine besitzt das Format).
  - `WikiConfig`: kein `mode`; ein Schreiber (Schreib-Klon, `<name>_write`) entsteht, wenn `token_env` oder
    `token_file` gesetzt ist; die Regel „direct_write braucht unverified“ entfällt. Ein `mode` in der Konfiguration ist
    ein Fehler mit Hinweis („removed: agents write agent pages when _meta/wiki.toml allows it“).
  - `WikiWriter.propose`, `_propose`, `_pr_body` und das Tool `<name>_propose` entfallen; `forge` bleibt nur für
    `smoke`.
  - `WikiWriter.write`: lehnt ab, wenn `agents_allowed(clone_root)` falsch ist („<wiki> does not allow agents to write“).
  - `apply_changes(root, changes, ignore, max_kb, today, client: str)`: vor dem Anwenden je Änderung: eine vorhandene
    Zieldatei (`put` auf Vorhandenes, `edit`, `delete`, Quelle und Ziel von `move`) muss `kind_of(author) == "agent"`
    haben, sonst `SourceError` und nichts geschrieben; jede geschriebene Datei bekommt `with_author(…, f"agent:{client}")`
    und wie bisher `updated`.
  - `fix_hint(name: str) -> str`: „fix them with <name>_write if you have it (agent pages only), otherwise tell the
    user“; `WikiCheck` ohne `mode`/`managed_by`-Warnung.
  - Web-Formular der Quellen: Feld `mode` entfällt, Texte de/en angepasst.

- [ ] **Step 1: Failing tests:** `write` ohne `_meta/wiki.toml` → Ablehnung; mit `agents = true`: neue Seite bekommt
  `author: agent:<client>`; `edit` einer Seite `agent:other` → erlaubt, `author` wird `agent:<client>`; `edit`, `delete`,
  `move` einer Mensch- oder Spine-Seite → Ablehnung, Repo unverändert (Review Focus); `move` auf einen Pfad mit fremder
  Seite → Ablehnung; Konfiguration mit `mode` → Fehler; kein Tool `<name>_propose`; Quelle mit Token hat `<name>_write`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren; Tests, die `pr_only`/`direct_write`/`managed_by` erwarten, auf das neue Modell
  umstellen.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): agents write agent pages only; no write modes`.

### Task 14: Doku und Anweisungen Thalamus

**Files:**
- Modify: `src/thalamus/sources/wiki/README.md`, `src/thalamus/sources/wiki/config.py` (`CURATED_PURPOSE`,
  `NOTES_PURPOSE`), `src/thalamus/core/resolve.py` (Zweck abgeleiteter Wikis), `config.example.toml`, `docs/` (wo
  `pr_only`, `direct_write`, `propose`, `managed_by`, `type=topic`, Seitentypen vorkommen), `README.md`

- [ ] **Step 1:** Zwecktexte sprechen von Autoren: Mensch-Seiten sind geprüft und gewinnen bei Widerspruch, Spine-Seiten
  sind Zusammenfassungen aus Chats, Agenten-Seiten ungeprüft; `stale_after` statt fester Altersangaben.
  `grep -rn "pr_only\|direct_write\|_propose\|managed_by\|type=topic\|\[types\." src docs README.md config.example.toml`
  abarbeiten.
- [ ] **Step 2:** Grep erneut → keine Treffer außer bewusst historischen in `docs/superpowers/`; `uv run pytest -q` →
  PASS (Tests, die Zwecktexte vergleichen, nachziehen).
- [ ] **Step 3:** Commit `docs: page model, slice 1`.

## Teil C: Umstellung

### Task 15: Wikis umstellen (mit OK des Users)

Kein Code. Reihenfolge, jede Stufe mit Sichtprüfung durch den User:

- [ ] **Step 1:** `facts_test` (Kopie): `spine wiki migrate <klon> --as human --pages no` → Diff dem User zeigen; nach
  Ja `--commit`, dann `git push` im Klon. `kp`/Thalamus-Check gegen die Kopie: `facts_test_check` ohne neue Fehler.
- [ ] **Step 2:** Spine-Wikis (`spine_wiki_full`, `spine_wiki_partly`, Home): `spine wiki migrate <klon> --as spine
  --pages yes|no` (Home: `no`) → Diff zeigen, nach Ja `--commit` und Push; danach ein normaler Lauf; `review.md` ohne
  „Nicht geschrieben“-Einträge.
- [ ] **Step 3:** Agenten-Wiki: eigener Klon, `--as agent`, Diff, nach Ja Commit und Push; Thalamus-Konfiguration ohne
  `mode`; ein Testschreiben über `agent_wiki_write`.
- [ ] **Step 4:** Echte Facts-Wiki erst am Prüfpunkt vor dem Merge nach `develop` (wie bisher vereinbart), nicht in
  dieser Scheibe.
- [ ] **Step 5:** Ein Dr.Thimble-Build aus beiden Branches und installieren, wie beim Fakten-Abgleich.
