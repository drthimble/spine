# claude.ai Incremental Export (delta + Folder-Ingest) — Design

> Status: **DESIGN (2026-06-15) — Brainstorm abgeschlossen, vom Nutzer approved-pending-review.**
> Nächster Schritt: User-Review → `writing-plans` → TDD-Bau.
>
> **Kontext/Priorisierung (diese Session):** Bulk-Export ist der **bessere Langzeit-Routinepfad für
> Quellen mit Export** (claude.ai/ChatGPT/Perplexity) — verbatim Ground Truth, echte Zeitstempel,
> **kein Drift**. Der Write-MCP (`docs/superpowers/specs/2026-06-15-write-mcp-design.md`) ist gespect, aber
> **danach** sequenziert; seine bleibende Nische sind **export-lose Clients** + selektive Sofort-
> Saves, nicht claude.ai. Diese Arbeit macht den **wöchentlichen** claude.ai-Bulk nachhaltig.

## 1. Ziel

Den wöchentlichen claude.ai-Export **inkrementell** machen: pro Lauf nur die **veränderten/neuen**
Konversationen voll laden, nicht das ganze Konto. Löst die „skaliert irgendwann nicht"-Sorge (Kosten
= Aktivität der Woche, nicht Gesamthistorie) **und** verkürzt die ungeliebte (aber alternativlose)
Konsolen-Paste-Aufgabe spürbar (kleines Delta = schneller Lauf).

## 2. Constraint (unverändert, Ground Truth)

claude.ai steht hinter Cloudflare + TLS-Inspection; Extension per Richtlinie untersagt. **Beschaffung
bleibt das Browser-Konsolen-Snippet** `tools/claude_chat_export.js` (kein headless, kein Python-
Fetcher, kein Bookmarklet — claude.ai-CSP blockt `javascript:` sehr wahrscheinlich). Konservatives
Rate-Limiting bleibt (langsam ist ok — harte Nutzer-Vorgabe).

## 3. Zwei kleine Änderungen — kein Schema-/SSOT-/Sink-Eingriff

### 3.1 Snippet → inkrementell (`tools/claude_chat_export.js`)

State lebt **nicht** im gepasteten Code, sondern im **`localStorage`** des Browsers (persistiert
pro Origin über Läufe hinweg) — der Nutzer pastet jede Woche **dasselbe** Snippet, **ohne ein Datum
oder sonstigen Input** anzugeben.

- **Manifest:** `localStorage["claude_export_manifest_<ORG>"]` (pro-Org gescoped) = JSON
  `{conversation_uuid: updated_at}`, geschrieben vom **vorigen** Lauf.
- **Pro Lauf:**
  1. Manifest lesen (fehlt/leer ⇒ Voll-Baseline).
  2. Konversationsliste holen (billig, ein Call, wie heute).
  3. Pro Listen-Eintrag `c`: **changed = `c.uuid` nicht im Manifest ODER `c.updated_at` ≠ gespeichert.**
     `changed` ⇒ Voll-Body laden (`?tree=True&rendering_mode=raw`, wie heute) und in die Ausgabe
     pushen; sonst Fetch überspringen.
  4. Delta-Datei downloaden: `claude-export-<YYYY-MM-DD>.json` (Array nur der geladenen Konvs).
     `out.length === 0` ⇒ kein Download, nur Log „keine Änderungen".
  5. Manifest neu schreiben: für jede gelistete uuid das **aktuelle** `updated_at` — **außer** für
     `changed`-Konvs, deren Voll-Fetch **fehlschlug**: die behalten ihren **alten** Wert (oder
     bleiben abwesend) ⇒ Retry nächsten Lauf (kein stiller Verlust). Gedroppte/gelöschte Konvs
     fallen aus dem Manifest.
- **Escape-Hatch:** `window.CLAUDE_EXPORT_FULL = true` ⇒ Manifest ignorieren (Voll-Fetch), Manifest
  am Ende trotzdem neu schreiben (Re-Baseline). Multi-Org via `window.CLAUDE_EXPORT_ORG` (wie heute).
- **Safe degradation:** verlorenes Manifest ⇒ einmalig Voll-Export; idempotenter Ingest dedupliziert
  ⇒ **nie Datenverlust**, nur ein größerer Lauf.

### 3.2 Ingest → Ordner von Deltas (`spine/normalizer/claude_chat.py`)

`files_glob` von `"claude-export.json"` → **`"claude-export*.json"`**. Damit ingestiert ein **Ordner**
(`knowledge/claude-chat/`) **alle** Wochen-Deltas. `detect`/`parse` unverändert (content-basiert, je
Datei ein Array von Konv-Dicts). Das ist die **einzige** Code-Zeile am Spine.

## 4. Warum konversations-level Deltas korrekt sind

claude.ais `updated_at` ist **pro Konversation**; der Ingest ist **idempotent auf Turn-Ebene**
(content-hash). Eine *veränderte* Konversation wird **ganz** neu gesendet — alte Turns deduplizieren,
neue Turns hängen an, Regenerate/Edit ⇒ Fork via geteiltem `prev_id` (every-fork-wins). Also: ganze
geänderte Konv = einfachste korrekte, verlustfreie Einheit. Kein Turn-Level-Diff nötig.

Anker bleibt `compute_document_id(SOURCE, conversation_uuid)` — über alle Deltas hinweg **dieselbe**
`document_id` pro Konversation ⇒ Wachstum/Forks landen korrekt in derselben Lineage.

## 5. Routine & Doku

- Wochen-Delta nach `knowledge/claude-chat/` legen → `spine run` (ingest-all → sync).
- **Cadence:** Ende der Woche, nachmittags („nächste Woche aktuell starten"). **Nur
  dokumentiert** (`docs/claude-chat-import.md`) — kein externer Scheduler (Nutzer-Entscheid). Run-
  Guide ergänzen: Manifest-/Delta-Mechanik, `CLAUDE_EXPORT_FULL`-Re-Baseline, Ordner-Konvention.
- `spine.toml.example`: `[[knowledge]]` claude-chat zeigt auf den **Ordner** `knowledge/claude-chat/`
  (Glob greift).

## 6. Tests

- **Ingest/Normalizer (Python):** Ordner mit mehreren `claude-export-*.json`-Deltas; selbe
  Konversation in Woche-1-Delta (2 Turns) und Woche-2-Delta (4 Turns) ⇒ gewachsene Konversation
  **idempotent** (kein Dup; Fork nur bei echtem Regenerate). Glob greift dated Dateien, ignoriert
  fremde `*.json`.
- **Snippet (JS):** kein JS-Testharness im Projekt — Snippet wird **manuell shape-/live-verifiziert**
  (wie beim Original). Siehe §7.

## 7. Ground-Truth-Checks beim Bau / ersten Lauf (Projekt-Lektion: verifizieren)

1. **✅ BESTÄTIGT (2026-06-15):** Listen-Meta trägt `updated_at` (genau dieser Feldname) als
   **Mikrosekunden-ISO-8601-Datetime** (`2026-06-15T21:24:31.846725Z`) — live gegen
   `/api/organizations/<org>/chat_conversations` geprüft. Datetime (nicht date-only) ⇒ Change-Detection
   ist exakt; der Edge-Case „selbe-Tag-Edit nach dem Export" entfällt.
2. **`localStorage` persistiert** über Paste-Läufe in der Browser-Umgebung des Nutzers.
3. **Delta-Ordner ingestiert sauber** (Tests + ein realer Lauf).

## 8. Non-Goals / Deferred

Turn-Level-Deltas; gemergte Einzeldatei (Snippet kann lokale Vordatei nicht lesen); headless/
automatisierter Fetch (Cloudflare); Bookmarklet (CSP); Konsolidieren/Pruning der wachsenden Delta-
Sammlung (idempotent + schnell für Jahre — YAGNI; ggf. später nur-neue-Datei-Ingest); Löschen
gelöschter Konvs aus der SSOT (append-only); Inkrementalität anderer Quellen (separat, falls je).

## 9. Entscheidungs-Log (2026-06-15)

- **Bulk-inkrementell zuerst**, Write-MCP danach (Bulk = besserer Langzeit-Pfad für Export-Quellen:
  Fidelity, echte Zeitstempel, kein Drift).
- **State im `localStorage`** (pro-Org-Manifest `{uuid: updated_at}`), **kein Datum/Input** beim
  Paste; Voll-Baseline als safe fallback; `CLAUDE_EXPORT_FULL`-Re-Baseline.
- **Delta-Dateien** `claude-export-<date>.json` + **`files_glob = "claude-export*.json"`** ⇒ Ordner-
  Ingest. Einzige Spine-Änderung.
- **Konversations-level Deltas** (claude.ais `updated_at` ist pro-Konv; Turn-Dedup idempotent).
- **Cadence nur dokumentiert**, kein Scheduler.
