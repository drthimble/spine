# Chat-Titel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude-Code-Chats tragen ihren `custom-title`; die Freigabe zeigt eigenen und Enrichment-Titel.

**Architecture:** Der Claude-Code-Normalizer legt den letzten `customTitle` der Datei als `title` in
`meta` jedes Events (wie claude-chat/chatgpt/hermes). `ApprovalChat` behält den eigenen Titel in
`title` und bekommt `summary_title` für den Enrichment-Titel; CLI und App zeigen beide.

**Tech Stack:** Python stdlib (`spine/`), Flask/Jinja (`spine_app/`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-17-v2-chat-titel-design.md`

## Global Constraints

- `events`-Schema und Event-ID (`content_hash_id`) bleiben unverändert; keine neue Tabelle.
- Titel bleiben eingefroren (erstes Event); kein Code für Umbenennungen.
- Keine Migration, kein Kompat-Code (Pre-v1; die App-DB wird gelöscht).
- Volle Suite: `uv run --extra app --with pytest pytest -q`.
- Echte Daten nur zählen: keine Titel oder Inhalte aus `~/.claude/projects` ausgeben.

## Review Focus

1. `customTitle` leer, nur Whitespace oder kein String (z. B. `null`) → übersprungen; der letzte Eintrag mit nicht leerem String gewinnt. Test in Task 1.
2. Session ohne `custom-title` → kein `title` in `meta`; `document_title` fällt auf die erste Nachricht zurück. Test in Task 1.
3. Enrichment-Titel mit Zeilenumbrüchen → `summary_title` auf eine Zeile gebracht (wie bisher `title`). Test in Task 2.
4. Enrichment-Titel gleich eigenem Titel → App zeigt die zweite Zeile nicht. Test in Task 2.
5. HTML-Escaping des neuen `summary_title` in Liste und Detailseite. Test in Task 2.

---

### Task 1: Claude-Code-Titel im Normalizer

**Files:**
- Modify: `spine/normalizer/claude_code.py` (`_base_meta`, `ClaudeCodeNormalizer.parse`)
- Test: `tests/test_normalizer_claude_code.py`

**Interfaces:**
- Produces: jedes RawEvent einer Claude-Code-Datei hat `meta["title"]`: `str` (letzter nicht leerer `customTitle`) oder `None`.

- [ ] **Step 1: Failing tests** (Fixtures inline als JSONL-Strings, wie `test_detect_true_when_first_line_is_metadata_without_uuid`)
  - `test_title_is_the_last_custom_title_on_every_event`: zwei `custom-title`-Records `"Alt"` dann `"Neu"` (einer vor, einer nach den Nachrichten), zwei user/assistant-Records → alle Events `meta["title"] == "Neu"`.
  - `test_title_skips_empty_and_non_string_custom_titles`: `"Gut"`, dann `""`, `"  "`, `null` → `"Gut"`.
  - `test_no_custom_title_gives_no_title`: `linear.jsonl` → `meta.get("title") is None` für alle Events; `document_title(evs[0].meta, evs[0].content) == "First question"`.
- [ ] **Step 2:** `uv run --with pytest pytest tests/test_normalizer_claude_code.py -q` → die drei neuen FAIL.
- [ ] **Step 3:** In `parse` nach dem Einlesen der Records den Titel bestimmen; `_base_meta(d, source_file, title)` setzt `"title": title`.
- [ ] **Step 4:** Test-Datei grün; `tests/test_ingest_claude_code.py` grün.
- [ ] **Step 5:** Commit `feat(normalizer): claude-code chats carry their custom-title`.

### Task 2: Freigabe zeigt beide Titel

**Files:**
- Modify: `spine/approval_view.py` (`ApprovalChat`, `list_chats`, `_shown_title` → ersetzt), `spine/cli.py` (`_cmd_approvals`-Ausgabe, ~Zeile 679), `spine_app/web/templates/approvals.html`, `spine_app/web/templates/approval.html`, ggf. `spine_app/web/static/app.css`
- Modify docs: `docs/sinks.md` (~Z. 118–127), `docs/app.md` (~Z. 798–806)
- Test: `tests/test_approval_view.py`, `tests/test_cli_approvals.py`, `tests/test_app_approvals.py`

**Interfaces:**
- Produces: `ApprovalChat(document_id, source, last_ts, n_events, status, title, summary_title: str | None)` — `title` = `DocumentInfo.title` (eigener Titel), `summary_title` = Titel des gespeicherten Enrichments (aktuell oder nicht), Whitespace-Läufe zu einem Leerzeichen, sonst `None`.
- `list_chats(..., match=X)`: trifft, wenn `title`, `summary_title` oder `document_id` X enthält (casefold).

- [ ] **Step 1: Tests anpassen/neu** in `tests/test_approval_view.py`
  - Die drei `test_list_chats_titles_*_enrichment*`/`one_line`-Tests prüfen künftig `summary_title`; `title` bleibt `_title(db, doc)`.
  - `test_list_chats_matches_the_title_it_shows_and_the_document_id` → `test_list_chats_matches_both_titles_and_the_document_id`: `match=old` liefert jetzt `[base]`.
  - Ohne Enrichment: `summary_title is None` (in `..._fall_back_without_an_enrichment_table`).
- [ ] **Step 2: CLI-Test** in `tests/test_cli_approvals.py`: Zeile eines Chats mit Enrichment endet auf `f"{own}  (Perplexity-Export einrichten)"`, ohne Enrichment auf `own` (ohne Klammer).
- [ ] **Step 3: App-Tests** in `tests/test_app_approvals.py`: Liste und Detailseite enthalten eigenen und Enrichment-Titel; bei gleichem Text erscheint er nur einmal in der Titelzelle; `test_titles_and_texts_of_chats_are_escaped` deckt auch `summary_title` ab.
- [ ] **Step 4:** Tests laufen lassen → FAIL.
- [ ] **Step 5:** Implementieren. Liste: in `td.title` eigener Titel, darunter `<span class="sub">…</span>` (eigene Klasse, klein/gedämpft) nur wenn `summary_title` und `!= title`. Detailseite: `<h2>` eigener Titel, darunter der Enrichment-Titel unter derselben Bedingung. CLI: `title` + `f"  ({summary_title})"` wenn gesetzt. Docs anpassen.
- [ ] **Step 6:** Die drei Test-Dateien grün.
- [ ] **Step 7:** Commit `feat(approvals): show the chat's own title beside its enrichment title`.

### Task 3: Verifikation

- [ ] **Step 1:** `uv run --extra app --with pytest pytest -q` → alles grün (Zahl der übersprungenen Tests nicht gestiegen).
- [ ] **Step 2:** Mutationsprobe: in `approvals.html` die `summary_title`-Zeile entfernen → App-Test muss scheitern; zurücksetzen.
- [ ] **Step 3:** Echte Daten zählen (Skript im Scratchpad, `python3 -I`): alle Hauptdateien `~/.claude/projects/*/*.jsonl` durch `ClaudeCodeNormalizer().parse` → Anzahl Dateien mit `title` im ersten Event. Erwartet 123 von 125. Keine Titel ausgeben.
