# Phase 2 (+ Phase-1-Rework) — Lineage-Modell & HindsightSink: Design

> **Stand: 2026-06-06. Freigegebener Spec** (Brainstorm-Ergebnis, vom Nutzer bestätigt). Definiert
> das **Lineage-Speichermodell** + `HindsightSink` für Phase 2.
> **✅ IMPLEMENTIERT + e2e-verifiziert (2026-06-06):** 68 Tests grün; Plan
> `docs/superpowers/plans/2026-06-06-phase2-lineage-sink.md`; Replace-mode + every-fork-wins live gegen die
> Mini-`:latest`-Instanz bewiesen (s. `spike/RESULTS.md` §Phase-2-Verifikation).
>
> **Amendiert/ersetzt** die Identitäts-/Projektions-Teile des Phase-1-Spine-Designs
> (`docs/superpowers/specs/2026-06-05-phase1-spine-design.md`): §4 (Schema), §5 (Idempotenz/latest-wins),
> §6 (`document_id`/Normalisierung), §12 (Read-Side) → `seq` wird zu `prev_id` (Hash-Kette),
> **every-fork-wins** statt latest-wins, minimale **NFC**-Normalisierung. Die übrigen
> Phase-1-Teile (Perplexity-Parsing, append-only/WAL/Immutability-Trigger, CLI,
> Ingest-Atomarität) gelten **unverändert** weiter. Implementierungsplan: siehe `docs/superpowers/plans/`.

---

## 0. Worum es geht (Ausgangslage)

Phase 2 sollte ursprünglich sein: `HindsightSink` + Per-Sink-Offset + Replay, mit
**latest-wins-Projektion** pro Slot `(source, document_id, seq)` und **conversation-batching**
(eine ganze Konversation = ein Retain-Item). Die Brainstorm-Session hat zwei Dinge bewiesen,
die das Fundament verschieben:

1. **Hindsight-Verhalten ist jetzt verifiziert** (vorher angenommen) — `document_id` ist ein
   idempotenter **Replace**-Schlüssel.
2. Der Nutzer will **Forks und Status-über-Zeit erhalten** (nicht latest-wins). Das macht
   latest-wins als *Speichermodell* obsolet und zwingt — aus **Korrektheitsgründen**, nicht aus
   Geschmack — `seq` durch eine **Lineage** (`prev_id`) zu ersetzen.

Daraus folgt ein **Kern-Schema-Rework von Phase 1** + ein darauf aufbauender Sink. Der Nutzer
hat Rework/Rewrite zur Sauberkeit ausdrücklich freigegeben („any rework is not too much … even
a full rewrite is not out-of-scope if the results are much cleaner"), solange wir früh sind
(nur Fixtures + wenig echte Daten).

## 1. Die zentrale Entscheidung — ✅ ENTSCHIEDEN (2026-06-06)

> **every-fork-wins IST das Speichermodell.** latest-wins ist nur noch eine **optionale
> Sink-Config** (später), nicht mehr Storage. **Der SSOT muss beide Modi bedienen können.**

Begründung (vom Nutzer getrieben): Forks sind selten, aber wenn sie auftreten, tragen sie echtes
Wissen (Status-Verlauf, parallele Exploration, dieselbe Frage an mehrere KIs). Prozess-getriebene
Chats (künftig prominenter, u.a. aus OpenWebUI) haben oft **feste Eröffnungen** bei wechselndem
Inhalt — die werden über die Lineage automatisch als Geschwister im Baum erhalten. Alles Folgende
baut darauf auf.

## 2. Verifizierte Hindsight-Grundlage (Ground Truth, nicht Annahme)

Aus den offiziellen Hindsight-Docs (Quellen unten):

- **`document_id` = idempotenter Upsert, Default = REPLACE.** Re-Retain mit gleicher
  `document_id` → *„it and all its associated memories are deleted before the new content is
  processed and inserted"*. Kein Doppeln.
- **Best Practice: ganze Konversation als EIN Item** unter einer `document_id`; wächst sie →
  erneut die **vollständige** aktualisierte Konversation mit derselben id retainen → Replace.
  Rationale: Teil-Updates erzeugen „conflicting interpretations and broken temporal
  relationships"; „Full replacement is deterministic." Atomar (Query sieht alt **oder** neu).
- **`update_mode: "append"`** existiert — aber für *Streaming* (Logfile/Journal,
  Nachricht-für-Nachricht) und **kann keinen geforkten/editierten Turn ersetzen** → für uns
  falsch.
- **Per-Document DELETE existiert** (`DELETE … /documents/{id}`); **kein** Per-Memory-Delete
  (nur Dokument-Granularität — vgl. Hermes-Issue #23023).
- **Ohne `document_id`** → zufällige UUID pro Request → Duplikate. (Deckt den Spike-Befund
  „keine Dedup auf Input-Ebene" — das war der No-`document_id`-Fall.)

**Konsequenz:** Recency-Trigger (welche Konversationen änderten sich) und `document_id`-Replace
(wie aktualisiere ich jede) sind **kein Entweder-oder — sie kombinieren.** Der Offset-Cursor
wählt die geänderten Konversationen; für jede projizieren wir die vollständige aktuelle Branch
und replace-upserten sie unter ihrer (Sink-)`document_id`. Das ist exakt Hindsights empfohlenes
Muster.

**Caveat:** Docs beschreiben aktuelles Hindsight; unser gepinntes `:latest` (Spike-Stand) muss
das verifizieren — gehört ohnehin in den e2e-Lauf (Replace + ob `update_mode` auf dieser Version
existiert).

## 3. Das Lineage-Modell (Phase-1-Schema-Rework)

**Kernidee:** Events sind Knoten in einem Baum pro `document_id`. Identität ist eine
**Hash-Kette**. `prev_id` ersetzt `seq`. Es gibt **kein latest-wins im Storage** — „Branches"
sind Wurzel-zu-Blatt-Pfade.

### 3.1 Warum `seq` weg muss (Korrektheit, nicht Geschmack)

Latest-wins *kollabiert* Branches → ein geteilter Knoten ist harmlos. Sobald wir **alle**
Branches erhalten, hat `seq`-basierte Identität einen latenten Baum-Korruptions-Bug:

> Zwei Branches forken bei Turn 2, sind gleich lang, und enden beide mit demselben Schluss-Turn
> — z.B. `"Danke, hilft"` bei Turn 5. `seq`-Identität: beide berechnen
> `hash(document_id, seq=5, role, "Danke…")` → **gleiche `id`** → `INSERT OR IGNORE` dedupliziert
> auf **eine Zeile**, deren einziges `prev_id` nur in *eine* Branch-Ahnenreihe zeigt. Läuft der
> Sink die *andere* Branch vom Blatt rückwärts, springt er an diesem Knoten in die **falsche**
> Lineage. Baum still korrumpiert.

Das ist nicht „selten egal": ein treuer SSOT darf seine Korrektheit nicht davon abhängig machen,
dass Inhalte nicht zufällig kollidieren.

### 3.2 Die Lösung: Hash-Kette

`id = sha256(json([source, document_id, role, content, prev_id]))` — eine **Kette**:
gleiche Ahnenreihe + gleicher Inhalt → dedupliziert (Wachstum/Prefix-Sharing funktioniert
weiter); andere Ahnenreihe → andere `id` (Branches bleiben getrennt, egal welcher Inhalt).

Verifikation an base/-2/-3 (gedanklich):
- **base:** `Q1(prev=∅) → A1(prev=Q1) → Q2(prev=A1) → A2(prev=Q2)` — Kette.
- **-2 (Growth):** Q1..A2 identische Kette → dedup; `Q3(prev=A2), A3(prev=Q3)` neu → angehängt.
- **-3 (Fork):** Q1..A2 dedup; `Q3'(prev=A2)` — gleicher Parent wie Q3, anderer Inhalt → andere
  `id` → Geschwister unter A2 (Fork erkannt); `A3'(prev=Q3')`.

`seq` → entfällt (Position = Tiefe in der Kette, ableitbar). `document_id`-Anker bleibt
**unverändert** (erste Runde, Q1; Wurzel = Turn mit `prev_id = NULL`). Status-Re-Asks
(gleiche Q1, anderes A1) sind dann einfach Geschwister unter Q1 → **kein** Q1+A1-Anker nötig.

### 3.3 Was sich am Schema ändert / was bleibt

**Ändert sich:**
- `content_hash_id(...)` → Hash-Kette mit `prev_id` statt `seq`.
- `RawEvent`/`Event`: Feld `prev_id` (ersetzt `seq`).
- `log` DDL: Spalte `prev_id` statt `seq`; Index `(document_id, prev_id)` (Kinder/Forks finden)
  + `(document_id)`; Projektion = Baum-Walk statt latest-wins-per-Slot.
- Normalizer: emittiert `prev_id` (kennt seine lineare Reihenfolge je Datei trivial).
- export/import (JSONL): trägt `prev_id`.
- Tests: alle Identitäts-/Idempotenz-/Fork-Tests neu (alle `id`s ändern sich → Fixtures
  re-ingestieren). Phase-1-Spec neu geschrieben.

**Bleibt unverändert (Reuse — kein Voll-Rewrite):**
- Perplexity-**Parsing** (Runden-Split, Rollen-Mapping, Citation-Inlining).
- Append-only / WAL / Immutability-Trigger.
- CLI-Struktur, Pro-Datei-Atomarität des Ingest.

### 3.4 Anker-Normalisierung & ID-Längen (Refinement 2026-06-06)

**Missverständnis ausgeräumt — `[:32]` kürzt den OUTPUT, nicht den Input.**
`sha256(normalize_anchor(zeile)).hexdigest()[:32]` hasht die **ganze** Zeile; `[:32]` nimmt nur
die ersten 32 Hex-Zeichen des *Hashes* (= 128 Bit, kollisionssicher ~2⁻¹²⁸). → Wird beim Fork
Zusatz-Info an den Prompt gehängt, ändert sich der gesamte Input → anderer Hash → andere
`document_id`. **Wird erkannt.** (Fall „gleiche Zeichenkette doppelt" → Dedup, kein Thema.)

**Normalisierung — so wenig wie möglich (Prinzip: Format strippen, Text behalten).**
Schlüsseleinsicht (Nutzer): Driften kann über die Zeit das **Export-FORMAT** (Markup/Deko, fett,
Logo, Citation-Marker, geänderte Renderung) — der **reine getippte Text** driftet nicht
(Re-Exporte byte-identisch). Also normalisieren wir nur das Format-Kontrollierte, nicht den Text.
Aktuell ist `normalize_anchor` (NFKC → casefold → **nur alphanumerisch**) zu aggressiv: kollabiert
`2+3` == `2-3`, faltet Groß/Klein und Wort-Spacing — im Deutschen bedeutungstragend. Neu:

- **Deko/Markup strippen** — passiert bereits im Parser (`_clean_decoration` + Citation-Marker +
  Heading-Struktur). *Das* ist die eigentliche Normalisierung und ein **Parse-Belang**, kein
  Zeichenfilter auf dem Endstring.
- **Unicode → NFC** (kanonische Form: präkomponierte Umlaute, kombinierende Akzente). **NICHT
  NFKC** — faltet Kompatibilitätszeichen zu aggressiv (`x²`→`x2`, Brüche, Ligaturen) → ändert
  Bedeutung.
- **KEIN casefold, KEIN alnum-strip, KEIN whitespace-strip.** Deutsch: Groß/Klein grammatisch
  bedeutungstragend (Wandern/wandern); Space kann (selten) Bedeutung ändern; Operatoren bleiben
  unterschieden. **Text = Text.**

Unter every-fork-wins ist jede Rest-Drift (→ False-Split) benign (Log behält alles, beide Branches
erhalten) — **weniger Normalisierung ist strikt sicherer**, Präzision gewinnt.

> **Merkhilfe — was NFC mit „Lösung" macht (und was nicht).** NFC vereinheitlicht nur *dieselbe
> Glyphe in verschiedener Code-Point-Schreibweise*:
> - ✅ `Lösung` mit ö = `U+00F6` (präkomponiert) **==** `Lösung` mit ö = `o` + `U+0308`
>   (kombinierendes Trema) — optisch identisch, andere Bytes → NFC macht sie gleich.
> - ❌ `Loesung` (oe-Umschrift) und `Lo"esung` (Buchstabe + literales `"`) bleiben **verschieden** —
>   das ist anderer *Text*, keine andere *Kodierung* desselben Zeichens. NFC fasst sie nicht zusammen.
> - ❌ Groß/Klein (`Lösung` vs `lösung`) bleibt getrennt (das wäre casefold — bewusst weggelassen).
>
> Faustregel: NFC behebt „gleiches Zeichen, andere Code-Points" — es weiß **nicht**, dass ein
> deutscher Leser `oe` als Ersatz für `ö` meint (das ist Transliteration, eine andere Ebene).

**Konsistenz (Antwort auf „warum erste Zeile anders als Fork-Zeile?"):** Anker (`document_id`)
**und** fork-doc-id leiten sich **beide aus der kanonischen Content-Form ab, identisch
normalisiert** (Deko-clean + NFC) — keine Sonderbehandlung der ersten Zeile. Praktisch: NFC auch
auf den kanonischen `content` (Parse-Zeit) → Lineage-`id` und Anker hashen denselben Text;
`document_id = source:trunc(sha256(NFC(clean(erste Runde))))`.

**Bewusst NICHT:** markdown-emphasis-Stripping (`**fett**`) im Anker — bräuchte markdown-aware
Parsing (sonst bricht `2*3`), erste Fragen haben praktisch nie Emphasis, Drift wäre benign.
Over-Engineering. **Jetzt ändern** (Re-Ingest läuft durch den Lineage-Rework ohnehin).

## 4. HindsightSink (Phase 2, auf dem Lineage-Modell)

- **Per-Sink-Offset-Cursor** = Recency-Trigger. `read(from_offset)` liefert neue Events;
  Cursor begrenzt die Arbeit auf **geänderte** Konversationen.
- Pro betroffener `document_id`: Baum lesen (via `prev_id`), **Branches (Blatt-Pfade)
  enumerieren**, jede Branch von Wurzel→Blatt rendern → **ein** Hindsight-Item → replace-upsert
  unter der **Sink-`document_id`** der Branch.
- **Sink-`document_id` (= „fork-doc-id"):** fork-**point**-verankert (stabil über Wachstum),
  Konvention **first-seen-Branch behält den Trunk** (= log-`document_id`), spätere Forks hängen
  einen Suffix an. **Suffix = die Lineage-`id`(s) der Fork-Entscheidungen der Branch** (welcher
  Turn an welchem Fork-Punkt gewählt wurde) — **NICHT** eine neu gehashte „divergente Zeile".
  Begründung: die Lineage-`id` ist die volle content-hash-Identität → **eindeutig pro Branch**
  (keine Normalisierungs-Kollision, die zwei echte Branches in EIN Hindsight-Doc überschreiben
  würde), **wachstums-stabil** (Tip bewegt sich, Fork-Entscheidungen nicht), deterministisch.
  **Stabil & bei Ingestion berechenbar, nie Update nötig.**
  - **Aber NICHT in `events` speichern** (Punkt 1): Prefix-Turns gehören zu mehreren Branches →
    keine 1:1-Abbildung; der Sink muss die Konversation ohnehin ganz lesen zum Rendern → bekommt
    die Fork-Struktur aus `prev_id` quasi gratis; Walk ist billig. Falls je nötig: separate
    *mutable* `branches`-Tabelle (YAGNI), nie denormalisiert in den immutable Log.
- **Replay** = derselbe Sink ab Cursor 0 in leere Bank. Kein Extra-Code.
- **latest-only** = optionale Sink-Projektion (Blätter eines Baums auf das max-offset-Blatt
  kollabieren, pro Source) — *falls* je eine Source Supersession will. Storage bleibt voll.

## 5. Vereinheitlichung (warum das Modell sauber ist)

Forks, **Status-über-Zeit-Re-Asks** und **prozess-getriebene Chats mit fester Eröffnung** sind
alle dasselbe: **Geschwister im Lineage-Baum.** Alle erhalten, `document_id`-Anker bleibt simpel.

- `document_id`-Ableitung ist **pro Normalizer (pro Source)** → künftige Sources (OpenWebUI/
  Prozess) wählen ihren *eigenen* Anker (z.B. Per-Run-Diskriminator), ohne Perplexity zu stören.
- Hochfrequente Prozess-Chats (viele Branches unter einer `document_id` → Sink-Bloat) löst die
  *Normalizer-Anker-Wahl der jeweiligen Source* (Per-Run = eigene `document_id`). **Erst
  entscheiden, wenn die Source landet.**

## 6. Kosten-Realität (Punkt 1, beantwortet)

- **Forks finden:** mit `prev_id` indiziert = „Parent mit >1 Kind", `GROUP BY prev_id HAVING
  COUNT(*)>1` je `document_id` — indizierte Aggregation über Konversations-Größe → sub-ms.
- **SHA:** µs pro Fork-Punkt, Forks selten; wir SHA-en ohnehin jeden Turn beim Ingest. Kein
  Bottleneck.
- **Cursor** begrenzt Arbeit auf Churn, nicht Gesamtdaten — das ist der einzige Hebel, der zählt.
- → **Keine gespeicherte fork-doc-id-Spalte.** Architektonischer Grund: derived state +
  append-only (kann nicht zurückgeschrieben werden). On-the-fly berechnen.

## 7. Scope dieses Zyklus

**IN:** Phase-1-Lineage-Rework (Schema/Identität/Normalizer/export-import/Tests) → `HindsightSink`
+ Per-Sink-Offset + Branch-Rendering + Replay → **e2e-Lauf auf dem Mini** (verifiziert zugleich
Replace-mode auf der gepinnten Version).

**OUT (eigene Zyklen):** per-Step-LLM-Tuning (orthogonal, eigene Verifikation: bricht reflect-
thinking JSON?); deploy/-Layout-Versionierung (STATE.md-Schritt 3); per-Source-Anker für
Prozess-Sources; `branches`-Cache-Tabelle (YAGNI).

## 8. Entschiedene Punkte (alle bestätigt 2026-06-06)

1. ✅ **PIVOT:** every-fork-wins ist das Speichermodell. latest-wins = optionale Sink-Config
   später; SSOT kann beides.
2. ✅ `prev_id` **im** Hash (Hash-Kette, §3.1-Korrektheit); `seq` wird **entfernt**. Umsetzung:
   **vor Löschen alle `seq`-Nutzungen gegenchecken** (id-hash, idx_slot, Projektion, Tests,
   export/import) — als Task im Plan.
3. ✅ Replace-mode + `update_mode`-Verfügbarkeit auf dem gepinnten `:latest` im e2e verifizieren
   (Ground-Truth, Phase-0-Lektion).
4. ✅ fork-doc-id **nicht** in `events` — at-sink ableiten (§4/§6).
5. ✅ Normalisierung minimal (§3.4): nur Deko-strip (Parser) + **NFC**; kein casefold/alnum/
   whitespace-strip; Anker & fork-doc-id identisch aus kanonischem Content; fork-doc-id-Suffix
   via Lineage-`id`.

## 9. Umsetzungs-Skizze (→ detaillierter Plan in `docs/superpowers/plans/`)

TDD durchgehend; pro Schritt Subagent (Opus) + Reviewer danach (Arbeitsweise-Memory). Reihenfolge
respektiert „Schema = Schlüsselstein zuerst":

1. **Schema:** Hash-Kette + `prev_id`; Tests: `id` deterministisch, ändert sich bei Ahnen/Inhalt,
   nicht bei ts/meta; Diamond-Fall (gleicher Inhalt, andere Ahnen → andere `id`).
2. **Log:** DDL `prev_id` + Indizes; `append` idempotent; `read(from_offset)`; Immutability/WAL
   bleiben. Tests inkl. Fork-Geschwister unter gleichem Parent.
3. **Normalizer:** `prev_id` emittieren (lokale Reihenfolge); golden-Events neu; base/-2/-3
   Growth/Fork-Invarianten am Lineage-Modell.
4. **Ingest:** unverändert in Struktur; Validierung um `prev_id`-Konsistenz erweitern.
5. **export/import:** `prev_id` round-trip.
6. **Sink (neu):** Per-Sink-Offset-Store (separate mutable Tabelle, NICHT in `events`);
   Branch-Enumeration; fork-doc-id (fork-point, first-seen-trunk); HindsightClient-Naht (faked
   für TDD) → render + replace-upsert; Replay ab 0.
7. **Replace-mode-Probe + e2e** gegen den Mini (Ground-Truth-Verifikation, Bank-Count/Logs, nie
   Chat-Antwort — Phase-0-Lektion).

## Quellen

- Hindsight retain API — https://hindsight.vectorize.io/developer/api/retain
- Hindsight documents (Upsert/Replace/Delete) — https://hindsight.vectorize.io/developer/api/documents
- „Document upserting: keeping evolving conversations fresh" — https://nicoloboschi.com/posts/20251222/
- Hindsight Repo — https://github.com/vectorize-io/hindsight
- Phase-1-Spine-Design (Identitäts-/Projektions-Teile amendiert, s. Header) — `docs/superpowers/specs/2026-06-05-phase1-spine-design.md`
- Spike-Ground-Truth — `spike/RESULTS.md`
