# Projekt-Status & Wiedereinstieg (Stand 2026-06-11)

> **Neue Session startet hier.** Dieses Dokument ist der Anker: Wo stehen wir, was ist
> entschieden, was kommt als Nächstes. Repo: `~/PycharmProjects/knowledge-pipeline`,
> Branch `main` (Phase 0–2 + Basics-Rework gemergt; auf Forgejo `tcgoellnitz/knowledge-pipeline`).

## Wo wir stehen
**Phase 0 (Hindsight-Spike) ist ABGESCHLOSSEN** — die load-bearing Annahme des Projekts
ist *bewiesen*, nicht vermutet:
- ✅ Self-hosted Hindsight als **geteilte Bank**, extern beschreibbar (REST), read-back ok.
- ✅ **Multilingual de+en** (`bge-m3`), cross-lingual Top-1 korrekt.
- ✅ **Hermes recall-only**, recreate-fest, über echten Telegram/Gateway-Kanal, mit Auth.
- ✅ Auth (API-Key) scharf, per-Step-LLM aus `.env`, Container-Cleanup durch.

Details: `spike/RESULTS.md`. Spec: `docs/specs/2026-06-03-knowledge-pipeline-design.md`.
Spike-Plan: `docs/plans/2026-06-04-phase0-hindsight-spike.md`.

**Phase 1 (Spine) ist ABGESCHLOSSEN** — der deterministische, LLM-freie Datenpfad steht auf `main`:
- ✅ Kanonisches **Event-Schema** (Turn/Segment-Level) + append-only **SQLite-SSOT** (`UNIQUE(id)`, Integer-PK-Offset, WAL, Immutability-Trigger gegen UPDATE/DELETE, `schema_version`).
- ✅ **content-hash-Idempotenz** — Growth/Fork an echten Perplexity-Exports (base/-2/-3) verifiziert; aktueller Stand = latest-offset-Projektion am Slot `(source, document_id, seq)` (Lese-/Sink-Belang, Phase 2).
- ✅ **Perplexity-Normalizer** im per-Format-Package `spine/normalizer/` (`detect`, Runden-Split, Citation-Inlining, `document_id`-Anker = normalisierte erste Runde). Neue Formate = neues Modul + Registry-Eintrag.
- ✅ Idempotenter **Ingest-Kern** (Validation-Gate, Pro-Datei-Atomarität), JSONL-**Export + Import** (Round-Trip-Restore: export→edit→import in frische DB = einzige Lösch-/Korrektur-Schiene bei append-only), CLI `ingest`/`export`/`import`/`stats`.
- ✅ **50 Tests** grün, **stdlib-only** Runtime. Code: `spine/`.

Details: Spec `docs/specs/2026-06-05-phase1-spine-design.md`, Plan `docs/plans/2026-06-05-phase1-spine.md`.

**Phase 2 (Lineage-Modell + HindsightSink) — ✅ ABGESCHLOSSEN (2026-06-06): 68 Tests grün, Final-Review ✅, e2e auf dem Mini grün (Replace-mode + every-fork-wins live bewiesen):**
- ✅ **every-fork-wins** als Speichermodell (latest-wins → optionale Sink-Config später; SSOT kann beides).
- ✅ **Phase-1-Schema-Rework:** `seq` → `prev_id` (**Hash-Kette** als Identität; löst latente Baum-Korruption bei Fork-Erhaltung — Diamond-Fall). `document_id`-Anker bleibt erste Runde, aber **minimale Normalisierung** (Deko-strip + **NFC**, kein casefold/alnum/whitespace-strip).
- ✅ **Hindsight-Ground-Truth verifiziert** (offizielle Docs, nicht mehr Annahme): `document_id` = idempotenter **Replace**-Upsert; ganze Konversation als *ein* Item. Recency-Cursor + Replace **kombinieren**.
- ✅ **Sink:** Per-Sink-Offset → pro geänderter Konversation Branches (Blatt-Pfade) enumerieren → je Branch ein Replace-Upsert unter *fork-doc-id* (fork-point-verankert, Suffix via Lineage-`id`, **nicht** in `events` gespeichert — at-sink abgeleitet). Replay = Sink ab Offset 0. **e2e auf dem Mini** verifiziert Replace-mode auf der gepinnten Version.

- ✅ **e2e auf dem Mini verifiziert (Task B7, 2026-06-06):** Replace-on-`document_id` (war Annahme, jetzt an Ground Truth bewiesen) + `sync --replay` der 3 Fixtures → Trunk- **und** Fork-Dokument in der Bank, `recall` liefert beide → every-fork-wins live. Wegwerf-Bank `kp_e2e` danach gelöscht. Details + **API-Drift** (Auth jetzt Pflicht; `stats`/`list` weg → `…/documents` nutzen): `spike/RESULTS.md` §Phase-2-Verifikation.

- ✅ **Sink-Refactor (sauberer base/provider-Split):** `sink/base.py` (`Sink`-Protocol, `SinkDocument`, `FakeSink`) + `sink/runner.py` (`SinkRunner`-Engine, generisch) + `cursor`/`branches`/`render` (alle provider-neutral) + **Provider** `sink/hindsight.py` (`HindsightSink`) + `SINK_BUILDERS`-Registry; CLI `--provider`. Ein **gleich-geformter** zweiter Sink (replace-on-`document_id`) = neue `sink/<provider>.py` + 1 Registry-Zeile, kein Eingriff in Generisches — *verifiziert nur gegen `FakeSink`* (selbst replace-on-`document_id`). Ein **anderes Memory-Modell** (Honcho: Sessions/Messages) wird den render→ein-Blob→replace-Seam verschieben (s. `docs/extending.md`); nicht „generisch verifiziert". Dead-Code raus (`idx_lineage`, render-Guards).

Code: `spine/sink/` (`base`, `runner`, `cursor`, `branches`, `render`, `hindsight` + `__init__`-Registry) + CLI `sync --provider --replay`. Commits `dd8f79d`..`1c3c552` (Bau + e2e + Refactor + Cleanup; **69 Tests grün**). Details: **Spec `docs/specs/2026-06-06-phase2-lineage-sink-design.md`** (amendiert die Identitäts-/Projektions-Teile des Phase-1-Specs). **Plan: `docs/plans/2026-06-06-phase2-lineage-sink.md`** (Part A Lineage-Rework A1–A8, Part B Sink B1–B8, TDD).

**Basics-Rework (Ingestion-Contract + Sink-Cleanup) — ✅ ABGESCHLOSSEN (2026-06-06): 80 Tests grün, Final-Review ✅, auf `main` + Forgejo gemergt:**
- ✅ **Normalizer drückt Lineage aus, ingest löst sie auf.** `RawEvent` trägt jetzt `key`/`parent_key` (datei-lokal, transient, **nicht** persistiert); neue reine Funktion `ingest.build_events(raws, ingested_at)` übersetzt `parent_key` → content-hash-`prev_id` + Validierung (dangling parent / duplicate key / child-doc-id≠parent). `ingest_path` linearisiert **nicht mehr** — die Lineage kommt vom Normalizer. Damit unterstützt der Seam jetzt **mehrere Konversationen pro Datei (Splitting), Bäume/Forks und volle Dokumente** (`role=None`) — Voraussetzung für ChatGPT/Claude-Importe.
- ✅ **SSOT/DB unangetastet** — Fix nur im Ingest↔Normalizer-Contract (`Event`, content-hash, `prev_id`-Kette, `finalize`, `export`, `sink/` byte-gleich; per `git diff` verifiziert). `RawEvent` ist ein transienter Input-DTO, nicht die SSOT.
- ✅ **CLI `--source`** aus `NORMALIZERS`-Registry (wie `--provider` aus `SINK_BUILDERS`) → neuer Normalizer = Modul + 1 Registry-Zeile, **kein** cli.py-Edit mehr.
- ✅ **Sink-Überklaim korrigiert** (Sink-Genericity nur gegen `FakeSink` verifiziert, nicht „generisch" — s. Phase-2-Block oben).

Code: `spine/` (`schema` +`RawEvent`-Lineage, `ingest` +`build_events`, `normalizer/perplexity`, `cli`) + neue Tests (`test_ingest_lineage`, `test_schema_rawevent`). Commits `095aed9`..`de77711` (5 Tasks, TDD, subagent-driven, je Spec- + Quality-Review). **Spec `docs/specs/2026-06-06-basics-normalizer-sink-design.md`**, **Plan `docs/plans/2026-06-06-basics-normalizer-sink.md`**.

**ChatGPT-Normalizer (Bulk-Import) — ✅ ABGESCHLOSSEN (2026-06-06): 105 Tests grün, je Task Spec- + Quality-Review, real-export ground-truth-verifiziert, auf `main` (lokal gemergt, nicht gepusht):**
- ✅ **Erster echter Verbraucher des Basics-Reworks.** Neues `spine/normalizer/chatgpt.py` (`detect` + `parse`) + 1 Registry-Zeile — **kein Eingriff in `schema`/`ingest`/`cli`/`sink`** (byte-gleich). `--source chatgpt` aus Registry.
- ✅ **Anker = `conversation_id`** (Fallback `id`) → stabilste Idempotenz; `title` nur in `meta`. **Knoten-Filter:** User + sichtbare Assistant; System/Tool/hidden-tool-call/leer/Bild-only gedroppt; **Code in der Antwort bleibt**. **Baum:** `parent`-Invertierung → **iterative** DFS (kein Recursion-Limit) → nearest-kept-ancestor-Relinking; Geschwister nach `create_time` (**ältester = Trunk**); `key`/`parent_key` = `conv_id:node_id`. `create_time`→ISO (`ts_source=original`); Bild-Parts übersprungen (v2). Konversation ohne `conversation_id`/`id` → saubere `NormalizationError`-Ablehnung.
- ✅ **An realen Daten verifiziert (ground truth, nicht committet):** 40 Konversationen / 297 Events / 44 Branches (40 Trunk + 4 Fork) / 3 Fork-Punkte / 1 Bild korrekt behandelt — exakt wie introspiziert. Synthetik-Fixtures (linear / regeneriert / edierte-Folgefrage / Split / multimodal / gefiltert+hidden / Multi-Root); realer Export gitignored (`examples/local-only-*/`), wird vom Nutzer gelöscht.

Code: `spine/normalizer/chatgpt.py` + `__init__`-Registry + `tests/fixtures/chatgpt/` + `test_normalizer_chatgpt`/`test_ingest_chatgpt`. Commits `e7ae707`..HEAD (6 Tasks, TDD, subagent-driven). **Spec `docs/specs/2026-06-06-chatgpt-normalizer-design.md`**, **Plan `docs/plans/2026-06-06-chatgpt-normalizer.md`**.

**Claude-Code-Normalizer (Bulk-Import) — ✅ ABGESCHLOSSEN (2026-06-10):**
- ✅ **Dritter Normalizer.** `spine/normalizer/claude_code.py` liest Claude-Code-Session-JSONL
  (`~/.claude/projects/<encoded>/<id>.jsonl`) als **conversation-only** Events + generierte
  `.md`-Artefakte. Threading via nächstem behaltenem `parentUuid`-Vorfahr; Anker = `sessionId`.
- ✅ **Empirisch fundiert** (597 reale Sessions, v2.1.119–2.1.165): separate Subagent-Dateien
  (per `detect` abgewiesen), keine `summary`-Records, kein Offset-Tailing.
- ✅ **conversation-only:** User-Prompts + Assistant-Text; `thinking`/`tool_use`/`tool_result`/
  System raus (kein Secret-Scan nötig). `.md`-`Write` → Artefakt-Event. `attachment type:file`
  → User-Event mit dreischichtigem Bild-/Binär-Guard. Pastes implizit über den User-String.
- ✅ Defensiv: unbekannte `type`s + partielle letzte Zeile toleriert; Forks = every-fork-wins.

Code: `spine/normalizer/claude_code.py` + `__init__`-Registry + `tests/fixtures/claude_code/` +
`tests/test_normalizer_claude_code.py` + `tests/test_ingest_claude_code.py`. Spec:
`docs/specs/2026-06-10-claude-code-normalizer-design.md`. Plan:
`docs/plans/2026-06-10-claude-code-normalizer.md`.

**Claude-Chat-Normalizer (claude.ai-Web-Chats) — ✅ ABGESCHLOSSEN (2026-06-11): 202 Tests grün, je Task Spec- + Quality-Review + finaler Gesamt-Review, auf `main` + Forgejo gemergt (`f5282df`):**
- ✅ **Vierter Normalizer.** `spine/normalizer/claude_chat.py` parst claude.ai-Export-JSON (Array
  voller Konversationen) → Events. Content = flaches `m.text` (**kein** `content`-Block-Array — an
  **94 Konversationen / 1333 Nachrichten ground-truth-verifiziert**: 0/1333 Block-Arrays); Anker =
  Konversations-`uuid`; `tree=True` → Edit-/Regenerate-**Forks** + **Multi-Root** (every-fork-wins);
  Geschwister-Sortierung `(created_at, index)`.
- ✅ **Text-Attachments** (`attachments[].extracted_content`) als **inline** in den Trunk gethreadete
  `user`-Events (bewusst anders als claude-codes Artefakt-Seiten-Blatt: Attachment = Input-Kontext).
  `files[]` (Bilder/Blobs/Doc-Referenzen) + `sync_sources` (Web-Zitate) = **v2** ausgeschlossen.
  Gate = „hat `extracted_content`" (NICHT Extension/MIME — `file_type` unzuverlässig).
- ✅ **Beschaffung = Browser-Konsolen-Snippet** `tools/claude_chat_export.js` (kein Python-Fetcher):
  claude.ai steht hinter **Cloudflare** (wallt `urllib` netz-unabhängig), TLS-Inspection +
  Extension per Richtlinie untersagt → Snippet läuft im authentifizierten Browser-Kontext, lädt **ein**
  `claude-export.json` (alle Chats), **konservativ getaktet** (Pausen + `429`-Backoff; langsam ist ok
  — **harte Nutzer-Vorgabe**). Kein sessionKey, kein Admin-/Full-Export nötig.
- ✅ **Rein additiv:** neues Modul + 1 Registry-Zeile; `schema`/`ingest`/`sink`/`cli`/`claude_code`
  **byte-gleich** (per `git diff` verifiziert). Der ursprünglich geplante geteilte Attachment-Guard
  wurde durch Ground Truth verworfen (Text/Binär strukturell getrennt: `attachments` vs `files[]`).
- ⏳ **Offen (Nutzer-Schritt):** den echten Export-Lauf des JS-Snippets gegen die eigene
  claude.ai-Session noch durchführen — das Snippet ist bisher nur **shape-verifiziert**, kein voller
  Live-Download. Danach `knowledge/claude-chat/claude-export.json` → `python -m spine ingest`.

Code: `spine/normalizer/claude_chat.py` + `__init__`-Registry + `tools/claude_chat_export.js` +
`tests/fixtures/claude_chat/` + `test_normalizer_claude_chat`/`test_ingest_claude_chat`. **Spec
`docs/specs/2026-06-11-claude-chat-normalizer-design.md`**, **Plan
`docs/plans/2026-06-11-claude-chat-normalizer.md`**, **Run-Guide `docs/claude-chat-import.md`**.
Commits `ec42f36`..`f5282df` (subagent-driven, TDD, je Step Spec+Quality-Review). Memory:
`project_claude_chat_acquisition`.

**Hermes-Normalizer (eigener Assistent) — ✅ ABGESCHLOSSEN (2026-06-24):**
- ✅ **Fünfter Normalizer.** `spine/normalizer/hermes.py` liest den Session-Export des eigenen
  Assistenten Hermes (`session_export_*.jsonl`, **eine JSON-Session je Zeile**) als
  **conversation-only** Events. Anker = `session.id`; Lineage = lineare Array-Reihenfolge
  (`prev_key`-Kette, wie Perplexity).
- ✅ **conversation-only:** nicht-leerer User-/Assistant-Text behalten; `tool`/`session_meta`/
  leere Tool-Call-Turns + `reasoning` raus. **Text-Attachments** sind von Hermes bereits inline
  im User-Turn → ohne Zusatzlogik erfasst (nicht gesplittet).
- ✅ **Injiziertes System-as-user** (cron-Prompt, CONTEXT COMPACTION, System-/Modell-Notizen)
  per stabiler Prefix-Denylist gedroppt; `[The user sent …]` bewusst ausgenommen. Cron-Sessions
  bleiben (nur der injizierte Prompt-Turn fällt).
- ✅ Defensiv: kaputte/partielle Zeile toleriert (andere Sessions ingesten weiter); enger
  Discovery-Glob `session_export*.jsonl`. **Kein Eingriff in `schema`/`ingest`/`sink`/`cli`.**

Code: `spine/normalizer/hermes.py` + `__init__`-Registry + `tests/fixtures/hermes/` +
`tests/test_normalizer_hermes.py` + `tests/test_ingest_hermes.py`. Spec:
`docs/specs/2026-06-24-hermes-normalizer-design.md`. Plan:
`docs/plans/2026-06-24-hermes-normalizer.md`.

**claude.ai Incremental-Export (Delta + Folder-Ingest) — ✅ ABGESCHLOSSEN (2026-06-15):**
- ✅ **Snippet inkrementell** (`tools/claude_chat_export.js`): pro-Org-Manifest `{uuid: updated_at}`
  im `localStorage`, lädt nur veränderte/neue Konversationen voll, downloadet dated
  `claude-export-<date>.json`; `CLAUDE_EXPORT_FULL`-Re-Baseline; verlorenes Manifest ⇒ Voll-Export
  (idempotent, kein Verlust). Manuell verifiziert (kein JS-Testharness).
- ✅ **Ingest-Ordner** (`spine/normalizer/claude_chat.py`): `files_glob = "claude-export*.json"` ⇒
  ein Ordner Wochen-Deltas ingestiert; Wachstum/Forks idempotent (Turn-Content-Hash). **Einzige**
  Spine-Zeile; Schema/SSOT/Sink byte-gleich. Doku + `spine.toml.example` aktualisiert.
- Spec `docs/specs/2026-06-15-claude-chat-incremental-export-design.md`, Plan
  `docs/plans/2026-06-15-claude-chat-incremental-export.md`.

**`knowledge/`-Ordner-Konvention — ✅ (2026-06-10):** Import-Quellen + die Default-SSOT leben
jetzt in `./knowledge/` (Ordner getrackt via `knowledge/README.md`, **Inhalt gitignored** —
`knowledge/*` + `!README.md`, plus `*.db*`). DB-Default = `knowledge/spine.db` (`cli.DEFAULT_DB`);
`EventLog` legt das Parent-Verzeichnis bei Bedarf an. `spine.toml.example`-`[[knowledge]]`-Pfade
zeigen auf `knowledge/<source>/`. **`examples/` entfernt** (Demo-Daten → lokal nach `knowledge/`).

**Config-getriebene Import-/Sync-Ergonomie (die "kleinen Features") — ✅ ABGESCHLOSSEN (2026-06-08): 128 Tests grün, je Task Spec- + Quality-Review + Final-Review, auf `main` + Forgejo gemergt (`1f4830f`):**
- ✅ **ChatGPT-Ordner-Auto-Detect:** neues `files_glob`-Attribut am `Normalizer`-Protocol (perplexity `*.md`, chatgpt `conversations.json`) steuert `ingest._iter_files` — `--source chatgpt` darf jetzt auf den **Ordner** zeigen (findet `conversations.json`, fremde Geschwister bleiben draußen), wie Perplexity. **Kein Eingriff in Schema/SSOT/Sink-Kern** (byte-gleich per `git diff` verifiziert).
- ✅ **`spine.toml`-Config (stdlib `tomllib`, neues `spine/config.py`):** `db`, `[[knowledge]]`-Liste (`path`+`format`), `[sink]` (provider/base_url/bank/api_key). Auto-Quelle `./spine.toml`, Override `--config PATH` (**auf allen** Kommandos); explizit fehlender `--config`-Pfad = Hartfehler, fehlendes Default-`./spine.toml` = ok (Config optional). Präzedenz **Flag > Config > (nur `db` Default `spine.db`; provider/base_url/bank/knowledge → sauberer rc-2-Fehler; api_key optional = no-auth)**. Unbekanntes `format`/`provider` → rc 2 mit „valid: …".
- ✅ **Ein-Kommando-Betrieb:** `spine ingest` (ohne Args = jeder `[[knowledge]]`-Eintrag, Pro-Eintrag- + TOTAL-Report; mit `PATH --source` = Einzel-Lauf wie bisher), `spine sync` (Sink-Args aus `[sink]`), `spine run` (ingest-all → `--- sync ---` → sync). Unleserlicher/fehlender Pfad eines Eintrags = **Rejection statt Traceback**, übrige Einträge laufen weiter (außer `--strict`).
- ✅ **Sync-Fortschritt:** `SinkRunner` bleibt print-frei via optionalem `progress`-Callback; CLI druckt `[i/N] <document_id> -> <k> items` pro Konversation (`touched` jetzt sortiert = deterministisch).
- ✅ `spine.toml` **gitignored** + `spine.toml.example` committet; `docs/extending.md` (files_glob) + README-Quickstart aktualisiert.

Code: `spine/config.py` (neu) + `normalizer/{base,perplexity,chatgpt}` (`files_glob`) + `ingest` (`_iter_files`, OSError→Rejection) + `sink/runner` (progress) + `cli` (Config-Auflösung `_resolve_config`/`_resolve_db`/`_fill_sink_args`/`_ingest_entries`/`_cmd_run`, `--config` überall) + `tests/test_config` + Ergänzungen in `test_ingest`/`test_cli`/`test_sink_runner`. Commits `2a0b755`..`bb71454` (8 Tasks, TDD, subagent-driven, je Spec+Quality-Review + Final-Review). **Spec `docs/specs/2026-06-08-config-import-sync-ergonomics-design.md`**, **Plan `docs/plans/2026-06-08-config-import-sync-ergonomics.md`**.

**Nachtrag — Sync-Cursor pro `(provider, namespace)` — ✅ (2026-06-08): 130 Tests grün, Spec- + Quality-Review, auf `main` + Forgejo gemergt (`24e8d8a`):** Der `sink_cursors`-Cursor keyt jetzt auf `(provider, namespace)` statt nur `provider` — sonst kollidieren zwei Ziele *desselben* Provider-Typs (z.B. zwei Hindsight-Banken) auf einer Offset-Zeile (relevant für Kern-Feature C / Plurality). `namespace` ist provider-neutral und wird **vom Sink exponiert** (`Sink.namespace`; `HindsightSink` → Bank, `FakeSink` → `""`; `""` = kein Sub-Ziel, NOT NULL wegen PK-Uniqueness). Generische Engine + `cli.py` unverändert (Bank steckt im Sink-Objekt). Code: `sink/{cursor,base,hindsight,runner}` + Tests. Commit `24e8d8a`.

**`radar`-Sink (News-Radar-Intake) — ✅ gebaut (2026-09-29), erster echter Sync steht aus (Thimo):**
- ✅ **Zweiter Provider, anderes Zielmodell.** Der News-Radar (`~/PycharmProjects/radar`,
  `radar mcp`) schlägt aus Thimos **eigenen** Turns neue Fragen vor und nimmt sie unter
  `POST <base_url>/intake` an (Bearer = `intake.key` des Radars, **nicht** der MCP-Key; Body
  `{"turns": [{id, role, content, ts}]}`; bekannte `id` wird übersprungen; 400 = ganze Lieferung
  abgelehnt, 401 = Key, 500 = nochmal senden). Radar-Seite: Commit `dc40a69` — liegt dort auf
  Branch `claude/llm-question-suggestions-acf2a9`, **nicht auf deren `main`** (Stand 2026-09-29).
- ✅ **Seam verschoben (klein):** hat ein Sink eine eigene `render(branch, tags)`, nimmt der
  `SinkRunner` diese statt `render_branch`; `upsert` bekommt, was `render` liefert. Hindsight-Pfad
  unverändert (neuer Charakterisierungstest mit gestubbtem `urlopen`, per Mutation geprüft).
  `RadarSink.render` = die `role == "user"`-Events des Branches als Dicts (`id` = Content-Hash,
  `ts` ISO 8601), **ohne Anhänge**; `upsert` POSTet sie, überspringt eine leere Liste, wirft bei Fehler → Runner
  merkt das Dokument für den nächsten Sync vor. `namespace` = `bank` (benennt nur den Cursor).
- ✅ **Nur eigene Worte (Entscheidung Thimo, 2026-09-29):** Anhänge sind auch `role == "user"`-Events
  (`meta.attachment`, claude-chat 82 + claude-code 18 im Korpus — 2 % der User-Turns, aber 33 % der
  Zeichen) und gehen **nicht** an den Radar. Hermes-Anhänge stehen inline im User-Turn und lassen
  sich nicht trennen; sie bleiben drin.
- ✅ **Lokal gegen den echten Radar-Handler verifiziert** (Code aus `dc40a69` per `git archive`
  in den Scratchpad, frischer Store, Kopie von `knowledge/spine-new.db`): 736 Konversationen /
  806 Branches → 793 Lieferungen (13 Perplexity-Konversationen ohne User-Turn), **5164 eigene
  User-Turns = 5164 Zeilen `statement_queue`**, 0 Anhänge, 0 Nicht-User-Turns; 744 geteilte
  Präfix-Turns als „known" übersprungen. Resync = No-op, `--replay` = 0 neu; falscher Key →
  723 × 401, rc 2, alle auf der Retry-Liste, nächster Sync mit richtigem Key liefert genau die nach.
- ⏳ **Offen:** Erster echter Sync gegen den Mini:
  `[[sink]] name="radar"` in `spine.toml` mit echtem `intake.key`; Radar-`mcp_host` darf nicht
  `127.0.0.1` sein, wenn die Pipeline nicht auf dem Mini läuft. Wöchentlich **vor Montag 07:00**
  syncen (dann läuft `run` des Radars).

Code: `spine/sink/radar.py` + `SINK_BUILDERS`-Zeile + Hook in `sink/runner.py` + `tests/test_sink_radar.py`
+ Ergänzungen in `tests/test_sink_runner.py`; Doku `docs/extending.md`, `docs/architecture.md`,
README, `spine.toml.example`. **358 Tests grün.**

## Doku-Karte
- **`README.md`** (Repo-Root) — Einstieg: Überblick, Architektur-Diagramm, Komponenten-Tabelle, Quickstart, Doku-Karte. (Englisch)
- `docs/architecture.md` — **Komponenten-/Kommunikationsmodell**: Lineage-Modell, beide Engines (ingest + SinkRunner), Invarianten & Gotchas. (Englisch)
- `docs/extending.md` — **wie man einen Normalizer / einen Sink hinzufügt** (Protokolle, Registry, Fallstricke). (Englisch)
- `docs/claude-chat-import.md` — **Run-Guide claude.ai-Web-Chats**: Export per Browser-Konsole (`tools/claude_chat_export.js`) → ingest. (Englisch)
- `docs/specs/2026-06-03-knowledge-pipeline-design.md` — **Architektur-Spec** (Ziele B+C, Prinzipien, Roadmap).
- `docs/specs/2026-06-05-read-only-memory-gateway.md` — **Read-Gateway-Design** (MCP write-suppress; neue Architektur-Komponente).
- `docs/specs/2026-06-05-phase1-spine-design.md` — **Phase-1-Spine-Design** (Schema, SSOT, Idempotenz/Fork, Normalizer, Export/Import). *Identitäts-/Projektions-Teile (§4/5/6/12) durch das Phase-2-Lineage-Design amendiert.*
- `docs/specs/2026-06-06-phase2-lineage-sink-design.md` — **Phase-2-Design** (Lineage-Modell/Hash-Kette, every-fork-wins, minimale NFC-Normalisierung, HindsightSink/Replay; amendiert Phase-1-Identität/Projektion).
- `docs/specs/2026-06-06-basics-normalizer-sink-design.md` — **Basics-Design** (Ingestion-Contract: `RawEvent`+`key`/`parent_key`, `build_events`-Resolver, Splitting/Trees/Full-Docs; Sink-Cleanup; SSOT-Schema „hohe Hürde, kein Tabu").
- `docs/plans/2026-06-05-phase1-spine.md` — ausgeführter Phase-1-Plan (15 Tasks, TDD).
- `docs/plans/2026-06-06-phase2-lineage-sink.md` — **Phase-2-Plan** (Part A Lineage-Rework, Part B HindsightSink, TDD; **ausgeführt**, 69 Tests grün).
- `docs/plans/2026-06-06-basics-normalizer-sink.md` — **Basics-Plan** (5 Tasks, TDD, subagent-driven; **ausgeführt**, 80 Tests grün).
- `spine/` — **Spine-Code** (`schema`, `log`, `normalizer/`, `ingest`, `export`, `cli`, `sink/`) + `tests/` (**80 grün**).
- `docs/plans/2026-06-04-phase0-hindsight-spike.md` — ausgeführter Spike-Plan.
- `spike/RESULTS.md` — Spike-Ergebnisse + alle hart erkämpften Lektionen.
- `docs/knowledge-pipeline-concept.md` — Ursprungskonzept.
- Auto-Memory: `project_hindsight_extraction_llm_config.md`, `project_hermes_recall_only_mode.md` (LLM-/Hermes-Betriebswissen) + `feedback_*` (Arbeitsweise-Prefs). **Wurden ins knowledge-pipeline-Projekt-Memory kopiert** → laden im cwd `~/PycharmProjects/knowledge-pipeline` automatisch. *(Duplikat: Originale liegen weiter im `backup_mac`-Memory; bei späteren Pref-Änderungen divergieren beide — ggf. konsolidieren oder Arbeitsweise-Prefs in globale `~/.claude/CLAUDE.md` heben.)*

## Umgebung (Stand, für Wiedereinstieg)
- **Runtime:** Apple Container (Build via **Podman** → `podman save --format oci-archive` → `container image load`, weil Apple-Container-Build-DNS buggy).
- **Hindsight:** `ghcr.io/vectorize-io/hindsight:latest`. API gepublished auf **`192.0.2.10:8989`** (intern 8888; 8989 wegen SearXNG-Konflikt auf Host). UI 9999 loopback. embedded pg0. Embedder/Reranker `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`. Bank: **`knowledge`**.
- **LLM (Extraktion):** Provider `litellmrouter`; `extra_body:{chat_template_kwargs:{enable_thinking:false}}` **in `litellm_params`** (nicht global — LiteLLM verschluckt sonst eine Ebene). Global = thinking-off, optional reflect-Override = thinking-on. Werte aus `.env`, per `-e` (nicht `--env-file` → JSON-Quotes). Modell aktuell remote „ExampleLLM" (Qwen3.6); Produktion: lokal geplant.
- **Auth:** Hindsight-REST via `HINDSIGHT_API_TENANT_EXTENSION` + `HINDSIGHT_API_TENANT_API_KEY` (Bearer; partitioniert Daten NICHT). Dashboard: `HINDSIGHT_CP_ACCESS_KEY` + `HINDSIGHT_CP_DATAPLANE_API_KEY`. Clients senden `Authorization: Bearer`.
- **Hermes:** NousResearch, `local_external`, `HINDSIGHT_API_URL=http://192.0.2.10:8989` (Host-Adresse bewusst behalten — interner Weg lohnt nicht, kein Alias in Apple Container). `memory_mode: hybrid` (**`context` feuert in dieser Version keinen Recall** — Befund!), `auto_retain:false`. `hindsight-client` ins Image-venv `/opt/hermes/.venv` gebacken (Overlay `localhost/hermes`). Hermes-Key via `HINDSIGHT_API_KEY`.
- **Deploy-Skripte liegen NICHT im Repo** (auf dem Mini / Container-Setup-Dir) → sollen nach `deploy/` versioniert werden (offener Punkt).

## Nächste Schritte (Auswahl für die neue Session)
**Eine Runde „kleine Features" ✅ erledigt (2026-06-08):** Config-getriebene Import-/Sync-Ergonomie (s. Block oben) — ChatGPT-Ordner-Auto-Detect, `spine.toml` + Ein-Kommando-`ingest`/`sync`/`run`, Sync-Fortschritt — **auf `main` + Forgejo** (`1f4830f`). Nachtrag Sync-Cursor pro `(provider, namespace)` (`24e8d8a`) **auf `main` + Forgejo gemergt**. **Flat-Layout (2026-06-08):** Paket von `src/spine/` nach `spine/` ins Repo-Root verschoben (kein `src/`-Layout mehr); pytest `pythonpath=["."]`. `python -m spine …` läuft jetzt direkt aus dem Repo-Root (kein `cd src`, kein Install) → `spine.db`/`spine.toml` landen dort, wo man es ausführt. Begründung: kein pip-Package geplant (läuft nur im eigenen Container), src-Layout-Nutzen (Test-gegen-Installiertes) wurde eh nicht gezogen. Reversibel, falls später doch Packaging gewünscht. **Nachtrag:** es gibt inzwischen doch einen `spine`-Console-Entry-Point (`[project.scripts]` in `pyproject.toml`), greift ab `pip install` — `python -m spine` läuft weiterhin. **Verbleibender Kandidaten-Pool für weitere kleine Features:** „Offene Tuning-/Aufräumpunkte (klein)" unten + Deploy-/-Layout versionieren (#5). *Danach* MCP-Write (s. nächster Absatz).

**MCP-Write / Live-Ingest — DESIGN finalisiert, BAU VERTAGT hinter Bulk-Inkrementell** (2026-06-15):
Strategischer Pivot vom OAuth/Public-Design (`docs/specs/2026-06-07-mcp-write-ingest-design.md`,
jetzt DEPRECATED) zu **local-first + Bearer + LAN/VPN** auf dem Mini — Spec
`docs/specs/2026-06-15-write-mcp-design.md` (approved-pending-review). Erkenntnis dieser Session:
**Bulk ist der bessere Langzeit-Routinepfad für Quellen mit Export** (Fidelity, echte Zeitstempel,
kein Drift) → daher zuerst Bulk-inkrementell (oben, ✅), dann Write-MCP. Bleibende Nische des
Write-MCP = **export-lose Clients** (OpenWebUI etc.) + selektive Sofort-Saves. **Wiedereinstieg:**
`writing-plans` für die Write-MCP-Spec → §15-Ground-Truth-Checks (FastMCP Bearer/Header, Desktop
Developer-Config) → TDD-Bau.

**(1) ChatGPT-Bulk-Import ✅ erledigt (s. „Wo wir stehen"). Weitere Optionen: (2)/(3)/(4)/(5).**
1. ~~**ChatGPT-Normalizer (Bulk-Import)**~~ — ✅ **ABGESCHLOSSEN (2026-06-06):** `spine/normalizer/chatgpt.py` + Registry-Zeile; Anker=`conversation_id`, Filter user+sichtbare-Assistant, Trunk=ältester (`create_time`), Splitting/Forks/Multi-Root an synthetischen Fixtures + **realem Export ground-truth-verifiziert** (40 Konversationen / 44 Branches / 3 Fork-Punkte). Keine Spine-Änderung. Spec `docs/specs/2026-06-06-chatgpt-normalizer-design.md`, Plan `docs/plans/2026-06-06-chatgpt-normalizer.md`. *Offen: realen Export löschen; ggf. `_iter_files`-Glob auf `.json` (heute: direkt auf die Datei zeigen).*
2. **Read-only Memory-Gateway** *(Kern-Feature B: Memory für Claude/OpenWebUI lesbar machen)* — Entscheidung getroffen: **Approach A** (per-Brain MCP-Read-Facade; default-forward + Write-Denylist + Drift-Guard; lokal-first, nginx-frontable). **Vereinfacht (2026-06-10):** für eigene/lokale Clients reicht **README + client-seitige Tool-Restriction** (OpenWebUI: `retain`/`sync-retain` deaktivieren); Proxy/Approach A erst bei **externer** Exposition. *Caveat: Convenience, nicht erzwungenes Single-Writer; Claude-per-Tool-Toggle verifizieren.* Siehe Spec §„Vereinfachung (2026-06-10)" + §„Entscheidung & Konvergenz".
3. **Honcho als zweiter Sink** *(Kern-Feature C output-seitig)* — gleicher Log, zweite Projektion, vergleichen. **Achtung:** anderes Memory-Modell (Sessions/Messages) → verschiebt den render→ein-Blob→replace-Seam (**kein** „1-Zeilen-Provider"; s. `extending.md`). Ein Stück ist schon verschoben: optionales `Sink.render(branch, tags)` (seit dem `radar`-Sink, 2026-09-29) — Honcho-Sessions mit serverseitigen IDs brauchen evtl. mehr. #1 liefert mehr Daten dafür.
4. **per-Step-LLM-Tuning** *(eigener Zyklus)* — retain/consolidation thinking-off, reflect thinking-on; offene Frage: bricht reflect-Reasoning den JSON-Output? Memory `project_hindsight_extraction_llm_config`.
5. **Deploy/-Layout** im Repo versionieren (Hindsight-/Hermes-Startscripts, Dockerfile, `.env.example`).

## Offene Tuning-/Aufräumpunkte (klein)
- `context`-Mode nach Hermes-Updates erneut testen (wäre strikt-read-only ohne Write-Tool).
- per-Step-LLM: reflect-Override testen (bricht Reasoning den JSON-Output? Falls ja → reflect auf thinking-off).
- Extraktion normalisiert nach Englisch — ggf. via Mission/Extraktionssprache steuern.
- `/opt/data/pylibs` (leerer Altlast-Ordner im `hermes_data`-Volume) löschen.
- **claude-code: `artifact_exts` über `spine.toml` exponieren** — aktuell nur Konstruktor-Seam (`ClaudeCodeNormalizer(artifact_exts=…)`, Default `.md`); volle Config-Verdrahtung berührt das Config-Schema → kleine Folgearbeit.
- **claude-code Attachment-Guard `_looks_binary` tunen** — über-blockt langen whitespace-armen Text (minified JSON/CSV), unter-blockt kurzes/zeilen-gewrapptes Base64. Latent (0 im Korpus, Bilder=v2); Mitigation = Text-Endungs-Allowlist vor dem Sniff.
- **No-Config-`DEFAULT_DB` ist cwd-relativ** (`knowledge/spine.db`); `EventLog` legt das Verzeichnis still an → Phantom-Leer-DB bei falschem cwd. Dokumentiert (aus Repo-Root ausführen); ggf. an Repo-Root verankern. (Config-`db` ist bereits an die Config-Datei verankert.)

## Wichtigste Arbeitsweise-Lektion aus Phase 0
Hermes (und Agenten generell) **rationalisieren/„lügen" über ihre eigene Funktion.**
Verifikation **immer** an Ground Truth (Hindsight-Logs `recall`+Statuscode, Bank-`fact_count`),
**nie** an der Chat-Antwort. Canary-Tests: Wert rotieren, nur via curl seeden, nie im Chat tippen
(built-in Memory kontaminiert sonst).
