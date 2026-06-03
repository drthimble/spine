# Personal Knowledge Pipeline — Konzept

> Arbeitsstand zum Brainstorming. Ziel: eine self-hosted, lokale Pipeline, die Wissen
> aus verschiedenen AI-Quellen einsammelt, in einem kanonischen JSON-Log als *Single
> Source of Truth* ablegt und von dort in austauschbare „Gedächtnisse" projiziert.

## 1. Zusammenfassung

Eine lokale Pipeline sammelt Konversationen/Events aus verschiedenen AI-Quellen
(Hermes Agent, OpenWebUI, Claude-/ChatGPT-Exporte, …) ein und legt sie in einem
**append-only JSONL-Log** ab. Dieser Log ist die einzige Wahrheit. Von dort werden die
Daten in nachgelagerte, **austauschbare Memory-Systeme** („Brains") projiziert —
zunächst Hindsight und Honcho. Die Brains sind ersetzbar; das Log überlebt sie.
Clients lesen die Brains **read-only** zurück (z. B. Hermes Agent).

Kernidee: erst die Pipeline + der Log stehen. Brains kommen später, in beliebiger
Reihenfolge, werden ausprobiert und verglichen.

## 2. Leitprinzipien

1. **Event-Sourcing.** Der JSONL-Log ist das System of Record. Brains sind
   wiederaufbaubare Projektionen — jederzeit per *Replay* neu befüllbar. Stirbt ein
   Produkt, tauscht man den Sink und spielt den Log neu ein.
2. **Pipeline = einziger Schreiber.** Kein Client (auch nicht Hermes) schreibt direkt
   in ein Brain. Clients emittieren in die Pipeline und lesen via MCP zurück.
3. **Dummer, deterministischer Spine.** Die Pipeline selbst ist **LLM-frei**; sie
   normalisiert und bewegt nur. Alle LLM-Arbeit (Extraktion, Synthese) lebt in den
   Brains.
4. **Local-first & frei.** Alles self-hosted auf dem Mac Mini (Apple Container /
   Podman). LLM = lokaler llama-server (OpenAI-kompatibel). Embeddings/Reranker lokal.
5. **Austauschbarkeit.** Honcho und Hindsight werden später installiert (Reihenfolge
   offen), parallel getestet und read-only an Hermes gebunden. Weitere Brains
   (ByteRover etc.) optional.
6. **Security.** Der Log ist das sensibelste Artefakt überhaupt — die komplette
   Gesprächshistorie an *einem* Ort: verschlüsseltes Volume, kein Netzwerk-Exposure,
   strenge Zugriffsrechte. Dieser Topf darf nie nach außen.

## 3. Architektur / Datenfluss

```
Quellen → Normalizer → JSONL-Log → Worker (per-Sink-Offset) → Brains → MCP (Lesen)
```

Komponenten:

- **Capture-Adapter (pro Quelle).**
  - Real-time: OpenWebUI-Filter/Function (POST je abgeschlossenem Turn), Hermes-Hook.
  - Batch: Importer für Claude-/ChatGPT-/OpenWebUI-Exporte.
  - Alle münden in denselben Normalizer.
- **Normalizer.** Übersetzt jedes Quellformat ins kanonische Event-Schema. Herzstück
  und stabiler Vertrag, der Quellen (vorne) von Brains (hinten) entkoppelt.
- **Kanonischer Log.** Append-only JSONL auf verschlüsseltem Volume. Optional eine
  SQLite daneben als Index — aber der Log bleibt die Wahrheit, nicht die DB.
- **Worker.** Tailt den Log und führt **pro Sink einen Offset** (Log-als-Queue). Das
  vereint Queue + Entkopplung (langsame Brain-Verarbeitung blockiert das Capture
  nicht) + Replay (neuer Sink = Offset 0). Idempotenz über die Event-`id`, Retry bei
  Fehlern.
- **Sinks (Brains).** Pro Brain ein Adapter (Hindsight `retain`, Honcho, optional
  ByteRover). Jeweils eigener Container, eigener Offset.
- **Read-Pfad.** Brains exponieren MCP; Clients fragen ab. Hermes als
  **Recall-only-Provider** (`auto_retain: false`, `auto_recall: true`) — liest aus
  der geteilten Bank, schreibt aber nicht, damit der einzige Schreibpfad die Pipeline
  bleibt.

## 4. Kanonisches Event-Schema

```json
{
  "id": "sha256(source + conversation_id + turn_index + content)",
  "schema_version": 1,
  "ts": "2026-06-03T12:00:00Z",
  "source": "openwebui | hermes | claude-export | chatgpt-export | ...",
  "conversation_id": "string",
  "turn_index": 0,
  "role": "user | assistant | tool",
  "content": "string",
  "model": "qwen3.5-35b-a3b",
  "tags": ["it", "garten"],
  "meta": {}
}
```

- `id` = Content-Hash → Idempotenz geschenkt (derselbe Turn zweimal eingespielt = ein
  Eintrag).
- `schema_version` von Anfang an mitschreiben, damit der Log evolvieren kann, ohne
  Replays zu brechen.
- Gruppierung über `conversation_id` erlaubt, ganze Konversationen am Stück zu
  retainen (z. B. bevorzugt Hindsight ein Dokument pro Gespräch statt Einzel-Turns).
- `tags` für Domänen-Scoping (z. B. `it` vs. `garten`).

## 5. Modulstruktur (Vorschlag)

```
knowledge-pipeline/
  app/            # FastAPI: POST /ingest, POST /import, GET /health
  normalize/      # pro Quelle ein Parser -> kanonisches Event
  log/            # append-only Writer + Reader (Offsets)
  worker/         # Loop: read(offset) -> gate -> sink.ingest -> advance(offset)
  sinks/          # Adapter-Interface + je Brain eine Implementierung
  config/         # Quellen, Sinks, Offsets, Secrets via env
```

FastAPI-Endpunkte (Skizze):
- `POST /ingest` — ein oder mehrere Events (real-time Capture).
- `POST /import` — Batch-Datei (bestehende Exporte).
- `GET /health` — Liveness.

## 6. Sink-Adapter-Interface (Contract)

```python
from typing import Protocol

class MemorySink(Protocol):
    name: str
    async def ingest(self, events: list["Event"]) -> None:
        """Idempotent. Pipeline garantiert Reihenfolge und trackt den Offset."""
        ...
```

Konkrete Sinks zu implementieren: `HindsightSink` (HTTP `retain`, ganze Konversation
als Dokument), `HonchoSink`, optional `ByteRoverSink`.

## 7. Schlüssel-Designentscheidungen

- **Content-Hash-`id`** für Idempotenz.
- **Per-Sink-Offset** vereint Queue, Entkopplung und Replay in einem Mechanismus —
  kein separater Broker (Redis/NATS) nötig.
- **JSONL** für Inspizierbarkeit/grep; bewusst keine DB als Wahrheit.
- **Gating/Fencing:** triviale Turns ("ok", "danke") raus; **niemals** die
  zurückgeholte Recall-Injektion eines Brains wieder einspeisen (Aufschaukeln/
  recursive pollution vermeiden) → pipeline-fremden Kontext taggen und ausschließen.
- **Spine LLM-frei** und deterministisch — billig, testbar, robust.

## 8. Roadmap

1. **Spine.** Normalizer + Schema + append-only Log + `POST /ingest`. *(Erstes
   Artefakt.)*
2. **Erster Sink + Worker.** Adapter-Interface, Offset/Replay, ein Sink. Replay-Test:
   leeren Sink von Offset 0 aus dem Log aufbauen.
3. **Brain #1 + Hermes.** Hindsight *oder* Honcho installieren, read-only an Hermes
   binden.
4. **Brain #2 + A/B.** Zweites Brain dazu, denselben Log einspielen, vergleichen.
5. **Mehr Capture.** OpenWebUI-Filter, Hermes-Hook, Batch-Import bestehender Exporte.

## 9. Offene Fragen (Brainstorm in Claude Code)

- Retain-Granularität: per Turn vs. ganze Konversation pro Brain?
- OpenWebUI- und Hermes-Hooks: exakter Mechanismus (Function/Filter bzw. Hook-API)?
- Schema-Versionierung: Migrationsstrategie, wenn sich `schema_version` ändert?
- Forgetting/Retention: was kommt nie in den Log, was wird später geprunt?
- Single-Bank vs. Multi-Bank (Domänen `it`/`garten` getrennt halten?).
- Tool-Call-Turns: ingestieren oder filtern?
- PII-Strategie: lokaler Scrub vor dem Log oder erst vor dem Sink?
- Offset-Persistenz: Datei pro Sink, SQLite, …?
- Near-duplicate-Dedup über die exakte `id` hinaus?
- Wie genau bindet man eine *self-hosted* Hindsight-/Honcho-Bank read-only an Hermes?

## 10. Tech-Stack

- **Spine:** Python / FastAPI, containerisiert (Apple Container / Podman). LLM-frei.
- **LLM:** lokaler llama-server (OpenAI-kompatibel) — hängt an den Brains, nicht am
  Spine.
- **Embeddings/Reranker:** lokal (z. B. Hindsight lädt diese selbst).
- **Brains:** Hindsight (MIT), Honcho (AGPL), optional ByteRover — jeweils eigener
  Container, via MCP/HTTP angebunden.
