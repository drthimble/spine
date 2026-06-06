# Phase 0 Spike — Ergebnisse (Stand 2026-06-04)

Status: **ABGESCHLOSSEN — alle Kriterien grün.** Kriterien 1, 2, Multilingual + **Kriterium 3 (Hermes recall-only, recreate-fest) bewiesen.** Decision Gate: **Freigabe für Phase 1 (Spine).**

## Umgebung
- Runtime: **Apple Container** (nicht Docker). Image: `ghcr.io/vectorize-io/hindsight:latest`.
- Hindsight-API auf **`192.0.2.10:8989`** (intern 8888 → wegen SearXNG auf 8989 gepublished). UI 9999 nur loopback.
- Storage: embedded pg0. Embedder/Reranker: **`BAAI/bge-m3`** (1024 Dim) + **`BAAI/bge-reranker-v2-m3`** (multilingual, in-process).
- Extraktions-LLM (Spike): remote Gateway „ExampleLLM" = **Qwen3.6 mit Reasoning** (OpenAI-kompatibel, Bearer-Token). *Produktion: lokal geplant.*
- Bank: `knowledge`. Basis-URL in der Shell: `export HINDSIGHT_BASE=http://192.0.2.10:8989`.

## Kriterium 1 — Bank extern beschreibbar ✅
- `retain` von außen (curl) → **HTTP 200**, `items_count:5`. Bank wird bei erstem `retain` automatisch angelegt.

## Kriterium 2 — REST-Interface dokumentiert ✅
- **retain:** `POST /v1/default/banks/{bank}/memories`
  Body: `{"async":false,"items":[{"content":"...","context?":"...","document_id?":"...","timestamp?":"ISO","tags?":[]}]}`
  `async:false` = synchron (wartet auf Fakten-Extraktion). `document_id` = unser `conversation_id`, `timestamp` = unser `ts`.
- **recall:** `POST /v1/default/banks/{bank}/memories/recall`
  Body: `{"query":"...","budget":"low|mid|high","types?":["world","experience","observation"]}`. **Treffer in `.results[].text`** (nicht `.facts`!). Default-Typen: world+experience.
- **list:** `GET /v1/default/banks/{bank}/memories/list` (→ `.items[]`). **stats:** `GET .../stats` (→ `.fact_count`). **bank löschen:** `DELETE /v1/default/banks/{bank}`.
- Keine API-Auth auf der Hindsight-Seite.

## Multilingual de+en ✅
- Mit `bge-m3`: cross-linguale Recall funktioniert — Top-1-Treffer korrekt in **beiden** Richtungen (en-Query→de-Fakt, de-Query→en-Fakt).

## ⚠️ Der LLM-Blocker und der Fix (wichtigster Befund)
Reasoning-Modell leakt Thinking → `LiteLLM returned invalid JSON` → `retain` 500 (output_tokens ~2400/Fakt).

- **Funktioniert NICHT:** globales `HINDSIGHT_API_LLM_EXTRA_BODY={"chat_template_kwargs":{"enable_thinking":false}}` — LiteLLM verschluckt beim openai-Provider eine `extra_body`-Ebene (LiteLLM #4769/#18039). Der Param erreicht den Gateway nicht.
- **Funktioniert (HTTP 200, ~160 Tokens/Fakt):** Provider **`litellmrouter`** + `HINDSIGHT_API_LLM_LITELLMROUTER_CONFIG`, mit `extra_body` **in den `litellm_params`** der `model_list` (`model_name` MUSS `"default"`):
  ```
  {"model_list":[{"model_name":"default","litellm_params":{"model":"openai/ExampleLLM","api_base":"<LLM_BASE>","api_key":"<TOKEN>","extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}}]}
  ```
- **Übergabe:** per `-e '...'` (Single-Quotes) an `container run` — **NICHT** `--env-file` (Apple-Container-env-file frisst die Double-Quotes → JSONDecodeError beim Start).
- **Geplantes Tuning (Phase 1):** Thinking nur für JSON-Schritte aus — per-step `HINDSIGHT_API_RETAIN_LLM_LITELLMROUTER_CONFIG` (+ vermutlich `..._CONSOLIDATION_LLM_...`); `..._REFLECT_LLM_...` (Synthese/Freitext) Reasoning AN. Vorher Output-Format je Phase prüfen. (Siehe Memory `project_hindsight_extraction_llm_config`.)

## Hindsight-Verhalten (Befunde)
- Speichert **extrahierte Fakten**, nicht Roh-Text. Pro Input ~2 Memories: `observation` (reine Aussage) + `experience` (mit Entities/`Involving`). → 5 Inputs = 10 Memories.
- Extraktion **normalisiert nach Englisch** (auch dt. Inputs). Embeddings bleiben multilingual → Recall ok. Steuerung später via Mission/Extraktionssprache.
- **Keine Dedup** auf Input-Ebene → Idempotenz gehört in die Pipeline (bestätigt content-hash-`id` + per-Sink-Offset im Design).

## Kriterium 3 — Hermes recall-only ✅ (recreate-fest bewiesen)
- **Read-Pfad über das Plugin BEWIESEN:** Hermes recallt die extern geseedeten Fakten (Canary-Test: eindeutiger Wert nur in der Bank → Hermes nennt ihn → unkonfundiert, da built-in Memory ihn nicht kennen kann). In `container logs hindsight` erscheint beim Turn ein `…/memories/recall`.
- **Kein Write BEWIESEN (empirisch, am Bank-Inhalt):** Bank gewiped → 1 Eintrag → abgefragt → Hermes zum Schreiben aufgefordert + Konversation → **`fact_count` unverändert**. Deckt auch den **Mirror-Pfad** (Stolperstein B) ab — Hermes schreibt nichts, auch nicht via built-in-Memory-Spiegelung.
- **Striktes read-only via `context`:** `{"auto_retain":false,"auto_recall":true,"memory_mode":"context"}`. `context` = Auto-Injektion, **keine Tools** → kein `hindsight_retain`-Schreib-Tool exponiert. **→ Reverse-Proxy NICHT nötig.** (Wichtig: `tools`/`hybrid` exponieren das Schreib-Tool — nur `context` ist strikt.)
  - *Hinweis:* Ein früherer „context feuert nicht"-Test war **konfundiert** (Client/venv/Config noch kaputt). Nach dem Packaging-Fix zündet `context` sauber.
  - *Hinweis:* Die Selbst-Auskunft des Agenten („read-only Volume gemountet" o. Ä.) ist **konfabuliert** — Hermes spricht HTTP, mountet die Bank nicht. Die echte Enforcement ist „kein Schreib-Tool in context". Verifikation immer am **Bank-Count/Logs**, nicht an der Agenten-Aussage.
- **Hermes-Config (Verbindung):** Env `HINDSIGHT_MODE=local_external`, `HINDSIGHT_BANK_ID=knowledge`, `HINDSIGHT_API_URL=http://192.0.2.10:8989` — **`http://` Pflicht** (Plugin-HTTP-Client ist strikt; `curl` verschleierte das). Provider aktivieren: `memory.provider: hindsight` (`config.yaml`). `recall_types` Default = `observation` (für breite Recall `"observation,world,experience"`).

## Gelöst: `hindsight-client`-Packaging (recreate-fest)
Der Client gehört in **`/opt/hermes/.venv`** (dort läuft Hermes — *nicht* `/usr/bin/python`; das war der Irrweg). Im Image gebacken über die **Cross-Runtime-Brücke**, weil Apple Containers Build-DNS buggy ist ([#148](https://github.com/apple/container/issues/148)/[#402](https://github.com/apple/container/issues/402)):
1. **Build mit Podman** (funktionierendes Build-DNS): `./hermes/Dockerfile` = `FROM docker.io/nousresearch/hermes-agent:latest` + `RUN uv pip install --python /opt/hermes/.venv/bin/python3 "hindsight-client>=0.4.22"`.
2. **`podman save --format oci-archive`** → **`container image load --input`** (Apple Container teilt die Image-Library nicht mit Podman/Docker → Tar-Brücke).
3. Startscript darf weiter `rm`+`run` (Security-Prinzip bleibt) — der Client steckt im Image, überlebt jeden Recreate.
- Verifikation: `container exec hermes /opt/hermes/.venv/bin/python3 -c 'import hindsight_client'` → ok.

## Decision Gate ✅
Alle Kriterien grün, Hermes recall-only recreate-fest. **Freigabe für Phase 1 (Spine).** Kein Fencing/Proxy nötig (context erzwingt kein-Write-Tool; Mirror-Pfad empirisch inaktiv). Offene Tuning-Punkte für später: per-Step-LLM (Reasoning für reflect, JSON-Modelle für retain/consolidation — siehe Memory `project_hindsight_extraction_llm_config`); Extraktions-Sprache (Englisch-Normalisierung); `recall_types` je nach Recall-Qualität.

## Phase-2-Verifikation (2026-06-06) — Replace-mode + Sink-e2e ✅
Gegen die **gepinnte `:latest`-Instanz** (`192.0.2.10:8989`, Wegwerf-Bank `kp_e2e`, **Bearer-Auth**), an **Ground Truth** (`/documents`, `recall`) — nicht an Chat-Antworten:
- **Replace-on-`document_id` BESTÄTIGT (war Design-Annahme, jetzt bewiesen):** retain `probe1`="31. Maerz" → re-retain `probe1`="15. April" → `/documents` zeigt **ein** Dokument (`total:1`, `created_at` < `updated_at` = in-place-Update), `original_text`=April, `recall` liefert **nur** April. Kein Append, kein Doppel. → trägt die ganze Phase-2-Architektur.
- **Sink-e2e:** `spine sync --replay` der 3 Fixtures (base/-2/-3) → **2 Branch-Dokumente**: Trunk `perplexity:bfaa…f952` (12 memory units) + Fork `…#cc62ca6c9d25f58f` (10 units). `recall` (24 Treffer) liefert **beide** document_ids (Trunk ×12, Fork ×10) → **every-fork-wins live bestätigt** (divergenter Branch erhalten, nicht überschrieben). Bank danach gelöscht (`deleted_count:43`).
- **API-Drift ggü. Spike (für künftige Sessions):** Auth jetzt **Pflicht** (`Authorization: Bearer <HINDSIGHT_API_TENANT_API_KEY>`). `GET …/memories/stats` + `…/memories/list` existieren **nicht mehr** (kollidieren mit `GET …/memories/{memory_id}` → „Invalid memory_id"). Stattdessen: **`GET …/banks/{bank}/documents`** (→ `items[].{id, memory_unit_count, text_length}`, `total`) und **`…/documents/{document_id}`** (→ `original_text`, `nodes_by_fact_type`). `POST …/memories` (retain), `POST …/memories/recall`, `DELETE …/banks/{bank}` unverändert.
