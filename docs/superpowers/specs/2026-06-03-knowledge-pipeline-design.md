# Knowledge Pipeline — Design (Brainstorm-Ergebnis)

> Stand: 2026-06-03. Ergebnis der Brainstorming-Session. Verfeinert das Ausgangskonzept
> (`2026-06-03-knowledge-pipeline-concept.md`) und legt **Phase 0 (Spike)** als nächstes
> Implementierungsziel fest.

## 1. Ziele

Zwei Ziele treiben das Projekt — bestätigt im Brainstorm:

- **B) Cross-Tool-Memory.** Clients (v. a. Hermes Agent) sollen sich an Wissen
  erinnern, das *woanders* besprochen wurde — echtes geteiltes Langzeitgedächtnis.
- **C) Experimentier-Plattform.** Memory-Systeme („Brains") vergleichen können, ohne
  sich festzulegen. **Hindsight ist das primär angestrebte System; Honcho ist das
  Experiment** — kein symmetrischer A/B-Test. Die Architektur behandelt Hindsight
  erstklassig und Honcho als austauschbares Add-on.

Ausdrücklich **nicht** primär: reines Backup (A). Das Event-Sourcing folgt aus B+C,
nicht aus Datenverlust-Angst.

## 2. Leitprinzipien (verfeinert)

1. **Event-Sourcing.** Append-only Log = System of Record. Brains sind wiederaufbaubare
   Projektionen (Replay). **Speicher: SQLite** (insert-only `events`-Tabelle) — nicht
   JSONL. *Begründung (im Brainstorm entschieden):* Die zwei Kernmechanismen
   Idempotenz (`UNIQUE(id)`) und Per-Sink-Offset (Integer-PK) gibt's geschenkt; SQLite
   ist archiv-tauglich und die meistgenutzte DB der Welt; Suche via `LIKE`/FTS5 schlägt
   `grep`. Immutability — die JSONL formatseitig erzwingt — wird via Trigger gegen
   `UPDATE`/`DELETE` hergestellt. Ein `export`-Befehl materialisiert jederzeit JSONL
   (Inspektion/Portabilität/Backup) als *abgeleiteten* Export, nicht als zweite Wahrheit.
2. **Strict single-writer.** Die Pipeline ist der **einzige** Schreiber in die Brains.
   Auch Hermes schreibt *nicht* direkt, sondern emittiert via `POST /ingest`.
   *Begründung (im Brainstorm geschärft):* Ein direkter Hermes-Schreibpfad würde Ziel C
   brechen (direkt geschriebene Memories fehlen beim Replay → A/B-Vergleich lügt) und
   die Durability-Garantie („Log überlebt das Brain") aushebeln. Der Preis für
   indirektes Schreiben ist winzig: ein `POST` statt eines direkten `retain`.
3. **Latenz unkritisch.** Das Gedächtnis ist für **langfristiges, cross-session**
   Wissen. Innerhalb eines Chats trägt der Context ohnehin. Sekunden- bis
   Minuten-Latenz bis zur Recall-Bereitschaft ist akzeptabel → kein Dual-write, die
   Pipeline darf sogar batch-artig sein.
4. **LLM-freier Runtime-Datenpfad — LLM erlaubt zur Build-time.** Der *laufende* Spine
   normalisiert/bewegt rein deterministisch; alle Runtime-LLM-Arbeit lebt in den Brains.
   *Verfeinerung:* Eine LLM darf zur Build-time *neue Parser schreiben* (z. B. für ein
   neues Import-Format). Das Ergebnis ist deterministischer Code, der dann LLM-frei
   läuft. Der Generierungs-Workflow hat ein Sicherheitsgate: Sample + kanonisches Schema
   → LLM schreibt Parser → **deterministische Validierung** (Parser auf Sample laufen
   lassen, Output gegen Schema prüfen) → menschliche Kontrolle → erst dann Registrierung.
   *Nie* ungeprüfter LLM-Output in die SSOT. (v1: Parser von Hand; werkzeuggesteuerte
   Generierung als explizit späteres Feature.)
5. **Local-first.** Alles self-hosted auf dem Mac Mini (Container). LLM = lokaler
   llama-server (OpenAI-kompatibel). Embeddings lädt Hindsight selbst.
6. **Security.** Der Log ist das sensibelste Artefakt — verschlüsseltes Volume, kein
   externes Exposure. *Brains* dürfen read-only intern lesbar sein.
7. **Ingest-Policy pro Quelle (Datenschutz).** Eine Konfigurationsvariable je Quelle
   entscheidet, ob eine Konversation in die SSOT aufgenommen wird: `auto` (alles rein —
   Default für Live-Capture, wo Incognito das bewusste Opt-out ist), `confirm` (pro
   Konversation bestätigen/nachfragen — Default für Einzelchat-Importe wie Perplexity),
   `off` (nur explizit ausgewählte). **Das Gate greift *vor* dem Log**, nicht erst vor
   dem Sink: Was nicht gespeichert werden soll, darf gar nicht erst in die SSOT.
8. **Read-only Memory-Gateway (Architektur-Komponente).** Jeder Nicht-Pipeline-Zugriff
   auf die Brains läuft über ein **write-supprimierendes Gateway** (Clients/extern lesen,
   nur die Pipeline schreibt — intern, am Gateway vorbei). *Wichtig:* MCP ist JSON-RPC
   (alles `POST` an einen Endpoint), nicht REST → Write-Block braucht **content-aware**
   Filterung: `tools/list` um Write-Tools kürzen **und** `tools/call` darauf ablehnen
   (sonst „irritierte AI"). Details + Optionen: `docs/superpowers/specs/2026-06-05-read-only-memory-gateway.md`.
   Bau vertagt (Phase 4-ish), aber Teil der Zielarchitektur.

## 3. Topologie

Alles co-located auf dem **Mac Mini** (Hermes-Container, Brain(s), Pipeline,
llama-server). Brain↔Hermes ist lokales Container-Networking — kein externes Exposure
nötig. **Entwicklung findet auf einer separaten Dev-Maschine statt**; Skripte/Configs
werden manuell auf den Mini geholt und dort ausgeführt. Für Phase 0 heißt das: *dieses
Repo liefert Runbook + Skripte + verifizierte Configs; die Ausführung auf dem Mini
erfolgt manuell, Outputs werden zur Iteration zurückgespielt.*

## 4. Reshaped Roadmap

Wichtigster Unterschied zum Ausgangskonzept: **risk-first**. Das ganze Risiko wird in
eine Phase 0 nach vorn gezogen, *bevor* der (sichere, voll kontrollierte) Spine gebaut
wird.

- **Phase 0 — Spike (NEU, risk-first).** Beweise die load-bearing Annahme: ein
  self-hosted Hindsight als *geteilte* Bank, von außen beschreibbar, read-only an
  Hermes gebunden. Wegwerf-Code. → Detail in §5. **Dies ist das nächste
  Implementierungsziel.**
- **Phase 1 — Spine.** Erst *nach* bestandenem Spike: Normalizer + kanonisches Schema +
  append-only Log (**SQLite**, insert-only `events`-Tabelle: `UNIQUE(id)`, Integer-PK
  als Offset, WAL, `schema_version`, Immutability-Trigger; `export`→JSONL-Befehl;
  FTS5 optional später) + Ingest-Policy-Gate (Prinzip 7) + `POST /ingest`. Mit dem in
  Phase 0 *verifizierten* Hindsight-Write-Interface (statt geraten).
- **Phase 2 — Worker + Replay.** Per-Sink-Offset, `HindsightSink`, Replay-Test (leere
  Bank von Offset 0 aufbauen).
- **Phase 3 — Honcho als zweiter Sink (das Experiment).** Denselben Log einspielen,
  vergleichen.
- **Phase 4 — Mehr Capture.** OpenWebUI-Filter, Hermes-Hook, Batch-Import bestehender
  Exporte. Erstes Import-Format: **Perplexity-Chats** (einzeln als Markdown exportiert,
  je Datei eine Konversation) — idealer Testfall für den Parser-Generierungs-Workflow
  (Prinzip 4) und die `confirm`-Ingest-Policy (Prinzip 7). Weiter: Claude-/ChatGPT-/
  OpenWebUI-Exporte.

**Schema-Festlegung — Zeitstempel & Identität (Phase 1).** Zwei Zeitpunkte: `ts` =
**Event-Zeit** (treibt Hindsights temporale Recall via `retain(timestamp=…)`) und
`ingested_at` = **Ingest-Zeit** (eigene SQLite-Spalte, für Reihenfolge/Debugging).
Fehlt die Original-Zeit, fällt `ts` auf die Ingest-Zeit zurück und `meta.ts_source`
markiert `"original"` vs. `"ingest"`. Die content-hash-`id` enthält **kein** `ts` →
derselbe Turn bleibt idempotent, egal wann eingespielt. **Bekannte Einschränkung:**
**Perplexity-Exporte haben keine Zeitstempel** → dort durchgehend `ts_source:"ingest"`;
temporale Recall für diese Quelle ist entsprechend unzuverlässig. Akzeptiert.

## 5. Phase 0 — Spike (Detail)

**Ziel:** Die Shared-Bank-+-Recall-only-Schleife einmal end-to-end auf dem Mini
beweisen, bevor eine Zeile Pipeline entsteht.

### Topologie (Spike)
- `hindsight-api` als **eigenständiger Daemon** (eigener Container) auf dem Mini,
  embedded pg0 zum Schnellstart (externe Postgres als Fallback).
- **Pipeline-Simulator** = `curl`/SDK, das ~5 Fakten via `retain` in eine Bank
  (z. B. `knowledge`) schreibt — *von außen*, ganz ohne Hermes.
- **Hermes** zeigt auf *dieselbe* Bank, mit `auto_retain:false`, `auto_recall:true`,
  `memory_mode:"context"` (recall-only).
- Hindsight-LLM (Fakten-Extraktion beim `retain`) hängt am lokalen **llama-server**:
  `HINDSIGHT_API_LLM_PROVIDER=openai` + `base_url` auf den llama-server (exakter
  Env-Var-Name im Spike zu bestätigen).
- **Multilingual (de+en) — harte Anforderung.** Default-Embedder `bge-small-en-v1.5`
  ist English-only → wird ersetzt **ab dem Spike** (nicht erst v1):
  `HINDSIGHT_API_EMBEDDINGS_PROVIDER=local`,
  `HINDSIGHT_API_EMBEDDINGS_LOCAL_MODEL=BAAI/bge-m3`,
  `HINDSIGHT_API_RERANKER_LOCAL_MODEL=BAAI/bge-reranker-v2-m3`.
  **Dimensions-Falle:** `bge-small-en`=384 vs. `bge-m3`=1024 Dim — das Embedding-Modell
  muss *vor dem ersten Ingest* feststehen; ein späterer Wechsel erzwingt Re-Indexing.
  (Replay aus dem Log macht genau dieses Re-Indexing billig — aber *innerhalb* einer
  Bank lassen sich Dimensionen nicht mischen.)

### Sharing-Strategie
**Geklärt (eigene Recherche): Hermes-Plugin hat einen `external_local`-Modus**, dem man
IP/Adresse des Hindsight gibt → Hermes zeigt direkt auf unseren standalone Container.
Das ist der Shared-Daemon-Pfad und damit gesetzt. Shared Postgres bleibt eine
*spätere* Option (s. §9), kein Spike-Fallback mehr.

### Erfolgskriterien
1. **Extern beschreibbar:** 5 Fakten von außen rein → `recall`/`bank` zeigt sie.
2. **Write-Interface dokumentiert:** der exakte `retain`-Call (REST-Endpoint+Payload
   *oder* SDK), den der spätere `HindsightSink` nutzt.
3. **Hermes recall-only (bilingual):** Hermes recallt in frischer Session die extern
   geschriebenen Fakten — Seed in **Deutsch *und* Englisch**, Recall in beiden Sprachen
   prüfen (verifiziert zugleich das `bge-m3`-Embedding) — **und** schreibt selbst nichts
   in die Bank (Bank-Inhalt vor/nach einem Hermes-Gespräch vergleichen; **Mirror-Schreibpfad**
   beobachten, s. §6).

### Deliverables (dieses Repo, auf der Dev-Maschine erzeugt)
- Runbook für den Mini: Container/Compose für `hindsight-api` (+ optional Postgres),
  Env-Vars, Hermes-`config.json`-Snippet, 5-Fakten-Seed-Skript, Verifikationskommandos.
- Verifizierte Configs.
- Ergebnis-Vorlage zum Zurückpasten der Outputs.

### Decision Gate
- **1–3 grün** → Phase 1 (Spine) mit bekanntem Write-Interface.
- **Kriterium 3 zeigt Hermes-Pollution** → Fencing-Entscheidung *vor* Phase 1.
- **Kriterium 1 rot** → Fallback (Shared Postgres / Server-Modus) testen, bevor das
  Hindsight-„single-writer"-Ziel als teuer eingestuft wird. Selbst dann überlebt der
  Log; nur ein Implementierungs-Detail ändert sich.

## 6. Verifizierte technische Fakten

Gegen die echten Repos/Docs geprüft (nicht geraten):

- **Hindsight** = [vectorize-io/hindsight](https://github.com/vectorize-io/hindsight)
  (OSS). Standalone-Image `ghcr.io/vectorize-io/hindsight:latest`, Ports `:8888` (REST
  API + MCP unter `/mcp`) und `:9999` (UI). Embedded pg0 oder externe Postgres
  (`HINDSIGHT_*_DATABASE_URL`, pgvector). LLM-Provider: `openai`/`anthropic`/`gemini`/
  `groq`/`ollama`/`lmstudio`. Write-Interface: `client.retain(bank_id, content,
  context?, timestamp?)`; `recall(bank_id, query)`; `reflect`. Banks isoliert über
  `bank_id`; alle Banks teilen *eine* DB. Keine API-Auth erkennbar.
- **Hindsight Embedding/Reranker** (offizielle Multilingual-Doku): Default
  `BAAI/bge-small-en-v1.5` (384 Dim, English-only) + Reranker
  `cross-encoder/ms-marco-MiniLM-L-6-v2` (en). Multilingual:
  `HINDSIGHT_API_EMBEDDINGS_LOCAL_MODEL=BAAI/bge-m3` (1024 Dim) +
  `HINDSIGHT_API_RERANKER_LOCAL_MODEL=BAAI/bge-reranker-v2-m3`. Provider `local`
  (in-process) oder OpenAI-kompatibel via `HINDSIGHT_API_EMBEDDINGS_OPENAI_BASE_URL`
  (→ Embeddings später auslagerbar, §9).
- **Hermes-Hindsight-Config** (`$HERMES_HOME/hindsight/config.json`): `mode`
  (`cloud`/`local`/**`external_local`** — letzteres nimmt IP/Adresse einer externen
  Hindsight-Instanz, eigene Recherche), `bank_id`, `recall_budget`, `memory_mode`
  (`hybrid`/`context`/`tools`), `auto_retain`, `auto_recall`, `retain_async`. →
  recall-only = `auto_retain:false` + `auto_recall:true` + `memory_mode:"context"`.
- **Stolperstein B (offen, im Spike zu beobachten):** Hermes *„mirrors built-in memory
  writes to the external provider"*. Selbst mit `auto_retain:false` könnte Hermes' eigene
  `MEMORY.md`-Kuratierung in die geteilte Bank schreiben → zweiter Schreiber, der
  strict single-writer unterläuft. Fencing-Optionen für Phase 1: eigene Bank für den
  Mirror, Mirroring deaktivieren, oder Hermes' Built-in-Kuratierung als legitime Quelle
  *durch die Pipeline* führen.
- **Honcho** (Phase 3) = [plastic-labs/honcho](https://github.com/plastic-labs/honcho).
  `docker compose up`, `:8000`, Postgres+pgvector, SDK mit `base_url` → extern
  beschreibbar. Recall-only via `recallMode:"context"` + `writeFrequency:"off"`.

## 7. Risikoeinschätzung

| Annahme | Einschätzung | Begründung |
|---|---|---|
| Recall-only per Config | ~90 % | Keys dokumentiert + im Konzept vorhanden. |
| Shared Bank, externer Schreiber | ~85 % | Standalone-Daemon mit REST + externer Postgres offiziell unterstützt. |
| Hermes' Mirror-Pfad zähmen | ~80 % | Fence-bar; Config-Problem, kein Showstopper. |
| Self-Hosting-Aufwand | hoch machbar | Reibung, kein Machbarkeitsrisiko. |

**Gesamt: tragbares Risiko.** Der Spike kauft die Antwort auf die einzige echte
Unbekannte (externer Schreibzugang) für einen Nachmittag, bevor der Spine entsteht.

## 8. Offene Fragen

**Im Brainstorm geklärt:** Single-writer (strict), Latenz (unkritisch/langfristig),
Brain-Reihenfolge (Hindsight zuerst, primär), Sequencing (risk-first Spike vor Spine),
read-only-Binding (Config-Flag, kein Code), Topologie (alles auf dem Mini),
Hermes↔Hindsight-Sharing (`external_local`-Modus), Multilingual de+en (`bge-m3` +
`bge-reranker-v2-m3`, ab Spike gesetzt wegen Dimensions-Falle), **Log-Speicher
(SQLite als Wahrheit, +JSONL-Export)**, **LLM-Rolle (Runtime frei, Build-time
Parser-Gen mit Gate)**, **Ingest-Policy (`auto`/`confirm`/`off`, Gate vor dem Log)**,
**Zeitstempel (`ts` Event-Zeit + `ingested_at` + `ts_source`-Flag; `ts` nicht in der
`id`; Perplexity ohne Zeit → `ts_source:"ingest"`)**.

**Im Spike zu klären:** exakter `retain`-REST-Pfad/-Payload; exakter Env-Var-Name für
llama-server-`base_url`; ob/wie Hermes' Mirror-Pfad in die Bank schreibt (lässt sich
Schreiben *vollständig* sperren?).

**Später (Phase 1+):** Retain-Granularität (Turn vs. ganze Konversation); Gating
trivialer Turns + Anti-recursive-pollution-Fencing; Schema-Versionierung/Migration;
Single- vs. Multi-Bank (`it`/`garten`); PII-Scrub vor Log oder vor Sink; Tool-Call-Turns
ingestieren oder filtern; Near-dup-Dedup über die exakte `id` hinaus; FTS5 für gerankte
Volltextsuche; werkzeuggesteuerte Parser-Generierung (LLM + Gate).

## 9. Spätere Deployment-Evolution (vertagt)

v1: **alles in einem Hindsight-Container** (embedded pg0, in-process Embedding/Reranker).
Später ggf. herauslösen — alles Config-Switches, keine Architekturänderung:

- **Embedding/Reranker auslagern** → eigener Embedding-Server via
  `HINDSIGHT_API_EMBEDDINGS_OPENAI_BASE_URL` (OpenAI-kompatibel) bzw. Reranker-Provider.
- **Postgres auslagern** → externe DB via `HINDSIGHT_*_DATABASE_URL` (pgvector,
  Compose-Variante vorhanden).
- **pgvectorscale statt pgvector** — *zu besprechen.* Erste Einschätzung: für eine
  persönliche Wissensbasis eher verfrühte Optimierung (StreamingDiskANN lohnt bei
  Millionen Vektoren); drop-in-nah, aber kein v1-Thema.

Hinweis: Ein Wechsel des Embedding-Modells nach Daten-Ingest erzwingt Re-Indexing —
durch den Log/Replay aber billig (Bank neu aufbauen).
