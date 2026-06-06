# Projekt-Status & Wiedereinstieg (Stand 2026-06-06)

> **Neue Session startet hier.** Dieses Dokument ist der Anker: Wo stehen wir, was ist
> entschieden, was kommt als Nächstes. Repo: `~/PycharmProjects/knowledge-pipeline`,
> Branch `main` (Phase 0 + Phase 1 gemergt; auf Forgejo `tcgoellnitz/knowledge-pipeline`).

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
- ✅ **Perplexity-Normalizer** im per-Format-Package `src/spine/normalizer/` (`detect`, Runden-Split, Citation-Inlining, `document_id`-Anker = normalisierte erste Runde). Neue Formate = neues Modul + Registry-Eintrag.
- ✅ Idempotenter **Ingest-Kern** (Validation-Gate, Pro-Datei-Atomarität), JSONL-**Export + Import** (Round-Trip-Restore: export→edit→import in frische DB = einzige Lösch-/Korrektur-Schiene bei append-only), CLI `ingest`/`export`/`import`/`stats`.
- ✅ **50 Tests** grün, **stdlib-only** Runtime. Code: `src/spine/`.

Details: Spec `docs/specs/2026-06-05-phase1-spine-design.md`, Plan `docs/plans/2026-06-05-phase1-spine.md`.

**Phase 2 (Lineage-Modell + HindsightSink) — ✅ ABGESCHLOSSEN (2026-06-06): 68 Tests grün, Final-Review ✅, e2e auf dem Mini grün (Replace-mode + every-fork-wins live bewiesen):**
- ✅ **every-fork-wins** als Speichermodell (latest-wins → optionale Sink-Config später; SSOT kann beides).
- ✅ **Phase-1-Schema-Rework:** `seq` → `prev_id` (**Hash-Kette** als Identität; löst latente Baum-Korruption bei Fork-Erhaltung — Diamond-Fall). `document_id`-Anker bleibt erste Runde, aber **minimale Normalisierung** (Deko-strip + **NFC**, kein casefold/alnum/whitespace-strip).
- ✅ **Hindsight-Ground-Truth verifiziert** (offizielle Docs, nicht mehr Annahme): `document_id` = idempotenter **Replace**-Upsert; ganze Konversation als *ein* Item. Recency-Cursor + Replace **kombinieren**.
- ✅ **Sink:** Per-Sink-Offset → pro geänderter Konversation Branches (Blatt-Pfade) enumerieren → je Branch ein Replace-Upsert unter *fork-doc-id* (fork-point-verankert, Suffix via Lineage-`id`, **nicht** in `events` gespeichert — at-sink abgeleitet). Replay = Sink ab Offset 0. **e2e auf dem Mini** verifiziert Replace-mode auf der gepinnten Version.

- ✅ **e2e auf dem Mini verifiziert (Task B7, 2026-06-06):** Replace-on-`document_id` (war Annahme, jetzt an Ground Truth bewiesen) + `sync --replay` der 3 Fixtures → Trunk- **und** Fork-Dokument in der Bank, `recall` liefert beide → every-fork-wins live. Wegwerf-Bank `kp_e2e` danach gelöscht. Details + **API-Drift** (Auth jetzt Pflicht; `stats`/`list` weg → `…/documents` nutzen): `spike/RESULTS.md` §Phase-2-Verifikation.

- ✅ **Sink-Refactor (sauberer base/provider-Split):** `sink/base.py` (`Sink`-Protocol, `SinkDocument`, `FakeSink`) + `sink/runner.py` (`SinkRunner`-Engine, generisch) + `cursor`/`branches`/`render` (alle provider-neutral) + **Provider** `sink/hindsight.py` (`HindsightSink`) + `SINK_BUILDERS`-Registry; CLI `--provider`. Ein **gleich-geformter** zweiter Sink (replace-on-`document_id`) = neue `sink/<provider>.py` + 1 Registry-Zeile, kein Eingriff in Generisches — *verifiziert nur gegen `FakeSink`* (selbst replace-on-`document_id`). Ein **anderes Memory-Modell** (Honcho: Sessions/Messages) wird den render→ein-Blob→replace-Seam verschieben (s. `docs/extending.md`); nicht „generisch verifiziert". Dead-Code raus (`idx_lineage`, render-Guards).

Code: `src/spine/sink/` (`base`, `runner`, `cursor`, `branches`, `render`, `hindsight` + `__init__`-Registry) + CLI `sync --provider --replay`. Commits `dd8f79d`..`1c3c552` (Bau + e2e + Refactor + Cleanup; **69 Tests grün**). Details: **Spec `docs/specs/2026-06-06-phase2-lineage-sink-design.md`** (amendiert die Identitäts-/Projektions-Teile des Phase-1-Specs). **Plan: `docs/plans/2026-06-06-phase2-lineage-sink.md`** (Part A Lineage-Rework A1–A8, Part B Sink B1–B8, TDD).

## Doku-Karte
- **`README.md`** (Repo-Root) — Einstieg: Überblick, Architektur-Diagramm, Komponenten-Tabelle, Quickstart, Doku-Karte. (Englisch)
- `docs/architecture.md` — **Komponenten-/Kommunikationsmodell**: Lineage-Modell, beide Engines (ingest + SinkRunner), Invarianten & Gotchas. (Englisch)
- `docs/extending.md` — **wie man einen Normalizer / einen Sink hinzufügt** (Protokolle, Registry, Fallstricke). (Englisch)
- `docs/specs/2026-06-03-knowledge-pipeline-design.md` — **Architektur-Spec** (Ziele B+C, Prinzipien, Roadmap).
- `docs/specs/2026-06-05-read-only-memory-gateway.md` — **Read-Gateway-Design** (MCP write-suppress; neue Architektur-Komponente).
- `docs/specs/2026-06-05-phase1-spine-design.md` — **Phase-1-Spine-Design** (Schema, SSOT, Idempotenz/Fork, Normalizer, Export/Import). *Identitäts-/Projektions-Teile (§4/5/6/12) durch das Phase-2-Lineage-Design amendiert.*
- `docs/specs/2026-06-06-phase2-lineage-sink-design.md` — **Phase-2-Design** (Lineage-Modell/Hash-Kette, every-fork-wins, minimale NFC-Normalisierung, HindsightSink/Replay; amendiert Phase-1-Identität/Projektion).
- `docs/plans/2026-06-05-phase1-spine.md` — ausgeführter Phase-1-Plan (15 Tasks, TDD).
- `docs/plans/2026-06-06-phase2-lineage-sink.md` — **Phase-2-Plan** (Part A Lineage-Rework, Part B HindsightSink, TDD; **ausgeführt**, 69 Tests grün).
- `src/spine/` — **Spine-Code** (`schema`, `log`, `normalizer/`, `ingest`, `export`, `cli`, `sink/`) + `tests/` (**69 grün**).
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
1. **Phase 2 ✅ erledigt** (Lineage-Rework + HindsightSink + e2e, s.o.). **Nächster Haupt-Track-Kandidat: per-Step-LLM-Tuning** *(eigener Zyklus)* — retain/consolidation thinking-off, reflect thinking-on; offene Frage: bricht reflect-Reasoning den JSON-Output? Memory `project_hindsight_extraction_llm_config`. Danach **Phase 3 — Honcho als zweiter Sink** (gleicher Log, zweite Projektion; vergleichen). Der Sink-Seam (`HindsightSink`) ist dünn genug, dass ein `HonchoSink` daneben passt.
2. **Read-only Memory-Gateway** *(jetzt Teil der Architektur)*: MCP-write-suppress vor den Brains. Eigener Design→Bau-Zyklus. Siehe `docs/specs/2026-06-05-read-only-memory-gateway.md`. Bau erst nötig, wenn Memory-Read nach außen exponiert wird (Phase 4-ish), aber **architektonisch gesetzt**.
3. **Deploy/-Layout** im Repo versionieren (Hindsight-/Hermes-Startscripts, Dockerfile, `.env.example`).

## Offene Tuning-/Aufräumpunkte (klein)
- `context`-Mode nach Hermes-Updates erneut testen (wäre strikt-read-only ohne Write-Tool).
- per-Step-LLM: reflect-Override testen (bricht Reasoning den JSON-Output? Falls ja → reflect auf thinking-off).
- Extraktion normalisiert nach Englisch — ggf. via Mission/Extraktionssprache steuern.
- `/opt/data/pylibs` (leerer Altlast-Ordner im `hermes_data`-Volume) löschen.

## Wichtigste Arbeitsweise-Lektion aus Phase 0
Hermes (und Agenten generell) **rationalisieren/„lügen" über ihre eigene Funktion.**
Verifikation **immer** an Ground Truth (Hindsight-Logs `recall`+Statuscode, Bank-`fact_count`),
**nie** an der Chat-Antwort. Canary-Tests: Wert rotieren, nur via curl seeden, nie im Chat tippen
(built-in Memory kontaminiert sonst).
