# Ein Seitenmodell für alle Wikis, Scheibe 3 (Ein Wiki-Sink für Fakten) – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fakten laufen über den Wiki-Sink: Jede Instanz schreibt die aktuell geteilten Fakten ihres Nutzers in
`_facts/<name>.json` der Wiki, die Instanz des Maintainers gleicht alle Dateien im Korb ab und schlägt wie heute
Änderungen an Mensch-Seiten vor (Zuordnung nur über passende Tags); `provider = "facts"` und der Pull-Request-Weg für
Wikis sind weg.

**Architecture:** Der Kern des Fakten-Abgleichs (`spine/facts/`: Korb, Zuordnung, ein Aufruf je Seite, Ja/Nein) bleibt
und bekommt zwei neue Module: `shared` (die Datei je Nutzer: rendern, lesen, „aktuell geteilt“ berechnen) und `run`
(der Lauf des Maintainers über den Korb, bisher `FactsSink.finish`). Der Wiki-Sink ruft beide am Ende jedes Laufs auf;
das Gate des Sinks sagt ihm, welche Chats geteilt sind. Der Facts-Sink, `mode`/`pr_only` und die Pull-Request-Methoden
der Forges entfallen ersatzlos.

**Tech Stack:** Python ≥ 3.14; spine: Standardbibliothek, SQLite, Flask/Jinja (App), pytest.

**Spec:** `docs/superpowers/specs/2026-12-03-wiki-seitenmodell-design.md`. Scheibe 3 = Abschnitt „Reihenfolge“, Punkt 3;
maßgeblich §6, §9 (SSOT), §10, „Entschieden“ (Maintainer; Fakten folgen ihrem Chat; eine Datei je Nutzer) und die
Anti-Ziele (kein Pull-Request-Weg neben Vorschlägen, kein Facts-Sink neben dem Wiki-Sink). Der Fakten-Abgleich gilt wie
gebaut: `docs/superpowers/specs/2026-12-01-fakten-abgleich-design.md`; dazu `2026-12-03-fakten-ohne-seite-entwurf.md`
(Stand nach dem Gespräch). Entscheidungen aus Scheibe 1 und 2: `.superpowers/sdd/2026-12-03-seitenmodell-scheibe-1/progress.md`
(U1–U9) und `.superpowers/sdd/2026-12-03-seitenmodell-scheibe-2/global-constraints.md` (Rulings P1–P20).

**Voraussetzung:** Scheibe 2 ist fertig, auch Task 7–13 (Seitenschritt mit `scan_pages`, Commit über Pfadliste,
`_GENERATED` ohne `pages/`, Maintainer-Prüfung für Facts-Sinks, App-Knopf, Einmal-Skript, Doku). Dieser Plan nennt deren
Schnittstellen, nicht ihre Zeilen.

**Arbeitszweig:** `feature/fakten-abgleich`, spine-Worktree
`/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/seitenmodell-scheibe-1-a62540`. Thalamus
ändert sich nicht (Entscheidung 24). Tests: `uv run --extra app --with pytest pytest -q`; Lint
`uv run --with ruff ruff check`. Jede Task hält die ganze Suite grün.

## Global Constraints

- Fakten sind heilig: Nichts ändert eine Mensch-Seite ohne Ja in der App (oder `spine facts confirm`); eine Bestätigung
  im Chat zählt nicht. Geschrieben wird nur ein Edit, den ein Mensch gesehen hat.
- Sauber ersetzen, keine Kompatibilitätsschichten: `provider = "facts"`, `spine/sink/facts.py`, `mode`
  (`direct_write`/`pr_only`), der Fallback auf einen Pull Request und das Öffnen/Finden von Pull Requests verschwinden.
  Kein Migrationscode für alte Daten; alte Wikis werden neu angelegt, die echte Facts-Wiki stellt das Einmal-Skript um.
- Fakten folgen ihrem Chat und tragen dessen Tags; keine Auswahl je Fakt. Geteilt ist ein Chat, den das Gate des
  Wiki-Sinks liefern würde (Tags, `approval`, Löschliste).
- Eine Datei je Nutzer: `_facts/<name>.json` mit den aktuell geteilten Fakten des Nutzers, ein Eintrag je Schlüssel und
  Scope (der neueste Chat gewinnt), geschrieben nur bei Änderung. Ein Nutzer schreibt nur seine eigene Datei. `<name>` ist
  `author` aus `spine.toml`.
- Raus aus der Datei: Chat nicht mehr geteilt, Chat älter als `max_chat_age_days` (Vorgabe 30), Chat gelöscht.
- Maintainer (`maintainer` in `_meta/wiki.toml` gleich `author`, `facts` in `accepts`): liest alle `_facts/*.json`; der
  Korb hält je (Wiki-Sink, Schlüssel, Scope) den neuesten Wert aus allen Dateien, egal von welchem Nutzer. Verschwindet
  ein Wert aus allen Dateien, werden der offene Eintrag und sein offener Vorschlag gelöscht (dessen übrige Einträge
  zurück in den Korb); ein älterer Wert eines anderen Nutzers, der nach vorn kommt, gilt als neuer Wert. Grabsteine
  (`confirmed`, `rejected`, `same`, `unrouted`, `failed`) bleiben und altern wie heute ab ihrer Entscheidung.
- Zuordnung: Ziel sind nur Mensch-Seiten der Wiki. Ein Fakt, dessen Tags auf keiner Mensch-Seite stehen, kostet keinen
  Aufruf und bleibt `unrouted`; der Seitenindex eines Aufrufs enthält nur Seiten mit passenden Tags.
- Beleg je Eintrag: Nutzer, Chat-Id, Datum, Titel, Pfad der Chat-Datei in der Wiki. Die App des Maintainers verlinkt den
  Chat auf der Forge statt auf die eigene Chat-Seite.
- LLM-Modi wie gebaut: Fakten-Aufrufe „Streng“ (`llm_client(enrich, "strict")`), Themenseiten „Standard“.
- Texte der App, der Meldungen und der Sprachpakete de/en. Keine Versionsnummern ändern.

## Review Focus

- **Datei eines anderen Nutzers kaputt** (ungültiges JSON, Handänderung, Merge-Rest, Name mit `:`): Erwartet: der Lauf
  des Maintainers über den Korb fällt für diesen Lauf aus (`FACTS FILE <pfad>: <grund>`, rc 2), kein offener Eintrag
  und kein Vorschlag geht verloren. Test in Task 6.
- **Chat wartet** (neu angereichert, Home-Wiki hat die Datei noch nicht: Gate `deferred`): Erwartet: seine Fakten
  bleiben in der Datei, die Datei ändert sich nicht, beim Maintainer kein Neuabgleich. Test in Task 5.
- **Karls neuerer Wert geht, Ottos älterer bleibt:** Erwartet: Ottos Wert ist ein neuer Wert (offen, wird zugeordnet);
  ein abgelehnter Grabstein desselben Werts bleibt abgelehnt. Test in Task 1.
- **Ja, während der Klon einen ungepushten Spine-Commit hat** (letzter Lauf konnte nicht veröffentlichen): Erwartet:
  Ablehnung mit Hinweis auf `spine sync`, kein Reset, Spines Commit bleibt, Vorschlag offen. Test in Task 7.
- **Mensch taggt eine Seite nach:** Erwartet: `unrouted`-Einträge mit dem Tag öffnen sich wieder und werden im selben
  Lauf zugeordnet; ein Fakt ohne passende Seite kostet weiter keinen Aufruf. Tests in Task 3 und Task 6.

## Entscheidungen des Planers

Je Zeile: Entscheidung — warum — Kosten, falls falsch.

1. Die eigene Datei wird bei jedem Lauf ganz neu berechnet: jeder Chat mit Anreicherung, deren `chat_date` nicht älter
   als `max_chat_age_days` ist, plus jeder Chat der bisherigen Datei; Gate `deliver` → seine Fakten aus der Anreicherung,
   `deferred` → seine Einträge aus der bisherigen Datei, sonst keine — der Runner besucht ausgeschlossene oder nicht
   freigegebene Chats nie wieder, „aktuell geteilt“ lässt sich nur so feststellen — je Lauf ein Gate-Urteil je jungem
   Chat (einige hundert Lesezugriffe).
2. Das Gate erreicht den Sink über `WikiSink.use_gate(verdict)`, aufgerufen von `wiring.gate_for`; ohne Gate (Löschen,
   `spine check`, `spine wiki regen|relabel|rewrite`) bleibt die Datei, wie sie ist — das Gate entsteht erst nach dem
   Sink, ein zweiter Bau wäre doppelt — die Datei folgt erst dem nächsten `spine sync`.
3. `unapproved` heißt nicht geteilt, auch für einen gewachsenen Chat, der auf die neue Freigabe wartet — die
   Freigaben unterscheiden „ältere Fassung freigegeben“ nicht billig — bei `approval = "manual"` verlassen Fakten kurz
   die Datei und kommen als neuer Wert zurück (offene Vorschläge werden neu gerechnet).
4. Format: `{"facts": [ … ]}`, je Eintrag `topic`, `key`, `value`, `scope`, `kind`, `status`, `origin`, `tags`,
   `chat_id`, `chat_date`, `title`, `chat_path` (`null`, wenn diese Wiki keine Spine-Chat-Datei des Chats hat); sortiert
   nach normalisiertem Schlüssel und Scope, `json.dumps(…, indent=2, ensure_ascii=False, sort_keys=True)` + `\n`; der
   Nutzer ist der Dateiname, nicht ein Feld — die Spec lässt das Format offen; der Dateiname ist die Identität — eine
   umbenannte Datei gilt als anderer Nutzer.
5. Ein `author` mit `/`, `\` oder führendem `.` kann keine Fakten teilen: eine Wiki mit `facts` in `accepts` scheitert
   beim Aufbau (`SinkSetupError`); `name_problem` bleibt (Thalamus hat eine Kopie) — der Name ist ein Dateiname — so ein
   Nutzer muss sich umbenennen.
6. „Neuester“ = größtes (`chat_date`, Nutzer, Chat-Id) — eindeutig bei gleichem Datum — keine.
7. Die Dateien sind die Wahrheit: `FactStore.take` überschreibt einen abweichenden Wert unabhängig vom Datum, löscht
   offene Einträge, deren Schlüssel in keiner Datei steht, behält Grabsteine; ein gleicher Wert lässt einen Grabstein
   erledigt — Spec §6 — ein abgelehnter Wert kommt wieder, wenn er nach einem anderen Wert erneut der neueste wird.
8. Eine Datei unter `_facts/`, die sich nicht lesen lässt (kein JSON, falsches Schema, Symlink, Name ungültig), stoppt
   den Lauf des Maintainers über den Korb für diesen Lauf (alle Dateien, nichts gelöscht, rc 2) — sonst verschwänden
   alle offenen Einträge dieses Nutzers samt Vorschlägen — eine kaputte Datei hält alle Vorschläge auf, bis sie repariert
   ist.
9. Tags passen, wenn das erste Segment eines Seiten-Tags (`normalize_label`) unter den ersten Segmenten der Fakt-Tags
   steht; eine Mensch-Seite ohne Tags bekommt keine Fakten — Chat-Tags kommen aus der groben Tag-Liste, Seiten-Tags
   können Themenpfade sein (`homelab/backup`) — ungetaggte Mensch-Seiten (in `INDEX.md` unter „Seiten ohne Thema“)
   bekommen keine Vorschläge.
10. Zuordnung je Gruppe von Einträgen mit derselben Menge passender Seiten: ein Aufruf je Gruppe und je 60 Einträge, der
    Index nur aus diesen Seiten — Spec „Seitenindex nur mit passenden Tags“ — mehr Aufrufe, wenn Tags stark streuen.
11. `fact_pages` merkt sich je Seite auch ihre Tags; eine neue Seite **oder** geänderte Tags öffnen alle `unrouted` —
    Nachtaggen ist der normale Weg, Fakten auf eine Seite zu holen — gelegentlich ein Wiederöffnen ohne Folgen (ohne
    passende Seite kein Aufruf).
12. Der Lauf über den Korb läuft genau dort, wo `decides_facts` gilt (`facts` in `accepts`, `maintainer == author`),
    unabhängig von `pages` — der Maintainer entscheidet die Vorschläge — keine.
13. Der Korb (`FactStore`) wird im Fakten-Schritt geöffnet und dort geschlossen; `close_sink` und `FactsSink.close`
    entfallen — einfache Lebensdauer — keine.
14. `max_chat_age_days` wandert an den Wiki-Sink (Vorgabe 30, `load_config` füllt sie für jeden Wiki-Sink) und gilt auf
    beiden Seiten: Datei des Nutzers (Chat-Alter) und Korb des Maintainers (`expire`) — eine Zahl statt zwei — keine.
15. Die alten Tabellen `fact_inbox`, `fact_proposals`, `fact_pages` behalten ihre Namen, bekommen neue Spalten; die
    Instanz löscht sie einmal von Hand (Sicherung vorher, Task 11) — kein Migrationscode (User); bisher nur Testdaten
    von `facts_test` — dessen Grabsteine gehen verloren (Abgelehntes kommt einmal wieder); vergessen → Fehler
    „no column“ beim ersten Lauf.
16. `confirm` behält die Vorspul-Regel auf dem Klon des Wiki-Sinks (verweigert bei uncommitteten Änderungen und
    ungepushten Commits, Hinweis „erst `spine sync`“) und setzt nur nach dem eigenen gescheiterten Push zurück — ein Reset
    nach einem Merge könnte Spines ungepushte Chat-Dateien verwerfen — ein Ja nach einem gescheiterten Veröffentlichen
    wartet auf den nächsten Lauf.
17. Eine lokale Wiki (ohne Forge) kann Fakten bestätigen: Commit ohne Pull und Push — Tests und lokale Wikis — keine.
18. Beleg-Link: `chat_path` → Forge-Ansicht der Chat-Datei; ohne `chat_path` und eigener Nutzer → eigene Chat-Seite der
    App; sonst Text — Spec „Forge statt eigener Chat-Seite“; in der Facts-Wiki (keine Chat-Dateien) bliebe sonst kein
    Weg zum eigenen Chat — zwei Regeln statt einer.
19. `spine delete` nimmt die Einträge des Chats im selben Commit wie die Chat-Datei aus der eigenen Datei;
    `FactStore.forget` bleibt für den eigenen Korb — ein gelöschter Chat verlässt die Forge sofort — Grabsteine von
    Chats anderer Nutzer altern normal aus.
20. Zählungen des Fakten-Schritts stehen flach mit Präfix `facts_` in den Details des Wiki-Sinks
    (`facts_proposals=…`, Listen `facts_failed_pages`, `facts_dropped_edits`, `facts_files`) — `finish: k=v` bleibt
    lesbar — keine.
21. Pull-Request-Weg: der Publisher pusht nur noch; ein auf geschütztem Zweig abgelehnter Push ist ein `WikiRepoError`
    mit Gits Bericht und Hinweis auf Push-Rechte; `branch_rights` bleibt für `spine check`; `mode` in `spine.toml` ist
    ein unbekannter Schlüssel — Spec §10 — eine `spine.toml` mit `mode` lädt nicht, bis die Zeile weg ist (Task 11).
22. Die Datei des Nutzers kennt nur Teilen und Alter; die übrigen Regeln des Korbs (Grabsteine) gelten beim Maintainer —
    die Instanz des Nutzers sieht dessen Entscheidungen nicht — keine.
23. `_facts/[^/]+\.json` kommt in `_GENERATED` (Konflikt → eigene Seite) — nur derselbe Nutzer auf zwei Instanzen kann
    kollidieren — keine.
24. Keine Thalamus-Task: `_facts/` ist `_`-Bereich (Agenten durchsuchen ihn nicht, Thalamus liest nur `.md`),
    `mode`/`pr_only`/`_propose` sind seit Scheibe 1 weg — keine Planänderung nötig — keine.
25. Das Einmal-Skript der Facts-Wiki bleibt unverändert (schreibt schon `accepts = ["facts"]`, seit Scheibe 2
    `pages = true`) — keine.
26. Ein ehemaliger Maintainer behält seine Vorschläge in seiner SSOT, App und CLI zeigen sie nicht mehr
    (`decides_facts_in`) — KISS — tote Zeilen bis zum Altern.
27. Scheitert die Zuordnung (Anfrage, Netz), meldet der Wiki-Sink `facts_error` (rc 2) und baut seine Themenseiten
    trotzdem; der Korb bleibt, wie er ist — bisher brach der Facts-Sink seinen eigenen Lauf ab, jetzt hinge sonst die
    ganze Wiki daran — keine.

---

### Task 1: Korb mit Beleg und Tags; Abgleich gegen die Dateien

**Files:**
- Modify: `spine/facts/store.py` (`Fact`, `_ENTRY_COLS`, `_entry`, neue `take`, `note_pages`), `spine/tables.py`
  (`fact_inbox`, `fact_pages`), `spine/sink/facts.py` (Aufruf von `note_pages`, bis Task 8)
- Test: `tests/test_facts_store.py`

**Interfaces:**
- Produces:
  - `Fact` bekommt nach den neun bisherigen Feldern: `tags: tuple[str, ...] = ()`, `user: str = ""`, `title: str = ""`,
    `chat_path: str | None = None`. `Entry`/`Proposal` tragen sie mit.
  - `fact_inbox` + `user TEXT NOT NULL DEFAULT ''`, `title TEXT NOT NULL DEFAULT ''`, `chat_path TEXT`,
    `tags TEXT NOT NULL DEFAULT '[]'` (JSON-Liste); `fact_pages` + `tags TEXT NOT NULL DEFAULT '[]'`. Spalte `sink` ist
    jetzt der Name des Wiki-Sinks.
  - `FactStore.take(sink: str, facts: Sequence[Fact]) -> tuple[int, int]`: `facts` hat je (norm Schlüssel, norm Scope)
    höchstens einen Eintrag (`shared.newest`, Task 2). Je Fakt: kein Eintrag → neu, offen; gleicher Wert → nur Beleg
    (Chat-Id, Datum, Nutzer, Titel, Pfad, Tags, `kind`, `status`, `origin`), Vorschlag und Erledigung bleiben; anderer
    Wert → überschreiben wie `put` es heute tut (offen, `settled`/`settled_from` leer, eigener Vorschlag gelöscht, dessen
    übrige Einträge ohne Vorschlag), **ohne** Datumsvergleich. Danach jeder offene Eintrag von `sink`, dessen Schlüssel
    in `facts` fehlt: gelöscht samt Vorschlag (übrige Einträge ohne Vorschlag). Grabsteine bleiben. Rückgabe
    (`new`: neu oder überschrieben, `gone`: gelöschte offene). Eine Transaktion.
  - `FactStore.note_pages(sink: str, pages: Mapping[str, Sequence[str]]) -> int` (Pfad → Tags): öffnet alle
    `unrouted` von `sink` wieder, wenn ein Pfad neu ist oder seine Tags sich geändert haben (nicht beim ersten Lauf).

- [ ] **Step 1: Failing tests** in `tests/test_facts_store.py` (bestehende `put`-Tests bleiben bis Task 8):
  - `test_take_new_and_evidence`: `take("w", [Fact(..., tags=("homelab",), user="otto", title="Ports",
    chat_path="chats/2026/a-1.md")])` → `(1, 0)`; `unassigned("w")[0].fact` trägt genau diese Werte.
  - `test_take_same_value_keeps_proposal`: Eintrag mit Vorschlag, gleicher Wert von Karl → `(0, 0)`, Vorschlag noch da,
    `fact.user == "karl"`.
  - `test_take_older_other_value_is_new` (Review Focus): offen mit Karls `chat_date` 2026-11-20, `take` mit Ottos Wert
    vom 2026-11-10 → `(1, 0)`, Wert ist Ottos, Eintrag offen ohne Vorschlag.
  - `test_take_same_value_keeps_tombstone` (Review Focus): Eintrag `rejected` mit Wert „8888“, `take` mit „8888“ von
    einem älteren Chat eines anderen Nutzers → bleibt `rejected` (nicht in `unassigned`, `inbox_count == 0`).
  - `test_take_gone_drops_entry_and_proposal`: Vorschlag mit zwei Einträgen, `take` ohne den ersten → `(0, 1)`, Vorschlag
    weg, der zweite in `unassigned`.
  - `test_take_gone_keeps_tombstones`: `confirmed`-Eintrag fehlt in `take` → bleibt erledigt; `expire` löscht ihn erst nach
    seinem `settled_from`.
  - `test_note_pages_retag_reopens`: erster Lauf `{"a.md": ["kitchen"]}` → 0; `unrouted`-Eintrag; zweiter Lauf
    `{"a.md": ["kitchen", "homelab"]}` → 1; dritter gleich → 0.
- [ ] **Step 2:** `uv run --extra app --with pytest pytest -q tests/test_facts_store.py` → FAIL.
- [ ] **Step 3:** Implementieren; `FactsSink.finish` übergibt `{page.path: () for page in index}`.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(facts): basket with evidence and tags, taken from the users' files`.

### Task 2: Die Datei je Nutzer

**Files:**
- Create: `spine/facts/shared.py`
- Modify: `spine/enrich/store.py` (`EnrichStore.recent`), `spine/facts/candidates.py` (nur Docstring: „the wiki“)
- Test: `tests/test_facts_shared.py` (neu), `tests/test_enrich_store.py`

**Interfaces:**
- Consumes: `Fact`, `norm` (Task 1), `candidates_of`, `name_problem`, `refuse_linked`, `read_wiki_file`.
- Produces:
  - `EnrichStore.recent(oldest: str) -> list[str]`: Chat-Ids mit `chat_date >= oldest` (als Strings verglichen), sortiert.
  - `FACTS_DIR = "_facts"`; `class FactsFileError(ValueError)`; `facts_path(name: str) -> str` = `"_facts/<name>.json"`,
    `ValueError` bei `name_problem`, `/`, `\` oder führendem `.`.
  - `render_facts_file(facts: Sequence[Fact]) -> str` (Format: Entscheidung 4; `user` wird nicht geschrieben).
  - `parse_facts_file(text: str, user: str) -> list[Fact]`: `FactsFileError` bei ungültigem JSON, fehlendem oder
    falsch getyptem Feld (Strings; `tags` Liste von Strings; `chat_path` String oder `null`) oder unbekanntem Schlüssel;
    jeder Fakt mit `user`.
  - `read_facts_files(repo: Path) -> tuple[list[Fact], list[tuple[str, str]]]`: alle `_facts/*.json` (nicht rekursiv),
    Nutzer = Dateiname ohne `.json`; (alle Fakten, Probleme als (Pfad, Grund)): Symlink, nicht UTF-8,
    `FactsFileError`, Dateiname, den `facts_path` ablehnt. Fehlt `_facts/`: `([], [])`.
  - `newest(facts: Iterable[Fact]) -> list[Fact]`: je (norm(`topic + " " + key`), norm(`scope`)) der Fakt mit größtem
    (`chat_date`, `user`, `document_id`), sortiert nach Schlüssel und Scope.
  - `own_facts(previous: Sequence[Fact], chats: Iterable[str], verdict: Callable[[str], str],
    facts_of: Callable[[str], list[Fact]], oldest: str) -> list[Fact]`: Regel aus Entscheidung 1 (`chats` ∪ Chat-Ids
    aus `previous`; `deliver` → `facts_of`, `deferred` → Einträge aus `previous` mit `chat_date >= oldest`, sonst
    nichts), dann `newest`.
  - `@dataclass(frozen=True) class FactsSetup: user: str; recent: Callable[[str], list[str]]; max_chat_age_days: int;
    today: Callable[[], date] = date.today` mit `oldest() -> str` (heute − Tage, ISO).

- [ ] **Step 1: Failing tests** in `tests/test_facts_shared.py`:
  - `test_render_parse_roundtrip`: zwei Fakten (einer mit `chat_path=None`) → `parse_facts_file(render_facts_file(f),
    "otto")` gleich bis auf `user == "otto"`; Text endet mit `\n`, `"chat_path": null` steht drin, kein `"user"`.
  - `test_render_is_stable`: Reihenfolge der Eingabe egal → gleicher Text.
  - `test_parse_refuses`: kein JSON, `"facts": {}`, `tags: "homelab"`, fehlendes `value`, Schlüssel `extra` → je
    `FactsFileError`.
  - `test_read_facts_files`: `_facts/otto.json` gültig, `_facts/karl.json` kaputt, `_facts/x:y.json`, `_facts/link.json`
    (Symlink) → Fakten nur von Otto, drei Probleme mit Pfad.
  - `test_facts_path_refuses`: `"a/b"`, `"..x"`, `"a:b"`, `""` → `ValueError`; `"tcgoellnitz"` →
    `"_facts/tcgoellnitz.json"`.
  - `test_newest_across_users`: gleicher Schlüssel (anders geschrieben: `Port`/` port `) von Otto (11-10) und Karl
    (11-20) → Karls; gleiches Datum → größerer Nutzername.
  - `test_own_facts_verdicts` (Review Focus): Chats A `deliver` (Fakt neu), B `deferred` (Eintrag aus `previous`
    bleibt), C `excluded`, D `unapproved`, E `deleted` (je ihr alter Eintrag weg), F `deliver`, aber älter als `oldest`
    → nur A und B.
  - In `tests/test_enrich_store.py`: `recent("2026-11-01")` liefert nur Chats ab diesem Datum.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(facts): one file per user with their shared facts`.

### Task 3: Zuordnung nur zu Mensch-Seiten mit passenden Tags

**Files:**
- Modify: `spine/facts/edits.py` (`PageInfo`, `page_index`, neue `pages_for`), `spine/facts/llm.py` (`_index_text`,
  neue `route_by_tags`), `spine/facts/prompts/route.md` (Tags im Index erwähnen; Wortlaut dem Bauer)
- Test: `tests/test_facts_edits.py`, `tests/test_facts_llm.py`

**Interfaces:**
- Consumes: `scan_pages`, `read_ignore` (Scheibe 2, `spine/wiki/sources.py`), `normalize_label`.
- Produces:
  - `PageInfo.tags: tuple[str, ...] = ()` (letztes Feld; die Tags der Seite wie geschrieben).
  - `page_index(repo: Path) -> list[PageInfo]`: aus `scan_pages(repo, read_ignore(repo)).pages` mit `kind == "human"`,
    nach Pfad; Titel, `template`, `description`, Überschriften des Rumpfs wie heute. (Damit gelten dieselben
    Ausschlüsse wie im Seitenschritt: `_`-Pfade, `ignore`, Spines feste Dateien, Chat-Dateien.)
  - `pages_for(tags: Sequence[str], index: Sequence[PageInfo]) -> tuple[str, ...]`: Pfade der Seiten, bei denen ein
    erstes Segment ihrer Tags unter den ersten Segmenten von `tags` steht (beide `normalize_label`; Entscheidung 9).
  - `route_by_tags(client, index: list[PageInfo], facts: list[Fact], tally: LLMTally) -> list[str | None]`: gruppiert
    die Fakten nach `pages_for(fact.tags, index)`; leere Gruppe → `None` ohne Aufruf; sonst `route(client, <nur diese
    Seiten>, <Fakten der Gruppe>, tally)`; Ergebnis in der Reihenfolge von `facts`. `_index_text` nennt `tags:`.

- [ ] **Step 1: Failing tests:**
  - `test_page_index_human_pages_with_tags` (`tests/test_facts_edits.py`): Repo mit `homelab/ports.md`
    (`author: tcgoellnitz`, `tags: [homelab]`), Themenseite (`author: spine`), Agenten-Seite, `_facts/a.json`,
    `skill/x.md` mit `ignore = ["skill/**"]` in `wiki-schema.toml` → genau `homelab/ports.md` mit `tags == ("homelab",)`.
  - `test_pages_for`: Seite mit `tags: ["Homelab/Backup"]`, Fakt-Tags `("homelab",)` → passt; Fakt-Tags `("kitchen",)`
    → `()`; Seite ohne Tags → passt nie.
  - `test_route_by_tags_no_call_without_page` (Review Focus): zwei Fakten `kitchen`, einer `homelab`, nur eine
    `homelab`-Seite → genau ein Aufruf, dessen Index nur `homelab/ports.md` nennt; die `kitchen`-Fakten `None`.
  - `test_route_by_tags_groups`: Fakten mit verschiedenen passenden Seitenmengen → ein Aufruf je Menge, Reihenfolge der
    Antworten wie die der Fakten.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren (`route` bleibt, `FactsSink` nutzt es bis Task 8).
- [ ] **Step 4:** Ganze Suite → PASS (Tests von `page_index`, die Seiten ohne `author`-Regel oder `README.md` in
  Unterordnern anders erwarteten, auf `scan_pages` umstellen).
- [ ] **Step 5:** Commit `feat(facts): route facts only to human pages with matching tags`.

### Task 4: Der Lauf des Maintainers über den Korb

**Files:**
- Create: `spine/facts/run.py`
- Test: `tests/test_facts_run.py` (neu; übernimmt die Fälle von `tests/test_sink_facts.py`, die `finish` prüfen)

**Interfaces:**
- Consumes: `FactStore.take`, `note_pages` (Task 1), `newest` (Task 2), `page_index`, `route_by_tags` (Task 3),
  `page_edits`, `FactsLLMError`, `refuse_linked`.
- Produces: `reconcile(repo: Path, sink: str, facts: Sequence[Fact], *, store: FactStore, client, oldest: str) -> dict`:
  `take(sink, newest(facts))` → `expire(sink, oldest)` → `note_pages(sink, {p.path: p.tags for p in index})` →
  `unassigned` → `route_by_tags` → je Seite ein Aufruf wie heute (`FactsSink.finish`: Vorschläge, `same`, `failed`,
  `FACTS FAILED`/`DROPPED`). Rückgabe wie heute plus `gone`: `inbox`, `new`, `gone`, `expired`, `reopened`, `routed`,
  `unrouted`, `pages`, `proposals`, `same`, `failed`, `calls`, `repairs`, `input_tokens`, `output_tokens`,
  `failed_pages`, `dropped_edits`. Eine gescheiterte Zuordnung wirft `FactsLLMError` wie heute.

- [ ] **Step 1: Failing tests** (Fake-LLM wie in `tests/test_sink_facts.py`, lokales Repo):
  - `test_reconcile_two_users`: Fakten von Otto und Karl zum selben Schlüssel → ein Eintrag mit Karls (neuerem) Wert, ein
    Aufruf je betroffener Seite, ein Vorschlag; `counts["new"] == 1`.
  - `test_reconcile_value_gone` (Review Focus): zweiter Lauf ohne Karls Fakt, Ottos älterer anderer Wert bleibt →
    alter Vorschlag weg, neuer Vorschlag mit Ottos Wert, `gone == 0`, `new == 1`; dritter Lauf ohne beide → `gone == 1`,
    kein Vorschlag, kein Aufruf.
  - `test_reconcile_retag_reopens` (Review Focus): Lauf 1 → `unrouted` ohne Aufruf; Seite bekommt `tags: [homelab]`;
    Lauf 2 → `reopened == 1`, ein Zuordnungsaufruf, Vorschlag.
  - Übernommen und auf `reconcile` umgestellt: `same` erledigt, ungültige Antwort → `failed`, gescheiterte Anfrage
    erledigt nichts, verworfene Edits, Altern.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren (`FactsSink.finish` bleibt bis Task 8 unberührt).
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(facts): the maintainer's run over the basket`.

### Task 5: Jede Instanz schreibt die Datei ihres Nutzers

**Files:**
- Modify: `spine/sink/wiki.py` (`__init__`, `use_gate`, `_finish`, `_commit_chats`, `delete`), `spine/wiring.py`
  (`_prepare_wiki`, `gate_for`, `prepared_sink_for`), `spine/sink/__init__.py` (`_build_wiki`), `spine/config.py`
  (`max_chat_age_days` am Wiki-Sink), `spine/wiki/remote.py` (`_GENERATED`)
- Test: `tests/test_sink_wiki_facts.py` (neu), `tests/test_config.py`, `tests/test_wiki_remote.py`

**Interfaces:**
- Consumes: `FactsSetup`, `own_facts`, `render_facts_file`, `parse_facts_file`, `facts_path` (Task 2), `candidates_of`,
  `scan_chats`, `Verdict`; die Pfadliste von `commit_all` (Scheibe 2 Task 8, Ruling P11).
- Produces:
  - `SINK_PROVIDER_KEYS["wiki"]` + `max_chat_age_days` (ganze Zahl ≥ 1; `load_config` füllt
    `DEFAULT_MAX_CHAT_AGE_DAYS` für jeden Wiki-Sink).
  - `WikiSink(..., facts: FactsSetup | None = None)`; `use_gate(verdict: Callable[[str], Verdict]) -> None`.
  - `_finish` (beide Wege, mit und ohne Seiten): mit `facts` und Gate zuerst die eigene Datei: `previous` =
    `parse_facts_file` der vorhandenen Datei (unlesbar → `[]`, Grund als `facts_files`-Problem); `facts_of(chat)` =
    `candidates_of` der gespeicherten Anreicherung mit `tags`, `title` und `chat_date` aus ihr, `user = facts.user`,
    `chat_path` aus `scan_chats(root)` (nur Spines Chat-Dateien); `own_facts(previous, facts.recent(oldest),
    lambda d: verdict(d).kind, facts_of, oldest)` mit `oldest = facts.oldest()`;
    `write_file` (nur bei Änderung). Die Datei geht über die Pfadliste in den Commit des Laufs. Detail
    `facts_shared` = Zahl der Einträge.
  - `delete(document_ids)`: Einträge mit `document_id` in `document_ids` aus der eigenen Datei (falls vorhanden) und
    derselbe Commit wie die Chat-Dateien; wird nur die Datei kleiner, committet `delete` trotzdem.
  - `wiring._prepare_wiki`: mit `facts` in `accepts` und `[enrich]` → `prepared["facts"] = FactsSetup(user=author,
    recent=enrich_store.recent, max_chat_age_days=c.max_chat_age_days)`; `facts_path(author)` scheitert →
    `SinkSetupError(f"sink {name!r}: …")`. `gate_for` ruft `built.use_gate(gate.verdict)`, wenn es die Methode gibt.
  - `_GENERATED` + `_facts/[^/]+\.json`.

- [ ] **Step 1: Failing tests** in `tests/test_sink_wiki_facts.py` (Hilfen aus `tests/wiki_helpers.py`, Anreicherungen
  mit `hard_facts`, ein Fake-Gate-Urteil je Chat):
  - `test_own_file_written_and_committed`: Wiki mit `accepts = ["chats", "facts"]`, Chat A mit Fakt `homelab/hindsight
    port = 8888`, Tags `("homelab",)` → `_facts/tcgoellnitz.json` enthält ihn mit `chat_id`, `title`, `tags`,
    `chat_path == "chats/2026/<datei von A>"`; `git show HEAD --stat` nennt die Datei.
  - `test_unchanged_file_not_written`: zweiter Lauf ohne Änderung → kein neuer Commit, Datei Byte für Byte gleich.
  - `test_deferred_chat_keeps_facts` (Review Focus): Lauf 1 mit A `deliver`; Lauf 2 mit A `deferred` → Datei unverändert.
  - `test_unshared_or_old_chat_leaves_file`: A `excluded` → Datei ohne A; B `deliver` mit `chat_date` älter als
    `max_chat_age_days` → nicht drin.
  - `test_newer_chat_overwrites`: A (11-10) und B (11-20) mit demselben Schlüssel → Wert von B.
  - `test_facts_only_wiki`: `accepts = ["facts"]` → keine Chat-Datei, Datei mit `chat_path: null`.
  - `test_no_facts_no_file`: `accepts = ["chats"]` → kein `_facts/`.
  - `test_without_gate_file_kept`: Sink ohne `use_gate` (wie von `sink_for`) → Datei unverändert.
  - `test_delete_removes_facts_in_same_commit`: `delete([A])` → Chat-Datei und Einträge von A weg, ein Commit.
  - `test_name_refused`: `author = "a/b"` mit `facts` in `accepts` → `SinkSetupError` mit `_facts`.
  - In `tests/test_config.py`: `max_chat_age_days = 0` am Wiki-Sink → `ConfigError`; ohne → 30. In
    `tests/test_wiki_remote.py`: Konflikt nur in `_facts/tcgoellnitz.json` → Merge löst sich mit eigener Fassung.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): every instance writes its user's shared facts to _facts/<name>.json`.

### Task 6: Der Maintainer gleicht im Wiki-Sink ab

**Files:**
- Modify: `spine/wiki/settings.py` (`decides_facts`, `decides_facts_in`), `spine/facts/shared.py` (`FactsSetup`),
  `spine/sink/wiki.py` (`_finish`), `spine/wiring.py` (`_prepare_wiki`, `prepared_sink_for`), `spine/cli.py`
  (`_print_finish`), `spine_app/queries/overview.py` (Fehler aus `facts_failed_pages`, `facts_files`)
- Test: `tests/test_sink_wiki_facts.py`, `tests/test_wiki_settings.py`, `tests/test_cli_facts.py` (dort wird
  `_print_finish` mit Facts-Zeilen geprüft), `tests/test_app_overview.py`

**Interfaces:**
- Consumes: `reconcile` (Task 4), `read_facts_files` (Task 2), Task 5.
- Produces:
  - `decides_facts(settings: WikiSettings | None, author: str | None) -> bool` (`facts` in `accepts` und
    `maintainer == author`); `decides_facts_in(repo: Path, author: str | None) -> bool` wie `builds_pages_in`.
  - `FactsSetup` + `client: object | None = None`, `db: Path | None = None`: beide gesetzt genau dann, wenn
    `decides_facts`; `_prepare_wiki` gibt `llm_client(enrich, "strict")` und die SSOT-Datei (`prepared_sink_for` reicht
    `cfg.db` bzw. `db` durch).
  - `_finish`: nach der eigenen Datei, mit `client` und `db`: `read_facts_files(root)`; Probleme → kein `reconcile`,
    Detail `facts_files = [[pfad, grund], …]`; sonst `with closing(FactStore(db)) as store: reconcile(root, self.name,
    facts, store=store, client=client, oldest=self.facts.oldest())`, jeder Wert als `facts_<schlüssel>` in den
    Details (`facts_failed_pages`, `facts_dropped_edits` als Listen). Ein
    `FactsLLMError` der Zuordnung → Detail `facts_error` (der Lauf des Wiki-Sinks geht weiter).
  - `_print_finish`: `FACTS FILE <pfad>: <grund>`, `FACTS FAILED`, `FACTS DROPPED`, `FACTS ERROR <grund>` aus den
    `facts_`-Listen; rc-relevant (True) bei `facts_files`, `facts_failed_pages` und `facts_error`.
  - Übersicht: ein Wiki-Sink mit `facts_failed_pages`, `facts_files` oder `facts_error` zeigt Fehler wie heute ein
    Facts-Sink.

- [ ] **Step 1: Failing tests:**
  - `test_maintainer_reads_all_files`: Maintainer-Instanz, `_facts/otto.json` im Repo (von Hand geschrieben mit
    `render_facts_file`) und eigene Datei → ein Lauf: Vorschlag aus Ottos Fakt in der SSOT mit `user == "otto"`,
    Details `facts_proposals == 1`.
  - `test_other_instance_no_basket`: `maintainer = "otto"` → eigene Datei geschrieben, kein LLM-Aufruf, keine Zeile in
    `fact_inbox`.
  - `test_broken_file_stops_basket` (Review Focus): Lauf 1 erzeugt einen offenen Vorschlag aus Ottos Datei; Ottos Datei
    wird kaputt; Lauf 2 → `facts_files == [["_facts/otto.json", …]]`, Vorschlag und Eintrag noch da, kein Aufruf;
    `_print_finish` gibt True und eine Zeile `FACTS FILE _facts/otto.json:`.
  - `test_facts_without_pages`: Maintainer mit `pages = false` → Abgleich läuft trotzdem.
  - `decides_facts`: Tabelle aus `accepts`/`maintainer`; `decides_facts_in` ohne Datei → False.
  - Übersicht: `finish` mit `facts_failed_pages` → Sink als fehlgeschlagen.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): the maintainer reconciles every user's facts in the wiki sink`.

### Task 7: Entscheiden am Wiki-Sink: CLI und App

**Files:**
- Modify: `spine/cli.py` (`_facts_sink`, `_cmd_facts_*`, Hilfetexte), `spine/facts/decide.py` (`confirm`, `_pull`,
  `fact_line`), `spine/wiring.py` (`wiki_publisher` ersetzt `facts_publisher`), `spine_app/queries/facts.py`,
  `spine_app/web/facts.py`, `spine_app/web/templates/facts.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_cli_facts.py`, `tests/test_facts_decide.py`, `tests/test_app_facts.py`

**Interfaces:**
- Consumes: `decides_facts_in` (Task 6), `Fact.user/title/chat_path` (Task 1), `Forge.view_url`.
- Produces:
  - `wiring.wiki_publisher(sink: SinkConfig, *, author: Author | None) -> Publisher | None`: der Publisher des
    Wiki-Sinks (wie `_build_wiki` ihn baut); `None` ohne Forge. `SinkSetupError` wie `facts_publisher` heute.
  - `spine facts … --sink NAME`: `NAME` ist ein Wiki-Sink, für den `decides_facts_in(repo, cfg.author)` gilt; sonst
    Fehler `facts: <name> is no wiki whose facts this instance decides (facts in accepts, maintainer = <author>)`.
  - `decide.confirm`: Publisher aus `wiki_publisher`; ohne Publisher kein Pull und kein Push (nur Commit,
    `done = "<seite>, committed"`). Verweigert der Vorspul-Pull (uncommittete Änderungen, Commits, die `origin` fehlen),
    hängt die `FactsError` an: `; run spine sync first (it publishes what a run left)` und setzt nichts zurück.
  - `fact_line(entry)`: `<schlüssel> = <wert>, chat <id> of <user> (<tag>)`; ohne `user` wie heute.
  - App: `read_facts` nimmt die Wiki-Sinks, für die `decides_facts_in` gilt (in `spine.toml`-Reihenfolge). Je Fakt
    `ChatLink`: `chat_path` mit Forge → `forge.view_url(branch, chat_path)`; ohne `chat_path` und `user == author` →
    `url_for('chats.chat', id=…)`; sonst nur Titel. Angezeigt: Titel des Chats, Datum, Nutzer. Herkunft für fremde
    Nutzer: de „gesagt von {user}“, en „said by {user}“; für den eigenen wie heute. Die Navigation zählt nur diese
    Wiki-Sinks.

- [ ] **Step 1: Failing tests:**
  - `test_cli_facts_on_wiki_sink`: Maintainer-Wiki mit Vorschlag → `spine facts list --sink w` zeigt ihn;
    `confirm` schreibt die Seite, Commit-Nachricht enthält `chat <id> of otto`, Push auf `origin`.
  - `test_cli_facts_refuses_other_wiki`: `maintainer = "otto"` → rc 2, Meldung wie oben.
  - `test_confirm_refuses_unpushed_commit` (Review Focus): Klon mit einem lokalen Spine-Commit, den `origin` nicht hat →
    `FactsError` mit `run spine sync first`; `git rev-parse HEAD` unverändert, Vorschlag offen.
  - `test_confirm_local_wiki`: Wiki ohne Forge → Seite geschrieben und committet, kein Push, Vorschlag erledigt.
  - App: Vorschlag mit Ottos Fakt und `chat_path` → Link auf `…/src/branch/main/chats/2026/…` (Forgejo), Text
    „gesagt von otto“; eigener Fakt ohne `chat_path` → Link auf `/chats/<id>`; fremder ohne Pfad → kein `<a>`; ein
    Wiki-Sink, dessen Maintainer ein anderer ist, erscheint nicht.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren, Texte de/en.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `feat(facts): decide the facts of a wiki sink in the CLI and the app`.

### Task 8: Der Facts-Sink entfällt

**Files:**
- Delete: `spine/sink/facts.py`, `tests/test_sink_facts.py` (was noch fehlt, ist in Task 4–6 abgedeckt)
- Modify: `spine/config.py` (`provider = "facts"`, `CONNECTION_KEY`, `SINK_PROVIDER_KEYS`, `_parse_facts`,
  `facts_needs_*`, `facts_manual`, Kommentare), `spine/messages.py`, `spine/sink/__init__.py` (`_build_facts`,
  `SINK_BUILDERS`), `spine/wiring.py` (`init_sink`, `_prepare_facts`, `facts_publisher`, `close_sink`, Facts-Zweige),
  `spine/cli.py` (Facts-Zweige in `wiki init`/`wiki settings` aus Scheibe 2 Task 10, `close_sink`-Aufrufe,
  `_print_finish`: unpräfixierte `failed_pages`/`dropped_edits`), `spine/check.py` (`_check_facts`), `spine/delete.py`
  (Docstring), `spine/facts/store.py` (`put` entfällt), `spine_app/queries/facts.py`, `spine_app/queries/overview.py`,
  `spine_app/web/filters.py` (`PROVIDER_NAMES`), `spine_app/i18n/{de,en}.toml`, `spine.toml.example`
- Test: `tests/test_config.py`, `tests/test_config_messages.py`, `tests/test_check.py`, `tests/test_facts_store.py`,
  `tests/test_cli_wiki.py`

**Interfaces:**
- Produces: `provider = "facts"` ist ein unbekannter Provider (die vorhandene Meldung für unbekannte Provider). Keine
  Erwähnung von `FactsSink`, `facts_publisher`, `_prepare_facts`, `close_sink`, `config.facts_*` mehr im Paket
  (`grep -rn` in `spine spine_app`).

- [ ] **Step 1: Failing tests:** `[sinks.f] provider = "facts"` → `ConfigError` „unknown provider“; `spine check` mit
  einem Wiki-Sink mit `facts` in `accepts` meldet nichts Facts-Eigenes; `put` gibt es nicht mehr (Tests auf `take`).
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Entfernen; danach liefert
  `grep -rnE 'FactsSink|_prepare_facts|facts_publisher|close_sink|provider == "facts"|facts_needs|facts_manual' spine spine_app tests`
  nichts.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `refactor(facts): the facts sink goes; facts run in the wiki sink`.

### Task 9: Der Pull-Request-Weg entfällt

**Files:**
- Modify: `spine/wiki/forge.py` (`MODES`, `DEFAULT_MODE`, `find_pull`, `open_pull`, `PULL_TERM`), `spine/wiki/forges/
  {forgejo,gitlab,github}.py`, `spine/wiki/publish.py` (`mode`, `_pull_request`, Fallback; `publish()` ohne
  `title`/`body`), `spine/sink/wiki.py` (`publish`, `_UPDATE_TITLE`, `_DELETE_TITLE`, `last_publish`), `spine/sink/__init__.py`,
  `spine/config.py` (`mode`, `config.pr_only`, `WIKI_FORGE_KEYS`), `spine/messages.py`, `spine/check.py` (pr_only-Zweige),
  `spine/cli.py` (Fallback-NOTE, `pull request` in Lauf und `delete`), `spine_app/web/settings/sinks.py` (Feld `mode`),
  `spine_app/queries/settings.py`, `spine_app/queries/overview.py` (`pull_request`, `fallback`, `pull_request_link`),
  `spine_app/web/filters.py` (`pr_term`), `spine_app/web/templates/{_sink_chips,overview,_settings_sinks}.html`,
  `spine_app/i18n/{de,en}.toml`, `spine.toml.example`
- Test: `tests/test_sink_wiki_remote.py`, `tests/test_wiki_remote.py`, `tests/test_wiki_forge*.py`,
  `tests/test_cli_wiki.py`,
  `tests/test_config.py`, `tests/test_check.py`, `tests/test_app_settings_sinks.py`, `tests/test_app_overview.py`

**Interfaces:**
- Produces:
  - `Publisher(repo, forge, *, name, clone_url, token=None, token_source="", branch=DEFAULT_BRANCH,
    push_attempts=DEFAULT_PUSH_ATTEMPTS, author=None)`; `publish() -> dict`: `{"pushed": branch}` (mit `push_retries`
    nach Wiederholung), `{}` ohne etwas zu veröffentlichen. Ein abgelehnter Push (nicht „behind“) ist `WikiRepoError`
    mit Gits Bericht; bei einer Token-Ablehnung wie heute mit `token_hint`; sonst mit dem Zusatz `(spine pushes straight
    to <branch>: give the token push rights there)`. Kein Aufruf von `branch_rights` beim Veröffentlichen.
  - `Forge`: ohne `find_pull`, `open_pull`, `PULL_TERM`; `branch_rights` bleibt (`spine check`).
  - `SinkConfig.mode` entfällt; `mode` in `[sinks.*]` ist ein unbekannter Schlüssel. App-Formular ohne Auswahl
    „Pull-Request“, Chip immer „direkt auf <branch>“, Übersicht ohne Pull-Request-Zeile.

- [ ] **Step 1: Failing tests:** geschützter Zweig ohne Push-Recht (Fake-Forge wie heute) → `WikiRepoError` mit
  `give the token push rights`, kein Branch `spine/<name>` auf `origin`, keine API-Anfrage; `mode = "pr_only"` in
  `spine.toml` → `ConfigError` unbekannter Schlüssel; `spine check` sagt bei fehlendem Push-Recht `fail` (nicht „changes
  go as pull requests“); App-Formular rendert kein `name="mode"`.
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Entfernen; danach liefert
  `grep -rnE 'pr_only|pull_request|open_pull|find_pull|PULL_TERM|pr_term|"fallback"|DEFAULT_MODE|\bMODES\b' spine spine_app`
  nichts.
- [ ] **Step 4:** Ganze Suite → PASS.
- [ ] **Step 5:** Commit `refactor(wiki): no pull request path; the maintainer's proposals are the review`.

### Task 10: Doku

**Files:**
- Modify: `docs/facts.md`, `docs/sinks.md`, `docs/wiki.md`, `docs/wiki-files.md`, `docs/wiki-forges.md`,
  `docs/wiki-sharing.md`, `docs/app-settings.md`, `docs/app-daily-work.md`, `docs/deleting.md`, `docs/enrichment.md`,
  `docs/extending.md`, `docs/architecture.md`, `README.md`, `spine/wiki/templates/SCHEMA.md`

- [ ] **Step 1:** Die Treffer von
  `grep -rnE 'provider = "facts"|facts sink|Facts-Sink|pr_only|pull request|Pull-Request|mode =|max_chat_age_days|spine facts' docs README.md spine/wiki/templates | grep -v docs/superpowers`
  abarbeiten: Fakten über
  den Wiki-Sink (`accepts`), `_facts/<name>.json` (Format, wann geschrieben, was rausfällt), Maintainer gleicht ab,
  Zuordnung über Tags, Beleg und Forge-Links, `spine facts --sink <wiki>`, kein Pull-Request-Weg (Push-Rechte nötig),
  `max_chat_age_days` am Wiki-Sink. `SCHEMA.md` nennt `_facts/` als Interna.
- [ ] **Step 2:** Grep erneut → nur bewusst historische Treffer; Suite → PASS.
- [ ] **Step 3:** Commit `docs: page model, slice 3`.

### Task 11: Umstellen (mit OK des Users)

Kein Code. Jede Stufe mit Sichtprüfung durch den User; die echte Facts-Wiki erst am Prüfpunkt vor dem Merge nach
`develop`.

- [ ] **Step 1:** Instanz stoppen, `spine.db` sichern (`spine.db.vor-scheibe-3`), dann
  `sqlite3 spine.db "DROP TABLE fact_inbox; DROP TABLE fact_proposals; DROP TABLE fact_pages; DELETE FROM sink_cursors
  WHERE provider = 'facts'; DELETE FROM sink_failures WHERE provider = 'facts';"`.
- [ ] **Step 2:** `spine.toml`: `[sinks.<facts>]` (`provider = "facts"`) und den zweiten Klon aus Scheibe 2
  (Entscheidung 21) zu **einem** Wiki-Sink auf `facts_test` zusammenlegen; `mode` überall entfernen; `spine check` grün.
- [ ] **Step 3:** `spine sync` → `_facts/tcgoellnitz.json` in `facts_test`, Vorschläge in „Unbestätigte Fakten“ mit
  Forge-/Chat-Links; ein Ja und ein Nein ausprobieren; `facts_test_check` ohne neue Fehler.
- [ ] **Step 4:** Dr.Thimble-Build aus `feature/fakten-abgleich` installieren, wie beim Fakten-Abgleich.

---

## Selbstprüfung (Planer)

- Spec §6: Ziel Mensch-Seiten (Task 3), Wiki-Sink statt Facts-Sink (Task 5, 6, 8), Fakten folgen Chat und Tags (Task 2,
  5), Datei je Nutzer mit neuem Wert / raus / Chat gelöscht (Task 2, 5), Tags je Fakt und kein Aufruf ohne Seite
  (Task 3), `unrouted` bleibt (Task 4), Maintainer mit neuestem Wert, verschwundenem Wert, älterem Wert als neuem,
  Grabsteinen (Task 1, 4, 6), Beleg und Forge-Link (Task 1, 2, 7). §9 SSOT (Task 1, 11). §10 (Task 8, 9). Anti-Ziele
  (Task 8, 9). Thalamus: nichts (Entscheidung 24).
- Bewusst nicht gebaut: Filter A (Nicht-Ziel der Spec); „übrige Regeln des Korbs“ wirken beim Maintainer, nicht in der
  Datei (Entscheidung 22).
