# Fakten aus Chats in die Facts-Wiki (erste Scheibe) – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein neuer Sink `facts` gleicht die harten Fakten neuer Chats mit einer Facts-Wiki ab, legt Änderungsvorschläge
als Arbeitsliste in die SSOT, und Ja/Nein in der App (bzw. `spine facts confirm|reject`) schreibt die Änderung in die
Facts-Wiki und markiert den Fakt in der Chat-Datei des Home-Wikis mit `[x]` oder `[-]`.

**Architecture:** Neues Paket `spine/facts/` (Markierungen, Kandidaten, Seitenindex und Änderungen, LLM-Aufrufe,
Arbeitsliste, Entscheiden) plus `spine/sink/facts.py` als Sink nach dem Muster von `WikiSink`: `render_chat` sammelt
die offenen Fakten eines Chats, `finish` ordnet sie Seiten zu, fragt das LLM einmal pro Seite und schreibt die
Arbeitsliste. Entscheiden läuft nur über die CLI; die App liest die SSOT und startet Jobs wie die Freigabe-Seite.
Thalamus bleibt unverändert.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (wie bisher), Flask/Jinja der App, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-fakten-abgleich-design.md` (gleiches Dokument in thalamus).

**Arbeitszweig:** `claude/llm-wiki-projects-overview-e0b52f` (dieser Worktree), abgezweigt von `develop`. Er ist der
getrennte Branch des Designs; `develop` bekommt bis zum Prüfpunkt nur Notfall-Fixes, die sofort hierher gemergt werden.
Gemergt und gepusht wird nur mit OK des Nutzers. Tests: `uv run --extra app --with pytest pytest -q`.

## Festlegungen (von Claude; beim Lesen prüfen)

- **Paket statt Einzeldateien:** `spine/facts/` mit `marks.py`, `candidates.py`, `edits.py`, `llm.py`, `store.py`,
  `decide.py`, Prompts in `spine/facts/prompts/{route.md,page.md}`; der Sink in `spine/sink/facts.py`.
- **Alter statt `--since`:** Das Design nennt `backfill_days` und einen Lauf mit `--since`. Einfacher und gleichwertig:
  Schlüssel `max_chat_age_days` (Standard 30). Ein Chat, dessen `Enrichment.chat_date` älter ist, liefert keine
  Kandidaten – beim ersten Lauf wie nach einer neuen Anreicherung aller Chats. Ältere Chats holt man mit größerem Wert und
  `spine sync --replay --sink facts`. Kein neuer Schalter.
- **Fehlgeschlagene Seiten:** Ihre Chats gehen über `CursorStore.pending_add("facts", namespace, document_id)` zurück in
  die Warteliste des Runners (der Cursor ist dann schon weiter); der nächste `sync` verarbeitet sie erneut.
- **Home-Wiki-Commits pushen nicht** (wie `spine wiki edit`): Hat das Home-Wiki eine Forge, nimmt sein nächster Lauf die
  Commits mit.
- **`--sink` ist Pflicht** bei `spine facts …` (wie bei `approvals`); die App gibt ihn immer mit.
- **Kein Pull Request:** `mode` und `push_attempts` sind für `facts` ein Konfigurationsfehler; `spine check` verlangt
  direktes Push-Recht.

## Global Constraints

- Entscheidungen stehen nur in der Chat-Datei des Home-Wikis: `- [ ] ` offen, `- [x] ` steht in der Facts-Wiki,
  `- [-] ` Nein. Die SSOT-Tabelle hält nur offene Vorschläge, ohne Zustandsfeld.
- Kandidat ist ein harter Fakt mit `status == "confirmed"`, nicht leerem `scope`, `origin in ("observed", "user")`,
  dessen Zeile in der Chat-Datei des Home-Wikis mit `- [ ] ` beginnt.
- Die Facts-Wiki wird nie im Format geändert: kein `verified`, kein `log.md`, `updated` und das ganze Frontmatter
  bleiben unberührt; nur `old` wird durch `new` ersetzt.
- Spine schreibt in die Facts-Wiki nur nach `spine facts confirm`, per direktem Push, nie per Pull Request.
- Seitenindex ohne `README.md`, `INDEX.md` und Pfade mit einem Segment, das mit `_` beginnt.
- Keine Datei wird ganz durchsucht: Chat-Dateien liest der Sink nur für die Chats seines Laufs, `decide` nur die des
  einen Vorschlags.
- Vorher/Nachher zeigt die Stelle mit 5 Zeilen Kontext.
- Jede Meldung an den Nutzer endet bei einem Fehler mit rc 2 und ohne Traceback.
- App-Texte in `en.toml` und `de.toml` mit gleichen Schlüsseln.

## Review Focus

1. **Zusammenfassung inzwischen korrigiert:** Die Faktzeile steht nicht mehr (Wert von Hand geändert, Zeile gelöscht)
   → `confirm`/`reject` schreiben nichts in die Facts-Wiki, löschen den Vorschlag und sagen es. (Test in Task 6.)
2. **Schlüssel mit `*` oder Wert mit Leerzeichen/Backticks:** `_hard_fact` schreibt `*` als `&#42;`; das Markieren
   muss genau diese Zeile treffen. (Test in Task 1.)
3. **Ein beteiligter Chat wurde gelöscht** (`spine delete`): Seine Chat-Datei fehlt → die übrigen werden markiert,
   die fehlende übersprungen, kein Fehler. (Test in Task 6.)
4. **Push abgelehnt** (geschützter Branch, fehlende Rechte): lokaler Commit wird verworfen, Vorschlag bleibt, rc 2 mit
   Grund; die Facts-Wiki im Klon ist danach wieder auf `origin/<branch>`. (Test in Task 6.)
5. **`old` vom LLM leicht anders als im Text** (Leerzeichen in Tabellen, CRLF): kein unscharfes Suchen; die Antwort
   ist ungültig, bekommt die Reparaturrunde, sonst scheitert die Seite und ihre Chats warten. (Tests in Task 3 und 4.)

---

### Task 1: Markierungen in Chat-Dateien

**Files:**
- Create: `spine/facts/__init__.py`, `spine/facts/marks.py`
- Modify: `spine/wiki/chatfile.py:264-330` (`keep_ticks` trägt auch `[-]`)
- Test: `tests/test_facts_marks.py`, `tests/test_wiki_chatfile.py` (bestehende Datei für `keep_ticks`, sonst neu)

**Interfaces:**
- Produces:
  - `Mark = Literal[" ", "x", "-"]`
  - `fact_line(fact: dict) -> str` – genau die Zeile, die `chatfile._hard_fact` schreibt (dieselbe Funktion
    wiederverwenden, nicht nachbauen).
  - `mark_of(text: str, fact: dict) -> Mark | None` – Markierung der Zeile mit dem Kopf des Fakts (``**topic key**:
    `value` ``, über `chatfile._fact_head`), `"x"` auch für `[X]`; `None`, wenn keine Zeile passt.
  - `set_marks(text: str, facts: Iterable[dict], mark: Mark) -> tuple[str, int]` – setzt die Markierung jeder
    passenden offenen Zeile (`- [ ] `), lässt schon markierte und den Rest unverändert; zählt geänderte Zeilen.

- [ ] **Step 1: Tests schreiben**

```python
FACT = {"topic": "grafana", "kind": "port", "key": "port", "value": "3001",
        "scope": "myhost", "status": "confirmed", "origin": "observed"}

def test_mark_of_open_ticked_rejected_missing():
    line = fact_line(FACT)
    assert mark_of(line, FACT) == " "
    assert mark_of(line.replace("- [ ] ", "- [X] ", 1), FACT) == "x"
    assert mark_of(line.replace("- [ ] ", "- [-] ", 1), FACT) == "-"
    assert mark_of(line, {**FACT, "value": "3000"}) is None

def test_set_marks_only_open_lines():
    text = fact_line(FACT) + " my note\n" + fact_line({**FACT, "key": "host"}) + "\n"
    new, n = set_marks(text, [FACT], "-")
    assert n == 1 and new.startswith("- [-] ") and new.endswith(" my note\n" + fact_line({**FACT, "key": "host"}) + "\n")
    assert set_marks(new, [FACT], "x") == (new, 0)

def test_star_in_key_and_backtick_value():
    f = {**FACT, "key": "a*b", "value": "x `y` z"}
    assert set_marks(fact_line(f), [f], "x")[1] == 1

def test_keep_ticks_carries_rejected():   # in tests/test_wiki_chatfile.py
    old = fact_line(FACT).replace("- [ ] ", "- [-] ", 1) + " weil\n"
    assert keep_ticks(fact_line(FACT) + "\n", old) == old
```

- [ ] **Step 2: Laufen lassen, Fehlschlag sehen**

Run: `uv run --extra app --with pytest pytest -q tests/test_facts_marks.py tests/test_wiki_chatfile.py`
Expected: FAIL (`ModuleNotFoundError: spine.facts`, `keep_ticks` verliert `[-]`)

- [ ] **Step 3: `spine/facts/marks.py` schreiben, `keep_ticks` erweitern**

`keep_ticks` nimmt aus der alten Fassung Zeilen mit `- [x] `, `- [X] ` **und** `- [-] ` und überträgt die Markierung
samt Notiz unverändert; Docstring nennt `[-]`.

- [ ] **Step 4: Tests grün, ganze Suite grün**

Run: `uv run --extra app --with pytest pytest -q`
Expected: PASS

- [ ] **Step 5: Doku und Commit**

`docs/wiki-files.md`, Abschnitt Chat-Dateien: ein Satz, dass `[-]` (Nein beim Fakten-Abgleich) wie ein Haken erhalten
bleibt, mit Link auf `facts.md` (entsteht in Task 5).

```bash
git add spine/facts spine/wiki/chatfile.py tests/test_facts_marks.py tests/test_wiki_chatfile.py docs/wiki-files.md
git commit -m "feat(facts): marks [x]/[-] on hard facts in chat files"
```

### Task 2: Arbeitsliste in der SSOT

**Files:**
- Create: `spine/facts/store.py`
- Modify: `spine/tables.py` (`DDL`)
- Test: `tests/test_facts_store.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Fact`: `document_id, chat_file, chat_date, topic, kind, key, value, scope, status,
    origin` (alle `str`; `chat_file` relativ zum Home-Wiki) und `as_dict() -> dict` mit den Schlüsseln eines
    harten Fakts (für `marks`).
  - `@dataclass(frozen=True) class Proposal`: `id: int | None, sink, page, kind ("change"|"add"), old, new, reason,
    facts: tuple[Fact, ...], earlier: tuple[Fact, ...], created_at: str`.
  - `class ProposalStore(db: Path, *, readonly: bool = False)` mit `open(sink) -> list[Proposal]` (nach Seite, dann
    neuestem `chat_date` der Fakten absteigend), `get(sink, id) -> Proposal | None`,
    `replace_page(sink, page, proposals: list[Proposal]) -> None` (löscht alle offenen der Seite, legt die neuen an,
    eine Transaktion), `delete(sink, id) -> None`, `count(sink) -> int`, `close()`.
- DDL: `fact_proposals(id INTEGER PRIMARY KEY AUTOINCREMENT, sink TEXT NOT NULL, page TEXT NOT NULL, kind TEXT NOT NULL
  CHECK (kind IN ('change','add')), old TEXT NOT NULL, new TEXT NOT NULL, reason TEXT NOT NULL, facts TEXT NOT NULL,
  earlier TEXT NOT NULL, created_at TEXT NOT NULL)`; `facts`/`earlier` als JSON-Listen. Mit `\n);` am Ende, damit
  `TABLES` sie findet.

- [ ] **Step 1: Tests schreiben** – `test_replace_page_replaces_only_that_page`, `test_open_sorted_by_page_then_newest`,
  `test_roundtrip_facts_and_earlier`, `test_readonly_store_on_db_without_table_is_empty` (Lesezugriff legt die Tabelle
  als TEMP an, wie `spine.log`), `test_delete_and_count`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_store.py`
- [ ] **Step 3: DDL und `ProposalStore` schreiben** – Verbindung wie `ApprovalStore` (`spine/approvals.py`).
- [ ] **Step 4: Tests grün** (die Datei und `tests/test_log_init.py`, das die Tabellenliste prüft)
- [ ] **Step 5: Commit** – `feat(facts): open proposals table in the SSOT`

### Task 3: Kandidaten, Gruppen, Seitenindex, Änderungen

**Files:**
- Create: `spine/facts/candidates.py`, `spine/facts/edits.py`
- Test: `tests/test_facts_candidates.py`, `tests/test_facts_edits.py`

**Interfaces:**
- Consumes: `marks.mark_of`, `store.Fact`.
- Produces (`candidates.py`):
  - `candidates_of(result: dict, chat_text: str, *, document_id: str, chat_file: str, chat_date: str) -> list[Fact]` –
    aus `result["hard_facts"]` die Fakten nach den Global Constraints, deren `mark_of(...) == " "`.
  - `@dataclass(frozen=True) class FactGroup`: `facts: tuple[Fact, ...]`; Properties `newest -> Fact` (größtes
    `chat_date`, bei Gleichstand die zuletzt übergebene) und `earlier -> tuple[Fact, ...]` (Fakten mit anderem Wert als
    `newest`, je Wert der neueste, neueste zuerst).
  - `group(facts: Iterable[Fact]) -> list[FactGroup]` – Schlüssel `(norm(topic + " " + key), norm(scope))`, `norm`:
    `casefold`, Leerraum zu einem Leerzeichen, außen getrimmt.
- Produces (`edits.py`):
  - `@dataclass(frozen=True) class PageInfo`: `path, title, type, description, headings: tuple[str, ...]`.
  - `page_index(repo: Path) -> list[PageInfo]` – alle `*.md` ohne `README.md`, `INDEX.md`, `_`-Segmente; `title` = erste
    H1, sonst Dateiname; `type`/`description` aus dem Frontmatter (`chatfile.read_front_matter`), fehlend `""`.
  - `@dataclass(frozen=True) class Edit`: `kind ("change"|"add"|"same"), groups: tuple[int, ...], old, new, reason`.
  - `check_edits(text: str, edits: list[Edit], n_groups: int) -> None` – wirft `ValueError` mit Grund, wenn ein `old`
    (bei `change`/`add`) nicht genau einmal vorkommt, zwei Stellen sich überschneiden, eine Gruppe mehrfach vorkommt oder
    ein Index außerhalb `range(n_groups)` liegt. `same` braucht kein `old`.
  - `apply(text: str, kind: str, old: str, new: str) -> str | None` – `change`: ersetzt `old`; `add`: fügt `new` als
    eigene Zeile(n) hinter der Zeile ein, die `old` enthält; `None`, wenn `old` nicht genau einmal vorkommt.
  - `context(text: str, kind: str, old: str, new: str, lines: int = 5) -> list[tuple[str, str]] | None` – Diff der Stelle
    mit `lines` Zeilen Kontext als `(" "|"-"|"+", zeile)`, `None` wenn `apply` `None` gäbe.

- [ ] **Step 1: Tests schreiben** – mindestens:

```python
def test_only_confirmed_scoped_observed_or_user_and_open(): ...      # discussed, scope "", origin assistant, [x], [-] fallen raus
def test_group_newest_and_earlier():
    g = group([fact("3000", "2026-11-01"), fact("3001", "2026-11-20"), fact("3001", "2026-11-10"), fact("3002", "2026-11-28")])[0]
    assert g.newest.value == "3002" and [f.value for f in g.earlier] == ["3001", "3000"] and len(g.facts) == 4
def test_group_key_ignores_case_and_spaces(): ...                    # "Grafana  Port" == "grafana port", Scope ebenso
def test_page_index_skips_readme_index_and_underscore(tmp_path): ...
def test_apply_change_add_and_not_unique():
    assert apply("a\nb\n", "change", "b", "c") == "a\nc\n"
    assert apply("a\nb\n", "add", "a", "x") == "a\nx\nb\n"
    assert apply("b\nb\n", "change", "b", "c") is None
def test_apply_is_exact_no_fuzzy_whitespace():
    assert apply("| 3000 |  Grafana |\n", "change", "| 3000 | Grafana |", "x") is None
def test_check_edits_rejects_overlap_duplicate_group_and_bad_index(): ...
def test_context_five_lines_each_side(): ...                         # 20 Zeilen, Änderung in Zeile 10 → Zeilen 5..15
```

- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_candidates.py tests/test_facts_edits.py`
- [ ] **Step 3: Beide Module schreiben** – `context` über `difflib.unified_diff(..., n=lines)` ohne Kopfzeilen.
- [ ] **Step 4: Tests grün**
- [ ] **Step 5: Commit** – `feat(facts): candidates, groups, page index and exact edits`

### Task 4: LLM – Zuordnung und Seitenaufruf

**Files:**
- Create: `spine/facts/llm.py`, `spine/facts/prompts/route.md`, `spine/facts/prompts/page.md`
- Test: `tests/test_facts_llm.py`

**Interfaces:**
- Consumes: `spine.enrich.llm.ask_json`, `LLMTally`, `strict_object`, `LLMCallError`, `AnswerCutOff`; `FactGroup`,
  `PageInfo`, `Edit`, `check_edits`.
- Produces:
  - `ROUTE_BATCH = 60` (Gruppen je Zuordnungsaufruf).
  - `route(client, index: list[PageInfo], groups: list[FactGroup], tally: LLMTally) -> list[str | None]` – je Gruppe
    ein Pfad aus `index` oder `None`; eine Antwort mit unbekanntem Pfad ist ungültig (Reparaturrunde von `ask_json`).
    Mehr als `ROUTE_BATCH` Gruppen → mehrere Aufrufe.
  - `page_edits(client, path: str, text: str, groups: list[FactGroup], tally: LLMTally) -> list[Edit]` – Antwort
    `{"edits": [{"kind", "groups", "old", "new", "reason"}]}`, geprüft mit `check_edits`; jede Gruppe kommt genau einmal
    vor (fehlende Gruppe = ungültig).
  - `class FactsLLMError(Exception)` – aus `LLMCallError`/`AnswerCutOff`, mit lesbarem Grund.
- Prompts (Englisch wie die übrigen; Wortlaut dem Bauer überlassen) sagen: Form der Seite nie ändern (Tabellen bleiben
  Tabellen), nur die Stelle des Fakts; `old` exakt aus dem Seitentext kopieren; `same`, wenn der Wert schon so dasteht;
  bei `newest`/`earlier` nur `newest` schreiben. Der Seitenaufruf bekommt je Gruppe `newest` (Schlüssel, Wert, Scope,
  Datum) und die älteren Werte als Info.

- [ ] **Step 1: Tests schreiben** – mit `tests/fakes.FakeChatClient`: `test_route_maps_and_none`,
  `test_route_unknown_path_gets_repair_then_ok` (zwei Antworten, `client.calls` hat 2, `tally.repairs == 1`),
  `test_route_batches_over_60_groups`, `test_page_edits_valid`, `test_page_edits_not_unique_old_repaired`,
  `test_page_edits_missing_group_is_invalid`, `test_page_edits_twice_invalid_raises_FactsLLMError`,
  `test_cut_off_raises_FactsLLMError`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_llm.py`
- [ ] **Step 3: `llm.py` und die zwei Prompts schreiben** – Antwortformat `{"type": "json_schema", "json_schema":
  {"name": ..., "strict": True, "schema": strict_object(...)}}` wie `synth.page_format`; Prompts laden wie
  `synth.load_wiki_prompt` (nur Paketdateien, kein Konfigurationsschlüssel).
- [ ] **Step 4: Tests grün**
- [ ] **Step 5: Commit** – `feat(facts): route facts to pages and ask for exact edits per page`

### Task 5: Sink `facts`, Konfiguration, `sync`, `check`, `wiki init`

**Files:**
- Create: `spine/sink/facts.py`, `docs/facts.md`
- Modify: `spine/config.py` (`SINK_PROVIDER_KEYS`, `_parse_sink`, `cursor_namespace`), `spine/sink/__init__.py`
  (`_build_facts`, `SINK_BUILDERS`), `spine/wiring.py` (`_resolve`: `home` und `commit_author` auch für `facts`;
  `_prepare_facts` neben `_prepare_wiki`; `pull`/`ready` auch für `facts`, damit `sync` die Facts-Wiki vor dem Lauf
  holt), `spine/cli.py`
  (`_print_finish`: `FACTS FAILED`, rc 2 wie `PAGE FAILED`; `wiki init` nimmt auch einen `facts`-Sink),
  `spine/check.py` (Facts-Sink: Klon, `origin`, Token, direktes Push-Recht), `spine.toml.example`,
  `docs/sinks.md`, `docs/architecture.md` (Registry-Tabelle), `README.md` (Link auf `docs/facts.md`)
- Test: `tests/test_sink_facts.py`, `tests/test_config.py`, `tests/test_check.py`, `tests/test_cli_facts.py`

**Interfaces:**
- Consumes: Tasks 1–4; `Publisher` (`spine/wiki/publish.py`) für `pull()`; `home_chat_file`, `commit_paths`,
  `author_of`; `CursorStore.pending_add`.
- Produces:
  - Konfiguration: `provider = "facts"` nimmt `wiki` (Pflicht, Verbindung mit `forge` und Token), `repo` (Pflicht),
    `max_chat_age_days` (int ≥ 1, Standard 30) und die gemeinsamen Schlüssel außer `approval = "manual"`. Fehler (rc 2
    beim Laden): kein `wiki`, Verbindung ohne Token, `mode`/`push_attempts` gesetzt, kein `[enrich]`, kein Home-Wiki.
    `SinkConfig` bekommt `max_chat_age_days: int = 30`.
  - `class FactsSink` mit `namespace` (= `cursor_namespace`, Pfad des Klons), `enrichment = "required"`, `home: Path`,
    `render_chat(document_id, events, tags) -> list[FactsItem]`, `upsert(item, *, async_=False)`, `pull() -> str`,
    `finish() -> dict`.
  - `@dataclass(frozen=True) class FactsItem`: `document_id: str, facts: tuple[Fact, ...]`.
  - `wiring.facts_publisher(sink: SinkConfig) -> Publisher` – `Publisher` mit `mode="direct_write"`, Forge und Token
    der Verbindung; genutzt vom Sink (`pull`) und von `decide` (Task 6).
  - `_prepare_facts(resolved, enrich, enrich_store, db) -> dict` mit den Schlüsseln `publisher`, `client`
    (`wiring.llm_client(enrich)`), `enrichment_of` (`enrich_store.get`), `proposals` (`ProposalStore(db)`) und
    `requeue: Callable[[str], None]` (= `CursorStore.pending_add("facts", namespace, document_id)`).
  - `finish()` liefert `candidates, routed, unrouted, pages, proposals_new, same, calls, repairs, input_tokens,
    output_tokens` und `failed_pages: list[[page, reason]]`.

Ablauf von `finish()` (Pull ist beim `sync` schon gelaufen):
1. Gruppen aus den Kandidaten des Laufs plus den Fakten der offenen Vorschläge (`ProposalStore.open`) bilden; offene
   Vorschläge zählen für ihre Seite als schon zugeordnet, nur neue Gruppen gehen in `route`.
2. Je Seite mit Gruppen `page_edits`; `same` → Fakten der Gruppe in ihren Chat-Dateien des Home-Wikis `[x]` setzen;
   `change`/`add` → `Proposal` (Fakten = alle der Gruppe, `earlier` = `group.earlier`); `replace_page`.
3. Scheitert eine Seite (`FactsLLMError`): ihre Chats per `requeue` zurück, offene Vorschläge der Seite bleiben,
   `failed_pages` bekommt sie.
4. Alle `[x]` aus Schritt 2 in **einem** Commit im Home-Wiki: `spine: facts: already in <wiki>: <n> facts`.

- [ ] **Step 1: Tests schreiben** – Aufbau: Home-Wiki und Facts-Wiki mit `tests/wiki_helpers.init_repo`, Chat-Datei mit
  `chatfile.render_chat_file`, Anreicherung mit `tests/enrich_helpers.put_enrichment`, LLM mit `FakeChatClient`. Tests:
  - `test_run_creates_proposal_for_changed_value` (Seite `homelab/ports.md` mit Tabellenzeile `| 3000 | Grafana |`,
    Fakt 3001 → ein offener Vorschlag, Facts-Wiki unverändert, keine Datei geschrieben außer der SSOT)
  - `test_same_sets_x_in_home_and_commits_once`
  - `test_unrouted_counted_no_proposal`
  - `test_old_chat_beyond_max_age_yields_nothing` (`chat_date` 31 Tage alt, Standard 30)
  - `test_already_marked_fact_is_not_candidate`
  - `test_new_fact_for_page_with_open_proposal_replaces_it` (zweiter Lauf, neuer Wert → ein Vorschlag mit neuem Wert,
    alter Wert in `earlier`)
  - `test_failed_page_requeues_chats_and_reports` (`FACTS FAILED homelab/ports.md: …`, rc 2, nächster `sync` versucht es)
  - Konfiguration: `test_facts_sink_keys_and_errors` (jeder Fehlerfall oben), `test_provider_keys_match_builders`
    bleibt grün.
  - `spine check`: `test_check_facts_requires_direct_push` (FakeForge mit `branch_rights == (True, False)` → Fehler
    mit „Spine writes confirmed facts directly“).
  - `spine wiki init --sink facts` klont (`clone_from`).
  - `test_sync_pulls_facts_wiki_before_run` (Commit auf `origin` der Facts-Wiki ist nach `spine sync --sink facts`
    im Klon).
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_sink_facts.py tests/test_config.py tests/test_check.py tests/test_cli_facts.py`
- [ ] **Step 3: Konfiguration, Builder, Wiring, Sink, CLI-Ausgabe, Check umsetzen** – der Home-Wiki-Sink läuft schon
  zuerst (`_cmd_sync`); `home` am Sink sorgt über `HomeWikiCurrent` dafür, dass die Chat-Datei aktuell ist.
- [ ] **Step 4: Ganze Suite grün** – `uv run --extra app --with pytest pytest -q`
- [ ] **Step 5: Doku** – `docs/facts.md` (Englisch, Stil der übrigen Doku): Zweck, Einrichten (`[wikis.facts]`,
  `[sinks.facts]`, Token mit Push-Recht, `spine wiki init --sink facts`, `spine check`), was ein Lauf tut,
  `max_chat_age_days` und `--replay`, die Markierungen `[ ]`/`[x]`/`[-]`, die Zeile im Laufprotokoll, Kosten.
  `spine.toml.example` mit auskommentiertem Beispiel; `docs/sinks.md` und `docs/architecture.md` nennen den Provider.
- [ ] **Step 6: Commit** – `feat(facts): the facts sink proposes edits to a facts wiki`

### Task 6: Entscheiden – `spine facts list|show|confirm|reject`

**Files:**
- Create: `spine/facts/decide.py`
- Modify: `spine/cli.py` (Unterbefehl `facts` mit `list`, `show`, `confirm`, `reject`; `facts` in `_RECORDED_COMMANDS`)
- Test: `tests/test_facts_decide.py`, `tests/test_cli_facts.py`

**Interfaces:**
- Consumes: `ProposalStore`, `edits.apply`, `edits.context`, `marks.set_marks`, `marks.mark_of`,
  `wiring.facts_publisher` (Task 5), `remote.push`, `remote.behind`, `repo.commit_paths`, `config.home_wiki`; die
  Chat-Datei eines Fakts liegt unter `<home repo>/<Fact.chat_file>`.
- Produces (`decide.py`):
  - `@dataclass(frozen=True) class Decided`: `id: int, outcome: Literal["confirmed", "rejected", "already", "gone",
    "changed"], message: str`.
  - `class FactsError(Exception)` – Push abgelehnt, Pull-Konflikt, fehlender `author`; die CLI macht daraus rc 2.
  - `confirm(cfg: Config, sink: SinkConfig, store: ProposalStore, id: int, *, author: Author) -> Decided`
  - `reject(cfg: Config, sink: SinkConfig, store: ProposalStore, id: int, *, author: Author, reason: str = "") -> Decided`

Ablauf `confirm` (Design §8):
1. Pull der Facts-Wiki (`Publisher.pull`).
2. Markierungen der Fakten in ihren Chat-Dateien lesen: alle schon `x`/`-` → `already` (Vorschlag löschen); keine
   Faktzeile mehr vorhanden (Zusammenfassung korrigiert, Chat gelöscht) → `gone` (löschen, nichts schreiben); sonst
   weiter mit den Fakten, deren Zeile `[ ]` ist.
3. `apply` → `None` → `changed` (löschen, nichts schreiben).
4. Seite schreiben, Commit nur dieser Seite mit Autor; Betreff `spine: facts: <page>: <topic key> = <value>`,
   Text: `Confirmed by <author>` und je Fakt `Chat: <document_id> (<chat_date>)`.
5. `remote.push`; `behind` → einmal neu pullen und ab 2; sonst Fehler: `git reset --hard origin/<branch>` im Klon,
   Vorschlag bleibt, `FactsError` mit dem Grund (rc 2).
6. `[x]` in den Chat-Dateien, Commit im Home-Wiki `spine: facts: confirmed <topic key> = <value>`; scheitert das, nur
   eine Warnung (der nächste Lauf heilt über `same`). Vorschlag löschen → `confirmed`.

`reject`: Schritt 2 wie oben, dann `[-]` und Commit im Home-Wiki `spine: facts: rejected <topic key> = <value>` mit
`Reason: <reason>` (falls gegeben) und `By: <author>`; Vorschlag löschen → `rejected`. Ohne `author` in `spine.toml`
sind beide ein Fehler (rc 2) vor jeder Änderung.

CLI: `spine facts list --sink NAME` (eine Zeile je Vorschlag: Id, Seite, Schlüssel, alt → neu, Datum),
`spine facts show ID --sink NAME` (Fakten, ältere Werte, Begründung, Diff aus `context` oder „the place changed“),
`spine facts confirm ID… --sink NAME`, `spine facts reject ID… --sink NAME [--reason TEXT]`; je Id eine Zeile mit
`outcome`, rc 2 wenn eine scheiterte. Unbekannte Id → Meldung, rc 2.

- [ ] **Step 1: Tests schreiben** – mit lokalen Repos und einem Bare-Repo als `origin` der Facts-Wiki:
  - `test_confirm_writes_page_commit_and_marks_x` (Seite geändert, Frontmatter und `updated` byte-gleich, Commit-Text,
    Chat-Datei `[x]`, Vorschlag weg)
  - `test_reject_marks_dash_writes_nothing_to_facts_wiki`
  - `test_confirm_place_changed_by_hand_is_changed` (Seite nach dem Vorschlag auf `origin` geändert)
  - `test_already_marked_by_hand_only_deletes`
  - `test_fact_line_gone_only_deletes` (Review Focus 1)
  - `test_one_chat_file_missing_others_marked` (Review Focus 3)
  - `test_push_refused_resets_clone_keeps_proposal_rc2` (Review Focus 4; Bare-Repo mit `pre-receive`-Hook `exit 1`)
  - `test_concurrent_commit_on_origin_pull_and_retry_once`
  - `test_no_author_is_error_before_any_change`
  - CLI: `test_facts_list_show_confirm_reject_output_and_rc`, `test_unknown_id_rc2`
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_decide.py tests/test_cli_facts.py`
- [ ] **Step 3: `decide.py` und CLI schreiben**
- [ ] **Step 4: Ganze Suite grün**
- [ ] **Step 5: Doku** – `docs/facts.md`: Abschnitt Entscheiden (Befehle, was Ja/Nein schreiben, die Fälle `already`,
  `gone`, `changed`, Push-Fehler).
- [ ] **Step 6: Commit** – `feat(facts): confirm and reject proposals`

### Task 7: App-Seite „Unbestätigte Fakten“

**Files:**
- Create: `spine_app/queries/facts.py`, `spine_app/web/facts.py`, `spine_app/web/templates/facts.html`
- Modify: `spine_app/web/__init__.py` (Blueprint registrieren), `spine_app/web/templates/base.html` (Navigation nach
  „Freigaben“, mit Zahl), `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`, `docs/app-daily-work.md`, `docs/app.md`
  (Tabelle der Texte)
- Test: `tests/test_app_facts.py`, `tests/test_app_i18n.py` (bleibt grün)

**Interfaces:**
- Consumes: `ProposalStore(readonly=True)`, `edits.context`, `spine_app.queries.ssot.checked_ssot`, `run_panel.start_job`,
  `actions.one_step`.
- Produces:
  - `read_facts(config_path: Path) -> FactsView` mit `FactsView(config_error, db_error, sinks: tuple[SinkFacts, ...])`,
    `total` (Navigation), `SinkFacts(name, error, pages: tuple[PageFacts, ...])`,
    `PageFacts(page, proposals: tuple[ProposalView, ...])`, `ProposalView(proposal: Proposal, diff: list | None)`
    (`None` = „Stelle geändert“). Liest nur die SSOT und die betroffenen Seiten im Klon der Facts-Wiki.
  - Blueprint `facts`: `GET /facts`, `POST /facts/<command>` mit `command in ("confirm", "reject")`, Formfelder `sink`,
    `id` (mehrfach, höchstens 200), bei `reject` optional `reason` → `start_job(..., one_step(("facts", command, *ids,
    "--sink", sink, *(["--reason", reason] if reason else []))))`.
- Anzeige je Vorschlag (Design §6): Fakt(en), Datum, Link zur Chat-Seite der App, `origin` als „gesehen“/„von dir
  gesagt“, ältere Werte als Info, Diff mit 5 Zeilen Kontext, Begründung, Ja/Nein (Nein mit optionalem Grund).
  Gruppiert nach Seite, neueste Chats zuerst. Keine Liste entschiedener Vorschläge.

- [ ] **Step 1: Tests schreiben** – nach `tests/test_app_approvals.py`: `test_page_lists_open_grouped_by_page`,
  `test_changed_place_shown_without_buttons_enabled`, `test_confirm_starts_job_with_ids_and_sink`,
  `test_reject_passes_reason`, `test_nav_shows_count`, `test_no_facts_sink_no_nav_entry`, `test_missing_db_is_empty`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_app_facts.py`
- [ ] **Step 3: Query, Blueprint, Template, Navigation, Texte (en/de)**
- [ ] **Step 4: Ganze Suite grün**
- [ ] **Step 5: Doku** – `docs/app-daily-work.md`: Abschnitt zur Seite; `docs/app.md`: Navigationszeile in der
  Texttabelle.
- [ ] **Step 6: Commit** – `feat(app): unconfirmed facts page`

### Task 8: Probelauf mit echten Daten (mit dem Nutzer)

Kein Code. Nur mit OK des Nutzers und gegen eine **Kopie** der Facts-Wiki (eigenes Repo oder lokaler Klon mit
`origin` auf ein Bare-Repo).

- [ ] **Step 1:** Mit dem Nutzer eine Test-`spine.toml` neben seiner echten anlegen: gleiche SSOT-Kopie, Home-Wiki-Kopie,
  `[sinks.facts]` auf die Kopie der Facts-Wiki, `max_chat_age_days = 30`.
- [ ] **Step 2:** `spine check`, dann `spine sync --sink facts`; die `finish:`-Zeile festhalten.
- [ ] **Step 3:** `spine facts list --sink facts`; 15 Vorschläge stichprobenartig mit `show` lesen und einordnen:
  richtig / falsche Seite / falsche Stelle / Rauschen.
- [ ] **Step 4:** Ergebnis (Zahlen, Stichprobe, Kosten in Tokens) als Abschnitt „Probelauf“ an die Spec anhängen;
  Spec in beide Repos kopieren und committen: `docs(spec): facts trial run`.

Danach Alltag an der echten Facts-Wiki; Prüfpunkt laut Spec.
