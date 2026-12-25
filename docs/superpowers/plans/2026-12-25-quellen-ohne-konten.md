# Eine Quelle je Anbieter – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Umsetzung in dieser Sitzung, Teil für Teil, danach ein unabhängiger Review über den ganzen Branch.

**Goal:** Das Konsolen-Skript lädt genau das Geänderte aus allen Konten, und ein Claude-Eintrag nimmt jede Claude-Datei.

**Architecture:** Spine merkt sich je geladenem Chat den Stand aus claude.ais Liste (Tabelle `fetched_chats`) und schreibt ihn ins Skript. Beide Claude-Formate sind ein Normalizer unter zwei Namen; was eine Datei ist, sagt ihr Inhalt.

**Tech Stack:** Python 3.14, SQLite, Flask, JavaScript ohne Bibliothek, Tests mit pytest (Skript in Node).

**Spec:** `docs/superpowers/specs/2026-12-24-quellen-ohne-konten-design.md`. Abweichung: Die Tabelle heißt `fetched_chats`, denn `chat_versions` gibt es schon (`spine/wiki/versions.py`).

## Global Constraints

- Code, Kommentare und Nutzer-Doku englisch; App-Texte de und en, Deutsch mit „du“.
- Datenbanken und `spine.toml` von 2.1.0 laufen weiter; `claude-chat` und `claude-chat-export` bleiben gültige Formate.
- Kein stiller Verlust: Im Zweifel wird ein Chat noch einmal geladen.

## Review Focus

- Offizielle Datei im selben Eintrag wie das Skript: ihre Chats gelten nicht als geladen.
- Absturz zwischen Events und Ständen: Chat kommt noch einmal, nie zu wenig.
- ChatGPT-`conversations.json` beim Claude-Eintrag und umgekehrt: laut abgelehnt.
- Safari-Namen `conversations.json`, `conversations 2.json`: werden angenommen.
- claude.ai blockt oder eine Organisation ist nicht auflistbar: Geladenes wird gespeichert.

### Task 1: Gedächtnis und Skript

**Files:** `spine/tables.py`, `spine/log.py`, `spine/ingest.py`, `spine/normalizer/base.py`, `spine/normalizer/claude_chat.py`, `spine_app/queries/sources.py`, `spine_app/web/settings/sources.py`, `spine_app/web/static/claude_chat_export.js`; Tests `test_ingest_claude_chat.py`, `test_console_script.py`, `test_app_settings_sources.py`

**Produces:** `EventLog.note_fetched(source: str, versions: dict[str, str]) -> None`, `EventLog.fetched(source: str) -> dict[str, str]`; Normalizer-Mitglied `versions(text: str) -> dict[str, str]`; `console_known(config_path: Path) -> dict[str, str]`. Entfällt: `EventLog.newest_ts`, `console_since`.

- [ ] Tests: Stände nur aus dem Feld `spine.version`; gelöschte und textlose Chats auch; abgelehnte und offizielle Datei nicht; Datei ohne Events, aber mit Ständen, wird angenommen; `note_fetched` scheitert → Datei bleibt.
- [ ] Skript-Tests: unbekannt, geändert, unverändert, `ALL`, ein Fehler überspringt, drei in Folge enden, 404 zählt nicht, zwei Organisationen, eine nicht auflistbar, Konto fehlt.
- [ ] Umsetzen, Tests grün, Commit.

### Task 2: ein Claude-Eintrag

**Files:** `spine/normalizer/*.py`, `spine/ingest.py`, `spine_app/queries/settings.py`, `spine_app/web/filters.py`, `spine_app/web/settings/sources.py`, Template, i18n, Doku

**Produces:** `files_glob: str | tuple[str, ...]`, `file_patterns(normalizer) -> tuple[str, ...]` in `spine/normalizer/base.py`; `SourceForm.patterns`; `CLAUDE_FORMATS`. Das Formular bietet `claude-chat` als „Claude“ an; das Skript steht in der Zeile, solange `[app] unlock` `unsupported` nennt.

- [ ] Tests: Zip, `conversations.json`, `conversations 2.json`, `claude-export*.json` in einem Ordner; ChatGPT-Datei bei Claude und Claude-Datei bei ChatGPT laut abgelehnt; alte Formatnamen laufen; Manifest bei beiden Namen.
- [ ] Umsetzen, Tests grün, Commit.

### Task 3: Herkunft und Texte

- [ ] Tests: `account_uuid` aus beiden Wegen, `organization_uuid` aus dem Skript, ohne Angabe kein Schlüssel.
- [ ] Hilfetext zum Namen, `manifest-*.json`, `docs/deleting.md` (die Kennung eines gelöschten Chats bleibt in `fetched_chats`), Changelog. Commit.

### Abschluss

- [ ] Probe an Kopien der echten Daten, unabhängiger Review, alle Tests, Pull Request.
