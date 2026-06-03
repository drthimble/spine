# Knowledge Pipeline — Design (Brainstorm-Ergebnis)

> Stand: 2026-06-03. Ergebnis der Brainstorming-Session. Verfeinert das Ausgangskonzept
> (`knowledge-pipeline-concept.md`) und legt **Phase 0 (Spike)** als nächstes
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

1. **Event-Sourcing.** Append-only JSONL-Log = System of Record. Brains sind
   wiederaufbaubare Projektionen (Replay).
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
4. **Dummer, deterministischer, LLM-freier Spine.** Alle LLM-Arbeit lebt in den Brains.
5. **Local-first.** Alles self-hosted auf dem Mac Mini (Container). LLM = lokaler
   llama-server (OpenAI-kompatibel). Embeddings lädt Hindsight selbst.
6. **Security.** Der Log ist das sensibelste Artefakt — verschlüsseltes Volume, kein
   externes Exposure. *Brains* dürfen read-only intern lesbar sein.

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
  append-only Log + `POST /ingest`. Mit dem in Phase 0 *verifizierten*
  Hindsight-Write-Interface (statt geraten).
- **Phase 2 — Worker + Replay.** Per-Sink-Offset, `HindsightSink`, Replay-Test (leere
  Bank von Offset 0 aufbauen).
- **Phase 3 — Honcho als zweiter Sink (das Experiment).** Denselben Log einspielen,
  vergleichen.
- **Phase 4 — Mehr Capture.** OpenWebUI-Filter, Hermes-Hook, Batch-Import bestehender
  Exporte.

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

### Sharing-Strategie (Spike-intern, kein User-Entscheid)
Erst **Shared Daemon** (Hermes zeigt auf unseren `:8888`) — simpler. Falls Hermes immer
einen eigenen embed-Daemon spawnt, Fallback auf **Shared Postgres** (beide Daemons,
gleiche DB via `HINDSIGHT_*_DATABASE_URL` + gleiche `bank_id`) — robuster.

### Erfolgskriterien
1. **Extern beschreibbar:** 5 Fakten von außen rein → `recall`/`bank` zeigt sie.
2. **Write-Interface dokumentiert:** der exakte `retain`-Call (REST-Endpoint+Payload
   *oder* SDK), den der spätere `HindsightSink` nutzt.
3. **Hermes recall-only:** Hermes recallt die 5 extern geschriebenen Fakten in frischer
   Session — **und** schreibt selbst nichts in die Bank (Bank-Inhalt vor/nach einem
   Hermes-Gespräch vergleichen; **Mirror-Schreibpfad** beobachten, s. §6).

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
- **Hermes-Hindsight-Config** (`$HERMES_HOME/hindsight/config.json`): `mode`
  (`cloud`/`local`), `bank_id`, `recall_budget`, `memory_mode`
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
read-only-Binding (Config-Flag, kein Code), Topologie (alles auf dem Mini).

**Im Spike zu klären:** exakter `retain`-REST-Pfad/-Payload; exakter Env-Var-Name für
llama-server-`base_url`; Shared-Daemon vs. Shared-Postgres; ob/wie Hermes' Mirror-Pfad
in die Bank schreibt.

**Später (Phase 1+):** Retain-Granularität (Turn vs. ganze Konversation); Gating
trivialer Turns + Anti-recursive-pollution-Fencing; Schema-Versionierung/Migration;
Offset-Persistenz (Datei vs. SQLite); Single- vs. Multi-Bank (`it`/`garten`); PII-Scrub
vor Log oder vor Sink; Tool-Call-Turns ingestieren oder filtern; Near-dup-Dedup über die
exakte `id` hinaus.
