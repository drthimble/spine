# Claude-Chat: offizieller Export und Konsole — Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude-Chats kommen auf zwei Wegen in die SSOT, über den offiziellen Export (Zips) und
über die Konsole (mit Anhängen). Man kann frei zwischen ihnen wechseln, ohne Dubletten. Der Text
kommt in beiden Wegen sauber aus den `text`-Blöcken.

**Architecture:** Ein Parser in `spine/normalizer/claude_chat.py`, zwei Formate (`claude-chat`,
`claude-chat-export`) mit derselben Quelle `claude-chat`. Anhänge werden Seitenblätter. Beim
Lesen faltet `enumerate_branches` sie hinter ihren Prompt. Für das Export-Format bekommt `ingest`
einen optionalen Lese-Schritt des Normalizers. Die App führt mit einem Manifest-Upload durch den
Download.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek im Kern (`zipfile`, `json`). App: Flask,
Jinja. Tests: pytest. App-Tests laufen mit `uv run --extra app pytest`.

**Spec:** `docs/superpowers/specs/2026-11-17-v2-claude-chat-offizieller-export-design.md`

## Global Constraints

- Der Kern (`spine/`) nutzt nur die Standardbibliothek. Keine neuen Abhängigkeiten.
- Das Schema von `events` ist tabu. `spine/log.py` und `spine/schema.py` bleiben unverändert.
- Laut scheitern: Eine Datei, die nicht passt, wirft `NormalizationError` mit Grund. `ingest`
  lehnt dann die Datei ab, liest die übrigen ein und endet mit rc 2.
- Kein Migrations-Code und keine Migrations-Hinweise im Repo.
- Code, Kommentare und englische Doku sind englisch. Texte in der App sind deutsch.
- Kein `git add -A`. Jede Datei wird einzeln hinzugefügt.
- Echte Daten unter `knowledge/` werden nie committet. Nur Kopien verändern. Übersichten geben nur
  Zahlen und Typen aus, keinen Chat-Text.
- Volle Testsuite: `uv run --extra app pytest -q`.
- Bekannte Blocktypen: `text`, `thinking`, `tool_use`, `tool_result`, `injected_prompt_block`.
- Die Abfrage der Konsole lautet genau: `?tree=True&rendering_mode=messages&render_all_tools=true`.
- Die App zeigt nur Links, die mit `https://claude.ai/export/` beginnen.

## Review Focus

1. **Eine Konsolen-Datei aus einem alten `raw`-Abruf liegt im Ordner.** Erwartet wird eine Ablehnung
   mit dem Hinweis auf das neue Skript, kein stilles Einlesen von verschmutztem Text. Der Test steht
   in Task 2.
2. **Derselbe Chat kommt zuerst per Konsole und danach per Export** (umgekehrt zum Normalfall).
   Erwartet: keine neuen Events, unveränderte `fork_doc_id`s. Der Test steht in Task 2.
3. **Ein Prompt mit mehreren Anhängen, und dazu ein Prompt, der nur aus einer Datei besteht.**
   Erwartet: Alle Anhänge stehen in Emissionsreihenfolge direkt hinter ihrem Elternteil. Der Test
   steht in Task 1 (Zweige) und Task 2 (Normalizer).
4. **Ein hochgeladenes Manifest enthält einen Link, der nicht auf `https://claude.ai/export/`
   zeigt** (oder `javascript:`). Erwartet: Der Link wird nicht angezeigt, die Seite sagt, dass
   Einträge verworfen wurden. Der Test steht in Task 5.
5. **Echte Daten werden durch das Löschen nach dem Einlesen vernichtet**, etwa wenn ein Test oder
   die Prüfung in Task 6 auf `knowledge/` statt auf eine Kopie zeigt, oder wenn ein bestehender Test
   eine Claude-Chat-Fixture direkt aus `tests/fixtures/` einliest und sie dabei löscht, oder wenn
   `consume` bei einem anderen Format greift. Erwartet: Nur die beiden Claude-Chat-Formate löschen,
   nur Kopien in `tmp_path`, und nur nach erfolgreichem
   Anhängen. Die Tests stehen in Task 3, die Kopier-Regel in Task 6.
6. **Ein Zip enthält `conversations.json` in einem Unterordner oder mehrfach.** Erwartet: Nur genau
   ein Eintrag mit dem Namen `conversations.json` auf oberster Ebene zählt. Sonst wird die Datei mit
   Grund abgelehnt. Der Test steht in Task 3.

---

### Task 1: Anhang-Blätter in `enumerate_branches` falten

**Files:**
- Modify: `spine/branches.py` (`enumerate_branches`)
- Modify: `spine/enrich/schema.py:18` (`ENRICH_VERSION = 3` → `4`)
- Modify: `docs/architecture.md` (Abschnitt zu Zweigen und `fork_doc_id`: ein Absatz zum Falten)
- Test: `tests/test_branches.py`

**Interfaces:**
- Consumes: `Event` (`spine/schema.py`). Ein Anhang ist ein Event mit `meta.get("attachment")`
  truthy.
- Produces: Die Signatur `enumerate_branches(events: list[Event]) -> list[Branch]` bleibt. Das
  Verhalten ist neu:
  1. Ein **Anhang-Blatt** ist ein Anhang ohne Kind-Events (keine `prev_id` zeigt auf ihn).
  2. Die Zweige und ihre `fork_doc_id` werden über `events` **ohne** Anhang-Blätter bestimmt, mit
     dem bestehenden Algorithmus.
  3. In jedem Zweig folgen auf jeden Turn die Anhang-Blätter mit `prev_id == turn.id`, in der
     Reihenfolge von `events` (Offset).
  4. Anhang-Blätter mit `prev_id is None` werden jedem Zweig vorangestellt, in Offset-Reihenfolge.
  5. Bestehen `events` **nur** aus Anhang-Blättern, entsteht ein einziger Zweig mit der
     Basis-`document_id` und diesen Turns.
  6. Ein Anhang mit Kindern ist ein gewöhnlicher Turn.

- [ ] **Step 1: Tests schreiben.** In `tests/test_branches.py` mit dem vorhandenen `_ev` und
  `make_event(..., meta={"title": "T", "attachment": True})` für Anhänge:
  - `test_attachment_leaf_is_folded_after_its_parent`: Q1 → A1, Anhang X an Q1 (Blatt). Erwartet
    1 Zweig, `fork_doc_id == DOC`, Inhalte `["Q1", "X", "A1"]`.
  - `test_attachment_leaves_keep_offset_order`: Zwei Anhänge X1, X2 an Q1. Erwartet
    `["Q1", "X1", "X2", "A1"]`.
  - `test_fork_doc_ids_unchanged_by_attachment_leaves`: Ein Baum mit Fork, einmal ohne und einmal
    mit Anhang-Blättern (an einem Turn vor und an einem Turn nach dem Fork). Die Mengen der
    `fork_doc_id` sind gleich.
  - `test_attachment_leaf_appears_in_every_branch_through_its_parent`: Fork unter A1 mit Anhang an
    A1. Der Anhang steht in beiden Zweigen direkt nach A1.
  - `test_root_attachment_leaf_is_prepended_to_every_branch`: Anhang mit `prev_id=None` plus zwei
    Wurzeln R1 und R2. Beide Zweige beginnen mit dem Anhang.
  - `test_attachment_with_children_stays_a_turn`: Q1 → Anhang X → A1 (X hat ein Kind). Inhalte
    `["Q1", "X", "A1"]`, 1 Zweig.
  - `test_only_attachment_leaves_yield_one_branch`: zwei Wurzel-Anhänge ohne andere Events. Ein
    Zweig mit `fork_doc_id == DOC`.
- [ ] **Step 2: Tests laufen lassen und Fehlschlag sehen.**
  Run: `uv run pytest tests/test_branches.py -q`. Expected: die neuen Tests scheitern (ohne Falten
  entstehen zusätzliche Zweige), die alten bestehen.
- [ ] **Step 3: Falten in `spine/branches.py` umsetzen.** Docstring von `enumerate_branches` und den
  Modul-Docstring um die Regel ergänzen. `ENRICH_VERSION` auf `4` setzen (der Text der Zweige mit
  Anhängen ändert sich).
- [ ] **Step 4: Tests laufen lassen.** Run: `uv run pytest tests/test_branches.py
  tests/test_ingest_claude_chat.py tests/test_delete.py tests/test_sink_runner.py -q`. Expected:
  PASS. `test_attachment_context_is_in_the_conversation_branch` muss weiterhin bestehen, denn die
  Anhänge stehen dort noch in der Kette und haben Kinder.
- [ ] **Step 5: Claude-Code-Bestand messen (nicht committen).** Ein Wegwerf-Skript im Scratchpad
  liest `knowledge/claude-code/` (nur lesend) über `ClaudeCodeNormalizer` und `build_events`. Es
  zählt je Dokument die `fork_doc_id`s mit der alten Logik (Commit vor Step 3, per
  `git show HEAD:spine/branches.py` in einen Scratch-Ordner) und mit der neuen. Expected: eine
  Zeile `documents N, changed fork_doc_ids M`. Die Zahl kommt in den Abschlussbericht des Tasks.
- [ ] **Step 6: Commit.**
  `git add spine/branches.py spine/enrich/schema.py docs/architecture.md tests/test_branches.py`
  `git commit -m "feat(branches): fold attachment leaves into the branch after their parent"`

### Task 2: Claude-Chat-Parser auf Textblöcke, Anhänge als Blätter, Format-Prüfung

**Files:**
- Modify: `spine/normalizer/claude_chat.py`
- Modify (in das neue Format umschreiben): `tests/fixtures/claude_chat/linear.json`, `forks.json`,
  `multiroot.json`, `attachments.json`
- Create: `tests/fixtures/claude_chat/blocks.json` (Thinking, Tool-Blöcke, mehrere Textblöcke,
  `injected_prompt_block`, Prompt nur aus Datei, Prompt mit zwei Anhängen)
- Test: `tests/test_normalizer_claude_chat.py`, `tests/test_ingest_claude_chat.py`

**Interfaces:**
- Consumes: `enumerate_branches` mit Falten (Task 1).
- Produces, in `spine/normalizer/claude_chat.py`:
  - `KNOWN_BLOCK_TYPES = frozenset({"text", "thinking", "tool_use", "tool_result", "injected_prompt_block"})`
  - `class ClaudeChatNormalizer` mit `source = "claude-chat"`, `files_glob = "claude-export*.json"`,
    `require_attachments_field = True`. `detect(path, text) -> bool` bleibt unverändert.
    `parse(path, text) -> Iterator[RawEvent]` prüft zuerst die ganze Datei (siehe Step 3) und
    yieldet dann die Events.
  - Task 3 leitet `ClaudeChatExportNormalizer(ClaudeChatNormalizer)` ab und setzt dort nur
    `files_glob`, `require_attachments_field = False` und `read`.

**Fixture-Format** (wie echte Daten, gekürzt): Nachrichten haben `uuid`,
`parent_message_uuid`, `sender`, `created_at`, `updated_at`, `text` und `content`. Konsolen-Fixtures
haben zusätzlich `index`, `attachments` und `files`. `content` ist eine Liste von Blöcken
`{"type": "text", "text": "..."}`, `{"type": "thinking", "thinking": "..."}`,
`{"type": "tool_use", "name": "...", "input": {}}`, `{"type": "tool_result", "content": []}`,
`{"type": "injected_prompt_block", "prompt": "..."}`. Das Feld `text` der Nachricht enthält absichtlich
den verschmutzten Fließtext (Thinking + `This block is not supported on your current device yet.`
+ Antwort), damit die Tests beweisen, dass es nicht benutzt wird. Die Inhalte der vier
bestehenden Fixtures (Texte, Baum, Zeitstempel) bleiben, wie sie sind. Nur die Form wird angepasst.

- [ ] **Step 1: Fixtures umschreiben und `blocks.json` anlegen.** Zu `blocks.json` gehören zwei
  Varianten derselben Konversation: `blocks.json` (Konsole: mit `attachments`/`index`/`files`) und
  `blocks_export.json` (Export: dieselben Nachrichten ohne `attachments`, `files` und `index`, dafür
  mit einem `injected_prompt_block` in einem Prompt). Die Konversation enthält:
  - eine Antwort `[thinking, text "Part one", tool_use, tool_result, thinking, text "Part two"]`
  - einen Prompt mit Text und zwei Anhängen
  - einen Prompt mit leerem Text und einem Anhang
  - eine Antwort darauf
- [ ] **Step 2: Tests schreiben.**
  - `test_content_comes_from_text_blocks_only`: Der Inhalt der Antwort ist
    `"Part one\n\nPart two"`. Kein Event enthält `"This block is not supported"` und keines
    Thinking-Text.
  - `test_attachments_are_leaves_under_their_prompt`: Die Anhang-Events haben als `parent_key` den
    Key des Prompts. Der `parent_key` der Antwort ist der Key des Prompts, nicht der eines Anhangs.
    Keys: `"<conv>:<msg>:att:<n>"`. Meta der Anhänge: `attachment is True`, `file_name`,
    `file_type`, `attachment_id`.
  - `test_attachment_of_text_less_prompt_hangs_on_nearest_kept_ancestor`: Der Anhang des leeren
    Prompts und die folgende Antwort haben denselben `parent_key` (die vorige Antwort).
  - `test_rejects_raw_console_file`: Eine Nachricht ohne `content` →
    `pytest.raises(NormalizationError, match="old console format")`, und die Meldung enthält
    `tools/claude_chat_export.js`.
  - `test_rejects_unknown_block_type`: ein Block `{"type": "voice_note"}` →
    `match="unknown content block type"`, und die Meldung enthält `voice_note`.
  - `test_rejects_unknown_sender`: `sender: "system"` → `match="unknown sender"`.
  - `test_rejects_message_whose_parent_is_missing`: eine Nachricht mit
    `parent_message_uuid: "gone"` → `match="missing"`. Die Meldung enthält `"all"`, als
    Vorschlag für den Zeitraum. Die bestehenden Fixtures nutzen nur den Sentinel und vorhandene
    Eltern-IDs. Der Test `test_multiroot_two_roots_two_branches` bleibt grün, weil beide Wurzeln
    am Sentinel hängen. Hängt eine Wurzel in `multiroot.json` an einer unbekannten ID, wird sie auf
    den Sentinel umgestellt.
  - `test_console_file_without_any_attachments_field_is_rejected`: `blocks.json` ohne jedes
    `attachments` → `match="attachments"`.
  - In `tests/test_ingest_claude_chat.py`:
    `test_export_then_console_adds_only_attachments_and_keeps_fork_doc_ids` und
    `test_console_then_export_adds_nothing`. Beide über `EventLog` in `tmp_path` und
    `ingest_path`:
    - Export-Variante mit `ClaudeChatExportNormalizer` — **bis Task 3 existiert, mit
      `ClaudeChatNormalizer` und `require_attachments_field = False` auf einer Instanz**. Task 3
      stellt den Test auf das echte Format um.
    - Erwartet: Die zweite Datei fügt genau die Anhang-Events hinzu (bzw. 0). Die Mengen der
      `fork_doc_id` aus `enumerate_branches` bleiben gleich. Der gelesene Zweig zeigt die Anhänge
      direkt hinter ihrem Prompt.
  - Bestehende Tests: Die Erwartung in `test_attachment_context_is_in_the_conversation_branch`
    bleibt gleich (Inhalte in Reihenfolge Prompt, Anhang, Antwort). Tests, die den `parent_key`
    der Antwort auf den Anhang prüfen, werden auf die neue Regel umgestellt.
- [ ] **Step 3: Tests laufen lassen und Fehlschlag sehen.** Run:
  `uv run pytest tests/test_normalizer_claude_chat.py tests/test_ingest_claude_chat.py -q`.
- [ ] **Step 4: Parser umsetzen.** Prüfung vor dem ersten Event, über alle Konversationen der
  Datei. Die Meldungen nennen Anzahlen, die Reihenfolge der Prüfungen ist die folgende:
  1. Nachrichten ohne `content`-Liste →
     `old console format without content blocks (rendering_mode=raw) in {n} messages: fetch again with the current tools/claude_chat_export.js`
  2. Unbekannte Blocktypen →
     `unknown content block type(s) {sorted types} ({n} blocks): this format is not known to the claude-chat normalizer yet`
  3. Unbekannte `sender` → `unknown sender(s) {sorted senders} ({n} messages)`
  4. Nachrichten, deren `parent_message_uuid` weder der Sentinel noch eine `uuid` desselben Chats
     ist →
     `{n} messages miss their parent in the conversation: messages are missing (an export of a time range, or a chat split across files?); export "all" instead`
  5. Wenn `require_attachments_field` gesetzt ist und mindestens eine Nachricht existiert, aber
     keine ein Feld `attachments` hat →
     `no message carries an attachments field: the console fetch has changed and attachments would be lost`

  Inhalt: `"\n\n".join` der `text`-Felder der Blöcke vom Typ `text`, dann `strip()`. Das Tor für
  Anhänge bleibt `_attachment_text`. Der Anker für Kinder ist das Haupt-Event, sonst der nächste
  behaltene Vorfahre (nie ein Anhang). Der Docstring des Moduls beschreibt beide Wege.
- [ ] **Step 5: Tests laufen lassen.** Run: `uv run --extra app pytest -q`. Expected: PASS, auch
  `tests/test_ingest_idempotency.py` mit `FOUR_EVENT_FILES["claude-chat"]` (linear.json ergibt
  weiterhin 4 Events).
- [ ] **Step 6: Commit.** `git add` für `spine/normalizer/claude_chat.py`, die fünf Fixtures und die
  beiden Testdateien. Message: `feat(normalizer): claude-chat reads text blocks, attachments as leaves, rejects unknown formats`

### Task 3: Format `claude-chat-export` (Zips des offiziellen Exports)

**Files:**
- Modify: `spine/normalizer/claude_chat.py` (neue Klasse)
- Modify: `spine/normalizer/__init__.py` (Registry, `__all__`)
- Modify: `spine/normalizer/base.py` (Kommentar zum optionalen `read`)
- Modify: `spine/ingest.py` (Lesen der Datei und Löschen nach dem Einlesen in `ingest_path`,
  `IngestSummary`)
- Modify: `spine/cli.py` (Ausgabe `NOT REMOVED` und Zahl der gelöschten Dateien)
- Test: `tests/test_normalizer_claude_chat.py`, `tests/test_ingest_claude_chat.py`, `tests/test_ingest.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `ClaudeChatNormalizer` (Task 2).
- Produces:
  - `class ClaudeChatExportNormalizer(ClaudeChatNormalizer)` mit `files_glob = "conversations-*.zip"`,
    `require_attachments_field = False` (`consume = True` erbt sie von `ClaudeChatNormalizer`, das es
    in diesem Task bekommt) und
    `read(self, path: Path) -> str`. `read` gibt den UTF-8-Text des einzigen Zip-Eintrags mit dem
    Namen genau `conversations.json` (oberste Ebene) zurück. Es wirft `NormalizationError` mit:
    - `not a zip file` (`zipfile.BadZipFile`)
    - `the zip holds no conversations.json`
    - `the zip holds more than one conversations.json`
    - `conversations.json is not UTF-8`
  - `NORMALIZERS["claude-chat-export"]`, dessen `source` ist `"claude-chat"`.
  - In `spine/ingest.py`: `_read(normalizer, file: Path) -> str`. Ruft `normalizer.read(file)` auf,
    wenn das Attribut existiert, sonst `file.read_text(encoding="utf-8")`. Ein `OSError` wird zu
    `NormalizationError(f"cannot read {file}: {exc}")`, wie bisher. `ingest_path` nutzt `_read`.
  - In `spine/normalizer/base.py`: Kommentar im `Normalizer`-Protokoll, dass ein Normalizer
    optional `read(path) -> str` und `consume: bool` haben darf (keine Protokoll-Member, weil
    optional).
  - **Löschen in `ingest_path`:** Ist `getattr(normalizer, "consume", False)` wahr, wird jede
    Datei nach dem erfolgreichen Anhängen ihrer Events an `log` gelöscht (`file.unlink()`). Das
    gilt auch, wenn alle Events schon bekannt waren oder die Löschliste sie verworfen hat.
    - **Nicht gelöscht wird:** eine abgelehnte Datei, und alles, wenn das Anhängen an `log` wirft.
    - **Fehler beim Löschen:** Ein `OSError` beim Löschen wird keine Ablehnung, sondern landet in
      der neuen Liste `IngestSummary.unremoved: list[tuple[str, str]]` (Datei, Grund). Die CLI gibt
      dafür je Datei eine Zeile `NOT REMOVED <file>: <reason>` aus, analog zu `REJECTED`, und der rc
      bleibt unverändert.
    - **Zählen:** `IngestSummary.n_removed: int` zählt die gelöschten Dateien. Die
      Zusammenfassungszeile der CLI nennt sie, wenn sie größer als 0 sind.

- [ ] **Step 1: Tests schreiben.** Zips werden im Test in `tmp_path` mit `zipfile` aus
  `blocks_export.json` gebaut:
  - `test_export_registered_with_source_claude_chat`
  - `test_export_read_returns_conversations_json`
  - `test_export_rejects_non_zip`, `test_export_rejects_zip_without_conversations_json`
    (Eintrag `other.json`), `test_export_rejects_nested_conversations_json_only`
    (`sub/conversations.json`), `test_export_rejects_two_conversations_json` (Duplikat-Eintrag via
    `ZipFile.writestr` zweimal) — jeweils `ingest_path(..., source="claude-chat-export")` ⇒
    `summary.rejected` enthält die Meldung
  - `test_export_ingest_skips_nothing_without_attachments_field`: Das Zip mit
    `blocks_export.json` wird ohne Ablehnung eingelesen.
  - `test_ingest_uses_read_hook_only_when_present` in `tests/test_ingest.py`: ein Fake-Normalizer
    ohne `read` liest wie bisher.
  - `test_export_zip_is_removed_after_ingest`: Nach `ingest_path` auf einen Ordner mit einem gültigen
    Zip existiert der Zip nicht mehr, `summary.n_removed == 1`, und die Events stehen im Log.
  - `test_export_zip_already_known_is_removed_too`: dasselbe Zip zweimal (Kopie). Beim zweiten Mal
    entstehen 0 neue Events, und es wird trotzdem gelöscht.
  - `test_rejected_export_zip_stays`: Ein Zip mit unbekanntem Blocktyp bleibt liegen,
    `n_removed == 0`.
  - `test_console_file_is_removed_after_ingest`: Eine gültige `claude-export-x.json` (Kopie von
    `blocks.json` in `tmp_path`) mit `source="claude-chat"` ist nach dem Einlesen weg.
  - `test_other_formats_never_remove_files`: Eine Hermes-Fixture (Kopie in `tmp_path`) und eine
    Claude-Code-Fixture bleiben nach dem Einlesen liegen.
  - **Schutz der Fixtures:** `consume = True` steht auf `ClaudeChatNormalizer`, und
    `ClaudeChatExportNormalizer` erbt es. Damit würde jeder Test, der eine Claude-Chat-Fixture direkt
    aus `tests/fixtures/claude_chat/` per `ingest_path` einliest, die Fixture im Repo löschen. Neu
    ist ein Helper `tests/helpers.py: copy_to(tmp_path: Path, src: Path) -> Path` (kopiert die
    Datei und gibt den neuen Pfad zurück). Ihn nutzen alle `ingest_path`-Aufrufe auf Claude-Chat-
    Fixtures:
    - `tests/test_ingest_claude_chat.py`
    - `tests/test_ingest_idempotency.py` und `tests/test_cli.py` über
      `FOUR_EVENT_FILES["claude-chat"]`, dort für alle Quellen kopieren, das ist einfacher
    - alle weiteren, die `grep -rn "fixtures.*claude_chat\|FOUR_EVENT_FILES" tests` findet

    Ein Test `test_suite_leaves_fixtures_untouched` ist nicht nötig. Nach der vollen Suite prüft
    Step 4 per `git status --short tests/fixtures`, dass nichts fehlt.
  - `test_unremovable_export_zip_is_reported_not_rejected`: `Path.unlink` per `monkeypatch` auf
    `PermissionError` setzen. Dann ist `summary.unremoved` gefüllt, `summary.rejected` leer, und
    die Events stehen im Log.
  - In `tests/test_cli.py`: `NOT REMOVED` erscheint in der Ausgabe, und der rc ist bei sonst
    erfolgreichem Lauf 0.
  - Die beiden Wechsel-Tests aus Task 2 laufen jetzt mit einem echten Zip und
    `source="claude-chat-export"`.
- [ ] **Step 2: Tests laufen lassen und Fehlschlag sehen.** Run:
  `uv run pytest tests/test_normalizer_claude_chat.py tests/test_ingest_claude_chat.py tests/test_ingest.py -q`
- [ ] **Step 3: Umsetzen** wie unter Interfaces beschrieben.
- [ ] **Step 4: Volle Suite.** Run: `uv run --extra app pytest -q && git status --short tests/fixtures`.
  Expected: PASS, und `git status` zeigt unter `tests/fixtures` nichts Gelöschtes (` D`). Tests,
  die alle Formate aufzählen (Formatliste der App, `spine check`), werden an das neue Format
  angepasst, falls sie scheitern.
- [ ] **Step 5: Commit.** Message: `feat(normalizer): add claude-chat-export for the official claude.ai export zips`

### Task 4: Konsolen-Skript und Doku zu den beiden Wegen

**Files:**
- Modify: `tools/claude_chat_export.js`
- Modify: `docs/claude-chat-import.md`, `docs/sources.md`

**Interfaces:**
- Consumes: die Formate `claude-chat` und `claude-chat-export` (Tasks 2 und 3).
- Produces: Das Skript fragt `?tree=True&rendering_mode=messages&render_all_tools=true` ab. Der
  Merkzettel heißt `"claude_export_manifest_v2_" + ORG`. Ein neuer Name erzwingt einen vollen
  Abruf beim ersten Lauf. Der alte Schlüssel bleibt unbeachtet liegen, das Skript räumt nicht auf.

- [ ] **Step 1: Skript ändern** (Abfrage, Merkzettel-Name). Der Kopfkommentar erklärt den Grund:
  Textblöcke statt verschmutztem Fließtext.
- [ ] **Step 2: Syntax prüfen.** Run: `node --check tools/claude_chat_export.js`. Expected: keine
  Ausgabe, rc 0.
- [ ] **Step 3: Doku schreiben.**
  - `docs/sources.md`: Die Zeile „Claude (web)“ beschreibt beide Wege. Export: über die App, ohne
    Anhänge, Format `claude-chat-export`, Ordner mit `conversations-*.zip`. Jeder Zeitraum ist
    erlaubt, Überschneidungen sind harmlos, und die Zips werden nach dem Einlesen gelöscht.
    Fehlen einem Chat Nachrichten, heißt der Rat „alles“ exportieren. Konsole: mit Anhängen, die
    Dateien werden nach dem Einlesen ebenfalls gelöscht. Neu aufbauen geht mit
    `window.CLAUDE_EXPORT_FULL = true`. Wechseln ist erlaubt.
  - `docs/claude-chat-import.md`:
    - der neue Abruf
    - Alte `claude-export*.json` aus dem `raw`-Abruf werden abgelehnt („old console format“) und
      gehören aus dem Ordner. Der erste Lauf des neuen Skripts holt alles neu.
    - Was erfasst wird: Text aus Textblöcken, Anhänge mit Text. Nicht erfasst: Thinking, Tools,
      Bilder und Blobs.
    - wie die Anhänge beim Lesen erscheinen
- [ ] **Step 4: Commit.** Message: `feat(tools): fetch claude.ai chats as content blocks; document both ways`

### Task 5: App — Export-Ablauf mit Manifest

**Files:**
- Modify: `spine_app/web/settings_routes.py`
- Modify: `spine_app/web/templates/settings.html`
- Modify: `docs/app.md`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: `NORMALIZERS["claude-chat-export"]` (Task 3). Die vorhandenen `_save_upload`,
  `read_settings` und `render`.
- Produces:
  - `SUGGESTED_PATHS["claude-chat-export"] = "knowledge/claude-chat-export"`. Der Ordner wird beim
    Anlegen erzeugt wie `INSTANCE_CHAT_FOLDER`: Die Bedingung prüft beide vorgeschlagenen
    Instanz-Ordner.
  - Der Upload `POST /settings/sources/<int:index>/upload` nimmt mehrere Dateien
    (`request.files.getlist("file")`) für alle Formate. Zuerst werden alle Namen gegen das Muster
    geprüft. Passt einer nicht, wird nichts gespeichert (bisherige Meldung). Danach wird jede Datei
    mit `_save_upload` gespeichert. Das Feld im Template bekommt `multiple`.
  - `POST /settings/sources/<int:index>/manifest` mit den Formularfeldern `path` (Prüfung auf
    Veraltung wie beim Upload) und `manifest` (Datei, höchstens `MANIFEST_LIMIT = 64 * 1024`
    Bytes, gelesen mit `stream.read(MANIFEST_LIMIT + 1)`). Nur für Quellen im Format
    `claude-chat-export`, sonst 422. Bei Erfolg 200: die Einstellungsseite mit der Liste
    `export_links: list[tuple[str, str]]` (`filename`, `export_url`) an dieser Quelle und
    `export_dropped: int`.

**Feste Texte (genau so):**
- Knopf: `Manifest hochladen`
- Hinweis über den Links: `Bei claude.ai angemeldet sein. Die Links gelten 24 Stunden und oft nur einmal: Download vollständig durchlaufen lassen; bricht er ab, einen neuen Export anfordern. Danach die Zips unten hochladen.`
- Bei verworfenen Einträgen: `{n} Einträge des Manifests wurden nicht angezeigt (kein Link von claude.ai).`
- 422, wenn kein JSON, kein Objekt oder ohne `data_files`-Liste: `Das ist keine Manifest-Datei des claude.ai-Exports.`
- 422, wenn kein Eintrag mit `category == "conversations"`: `Das Manifest nennt keine Chat-Dateien (conversations).`
- 422, wenn zu groß: `Die Manifest-Datei ist zu groß.`
- 422, wenn die Quelle ein anderes Format hat: `Ein Manifest gehört zu einer Quelle im Format claude-chat-export.`

**Gültiger Eintrag:** ein Objekt mit `category == "conversations"`, `filename` als String, der zum
Muster `conversations-*.zip` passt, und `export_url` als String, der mit
`https://claude.ai/export/` beginnt. Jeder andere Eintrag mit `category == "conversations"` zählt
zu `export_dropped`. Einträge anderer Kategorien werden still übergangen.

- [ ] **Step 1: Tests schreiben** (Muster und Fixtures wie `chat_folder` und `_upload`, mit einer
  neuen Fixture `export_folder`, die eine `claude-chat-export`-Quelle anlegt):
  - `test_export_source_suggests_its_own_folder`
  - `test_manifest_lists_only_conversations_links`: echtes Format mit 5 Einträgen (Kategorien
    `light_metadata`, `projects`, `memories`, `frames`, `conversations`). Die Seite enthält genau
    einen Link `https://claude.ai/export/.../download/...`, den Text `conversations-000.zip`,
    `target="_blank"` und `rel="noopener noreferrer"`.
  - `test_manifest_drops_foreign_links`: ein Eintrag `conversations` mit `javascript:alert(1)` und
    einer mit `https://evil.example/export/x`. Keiner erscheint als `href`, die Seite zeigt den
    Verworfen-Text mit `2`.
  - `test_manifest_rejects_non_manifest`, `test_manifest_without_conversations`,
    `test_manifest_too_large`, `test_manifest_for_other_format_is_refused`: jeweils 422 mit dem
    festen Text.
  - `test_manifest_is_not_stored`: Nach dem Upload liegt im Quellordner keine neue Datei.
  - `test_upload_takes_several_files`: `conversations-000.zip` und `conversations-001.zip` in einem
    Request landen beide im Ordner.
  - `test_upload_of_several_files_saves_none_if_one_name_misses`
- [ ] **Step 2: Tests laufen lassen und Fehlschlag sehen.** Run:
  `uv run --extra app pytest tests/test_app_settings_web.py -q -k "manifest or export_source or several"`
- [ ] **Step 3: Route, Template und Mehrfach-Upload umsetzen.** Die Links werden mit Jinja-Escaping
  ausgegeben, ohne `|safe`. Wo genau die Liste in der Karte „Quellen“ sitzt, entscheidet der
  Builder. In der Formular-Hilfe (`settings.html`, bei den Absätzen zu `claude-chat` und
  `claude-code`) kommt dieser Absatz dazu:
  `<p><b>claude-chat-export</b> (offizieller Export von claude.ai): Der Vorschlag ist der Ordner <code>{{ suggested["claude-chat-export"] }}</code> der Instanz. Den Export forderst du bei claude.ai an; die Manifest-Datei aus der E-Mail lädst du hier mit „Manifest hochladen“ hoch, dann zeigt die App die Links zu den Chat-Dateien. Die heruntergeladenen Zips kommen über „Datei hinzufügen“ hinein. Nach dem Einlesen löscht Spine sie wieder. Anhänge enthält dieser Export nicht.</p>`
  Im bestehenden Absatz zu `claude-chat` wird „der nächste Lauf liest sie ein“ zu „der nächste Lauf
  liest sie ein und löscht sie danach“. Ein Test prüft, dass die Hilfe `claude-chat-export`, den
  vorgeschlagenen Ordner und bei beiden Claude-Chat-Formaten das Löschen nennt.
- [ ] **Step 4: `docs/app.md`** bekommt einen Abschnitt „Claude-Export holen“: Export bei claude.ai
  anfordern, Manifest hochladen, Links anklicken, Zips hochladen, „Jetzt aktualisieren“.
- [ ] **Step 5: Volle Suite.** Run: `uv run --extra app pytest -q`. Expected: PASS.
- [ ] **Step 6: Commit.** Message: `feat(app): guide the official claude.ai export via its manifest`

### Task 6: Prüfung gegen echte Daten (vor dem Merge)

**Files:** keine im Repo. Skripte nur im Scratchpad. Daten unter `knowledge/claude-chat/` werden nur
gelesen, Scratch-DBs liegen im Scratchpad.

**Interfaces:**
- Consumes: `ingest_path`, `EventLog`, `enumerate_branches` und beide Formate.

- [ ] **Step 1: Export einlesen.** ⚠️ `claude-chat-export` löscht eingelesene Zips. Deshalb zuerst
  `conversations-000.zip` aus `knowledge/claude-chat/` in einen Scratch-Ordner **kopieren** und
  nur die Kopie einlesen. `ingest_path` läuft auf den Scratch-Ordner mit
  `source="claude-chat-export"`, in eine neue Scratch-DB. Danach prüfen, dass das Original in
  `knowledge/claude-chat/` noch da ist. Expected: 0 abgelehnt, 274
  Dokumente. Es gibt kein Event mit dem Text `This block is not supported on your current device yet`.
- [ ] **Step 2: Vergleichsdatei dazu.** `claude-compare-2026-11-17.json` mit `source="claude-chat"`
  in dieselbe DB. ⚠️ Auch `claude-chat` löscht eingelesene Dateien, deshalb wird nur eine Kopie
  eingelesen. Damit das Muster greift, heißt sie `claude-export-compare.json` und liegt in einem
  Scratch-Ordner. Danach prüfen, dass das Original noch da ist. Expected: nur Anhang-Events neu (3
  Anhänge laut Versuch). Die `fork_doc_id`s der 8 Chats sind unverändert.
- [ ] **Step 3: Nutzer-Schritt, blockierend.** Der Nutzer führt das neue
  `tools/claude_chat_export.js` einmal voll aus und legt `claude-export-<Datum>.json` nach
  `knowledge/claude-chat/`. Der Implementierer fragt danach und wartet.
- [ ] **Step 4: Voller Vergleich.** Eine **Kopie** der vollen Konsolen-Datei in einem Scratch-Ordner
  mit `source="claude-chat"` in eine DB, die schon den Export enthält. Das Original bleibt in
  `knowledge/claude-chat/`. Expected:
  - 0 Ablehnungen, also keine unbekannten Blocktypen
  - nur Anhang-Events neu
  - keine geänderten `fork_doc_id`s

  Zusätzlich je Nachricht: der Text aus beiden Quellen gleich. Ausgabe nur als Zahlen. Abweichungen
  werden dem Nutzer berichtet, nicht still behoben.
- [ ] **Step 5: Ergebnis melden.** Zahlen aus Task 1 Step 5 und aus Task 6 an den Nutzer. Kein
  Commit.
