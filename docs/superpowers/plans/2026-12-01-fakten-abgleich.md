# Fakten aus Chats in die Facts-Wiki (erste Scheibe) – Implementierungsplan

> **Später geändert:** Die Änderungsart `add` wurde entfernt; es gibt nur `change` und `same` (siehe Spec §4).

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harte Fakten verschwinden aus den Chat-Dateien; ein neuer Sink `facts` sammelt sie in einem Eingangskorb der
SSOT, gleicht ihn mit einer Facts-Wiki ab und legt Änderungsvorschläge an; Ja/Nein in der App (bzw.
`spine facts confirm|reject`) schreibt die Änderung in die Facts-Wiki bzw. verwirft sie.

**Architecture:** Neues Paket `spine/facts/` (Store mit Korb und Vorschlägen, Kandidaten, Seitenindex und Änderungen,
LLM-Aufrufe, Entscheiden) plus `spine/sink/facts.py` nach dem Muster von `WikiSink`: `render_chat` liefert die
Kandidaten eines Chats aus seiner Anreicherung, `upsert` legt sie in den Korb, `finish` räumt Altes ab, ordnet die
Einträge ohne Vorschlag Seiten zu und fragt das LLM einmal pro Seite. Entscheiden läuft nur über die CLI; die App liest
die SSOT und startet Jobs wie die Freigabe-Seite.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (wie bisher), Flask/Jinja der App, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-fakten-abgleich-design.md` (gleiches Dokument in thalamus).

**Arbeitszweig:** `claude/llm-wiki-projects-overview-e0b52f` (dieser Worktree), abgezweigt von `develop`; in thalamus
`claude/llm-wiki-projects-overview-a88884` (nur Task 1, Doku). `develop` bekommt bis zum Prüfpunkt nur Notfall-Fixes.
Gemergt und gepusht wird nur mit OK des Nutzers. Tests: `uv run --extra app --with pytest pytest -q`.

## Festlegungen (von Claude; beim Lesen prüfen)

- **Paket:** `spine/facts/` mit `store.py`, `candidates.py`, `edits.py`, `llm.py`, `decide.py`, Prompts in
  `spine/facts/prompts/{route.md,page.md}`; der Sink in `spine/sink/facts.py`.
- **Korb statt Warteliste:** Gescheiterte Seiten brauchen keinen Rückweg über den Cursor; ihre Einträge bleiben ohne
  Vorschlag im Korb und werden im nächsten Lauf erneut bearbeitet.
- **`--sink` ist Pflicht** bei `spine facts …` (wie bei `approvals`).
- **Kein Pull Request:** `mode` und `push_attempts` sind für `facts` ein Konfigurationsfehler; `spine check` verlangt
  direktes Push-Recht.
- **„Neuer“ heißt größeres `chat_date`,** bei Gleichstand gewinnt der zuletzt verarbeitete Chat.

## Global Constraints

- Chat-Dateien enthalten keine harten Fakten mehr; kein Code rendert, erhält oder liest Faktzeilen oder Haken in
  Chat-Dateien. Die Anreicherung zieht `hard_facts` unverändert heraus.
- Korb: ein Eintrag je (Sink, normalisierter Thema+Schlüssel, normalisierter Scope); ein Chat mit größerem
  `chat_date` überschreibt Wert, Chat und Datum, ein älterer ändert nichts; ein überschriebener Eintrag verliert seinen
  Vorschlag (der Vorschlag wird gelöscht).
- Kandidat: harter Fakt mit `status == "confirmed"`, nicht leerem `scope`, `origin in ("observed", "user")`, aus
  einem Chat mit `chat_date` höchstens `max_chat_age_days` (Standard 30) Tage alt.
- Ein Eintrag verlässt den Korb bei Ja, Nein, „steht schon so drin“ (`same`), ohne passende Seite (`unrouted`) oder
  wenn er älter als `max_chat_age_days` wird.
- Die Facts-Wiki wird nie im Format geändert: kein `verified`, kein `log.md`, `updated` und das ganze Frontmatter
  bleiben unberührt; nur `old` wird durch `new` ersetzt.
- Spine schreibt in die Facts-Wiki nur nach `spine facts confirm`, per direktem Push, nie per Pull Request.
- Seitenindex ohne `README.md`, `INDEX.md` und Pfade mit einem Segment, das mit `_` beginnt.
- Vorher/Nachher zeigt die Stelle mit 5 Zeilen Kontext.
- Jede Meldung an den Nutzer endet bei einem Fehler mit rc 2 und ohne Traceback.
- App-Texte in `en.toml` und `de.toml` mit gleichen Schlüsseln.

## Review Focus

1. **Alte Chat-Dateien mit Faktliste** nach dem Umbau: werden beim Neuschreiben (`spine wiki rewrite`, gewachsener
   Chat) ohne sie geschrieben; nichts scheitert an ihnen; eine eigene Chat-Vorlage mit `$hard_facts` ergibt eine klare
   Vorlagen-Meldung (rc 2), keinen Traceback. (Test in Task 1.)
2. **Schlüssel mit `*` oder Wert mit Leerzeichen/Backticks; Groß/Klein und Leerraum im Schlüssel:** derselbe Eintrag
   wird getroffen, der Wert unverändert gespeichert. (Test in Task 2.)
3. **Push abgelehnt** (geschützter Branch, fehlende Rechte): lokaler Commit wird verworfen, Vorschlag bleibt, rc 2 mit
   Grund; der Klon ist danach wieder auf `origin/<branch>`. (Test in Task 6.)
4. **`old` vom LLM leicht anders als im Text** (Leerzeichen in Tabellen, CRLF): kein unscharfes Suchen; die Antwort
   ist ungültig, bekommt die Reparaturrunde, sonst scheitert die Seite und ihre Einträge warten. (Tests in Task 3, 4.)
5. **Entscheidung auf einen schon gelöschten Vorschlag** (zwei Jobs; der Lauf hat ihn durch Überschreiben gelöscht):
   unbekannte Id → Meldung, rc 2, nichts geschrieben. (Test in Task 6.)

---

### Task 1: Harte Fakten raus aus den Chat-Dateien

**Files:**
- Modify: `spine/wiki/chatfile.py` (Platzhalter `hard_facts` aus der Liste erlaubter Namen ~:38; `_hard_fact`,
  `keep_ticks`, `_fact_head`, `_note_after`, `_GROUP_END` und die Docstring-Sätze entfallen), `spine/sink/wiki.py`
  (Aufruf von `keep_ticks`, Docstrings), `spine/cli.py` (Hilfetext von `wiki rewrite`: „ticks and splits kept“ →
  „splits kept“), `spine/wiki/lang/en/chat.md`, `spine/wiki/lang/de/chat.md` (Abschnitt harte Fakten),
  `spine/wiki/prompts/page.md` (Satz über das Kästchen/harte Fakten), `spine/wiki/templates/SCHEMA.md` (Faktformat und
  Abhaken), `spine/enrich/prompts/enrich.md:28-29` und `merge.md` (nur die Sätze über abgehakte Fakten; das Extrahieren
  von `hard_facts` bleibt), `spine_app/i18n/en.toml:483` und `de.toml` (`facts_hint` und seine Nutzung im Template der
  Chat-Seite), Doku: `docs/wiki-files.md`, `docs/wiki-pages.md:169-170,211-214`, `docs/enrichment.md:138` (Satz über
  Haken; dazu ein Satz: harte Fakten gehen nur noch an den Facts-Sink), `docs/app-daily-work.md:166-167`,
  `docs/app-settings.md:175`
- Modify (thalamus-Worktree `/Users/me/PycharmProjects/thalamus/.claude/worktrees/llm-wiki-projects-overview-a88884`):
  `src/thalamus/sources/wiki/README.md:171-174` – der Satz über Spines Faktzeilen entfällt; Thalamus' Parser bleibt
  (Facts-Wiki-Seiten nutzen `- **Key**: Value` weiter).
- Test: `tests/test_wiki_chatfile.py`, `tests/test_sink_wiki*.py`, `tests/test_wiki_pages.py`, `tests/test_app_*.py`
  (wo sie harte Fakten oder Haken prüfen)

**Interfaces:**
- Produces: eine Chat-Datei ohne Faktliste; `chatfile`-Vorlagenprüfung kennt `$hard_facts` nicht mehr.

- [ ] **Step 1: Tests anpassen/schreiben** – `test_chat_file_has_no_hard_facts` (Anreicherung mit zwei harten Fakten →
  kein Faktwert und kein `**…**: \`…\`` im Body); `test_template_with_hard_facts_is_a_template_error` (rc 2, Meldung
  nennt `$hard_facts`); `test_rewrite_of_old_file_with_fact_list_drops_it` (alte Datei mit `- [x] …`-Zeilen und Notiz →
  nach dem Neuschreiben eines gewachsenen Chats ohne sie, kein Fehler); Tests für `keep_ticks` entfallen.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_wiki_chatfile.py`
- [ ] **Step 3: Code, Vorlagen, Prompts, `SCHEMA.md`, App-Text umstellen;** danach zeigt
  `grep -rn -i "hard.fact\|harte.fakt\|tick\|\[x\]" spine spine_app/i18n spine_app/web/templates docs/*.md` nur noch
  das Extrahieren in der Anreicherung (`spine/enrich/`, `docs/enrichment.md`) und Kästchen in Formularen der App.
- [ ] **Step 4: Ganze Suite grün** – `uv run --extra app --with pytest pytest -q`
- [ ] **Step 5: Commit in spine** – `refactor(wiki): no hard facts in chat files; ticks and keep_ticks are gone`
- [ ] **Step 6: Thalamus-Doku, Commit in thalamus** – `docs(wiki): Spine's chat files carry no hard facts`

### Task 2: Store – Korb und Vorschläge in der SSOT

**Files:**
- Create: `spine/facts/__init__.py`, `spine/facts/store.py`
- Modify: `spine/tables.py` (`DDL`)
- Test: `tests/test_facts_store.py`, `tests/test_log_init.py` (Tabellenliste)

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Fact`: `document_id, chat_date, topic, kind, key, value, scope, status, origin`
    (alle `str`).
  - `norm(s: str) -> str` – `casefold`, Leerraum zu einem Leerzeichen, außen getrimmt.
  - `@dataclass(frozen=True) class Entry`: `id: int, fact: Fact, proposal: int | None`.
  - `@dataclass(frozen=True) class Proposal`: `id: int, sink, page, kind ("change"|"add"), old, new, reason,
    created_at, entries: tuple[Entry, ...]`.
  - `class FactStore(db: Path, *, readonly: bool = False)`:
    - Korb: `put(sink, fact: Fact) -> bool` (Eintrag je `(sink, norm(topic + " " + key), norm(scope))`; neu oder
      überschreiben, wenn `fact.chat_date` ≥ dem gespeicherten; beim Überschreiben eines Eintrags mit Vorschlag wird der
      Vorschlag gelöscht und alle seine Einträge verlieren ihn; `True`, wenn sich etwas änderte),
      `unassigned(sink) -> list[Entry]`, `entries_of_page(sink, page) -> list[Entry]` (über die Vorschläge der Seite),
      `drop_entries(sink, ids: Iterable[int]) -> None`, `expire(sink, before: str) -> int` (Einträge mit `chat_date <
      before` löschen, samt ihrer Vorschläge; Anzahl), `inbox_count(sink) -> int`;
    - Vorschläge: `add_proposal(sink, page, kind, old, new, reason, entry_ids, *, when) -> int`,
      `drop_page_proposals(sink, page) -> None` (Vorschläge der Seite löschen, Einträge werden wieder `unassigned`),
      `open(sink) -> list[Proposal]` (nach Seite, dann neuestem `chat_date` absteigend), `get(sink, id) -> Proposal |
      None`, `release(sink, id) -> None` (Vorschlag löschen, Einträge bleiben `unassigned`), `resolve(sink, id) -> None`
      (Vorschlag und seine Einträge löschen), `count(sink) -> int`;
    - `close()`.
- DDL (mit `\n);` am Ende, damit `TABLES` sie findet):
  - `fact_proposals(id INTEGER PRIMARY KEY AUTOINCREMENT, sink TEXT NOT NULL, page TEXT NOT NULL, kind TEXT NOT NULL
    CHECK (kind IN ('change','add')), old TEXT NOT NULL, new TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT
    NULL)`
  - `fact_inbox(id INTEGER PRIMARY KEY AUTOINCREMENT, sink TEXT NOT NULL, norm_key TEXT NOT NULL, norm_scope TEXT NOT
    NULL, topic TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, scope TEXT NOT NULL, status
    TEXT NOT NULL, origin TEXT NOT NULL, document_id TEXT NOT NULL, chat_date TEXT NOT NULL, proposal INTEGER,
    UNIQUE (sink, norm_key, norm_scope))`

- [ ] **Step 1: Tests schreiben** – `test_put_new_then_newer_overwrites_older_does_not`,
  `test_put_normalizes_key_and_scope_keeps_value` (`"Grafana  Port"`/`" myhost"` == `"grafana port"`/`"myhost"`;
  Review Focus 2 mit `*` und Backticks), `test_overwrite_drops_its_proposal_and_releases_siblings`,
  `test_expire_removes_old_entries_and_their_proposals`, `test_drop_page_proposals_releases_entries`,
  `test_release_keeps_entries_resolve_removes_them`, `test_open_sorted_by_page_then_newest`,
  `test_readonly_store_on_db_without_tables_is_empty`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_store.py`
- [ ] **Step 3: DDL und `FactStore` schreiben** – Verbindung wie `ApprovalStore` (`spine/approvals.py`); jede
  Methode, die schreibt, ist eine Transaktion.
- [ ] **Step 4: Tests grün** (die Datei und `tests/test_log_init.py`)
- [ ] **Step 5: Commit** – `feat(facts): inbox and proposals in the SSOT`

### Task 3: Kandidaten, Seitenindex, Änderungen

**Files:**
- Create: `spine/facts/candidates.py`, `spine/facts/edits.py`
- Test: `tests/test_facts_candidates.py`, `tests/test_facts_edits.py`

**Interfaces:**
- Consumes: `store.Fact`.
- Produces (`candidates.py`):
  - `candidates_of(result: dict, *, document_id: str, chat_date: str) -> list[Fact]` – aus `result["hard_facts"]` die
    Fakten nach den Global Constraints (ohne Altersprüfung, die macht der Sink).
- Produces (`edits.py`):
  - `@dataclass(frozen=True) class PageInfo`: `path, title, type, description, headings: tuple[str, ...]`.
  - `page_index(repo: Path) -> list[PageInfo]` – alle `*.md` ohne `README.md`, `INDEX.md`, `_`-Segmente; `title` = erste
    H1, sonst Dateiname; `type`/`description` aus dem Frontmatter (`chatfile.read_front_matter`), fehlend `""`.
  - `@dataclass(frozen=True) class Edit`: `kind ("change"|"add"|"same"), entries: tuple[int, ...], old, new, reason`
    (`entries` sind Indizes in die Liste, die dem LLM gegeben wurde).
  - `check_edits(text: str, edits: list[Edit], n: int) -> None` – wirft `ValueError` mit Grund, wenn ein `old` (bei
    `change`/`add`) nicht genau einmal vorkommt, zwei Stellen sich überschneiden, ein Index mehrfach, gar nicht oder
    außerhalb `range(n)` vorkommt. `same` braucht kein `old`.
  - `apply(text: str, kind: str, old: str, new: str) -> str | None` – `change`: ersetzt `old`; `add`: fügt `new` als
    eigene Zeile(n) hinter der Zeile ein, die `old` enthält; `None`, wenn `old` nicht genau einmal vorkommt.
  - `context(text: str, kind: str, old: str, new: str, lines: int = 5) -> list[tuple[str, str]] | None` – Diff der Stelle
    mit `lines` Zeilen Kontext als `(" "|"-"|"+", zeile)`, `None` wenn `apply` `None` gäbe.

- [ ] **Step 1: Tests schreiben** – mindestens:

```python
def test_only_confirmed_scoped_observed_or_user(): ...   # discussed, scope "", origin assistant fallen raus
def test_page_index_skips_readme_index_and_underscore(tmp_path): ...
def test_apply_change_add_and_not_unique():
    assert apply("a\nb\n", "change", "b", "c") == "a\nc\n"
    assert apply("a\nb\n", "add", "a", "x") == "a\nx\nb\n"
    assert apply("b\nb\n", "change", "b", "c") is None
def test_apply_is_exact_no_fuzzy_whitespace():
    assert apply("| 3000 |  Grafana |\n", "change", "| 3000 | Grafana |", "x") is None
def test_check_edits_rejects_overlap_duplicate_missing_and_bad_index(): ...
def test_context_five_lines_each_side(): ...             # 20 Zeilen, Änderung in Zeile 10 → Zeilen 5..15
```

- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_candidates.py tests/test_facts_edits.py`
- [ ] **Step 3: Beide Module schreiben** – `context` über `difflib.unified_diff(..., n=lines)` ohne Kopfzeilen.
- [ ] **Step 4: Tests grün**
- [ ] **Step 5: Commit** – `feat(facts): candidates, page index and exact edits`

### Task 4: LLM – Zuordnung und Seitenaufruf

**Files:**
- Create: `spine/facts/llm.py`, `spine/facts/prompts/route.md`, `spine/facts/prompts/page.md`
- Test: `tests/test_facts_llm.py`

**Interfaces:**
- Consumes: `spine.enrich.llm.ask_json`, `LLMTally`, `strict_object`, `LLMCallError`, `AnswerCutOff`; `Fact`,
  `PageInfo`, `Edit`, `check_edits`.
- Produces:
  - `ROUTE_BATCH = 60` (Fakten je Zuordnungsaufruf).
  - `route(client, index: list[PageInfo], facts: list[Fact], tally: LLMTally) -> list[str | None]` – je Fakt ein Pfad
    aus `index` oder `None`; eine Antwort mit unbekanntem Pfad ist ungültig (Reparaturrunde von `ask_json`). Mehr als
    `ROUTE_BATCH` Fakten → mehrere Aufrufe.
  - `page_edits(client, path: str, text: str, facts: list[Fact], tally: LLMTally) -> list[Edit]` – Antwort
    `{"edits": [{"kind", "entries", "old", "new", "reason"}]}`, geprüft mit `check_edits(text, edits, len(facts))`.
  - `class FactsLLMError(Exception)` – aus `LLMCallError`/`AnswerCutOff`, mit lesbarem Grund.
- Prompts (Englisch wie die übrigen; Wortlaut dem Bauer überlassen) sagen: Form der Seite nie ändern (Tabellen bleiben
  Tabellen), nur die Stelle des Fakts; `old` exakt aus dem Seitentext kopieren; `same`, wenn der Wert schon so dasteht;
  mehrere Fakten derselben Zeile in einer Änderung.

- [ ] **Step 1: Tests schreiben** – mit `tests/fakes.FakeChatClient`: `test_route_maps_and_none`,
  `test_route_unknown_path_gets_repair_then_ok` (zwei Antworten, `client.calls` hat 2, `tally.repairs == 1`),
  `test_route_batches_over_60_facts`, `test_page_edits_valid`, `test_page_edits_not_unique_old_repaired`,
  `test_page_edits_missing_entry_is_invalid`, `test_page_edits_twice_invalid_raises_FactsLLMError`,
  `test_cut_off_raises_FactsLLMError`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_llm.py`
- [ ] **Step 3: `llm.py` und die zwei Prompts schreiben** – Antwortformat `{"type": "json_schema", "json_schema":
  {"name": ..., "strict": True, "schema": strict_object(...)}}` wie `synth.page_format`; Prompts als Paketdateien
  laden wie `synth.load_wiki_prompt` (kein Konfigurationsschlüssel).
- [ ] **Step 4: Tests grün**
- [ ] **Step 5: Commit** – `feat(facts): route facts to pages and ask for exact edits per page`

### Task 5: Sink `facts`, Konfiguration, `sync`, `check`, `wiki init`

**Files:**
- Create: `spine/sink/facts.py`, `docs/facts.md`
- Modify: `spine/config.py` (`SINK_PROVIDER_KEYS`, `_parse_sink`, `cursor_namespace`, `SinkConfig.max_chat_age_days`),
  `spine/sink/__init__.py` (`_build_facts`, `SINK_BUILDERS`), `spine/wiring.py` (`_resolve`: `commit_author` auch für
  `facts`; `_prepare_facts` neben `_prepare_wiki`; `pull`/`ready` auch für `facts`, damit `sync` die Facts-Wiki vor dem
  Lauf holt; `facts_publisher`), `spine/cli.py` (`_print_finish`: `FACTS FAILED`, rc 2 wie `PAGE FAILED`; `wiki init`
  nimmt auch einen `facts`-Sink), `spine/check.py` (Facts-Sink: Klon, `origin`, Token, direktes Push-Recht),
  `spine.toml.example`, `docs/sinks.md`, `docs/architecture.md` (Registry-Tabelle), `README.md` (Link auf
  `docs/facts.md`)
- Test: `tests/test_sink_facts.py`, `tests/test_config.py`, `tests/test_check.py`, `tests/test_cli_facts.py`

**Interfaces:**
- Consumes: Tasks 2–4; `Publisher` (`spine/wiki/publish.py`); `EnrichStore.get`.
- Produces:
  - Konfiguration: `provider = "facts"` nimmt `wiki` (Pflicht, Verbindung mit `forge` und Token), `repo` (Pflicht),
    `max_chat_age_days` (int ≥ 1, Standard 30) und die gemeinsamen Schlüssel; Fehler (rc 2 beim Laden): kein `wiki`,
    Verbindung ohne Token, `mode`/`push_attempts` gesetzt, `approval = "manual"`, kein `[enrich]`.
  - `wiring.facts_publisher(sink: SinkConfig) -> Publisher` – `mode="direct_write"`, Forge und Token der Verbindung;
    genutzt vom Sink (`pull`) und von `decide` (Task 6).
  - `_prepare_facts(resolved, enrich, enrich_store, db) -> dict` mit `publisher`, `client` (`wiring.llm_client(enrich)`),
    `enrichment_of` (`enrich_store.get`), `store` (`FactStore(db)`).
  - `class FactsSink`: `namespace` (= `cursor_namespace`, Pfad des Klons), `enrichment = "required"`,
    `render_chat(document_id, events, tags) -> list[Fact]` (Kandidaten mit `chat_date` innerhalb `max_chat_age_days`),
    `upsert(fact, *, async_=False)` (`FactStore.put`), `pull() -> str`, `finish() -> dict`.
  - `finish()` liefert `inbox, new, expired, routed, unrouted, pages, proposals, same, calls, repairs, input_tokens,
    output_tokens` und `failed_pages: list[[page, reason]]`.

Ablauf von `finish()` (Pull ist beim `sync` schon gelaufen; „heute“ über eine injizierbare Uhr):
1. `expire(sink, heute - max_chat_age_days)`.
2. `unassigned` → `route`; `None` → `drop_entries` (`unrouted`).
3. Je Seite mit neu zugeordneten Einträgen: `drop_page_proposals`, dann `page_edits` über alle Einträge der Seite
   (neue plus freigewordene); `same` → `drop_entries`; `change`/`add` → `add_proposal`.
4. Scheitert eine Seite (`FactsLLMError`): ihre Einträge bleiben ohne Vorschlag, `failed_pages` bekommt sie.

- [ ] **Step 1: Tests schreiben** – Aufbau: Facts-Wiki mit `tests/wiki_helpers.init_repo` (und Bare-Repo als
  `origin`), Anreicherung mit `tests/enrich_helpers.put_enrichment`, LLM mit `FakeChatClient`. Tests:
  - `test_run_creates_proposal_for_changed_value` (Seite `homelab/ports.md` mit Tabellenzeile `| 3000 | Grafana |`,
    Fakt 3001 → ein offener Vorschlag, Facts-Wiki unverändert)
  - `test_same_drops_entry_without_proposal`
  - `test_unrouted_dropped_and_counted`
  - `test_chat_beyond_max_age_not_put_and_old_entries_expire` (`chat_date` 31 Tage alt, Standard 30)
  - `test_newer_chat_overwrites_value_and_recomputes_page` (zweiter Lauf, neuer Wert → alter Vorschlag weg, ein neuer
    mit dem neuen Wert)
  - `test_failed_page_keeps_entries_and_reports` (`FACTS FAILED homelab/ports.md: …`, rc 2, nächster `sync` versucht
    es)
  - `test_sync_pulls_facts_wiki_before_run` (Commit auf `origin` ist nach `spine sync --sink facts` im Klon)
  - Konfiguration: `test_facts_sink_keys_and_errors` (jeder Fehlerfall oben); `test_provider_keys_match_builders`
    bleibt grün.
  - `spine check`: `test_check_facts_requires_direct_push` (FakeForge mit `branch_rights == (True, False)` → Fehler
    mit „Spine writes confirmed facts directly“).
  - `spine wiki init --sink facts` klont (`clone_from`).
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_sink_facts.py tests/test_config.py tests/test_check.py tests/test_cli_facts.py`
- [ ] **Step 3: Konfiguration, Builder, Wiring, Sink, CLI-Ausgabe, Check umsetzen**
- [ ] **Step 4: Ganze Suite grün** – `uv run --extra app --with pytest pytest -q`
- [ ] **Step 5: Doku** – `docs/facts.md` (Englisch, Stil der übrigen Doku): Zweck, Einrichten (`[wikis.facts]`,
  `[sinks.facts]`, Token mit Push-Recht, `spine wiki init --sink facts`, `spine check`), der Korb (ein Eintrag je
  Schlüssel und Scope, neuerer Chat überschreibt, wann ein Eintrag geht), `max_chat_age_days`, die Zeile im
  Laufprotokoll, Kosten. `spine.toml.example` mit auskommentiertem Beispiel; `docs/sinks.md` und
  `docs/architecture.md` nennen den Provider.
- [ ] **Step 6: Commit** – `feat(facts): the facts sink proposes edits to a facts wiki`

### Task 6: Entscheiden – `spine facts list|show|confirm|reject`

**Files:**
- Create: `spine/facts/decide.py`
- Modify: `spine/cli.py` (Unterbefehl `facts` mit `list`, `show`, `confirm`, `reject`; `facts` in `_RECORDED_COMMANDS`)
- Test: `tests/test_facts_decide.py`, `tests/test_cli_facts.py`

**Interfaces:**
- Consumes: `FactStore`, `edits.apply`, `edits.context`, `wiring.facts_publisher` (Task 5), `remote.push`,
  `remote.behind`, `repo.commit_paths`, `git.author_of`.
- Produces (`decide.py`):
  - `@dataclass(frozen=True) class Decided`: `id: int, outcome: Literal["confirmed", "rejected", "changed"],
    message: str`.
  - `class FactsError(Exception)` – Push abgelehnt, Pull-Konflikt, fehlender `author`, unbekannte Id; die CLI macht
    daraus rc 2.
  - `confirm(cfg: Config, sink: SinkConfig, store: FactStore, id: int, *, author: Author) -> Decided`
  - `reject(cfg: Config, sink: SinkConfig, store: FactStore, id: int) -> Decided`

Ablauf `confirm` (Spec §8):
1. Vorschlag holen (unbekannt → `FactsError`), Pull der Facts-Wiki (`Publisher.pull`).
2. `apply` → `None` → `release` → `changed` (nichts geschrieben).
3. Seite schreiben, Commit nur dieser Seite mit Autor; Betreff `spine: facts: <page>: <topic key> = <value>` (erster
   Eintrag, bei mehreren `+N`), Text: `Confirmed by <author>` und je Eintrag
   `<topic key> = <value>, chat <document_id> (<chat_date>)`.
4. `remote.push`; `behind` → einmal neu pullen und ab 2; sonst `git reset --hard origin/<branch>` im Klon, Vorschlag
   bleibt, `FactsError` mit dem Grund.
5. `resolve` → `confirmed`.

`reject`: Vorschlag holen (unbekannt → `FactsError`), `resolve` → `rejected`; die Facts-Wiki wird nicht angefasst.
Ohne `author` in `spine.toml` ist `confirm` ein Fehler (rc 2) vor jeder Änderung.

CLI: `spine facts list --sink NAME` (Id, Seite, Schlüssel = Wert, Datum), `spine facts show ID --sink NAME` (Fakten mit
Chat und Datum, Begründung, Diff aus `context` oder „the place changed“), `spine facts confirm ID… --sink NAME`,
`spine facts reject ID… --sink NAME`; je Id eine Zeile mit `outcome`, rc 2 wenn eine scheiterte.

- [ ] **Step 1: Tests schreiben** – mit lokalen Repos und einem Bare-Repo als `origin` der Facts-Wiki:
  - `test_confirm_writes_page_commit_and_resolves` (Seite geändert, Frontmatter und `updated` byte-gleich,
    Commit-Text, Vorschlag und Einträge weg)
  - `test_reject_resolves_and_leaves_facts_wiki_untouched`
  - `test_confirm_place_changed_by_hand_releases_entries` (Seite nach dem Vorschlag auf `origin` geändert → `changed`,
    Einträge wieder ohne Vorschlag)
  - `test_push_refused_resets_clone_keeps_proposal_rc2` (Review Focus 3; Bare-Repo mit `pre-receive`-Hook `exit 1`)
  - `test_concurrent_commit_on_origin_pull_and_retry_once`
  - `test_no_author_is_error_before_any_change`
  - `test_unknown_or_already_deleted_id_rc2_nothing_written` (Review Focus 5)
  - CLI: `test_facts_list_show_confirm_reject_output_and_rc`
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_facts_decide.py tests/test_cli_facts.py`
- [ ] **Step 3: `decide.py` und CLI schreiben**
- [ ] **Step 4: Ganze Suite grün**
- [ ] **Step 5: Doku** – `docs/facts.md`: Abschnitt Entscheiden (Befehle, was Ja/Nein tun, `changed`, Push-Fehler).
- [ ] **Step 6: Commit** – `feat(facts): confirm and reject proposals`

### Task 7: App-Seite „Unbestätigte Fakten“

**Files:**
- Create: `spine_app/queries/facts.py`, `spine_app/web/facts.py`, `spine_app/web/templates/facts.html`
- Modify: `spine_app/web/__init__.py` (Blueprint registrieren), `spine_app/web/templates/base.html` (Navigation nach
  „Freigaben“, mit Zahl), `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`, `docs/app-daily-work.md`, `docs/app.md`
  (Tabelle der Texte)
- Test: `tests/test_app_facts.py`, `tests/test_app_i18n.py` (bleibt grün)

**Interfaces:**
- Consumes: `FactStore(readonly=True)`, `edits.context`, `spine_app.queries.ssot.checked_ssot`, `run_panel.start_job`,
  `actions.one_step`.
- Produces:
  - `read_facts(config_path: Path) -> FactsView` mit `FactsView(config_error, db_error, sinks: tuple[SinkFacts, ...])`,
    `total` (Navigation), `SinkFacts(name, error, pages: tuple[PageFacts, ...])`, `PageFacts(page, proposals:
    tuple[ProposalView, ...])`, `ProposalView(proposal: Proposal, diff: list | None)` (`None` = „Stelle geändert“).
    Liest nur die SSOT und die betroffenen Seiten im Klon der Facts-Wiki.
  - Blueprint `facts`: `GET /facts`, `POST /facts/<command>` mit `command in ("confirm", "reject")`, Formfelder `sink`,
    `id` (mehrfach, höchstens 200) → `start_job(..., one_step(("facts", command, *ids, "--sink", sink)))`.
- Anzeige je Vorschlag (Spec §6): Fakt(en), Datum, Link zur Chat-Seite der App, `origin` als „gesehen“/„von dir
  gesagt“, Diff mit 5 Zeilen Kontext, Begründung, Ja/Nein. Gruppiert nach Seite, neueste Chats zuerst.

- [ ] **Step 1: Tests schreiben** – nach `tests/test_app_approvals.py`: `test_page_lists_open_grouped_by_page`,
  `test_changed_place_shown_without_yes_button`, `test_confirm_starts_job_with_ids_and_sink`,
  `test_reject_starts_job`, `test_nav_shows_count`, `test_no_facts_sink_no_nav_entry`, `test_missing_db_is_empty`.
- [ ] **Step 2: Fehlschlag sehen** – `uv run --extra app --with pytest pytest -q tests/test_app_facts.py`
- [ ] **Step 3: Query, Blueprint, Template, Navigation, Texte (en/de)**
- [ ] **Step 4: Ganze Suite grün**
- [ ] **Step 5: Doku** – `docs/app-daily-work.md`: Abschnitt zur Seite; `docs/app.md`: Navigationszeile in der
  Texttabelle.
- [ ] **Step 6: Commit** – `feat(app): unconfirmed facts page`

### Task 8: Probelauf mit echten Daten (mit dem Nutzer)

Kein Code. Nur mit OK des Nutzers und gegen eine **Kopie** der Facts-Wiki (eigenes Repo oder lokaler Klon mit
`origin` auf ein Bare-Repo).

- [ ] **Step 1:** Mit dem Nutzer eine Test-`spine.toml` neben seiner echten anlegen: SSOT-Kopie, `[sinks.facts]` auf
  die Kopie der Facts-Wiki, `max_chat_age_days = 30`.
- [ ] **Step 2:** `spine check`, dann `spine sync --sink facts`; die `finish:`-Zeile festhalten.
- [ ] **Step 3:** `spine facts list --sink facts`; 15 Vorschläge stichprobenartig mit `show` lesen und einordnen:
  richtig / falsche Seite / falsche Stelle / Rauschen.
- [ ] **Step 4:** Ergebnis (Zahlen, Stichprobe, Kosten in Tokens) als Abschnitt „Probelauf“ an die Spec anhängen;
  Spec in beide Repos kopieren und committen: `docs(spec): facts trial run`.

Danach Alltag an der echten Facts-Wiki; Prüfpunkt laut Spec.
