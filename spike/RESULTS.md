# Phase 0 Spike — Ergebnisse (Stand 2026-06-04)

Status: **Kriterien 1, 2, Multilingual = grün. Kriterium 3 (Hermes) = Read-Pfad auf HTTP-Ebene bewiesen, Plugin-Anbindung blockiert durch `hindsight-client`-Packaging.** Architektur validiert; Rest ist Last-Mile-Packaging.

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

## Kriterium 3 — Hermes recall-only (teilweise)
- **Read-Pfad auf HTTP-Ebene BEWIESEN:** In-Container-`curl` aus dem Hermes-Container gegen `…/memories/recall` liefert unsere Fakten. Bank von Hermes aus erreichbar, `fact_count:10`.
- **Hermes-Config:**
  - Env: `HINDSIGHT_MODE=local_external`, `HINDSIGHT_BANK_ID=knowledge`, `HINDSIGHT_API_URL=http://192.0.2.10:8989` — **`http://` ist Pflicht** (Plugin-HTTP-Client ist strikt; `curl` ergänzt es automatisch und verschleierte das).
  - Recall-only via Config-Datei `$HERMES_HOME/hindsight/config.json`: `{"auto_retain":false,"auto_recall":true,"memory_mode":"context"}`. (`context` = Auto-Injektion, KEINE Tools → kein Schreib-Tool exponiert.)
  - Provider aktivieren: `memory.provider: hindsight` in `config.yaml` (via `hermes memory setup` oder direkt). Env allein aktiviert nicht.
- **OFFENER BLOCKER — `hindsight-client`-Packaging:** Das Plugin sucht den Client am **System-Python** (`/usr/bin/python`); der Wizard installiert ihn nur ins **venv**. Manuelle Installation scheitert mehrfach:
  - Kein `pip` im Image (nur `uv`).
  - `/usr/bin/python` = externally-managed (PEP 668) → braucht `--break-system-packages`.
  - **Build-time install** scheitert an **Apple-Container-Build-DNS-Bug** ([apple/container #148](https://github.com/apple/container/issues/148), [#402](https://github.com/apple/container/issues/402)) → pypi nicht erreichbar im Build.
  - **Runtime-install ins Volume** scheitert an **virtiofs `os error 117` (stale file handle)** bei uv's Viel-Datei-Install (auch mit `--link-mode=copy`).
- **Noch NICHT verifiziert:** Hermes-Recall *über das Plugin* im Chat; Kein-Eigen-Write (Mirror-Pfad) per Bank-Count vorher/nachher.

## NÄCHSTE SESSION — hier starten
**Ziel: `hindsight-client` ins Image-Layer backen (löst Build-DNS *und* virtiofs-ESTALE auf einmal):**
1. Wheels **zur Laufzeit** holen (Netz geht im laufenden Container): in einem laufenden Container `uv pip download hindsight-client -d /pfad` bzw. auf den Host/ein Volume.
2. Dockerfile: `COPY wheels /wheels` + `RUN uv pip install --python /usr/bin/python --break-system-packages --no-index --find-links /wheels "hindsight-client>=0.4.22"` → landet im Image-Layer (kein virtiofs, kein Build-Netz nötig).
3. Hermes aus diesem Image starten (Startscript darf weiter `rm`+`run`), dann **Kriterium 3 abschließen:**
   - Chat: „Welche Datenbank nutzt das Knowledge-Pipeline-Projekt?" → SQLite?
   - Bank-Count vorher/nachher (`…/stats` `.fact_count`) + `container logs -f hindsight` → **kein** `retain`/`POST …/memories` von Hermes = recall-only bestätigt (Mirror-Pfad inaktiv).

## Decision Gate
Architektur validiert (1+2+Multilingual + Hermes liest die geteilte Bank auf HTTP-Ebene). **Freigabe für Phase 1 (Spine) sobald Kriterium 3 über das Plugin bestätigt ist.** Falls Kriterium-3-Check Pollution zeigt → Fencing-Entscheidung vor Phase 1.
