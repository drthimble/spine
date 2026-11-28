# LLM-Tagging der SSOT-Konversationen (brain-agnostisch, gecacht) — Design

> Status: **DESIGN (2026-06-18) — Brainstorm abgeschlossen, vom Nutzer approved-pending-review.**
> Nächster Schritt: User-Review → `writing-plans` → TDD-Bau.
>
> **Kern-Entscheidung:** Tags werden **einmal im Spine** berechnet (kleines LLM), als **derived,
> gecachte Projektion** neben dem Log abgelegt und beim Sync an das jeweilige Brain durchgereicht.
> Sie sind damit **brain-agnostisch** und überleben den Wechsel/Replay in jedes künftige
> Memory-System — genau das Kernziel (Mehr-Brain-Experimentier-Plattform).

## 1. Ziel & Motivation

Jede Konversation der SSOT mit **groben Domänen-Tags** versehen (z. B. `IT`, `Gardening`,
`Medical`, `AI`), um zwei Nutzungen zu bedienen:

1. **Recall-Scoping / In-Bank-Effizienz** — das Brain (Hindsight) nutzt mitgelieferte Tags, um
   Suche/Mental-Models zu schärfen.
2. **Routing (späterer Increment)** — Konversationen tag-gefiltert in getrennte Banks/Brains
   schieben.

**Warum im Spine und nicht im Brain:** Hindsights Retain-Extraktion erzeugt **feingranulare**
Entities/Memories, kein grobes, vom Nutzer definiertes Domänen-Schema; sie läuft zudem **nach** der
Bank-Wahl (kann also nie Routing treiben) und wäre **brain-gebunden** (beim Replay in Honcho/Brain #2
nicht vorhanden → A/B kaputt). Hindsight hat ein **`tags`-Feld am Upsert** (`spike/RESULTS.md`,
Upsert-Body: `…"tags?":[]`), das heute leer bleibt, weil die Pipeline es nie füllt — `list_tags` der Live-Bank
liefert `0`. Das ist die Lücke, die diese Arbeit füllt. Das Tag-Feld war im Ur-Konzept bereits
vorgesehen (`docs/superpowers/specs/2026-06-03-knowledge-pipeline-concept.md`: `"tags": ["it","garten"]` für „Domänen-Scoping").

## 2. Architektur-Einordnung — dritte symmetrische Naht

Neben `spine/normalizer/` (Input-Naht) und `spine/sink/` (Output-Naht) entsteht **`spine/tagger/`**.
Tagging ist ein **eigenständiges Subsystem**, gekoppelt an den Spine nur über zwei Nähte: es **liest**
Events aus `EventLog`, und der Sink **liest** seine Tabelle. Kein Eingriff in `ingest`.

- **SSOT-Schema bleibt unberührt.** Tags sind **derived, mutable** und landen in **separaten
  Tabellen** — exakt nach dem etablierten Muster von `CursorStore` (Docstring: *„never store derived
  sink state in events; the events table is append-only"*). Die `events`-Tabelle wird nicht angefasst.
- **Datenpfad bleibt LLM-frei & deterministisch.** Der Pfad `ingest → log` bekommt **kein** LLM. Das
  LLM lebt ausschließlich in diesem **optionalen, gecachten Projektionsschritt** — analog dazu, dass
  Brains Projektionen des Logs sind. Tags sind eine **Projektion zweiter Ordnung** (aus der SSOT
  abgeleitet, vom Sink konsumiert).
- **stdlib-only Runtime bleibt.** Der LLM-Call ist ein `urllib`-POST an ein lokales,
  OpenAI-kompatibles/litellm-Endpoint (wie `HindsightSink` HTTP spricht) — keine neue Dependency.

## 3. Modul-Layout

| Datei | Verantwortung |
|---|---|
| `spine/tagger/store.py` | `TagStore` — die zwei Sidecar-Tabellen (Analog zu `CursorStore`). |
| `spine/tagger/taxonomy.py` | Tag-Liste aus Textdatei laden; `taxonomy_fp` (Fingerprint) berechnen. |
| `spine/tagger/classify.py` | `Classifier`-Protocol + `LLMClassifier` (`urllib`-HTTP) + `FakeClassifier` (Tests). |
| `spine/tagger/runner.py` | `TagRunner` — stale Konversationen finden, klassifizieren, persistieren (Analog `SinkRunner`). |

## 4. Storage — zwei mutable Sidecar-Tabellen (nie in `events`)

```sql
CREATE TABLE document_tag_state (
  document_id  TEXT PRIMARY KEY,   -- Basis-document_id der Konversation
  content_fp   TEXT NOT NULL,      -- Fingerprint des Inhalts zum Tag-Zeitpunkt
  taxonomy_fp  TEXT NOT NULL,      -- Fingerprint der Tag-Liste zum Tag-Zeitpunkt
  tagged_at    TEXT NOT NULL       -- ISO-Zeitstempel
);
CREATE TABLE document_tags (
  document_id  TEXT NOT NULL,
  tag          TEXT NOT NULL,
  confidence   REAL NOT NULL,      -- Modell-Selbsteinschätzung (siehe §7-Caveat)
  PRIMARY KEY (document_id, tag)   -- flat, multi-label: 0..N Tags je Konversation
);
```

**Warum die `state`-Tabelle separat ist:** sie trennt *„klassifiziert, Ergebnis war nichts"*
(state-Zeile vorhanden, 0 Tag-Zeilen) sauber von *„nie klassifiziert"* (keine state-Zeile). Beides
muss unterscheidbar sein, sonst würde eine berechtigt leer getaggte Konversation bei jedem Lauf neu
befragt. **Re-Tag** ist eine Transaktion: alte `document_tags`-Zeilen löschen, `state` upserten, neue
Tags einfügen.

`TagStore` lebt in **derselben DB** wie Log + Cursor (eine Datei, ein Backup-Ziel), exakt wie
`sink_cursors`/`sink_failures`.

## 5. Change-Detection — Content-Hash, **nicht** das document_id

Zwei klar getrennte Dinge:

- **`document_id`** = `compute_document_id(source, anchor)` (Hash des **Ankers**, z. B. Titel) =
  **Identität / Upsert-Key**. **Bleibt über Inhaltsänderungen stabil.** Wird hier nie berührt.
- **`content_fp`** = `sha256` über die **geordneten Event-IDs** der Konversation
  (`EventLog.events_for_document(document_id)`). Reiner **Change-Detector** in eigener Spalte; fließt
  in nichts ein, was der Sink für Identität nutzt.

**Warum Event-ID-Hash statt Datum** (Nutzer hatte Datum erwogen): Events sind ohnehin
content-gehasht — jede Bearbeitung/jeder neue Turn → neue Event-ID → `content_fp` ändert sich, gratis.
Der Hash ist **replay-stabil** (überlebt `export`→`import`-Roundtrips und DB-Rebuilds; Datum/Offset
nicht) und meidet die Schwachstellen, gegen die die Tests bereits verteidigen (fehlendes `created_at`,
Selbe-Tag-Edit).

Eine Konversation ist **stale** (Re-Tag nötig), wenn: **keine state-Zeile** ODER `content_fp` weicht ab
ODER `taxonomy_fp` weicht ab. Damit decken beide vom Nutzer geforderten Trigger — *Chat geändert* und
*Tag-Liste geändert* — eine einzige uniforme Prüfung ab. Der **erste** `spine tag`-Lauf taggt
**alles** (alle Konvs sind „nie klassifiziert"); es gibt kein Henne-Ei-Problem.

## 6. Taxonomie — separate Textdatei, Pfad in spine.toml

Eigene Datei (Default `tags.txt`), referenziert via `[tagger] taxonomy = "tags.txt"`:

- Ein Tag pro Zeile; `#`-Kommentare; optionaler Inline-Hinweis zur Steuerung des Modells, z. B.
  `IT: software, programming, infrastructure`.
- `taxonomy_fp` = `sha256` der normalisierten Liste (getrimmt, sortiert).

**Warum separate Datei statt in spine.toml:** (a) entspricht dem Nutzer-Bild („eine Textdatei mit
Tags"); (b) Plain-Text trägt Pro-Tag-Hinweise natürlich; (c) **saubere Fingerprint-Isolation** — ein
geänderter Sink-URL in spine.toml invalidiert die Tags nicht, und ein Tag-Edit churnt die zentrale
Config nicht. Lebte die Liste in spine.toml, müsste man einen Sub-Abschnitt hashen (fummelig/leaky).

## 7. Classifier — lokales Modell, Confidence-Paare

- **`Classifier`-Protocol:** `classify(text, taxonomy) -> list[tuple[str, float]]` — gibt die als
  plausibel erachteten Tags **mit Confidence** zurück.
- **`LLMClassifier`:** `urllib`-POST an konfigurierbares OpenAI-kompatibles/litellm-Endpoint; niedrige
  Temperatur, kurze Ausgabe, fragt eine JSON-Liste `[{"tag":…,"confidence":…}]` an.
- **Striktes Parsen:** nur Tags, die in der Taxonomie existieren, werden behalten; halluzinierte
  verworfen. Unparsebare Ausgabe → **ein** Retry, sonst leeres Ergebnis aufzeichnen (Lauf nie wedgen).
- **Kostenkontrolle:** klassifiziert auf einem **begrenzten Prefix** (Titel + erste Turns / Zeichen-
  budget `max_chars`), nicht dem ganzen Transkript — grobe Domäne braucht den Volltext nicht. Der
  `content_fp` deckt trotzdem die **ganze** Konversation; im Worst Case re-taggt ein gewachsener Chat
  (lokal billig).
- **`FakeClassifier`:** deterministische Labels → der `TagRunner` ist ohne Live-LLM voll testbar
  (Muster `Sink`-Protocol + `FakeSink`).

**Caveat (ehrlich im Spec):** LLM-Selbst-Confidence ist **schwach kalibriert** — ein brauchbares
**grobes Gate** („nur taggen, wenn einigermaßen sicher"), keine echte Wahrscheinlichkeit.

## 8. Confidence-Schwelle & `max_tags` — **read-time** Filter

`min_confidence` und `max_tags` wirken **beim Lesen** (Sync), nicht beim Taggen:

- `document_tags` speichert **alle plausiblen Kandidaten mit Confidence**. Der Sink hängt beim Sync nur
  die `≥ min_confidence` an, optional gekappt auf die **Top-`max_tags`** nach Confidence.
- **Folge:** Schwelle/Cap sind **freie Knöpfe** — ändern = einfach **re-syncen**, **kein** LLM-Re-Run.
  Sie fließen **nicht** in `taxonomy_fp` ein, markieren also nichts als stale.

*Verworfene Alternative (tag-time Filter):* einfacheres Schema (keine `confidence`-Spalte), aber jede
Schwellenänderung erzwingt `spine tag --all` (LLM-Kosten). Read-time gewinnt, da Experimentieren billig
bleiben soll.

`max_tags` schützt zusätzlich gegen ein Modell, das alles taggt (Top-N nach Confidence behalten).

## 9. CLI + Config — vollständig optional

- **`python -m spine tag`** — klassifiziert alle **stale** Konversationen. Flags: `--taxonomy`,
  `--base-url`, `--model`, `--api-key`, `--all` (Fingerprints ignorieren → alles re-taggen,
  *erzwungenes Re-Tagging*), `--db`. (`--source <name>` als spätere Verfeinerung möglich.)
- **`[tagger]`-Block** in spine.toml (neuer `TaggerConfig`, spiegelt `SinkConfig`): `taxonomy`,
  `min_confidence` (Default `0.0`), `max_tags` (Default keine Kappung), `max_chars`, plus
  LLM-Endpoint (`base_url`, `model`, `api_key`). Alle optional; Parsing/Validierung analog `[sink]`.
- **`--tag` Opt-in an den Intake-Kommandos:** `run`, `ingest` und `import` bekommen ein optionales
  **`--tag`**, das einen Tag-Pass **inline** aktiviert:
  - **`run --tag`** = **ingest → tag → sync** (in dieser Reihenfolge): die frisch ingestierten
    Konversationen werden **vor** dem Sync getaggt, sodass die neuen Tags im selben Lauf angehängt
    werden.
  - **`ingest --tag` / `import --tag`** = Intake, dann Tag-Pass über die nun stale Konversationen
    (kein Sync — diese Kommandos pushen nicht).
  - `--tag` macht einen **normalen stale-only** Pass (neue/geänderte Konvs); der Force-alles-Pfad
    bleibt das explizite `spine tag --all`.
  - `--tag` erfordert einen `[tagger]`-Block; ohne ihn → sauberer Fehler.
- **Optionalität bleibt der Default:** ohne `--tag` (und ohne separaten `spine tag`-Lauf) ist die
  Tabelle leer und alles verhält sich **exakt wie heute**. `run`/`ingest`/`import` taggen **nie**
  ungefragt.

## 10. Sink-Integration — Pass-through, ein Feld

- `SinkDocument` bekommt `tags: tuple[str, ...] = ()`.
- `SinkRunner` holt pro Konversation `TagStore.get(document_id, min_confidence, max_tags)` (es hat die
  Basis-`document_id` bereits in der Schleife, `runner.py:51`) und hängt die Tags an jedes Branch-Doc.
- `HindsightSink.upsert`: `if doc.tags: entry["tags"] = list(doc.tags)` — füllt Hindsights vorhandenes
  natives `tags`-Feld. Ein künftiger Honcho-Sink mappt dasselbe Feld auf seine Metadaten.
- `FakeSink` zeichnet Tags mit auf (Tests).
- **Rückwärtskompatibel:** leere Tags → Feld weggelassen → **byte-identisch zum heutigen Verhalten**.

Read-Knöpfe (`min_confidence`/`max_tags`) liest der Sync-Pfad aus `[tagger]`; fehlen sie, gelten die
Defaults (alles anhängen, keine Kappung). Tags bleiben unabhängig davon optional (leere Tabelle → keine
Tags).

## 11. Untagged-Handling (an Routing-Increment **vertagt** — hier nur Leitplanken)

Die Sorge „was passiert mit untagged Konvs in einem tag-gefilterten Brain?" ist primär eine
**Routing-Frage**, nicht eine Tag-Definitions-Frage — die read-time-Architektur entkoppelt beides
(Taxonomie später frei änderbar via `--all`).

- **Mentales Modell:** Per-Sink-Filter sind **Teilmengen eines Catch-all, keine Partition.** Sink
  **ohne** `tags`-Filter bekommt **alles** (heutiges Verhalten = Voll-Archiv-Bank); Sink **mit**
  `tags = ["Medical"]` bekommt **nur** die Teilmenge. „Untagged" = in keiner positiven Teilmenge →
  landet weiter im Catch-all. **Verloren geht nie etwas, solange ein ungefilterter Sink existiert.**
- **Reservierte Keys (Routing-Round, nicht v1):** `[sink] tags = [...]` (Include-Filter) und
  `[sink] include_untagged = true` (gefilterter Sink fegt zusätzlich Unkategorisiertes ein). Hook-
  Punkt: ein Filter auf `document_tags` in der `touched`/Branch-Schleife des `SinkRunner`.
- **Taxonomie-Leitlinie (gilt schon jetzt, Entscheidung „implicit untagged"):** `tags.txt` enthält
  **nur echte Domänen** — **kein** `other`/`misc`-Sammeltag. „Untagged" = 0 Zeilen ≥ Schwelle, rein
  zur Routing-Zeit behandelt. Grund: ein explizites `other` verleitet Modelle, faul den Sammeltopf zu
  wählen, was die echten Tags verwässert. Coverage-Lücken sind ein Routing-, kein Tagging-Thema.

## 12. Tests (TDD)

Mit `FakeClassifier` voll ohne Live-LLM:

- **`TagRunner` / Stale-Detection:** unverändert → übersprungen (**kein** LLM-Call); `content_fp`
  geändert → Re-Run; `taxonomy_fp` geändert → Re-Run; erster Lauf taggt alles.
- **Multi-Label & leer:** mehrere Tags je Konv; „kein Treffer" → state-Zeile, 0 Tag-Zeilen.
- **Re-Tag-Transaktion:** alte Tags weg, neue da, state aktualisiert.
- **`TagStore`:** CRUD; read-time-Filter `min_confidence`/`max_tags` (inkl. Top-N nach Confidence).
- **Taxonomie:** Parsing (Kommentare/Hinweise) + `taxonomy_fp`-Stabilität/-Änderung.
- **Sink:** `SinkDocument.tags` → `FakeSink`; `HindsightSink` baut `tags` im Request-Body; leere Tags →
  Feld fehlt (Rückwärtskompatibilität).
- **`LLMClassifier`:** striktes Parsen (nicht-Taxonomie-Tags verworfen), Retry-dann-leer bei kaputter
  Ausgabe — gegen einen gefälschten HTTP-Transport (kein echtes Netz).
- **CLI `--tag`-Verdrahtung:** `run --tag` ruft die Stufen in der Reihenfolge ingest→tag→sync;
  `ingest --tag`/`import --tag` triggern den Tag-Pass ohne Sync; ohne `--tag` kein Tag-Pass; `--tag`
  ohne `[tagger]` → Fehler (mit `FakeClassifier`, kein Live-LLM).

## 13. Non-Goals / Deferred

- **Routing / Per-Sink-Tag-Filter** (`[sink] tags`, `include_untagged`) — eigener Increment (§11).
- **Hierarchische Tags** — flat reicht; shallow Hierarchie später als `IT`+`IT/Python` ohne Schema-
  Änderung darstellbar.
- **Kalibrierte Confidence** (Logprobs/Multi-Sample/Self-Consistency) — v1 nutzt Modell-Selbst-
  Confidence als grobes Gate.
- **Auto-Tagging ohne Opt-in** — `run`/`ingest`/`import` taggen nur mit explizitem `--tag` (§9); ohne
  Flag passiert nichts.
- **Explizites `other`-Tag** — verworfen (implicit untagged, §11).

## 14. Entscheidungs-Log (2026-06-18)

- **Spine-seitig, pre-push, gecacht** — erzwungen durch das Kernziel „neues Brain in einem Jahr mit
  allen Daten testen": Tags müssen brain-agnostisch + replay-stabil sein. Hindsight-Extraktion scheidet
  aus (feingranular, brain-gebunden, post-push).
- **Approach 1** (dediziertes `tag`-Kommando, attach-only) gegenüber Lazy-im-Sync / Full-mit-Routing —
  kleinste Fläche fürs eigentliche Ziel; Tagging entkoppelt von Sync.
- **`content_fp` = Event-ID-Hash**, nicht Datum (replay-stabil, gratis aus content-hash-Identität);
  `document_id` bleibt stabil.
- **Taxonomie = separate Datei**, Pfad in spine.toml (Fingerprint-Isolation).
- **Flat, multi-label.**
- **Confidence read-time gefiltert** (`min_confidence`/`max_tags`), nicht tag-time → freies Tuning ohne
  LLM-Re-Run; Confidence wird gespeichert.
- **Implicit untagged** (kein `other`-Tag); Untagged-Routing per Catch-all/`include_untagged` vertagt.
- **`--tag` Opt-in** an `run`/`ingest`/`import` (Default aus); `run --tag` = ingest→tag→sync. Standalone
  `spine tag` bleibt zusätzlich.
- **Optional**: ohne `--tag` taggt nichts; leere Tabelle = heutiges Verhalten; stdlib-only Runtime bleibt.
