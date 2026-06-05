# Projekt-Status & Wiedereinstieg (Stand 2026-06-05)

> **Neue Session startet hier.** Dieses Dokument ist der Anker: Wo stehen wir, was ist
> entschieden, was kommt als Nächstes. Repo: `~/PycharmProjects/knowledge-pipeline`,
> Branch `spike/phase0-hindsight` (alles committet; Merge nach `main` optional/offen).

## Wo wir stehen
**Phase 0 (Hindsight-Spike) ist ABGESCHLOSSEN** — die load-bearing Annahme des Projekts
ist *bewiesen*, nicht vermutet:
- ✅ Self-hosted Hindsight als **geteilte Bank**, extern beschreibbar (REST), read-back ok.
- ✅ **Multilingual de+en** (`bge-m3`), cross-lingual Top-1 korrekt.
- ✅ **Hermes recall-only**, recreate-fest, über echten Telegram/Gateway-Kanal, mit Auth.
- ✅ Auth (API-Key) scharf, per-Step-LLM aus `.env`, Container-Cleanup durch.

Details: `spike/RESULTS.md`. Spec: `docs/specs/2026-06-03-knowledge-pipeline-design.md`.
Spike-Plan: `docs/plans/2026-06-04-phase0-hindsight-spike.md`.

## Doku-Karte
- `docs/specs/2026-06-03-knowledge-pipeline-design.md` — **Architektur-Spec** (Ziele B+C, Prinzipien, Roadmap).
- `docs/specs/2026-06-05-read-only-memory-gateway.md` — **Read-Gateway-Design** (MCP write-suppress; neue Architektur-Komponente).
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
1. **Phase 1 — Spine** *(Haupt-Track)*: Brainstorm→Spec→Plan→Bau von Normalizer + kanonischem Event-Schema + **SQLite-Log (SSOT)** + `POST /ingest`. Nutzt das in Phase 0 *verifizierte* Hindsight-Write-Interface (`POST …/banks/{bank}/memories`, `items[]`) für den späteren `HindsightSink`. Idempotenz = content-hash-`id` + per-Sink-Offset (Hindsight dedupliziert NICHT — im Spike bestätigt).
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
