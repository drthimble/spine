# Phase 1 — Spine: Design (Brainstorm-Ergebnis)

> Stand: 2026-06-05. Ergebnis der Phase-1-Brainstorming-Session. Baut auf der
> Architektur-Spec (`docs/superpowers/specs/2026-06-03-knowledge-pipeline-design.md`) und den
> *verifizierten* Spike-Ergebnissen (`spike/RESULTS.md`) auf. Definiert den **Spine**:
> den deterministischen, LLM-freien Datenpfad, der Inhalte normalisiert, gegen ein
> kanonisches Schema validiert und in den append-only SSOT schreibt.

## 1. Kontext, Ziel & Abgrenzung

Phase 0 (Hindsight-Spike) ist abgeschlossen: Shared-Bank, externer Schreibzugang,
multilingual, Hermes recall-only — alles bewiesen. **Das Write-Interface ist bekannt**
(`POST /v1/default/banks/{bank}/memories`), nicht geraten.

**Phase 1 baut den Spine** — den sicheren, voll kontrollierten Kern:

```
Quell-Dateien (Perplexity-MD)
   → Normalizer (parst + validiert Format)
      → kanonische Events (Turn/Segment-Level)
         → Validation-Gate (Schema-Check)
            → append-only SQLite-Log (SSOT, idempotent)

SSOT → export → JSONL   (abgeleitete Sicht, nicht zweite Wahrheit)
```

**In Phase 1 (Scope):**
- Kanonisches Event-Schema (der Schlüsselstein).
- Append-only SQLite-Log (SSOT): `UNIQUE(id)`, Integer-PK-Offset, WAL, `schema_version`,
  Immutability-Trigger.
- Idempotenter Ingest-Kern (`ingest(events)`) als Library.
- **Ein** echter Normalizer: Perplexity-Markdown-Chat-Export (1 Chat/Datei).
- `export`→JSONL.
- CLI als einziger Transport.

**Ausdrücklich NICHT in Phase 1** (→ spätere Phasen, siehe §13):
- `POST /ingest` (HTTP) und MCP-Server — kein Aufrufer existiert; werden später triviale
  Adapter über demselben Kern.
- Sinks / `HindsightSink` / Replay / Per-Sink-Offset (Phase 2).
- `auto`/`confirm`/`off`-Ingest-Policy-Maschinerie (Phase 4, Live-Capture).
- Async-Queue / sync-Ack (Eigenschaft der Netzwerk-Transporte; Phase 4).
- Werkzeuggesteuerte Parser-Generierung; PDF→MinerU→MD-Pipeline; Web-Frontend.
- Source-Level-Skip / Trivial-Turn-Gating / PII-Scrub / FTS5.

## 2. Scope-Entscheidungen & verworfene Alternativen

Diese Entscheidungen fielen im Brainstorm nach Pressure-Test (Proportionalität: „wie häufig
kommt das vor?", „existiert ein Aufrufer?"). Dokumentiert, damit sie nicht neu aufgerollt
werden.

| Entscheidung | Gewählt | Verworfen / warum |
|---|---|---|
| **Ingest-Transport** | Kern als Library + dünnes CLI | `POST /ingest` *jetzt* — kein HTTP-Aufrufer bis Phase 4; der *größte* künftige Weg ist MCP, nicht REST → sich jetzt auf HTTP festnageln wäre die falsche Transport-Wette. Kern bleibt transport-neutral. |
| **Normalizer** | Option 1: Kern + **ein** echter Normalizer (Perplexity), hinter schmaler Naht | Option 2 (nur kanonische Events) — Nutzer hat keine kanonischen Events → kein realer Input. Option 3 (nur Interface) — strandet Phase 1 ebenfalls ohne Input. |
| **Speicher (SSOT)** | SQLite, insert-only `events` | JSONL — bereits in der 2026-06-03-Spec entschieden (Idempotenz via `UNIQUE(id)`, Offset via Integer-PK, FTS5, Archiv-Tauglichkeit). Hier *nicht* neu verhandelt. |
| **Event-Einheit** | **Turn/Segment-Level** | Konversations-Level — verspielt saubere Wachstums-Idempotenz, `role`/`seq`-Struktur, Per-Segment-Gating. „Zusammenfügen geht, aufteilen nicht." Der Hindsight-„ganze Konversation als ein Item"-Befund ist eine *Sink*-Frage (Phase 2), keine Storage-Frage — am Sink erfüllt. |
| **Phase-1-„Gate"** | Format- + Schema-**Validierung** | `auto`/`confirm`/`off`-Policy-Config — gehört zur Live-Capture (Phase 4), pro Chat-Client konfigurierbar. Beim Batch-Import *ist die Dateiauswahl die Bestätigung*. |
| **Datei-Disposition** | Input unangetastet (Default) + Error-Log | In-place `_error.md`-Umbenennen (destruktiv, bricht Re-Runs, verschmutzt den Glob) *und* Archive-/Error-Ordner-Verschiebung (KISS — unnötige Code-Länge; Idempotenz macht Disposition für die Korrektheit überflüssig). |
| **Async-Queue / sync-Ack** | vertagt (Netzwerk-Transport-Eigenschaft) | Jetzt bauen — CLI-Batch ist ein-Prozess/sequentiell, keine Nebenläufigkeit. Idempotenz macht die spätere Queue ohnehin durability-frei (nur Durchsatz). |

## 3. Architektur & Komponenten

Deterministischer, LLM-freier Python-Spine. Jedes Modul ist fokussiert und hinter einer
klaren Naht testbar.

| Modul | Aufgabe | Hängt ab von |
|---|---|---|
| **`schema`** | Kanonisches `Event` (dataclass), content-hash-`id`-Berechnung, `document_id`-Anker-Hash, `SCHEMA_VERSION`. Der Schlüsselstein. | stdlib |
| **`log`** (SSOT) | SQLite append-only: `events`-Tabelle, `append(events)` (idempotent), `read(from_offset)`, `stats()`. Immutability-Trigger, WAL, `idx_slot`. | `schema`, `sqlite3` |
| **`normalizer`** | Protokoll `Normalizer` + **`PerplexityNormalizer`** (Format-Erkennung, Turn-Splitting, `document_id`-Ableitung, Citation-Inlining). | `schema` |
| **`ingest`** (Kern) | Orchestriert: Events → Validation-Gate → idempotentes `append` → Summary. Pro-Datei-Atomarität. Der stabile Kernel jedes künftigen Transports. | `schema`, `log`, `normalizer` |
| **`export`** | Materialisiert JSONL aus dem Log (roh, abgeleitet). | `log` |
| **`cli`** | `argparse`-Entrypoint: `ingest`, `export`, `stats`. Dünn — verdrahtet Args → Kern. | `ingest`, `export`, `log` |

**Zwei getrennte Checks:** *Format-Erkennung* im Normalizer (ist das Perplexity?),
*Event-Validierung* im Gate (sind die kanonischen Felder gültig?). Beide **vor** dem Log.

**Paket-Layout:** `src/spine/{schema,log,normalizer,ingest,export,cli}.py` + `tests/`.
`normalizer` wird ein Package, sobald Format #2 kommt; in Phase 1 reicht ein Modul mit
Protokoll + Perplexity-Impl.

**Stack:** Python, **stdlib-first**, **null externe Runtime-Deps** (`sqlite3`, `hashlib`,
`json`, `argparse`, `pathlib`, `datetime`, `unicodedata`, `re`). `pytest` als Dev-Dependency.
HTTP-Schicht später = FastAPI (eigener Adapter, Phase 4).

## 4. Kanonisches Event-Schema

Die **Segment-Einheit** verallgemeinert „Turn": ein Chat-Turn ist eine Art Segment, ein
Buch-Absatz eine andere. `role` ist nullable für Nicht-Chat-Quellen.

```sql
CREATE TABLE events (
  offset         INTEGER PRIMARY KEY,        -- rowid-Alias: monotoner Append-Cursor (Per-Sink-Replay, Phase 2)
  id             TEXT    NOT NULL UNIQUE,     -- content-hash: Idempotenz-Schlüssel
  source         TEXT    NOT NULL,            -- "perplexity"
  document_id    TEXT    NOT NULL,            -- Gruppierung je Quell-Artefakt (= Hindsights document_id)
  seq            INTEGER NOT NULL,            -- Segment-Reihenfolge im Dokument (0,1,2,…)
  role           TEXT,                        -- "user" | "assistant" | NULL (Nicht-Chat)
  content        TEXT    NOT NULL,            -- kanonischer Segment-Text (bereinigt, Citations inline)
  ts             TEXT    NOT NULL,            -- Event-Zeit ISO8601; Fallback = ingested_at
  ts_source      TEXT    NOT NULL CHECK(ts_source IN ('original','ingest')),
  ingested_at    TEXT    NOT NULL,            -- Ingest-Zeit ISO8601 (UTC)
  meta           TEXT    NOT NULL DEFAULT '{}', -- JSON (title, source_file, source_sha, citations, topic, …)
  schema_version INTEGER NOT NULL
);

CREATE INDEX idx_slot ON events(source, document_id, seq, offset);
```

**content-hash-`id`** — `sha256`-Hex (64 Zeichen) über eine deterministische
Serialisierung von **genau** `(source, document_id, seq, role, content)`:

```python
id = sha256(json.dumps([source, document_id, seq, role, content],
                       ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
```

JSON-Array statt String-Concat → kodiert `None` (role) und Unicode stabil/kollisionsfrei.
`content` ist die **finale kanonische Form** (bereinigt, Citations inline — §6); der Transform
ist deterministisch. **`ts`/`ingested_at`/`meta` gehen NICHT in den Hash** → derselbe Turn
ist idempotent, egal wann/wie oft eingespielt.

**`ts`-Logik:** Normalizer setzt `ts` aus der Quelle, falls vorhanden (`ts_source='original'`);
sonst `ts=ingested_at`, `ts_source='ingest'`. `ingested_at` stempelt der Ingest-Kern beim
Append (UTC). Für Perplexity: durchgehend `ts_source='ingest'` (keine Zeitstempel im Export).
Das Feld ist in Phase 1 effektiv konstant — es aktiviert sich, sobald eine zeitstempel-tragende
Quelle landet (ChatGPT/Claude-JSON, Live-Capture). Bewusst **jetzt** im Schema, weil der Log
*immutable* ist und eine spätere Spaltenergänzung eine Migration erzwänge.

**`meta`** (JSON, nicht identitätsbildend): `title` (lesbarer Chat-Titel), `source_file`
(Original-Dateiname, Provenienz), `source_sha` (sha256 der rohen Datei-Bytes — enabling für
späteren Source-Level-Skip, z.B. MinerU; in Phase 1 ungenutzt), `citations` (strukturierte
URL-Liste, redundant zu inline), `topic` (H2-Titel bei fehlender User-Frage).

**Immutability — am DB-Level erzwungen:**

```sql
CREATE TRIGGER events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
CREATE TRIGGER events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
```

Dadurch ist `offset` garantiert monoton (kein Delete, keine rowid-Wiederverwendung).
`PRAGMA journal_mode=WAL`. `schema_version` pro Zeile → spätere Schema-Evolution kann
gemischte Versionen lesen und beim Replay normalisieren.

## 5. Idempotenz-Modell (an echten Daten verifiziert)

**Snapshot vs. Delta — egal.** Der content-hash macht beide Wege idempotent: Ein Aufrufer
kann *immer den ganzen aktuellen Chat* (Snapshot) oder *nur neue Turns* (Delta) schicken.
Unveränderten Chat erneut schicken → alle Hashes matchen → `INSERT OR IGNORE` überspringt →
No-op. Es muss **keinen „finalen" Chat geben.**

**Append-Mechanik:** `append` nutzt `INSERT OR IGNORE` auf `UNIQUE(id)`. Re-Import →
Hashes identisch → Duplikate still übersprungen, ursprünglicher `offset`/`ingested_at`
bleibt erhalten.

**Wachstum (neue Turns am Ende):** Neuer Turn = neues Event mit neuer `seq` → reines Append,
alte Turns unberührt.

**Edit/Fork (gleicher Slot, neuer Inhalt):** Editierter Turn → neuer `content` → neuer Hash
→ **neues Event**. Beide Versionen liegen im Log (gleiche `(document_id, seq)`,
unterschiedliche `id`/`offset`). Das ist **korrektes Event-Sourcing**, kein Bug:

> **Logische Identität eines Slots = `(source, document_id, seq)`. Physische Event-Identität
> = content-hash `id`. Eine Projektion/Sink rekonstruiert den aktuellen Zustand, indem sie
> pro Slot das Event mit dem höchsten `offset` nimmt** (latest-wins).

**Komposition mit Hindsight (Phase 2):** Der Sink schickt die *projizierte aktuelle
Konversation* unter derselben `document_id`; Hindsights eigener replace-mode (re-retain mit
gleicher `document_id` → altes Dokument löschen, neu extrahieren — aus dem Spike bestätigt)
absorbiert das Update. SSOT bleibt append-only, niemand mutiert ihn.

**Verifiziert an `examples/Perplexity/` (base/-2/-3, identische erste 97 Zeilen):**
mit fortlaufendem `seq` ergibt base = `[seq0 user Q1, seq1 asst A1, seq2 user Q2, seq3 asst A2]`.
- **-2 (Growth):** Q1..A2 dedupliziert; Q3/A3 „Ratelimit?" neu → seq 4,5 angehängt.
- **-3 (Fork):** Q1..A2 dedupliziert; Q3/A3 „20-Downloads-Errors" → Slot (document_id, seq=4/5)
  bekommt zweite, konkurrierende Events; Latest-Offset-Projektion liefert den zuletzt
  eingespielten Fork.

**Caveat (Latest-wins ist first-seen-offset, nicht re-import-recency):** Ein altes Export
erneut einzuspielen „reaktiviert" es nicht als aktuell (Hash existiert bereits am früheren
Offset → übersprungen). Für echtes Branch-Switching später ggf. ein explizites Event.

**Bekannte Grenzfälle (akzeptiert):**
- **Einfügen mitten im Chat** verschiebt `seq` der Folge-Turns → werden re-angehängt (Log
  korrekt, nur größer). Bei linearen Q→A-Chats selten.
- **Löschen eines Turns in der Quelle** ist aus einem Snapshot nicht erkennbar („Abwesenheit"
  ist kein Event). Append-only hat dafür keinen Mechanismus; bei Bedarf später Tombstone-Event.

## 6. Normalizer

**Naht** (die alle künftigen Normalizer teilen):

```python
class Normalizer(Protocol):
    source: str
    def detect(self, path: Path, text: str) -> bool: ...
    def parse(self, path: Path, text: str) -> Iterator[RawEvent]: ...
```

**Verantwortungstrennung:** Der Normalizer liefert nur die Inhalts-Felder (`source`,
`document_id`, `seq`, `role`, `content`, `ts`, `ts_source`, `meta`). Die `id`-Berechnung und
der `ingested_at`-Stempel leben **zentral** im `schema`/`ingest`-Layer
(`schema.finalize(raw, ingested_at)`), `ingest` vergibt `offset` beim Insert. So existiert die
Idempotenz-/Hash-Logik genau einmal; kein Normalizer kann den Hash falsch bilden.

### `PerplexityNormalizer`

**Variantenübergreifende Signale** (an base/-2/-3 + LoRA verifiziert):
- **Logo-Zeile** `r2cdn.perplexity.ai` → `detect()`-Signatur (refuse non-Perplexity).
- **`---`** trennt Runden.
- **Zitations-Namespace `[^N_x]`** — `N` = 1-basierter Runden-Index; Cross-Check für Grenzen.

**Parsing-Modell:**
1. `detect()`: Logo-Signatur in den ersten Zeilen.
2. **Titel** = erste Heading-Zeile (`# ` oder `## `) → `meta.title`.
3. **Runden** per Top-Level-`---` splitten, mit `[^N_`-Inkrement als Cross-Check (in Antworten
   vorkommende `##`/`###`/`---` sind Body).
4. **Heading-Typ → Rolle:**
   - **`# ` (H1)** = User-Frage → User-Turn (`content`=Frage) + Assistant-Turn (`content`=Antwort-Body).
   - **nur `## ` (H2)** (LoRA-Fall) = generierter Topic-Titel, **keine** User-Frage → **nur**
     Assistant-Turn; Topic-Titel → `meta.topic`. **Keine** User-Frage erfinden.
5. `seq` fortlaufend über *vorhandene* Turns (0,1,2,…); `role` explizit (keine Paritäts-Annahme).
6. **content-Cleaning:** Deko entfernen (Logo, `<div align="center">⁂</div>`,
   `<span style="display:none">`); Fußnoten-Definitionsblock auflösen → **Citations inline**:
   `[^N_x]`-Marker werden zu Markdown-Links `[x](url)` am zitierenden Satz (reisen durch
   Extraktion/Recall mit). URLs *zusätzlich* als `meta.citations`-Liste.
7. `ts` fehlt → `ts_source='ingest'`.

### `document_id`-Ableitung (Fork-Gruppierung)

**Regel (vom Nutzer festgelegt):** Gleicher *Titel* ≠ gleicher Chat (Titel kollidieren, v.a.
bei prozessualen Systemen). Gleiche *erste Runde* = gleicher Chat mit Forks.

- **Identitäts-Anker** = **erste User-Frage**; fehlt sie (LoRA) → **erste AI-Antwort**. Der
  Anker wird stets aus dem **rohen** Segment-Text gebildet (vor dem Citation-Inlining, mit
  `[^N_x]`-Markern entfernt) — sonst verschöbe eine Citation-Umnummerierung beim Re-Export den
  `document_id`. (User-Fragen haben ohnehin keine Citations; relevant nur für den Antwort-Fallback.)
- `normalize(anker)` = **Unicode-NFKC → casefold → nur alphanumerische Zeichen behalten**
  (robust gegen Whitespace-/Satzzeichen-/Groß-Klein-Drift).
- `document_id = "perplexity:" + sha256(normalize(anker).encode()).hexdigest()[:32]`.
  **32 hex = 128 bit** bewusst großzügig: `document_id` ist in jeden `id`-Hash gebacken
  (immutable Log) → die Länge ist `now-or-never`, eine spätere Änderung erzwänge Full-Re-Ingest.

**Folge:** base/-2/-3 → identische erste Frage → selbe `document_id` → ein Chat mit Forks
(verifiziert). Fork der *allerersten* Frage → neuer Chat (konsistent mit „verschiedene erste
Runde = verschiedene Chats").

**Bewusster Trade-off:** Zwei Fragen, die sich nur in Satzzeichen/Groß-Klein unterscheiden,
bekommen denselben Anker → gelten als ein Chat. Das ist die gewünschte Fork-Semantik, kein Bug.

## 7. Ingest-Kern

`ingest(events_or_path, *, source, strict=False) -> IngestSummary`:
1. Normalizer liefert Events (bei Pfad-Input) **pro Datei komplett**.
2. **Validation-Gate** pro Event: Pflichtfelder nicht leer; `role ∈ {user,assistant,None}`;
   `seq ≥ 0`; `ts` ISO8601-parsebar; `document_id`/`source` gesetzt. Ungültig → typed
   `NormalizationError(file, reason)`.
3. **Pro-Datei-Atomarität:** Eine Datei wird erst vollständig zu validierten Events; wirft
   Parsen/Validierung → Datei **ganz übersprungen**, nichts davon erreicht den SSOT.
4. `schema.finalize` (id + ingested_at) → `log.append` (`INSERT OR IGNORE`).
5. Rückgabe `IngestSummary{n_files, n_new, n_duplicate, n_rejected, rejected:[(file,reason)]}`.

Der Kern ist transport-neutral: CLI heute, künftiger HTTP/MCP-Adapter und Phase-2-Worker
rufen ihn identisch auf.

## 8. Export

`export(out_path)` materialisiert **alle** Events (roh, inkl. überschriebener) als JSONL,
nach `offset` sortiert — eine faithful Sicht des SSOT, **nicht** die Projektion. Ein
`--latest`-Flag (nur aktuelle Slot-Version) kann später dazu.

## 9. CLI

`argparse`, Befehle:
- `spine ingest <pfad> --source perplexity [--db PATH] [--strict] [--error-log PATH]`
  — Datei oder Verzeichnis; gibt `IngestSummary` aus.
- `spine export <out.jsonl> [--db PATH]`
- `spine stats [--db PATH]` — `fact_count`/Offsets/Quellen.

**Verhalten:** Input-Ordner **unangetastet** (KISS — keine Verschiebe-/Umbenenn-Logik; die
Idempotenz macht Datei-Disposition für die Korrektheit überflüssig). Abgelehnte Dateien sind
**nicht fatal** (Batch-Resilienz); Gründe gehen in `--error-log` + Summary. `--strict` bricht
bei jeder Ablehnung ab. Fatal-Exit nur, wenn die DB nicht öffenbar ist.

## 10. Error Handling

- **Format-Ablehnung:** `detect()` false → klare Meldung „kein Perplexity-Format", Batch läuft weiter.
- **Parse-/Validierungsfehler:** typed `NormalizationError`, Datei ganz übersprungen, geloggt.
- **Crash-Safety:** WAL → abgebrochener Batch lässt konsistente DB; **einfach neu starten**,
  `INSERT OR IGNORE` dedupliziert (keine Teil-Duplikate). Idempotenz macht Re-Runs gefahrlos.
- **Immutability-Trigger** feuert nur bei Bug → als Fehler hochreichen.

## 11. Testing-Strategie (TDD, Test zuerst)

**Fixtures = die echten Beispieldateien** (`examples/Perplexity/` → kopiert/verlinkt nach
`tests/fixtures/perplexity/`: base/-2/-3, LoRA + künftige).

**Idempotenz/Fork-Tests (Kronjuwel, mit base/-2/-3):**
- base → base nochmal = **0 neue** Events.
- base → -2 = **genau die Runde-3-Events** dazu (Growth); geteilte Runden dedupliziert.
- base → -3 = Runde-3-**Fork**-Events dazu; Slot `(document_id, seq=4/5)` hat 2 Events;
  Latest-Offset-Projektion liefert -3.
- Reihenfolge-Unabhängigkeit: -2 → base = 0 neue (Teilmenge).
- **`document_id`-Invariante:** identisch über base/-2/-3.

**Normalizer:** `detect()` true/false; golden-Events je Fixture (seq/role/content);
LoRA → assistant-only, Anker = erste Antwort; Citation-Inlining korrekt; `document_id`-Anker
robust gegen Whitespace/Satzzeichen.

**Log:** Immutability-Trigger blocken UPDATE/DELETE (RAISE); `offset` monoton; WAL gesetzt;
`INSERT OR IGNORE` dedupliziert auf `id`.

**Schema:** `id` deterministisch; ändert sich bei `ts`/`ingested_at`/`meta` **nicht**, bei den
5 Identitätsfeldern **schon**.

**export:** JSONL enthält alle Events (roh), nach `offset`.

**CLI:** ingest eines Fixture-Verzeichnisses → erwartete Summary; abgelehnte Datei gemeldet.

Umsetzung: pro Schritt Subagent (Opus) + Reviewer danach; TDD durchgehend.

## 12. Read-Side-Contract (Phase-2-Vorbereitung)

Aus dem SSOT laufen später **mehrere unabhängige Pipelines** in verschiedene Memories. Saubere
Naht = der **Offset**: Der Log bietet `read(from_offset)` (neutral, sink-agnostisch); **jede
Pipeline besitzt ihren eigenen Offset-Cursor**, keine kennt die andere, keine ist an
Log-Interna gekoppelt. Events sind **self-contained**. Die Projektion (latest-wins pro Slot,
§5) ist ein Lese-/Sink-Belang (Phase 2) — Phase 1 stellt nur die Primitive bereit (`offset`,
`idx_slot`, `read`).

## 13. Was später kommt (Pointer)

- **Phase 2:** `HindsightSink`, Per-Sink-Offset, Replay; Projektion (latest-wins) am Sink;
  Konversations-Batching per `document_id`; per-Step-LLM-Tuning (siehe Memory
  `project_hindsight_extraction_llm_config`).
- **Phase 3:** Honcho als zweiter Sink.
- **Phase 4:** Mehr Capture-Transporte (HTTP `POST /ingest` via FastAPI, MCP-Ingest-Server,
  Live-Hooks); `auto`/`confirm`/`off`-Ingest-Policy pro Quelle; sync-Ack + Async-Queue;
  PDF→MinerU→MD-Pipeline + Web-Frontend; Source-Level-Skip (via `meta.source_sha`);
  Trivial-Turn-Gating, PII-Scrub, FTS5.

## 14. Caveats (gesammelt)

- `ts_source` in Phase 1 konstant `'ingest'` (Perplexity ohne Zeit) — Feld dennoch im
  immutable Schema, aktiviert sich mit der ersten zeitstempel-tragenden Quelle.
- `document_id`-Anker hängt am Rendering der ersten Runde; alphanumerische Normalisierung
  macht das robust, aber ein hypothetischer Perplexity-Format-Bruch der ersten Frage würde den
  ganzen Chat neu anhängen. Verifizierte Re-Exporte sind byte-identisch → in der Praxis stabil.
- Titel-Kollision wird bewusst *nicht* als Gleichheit gewertet; gleiche erste Runde *schon*.
- Latest-wins = first-seen-offset (kein Re-Import-Recency-Branch-Switch).
- Einfügen/Löschen mitten im Chat: dokumentierte Grenzfälle (§5).
