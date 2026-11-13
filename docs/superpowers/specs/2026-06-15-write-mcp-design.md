# Write-MCP (local-first, Bearer) — Design

> Status: **DESIGN (2026-06-15) — Brainstorm abgeschlossen, vom Nutzer approved-pending-review.**
> Nächster Schritt: User-Review dieses Dokuments → `writing-plans` → TDD/subagent-driven Bau.
>
> **Ablöser (für v1) des OAuth-/Public-Designs** `docs/superpowers/specs/2026-06-07-mcp-write-ingest-design.md`
> (dort jetzt DEPRECATED-Banner). Jenes Dokument bleibt der Plan für die spätere **öffentliche
> Exposition** (Claude Web/iPhone via OAuth 2.1). Dieses hier ist der **local-first, Bearer-Token,
> LAN/VPN**-Weg — der pragmatische erste Schritt. Komplementär zum Read-Pfad: Reads laufen bereits
> über **Hindsights eigenen MCP-Server** (read-only in Hindsights Settings erzwungen) — dieses
> Dokument ist die **Write-/Ingestion-Seite** (Schreiben in die SSOT, *nicht* an die Brains).

## 1. Ziel & Motivation

Live-Schreibpfad in die SSOT über ein **MCP-`save`-Tool** → **tägliche Datensammlung** als Routine-
Pfad. Die SSOT ist die verlustfreie Quelle für mehrere Sinks (Kern-Feature C, Plurality input-
seitig). **Live = Routine**; **Bulk-Import = Bootstrap + historischer Backstop** (kooperations-
unabhängig).

**v1-Leitsatz:** kleinster korrekter Schritt. *Foundation only* — Write-Seam + ein `save`-Tool +
Bearer-Auth, lokal auf dem Mini. Inkrementelles/Pro-Turn-Capture, OAuth/Public, Per-Client-Policy,
Web-Frontend sind **spätere, additive Zyklen über denselben Seam** (§14).

## 2. Topologie (Ground Truth, 2026-06-15)

- **Mini** (always-on): Hindsight **+** SSOT (`spine.db`) **+** Bulk-Export-Dateien — **alle
  gebackupt** (Dateien *und* SQLite-DB). Die gesamte Spine-Pipeline (ingest, sink, künftig
  write-mcp) läuft hier.
- **LAN-/Heimnetz-Clients** (Claude Desktop auf dem Mac, später OpenWebUI etc.): erreichen den Mini
  über das Heimnetz; **kein** Client läuft auf dem Mini. Off-LAN-Zugriff via **VPN** ins Heimnetz.
- Folge 1: Der Write-MCP läuft **auf dem Mini**, neben den Daten, die er schreibt.
- Folge 2: Die im OAuth-Design (§8) als „neu load-bearing" markierte **Durability-Anforderung ist
  bereits erfüllt** — das vorhandene Backup deckt die unersetzlichen Live-Daten ab.

## 3. Architektur-Entscheidung

- **In-process, kein FastAPI-Layer.** Der MCP-Server ist Python und importiert die Spine-Write-
  Funktion **direkt** — kein zweiter HTTP-Hop. Der im alten Design gewünschte „generische Server-
  Seam" wird damit zu einer **reinen Python-Funktion** (`spine/write.py`), nicht zu einer HTTP-
  Grenze. Ein späterer öffentlicher/OAuth-Server kann dieselbe Funktion wrappen, ohne sie zu ändern.
  (Der FastAPI-Layer im alten Design war nur durch die öffentliche Exposition motiviert — die ist
  vertagt.)
- **Zwei neue Einheiten, sauber entlang der bestehenden stdlib/deps-Grenze:**
  - **`spine/write.py`** — *neu, stdlib-only, Teil des Cores.* Reine Funktion, der Write-Seam (§4).
    Vollständig ohne Server unit-testbar.
  - **`server/`** — *neues Top-Level-Package, trägt die Dependencies* (`mcp` / FastMCP). FastMCP-
    **streamable-HTTP**-Server, ein `save`-Tool, Bearer-Auth, Config. Importiert `spine.write`.
- **Core-Spine bleibt stdlib-only**; alle dependency-tragende, „unsichere" Oberfläche lebt in
  `server/`. („stdlib-only" ist im `server/`-Layer explizit **kein** Gebot.)
- **SSOT-Datei bleibt hinter dem Server** — nie direkt vom Netz erreichbar.

## 4. Der Write-Seam (`spine/write.py`)

Vertrag (eine reine Funktion):

```
ingest_turns(source: str,
             turns: list[Turn],          # Turn = {role: "user"|"assistant", content: str}
             *, title: str | None = None,
             ingested_at: str) -> WriteResult
```

Ablauf — **kein neues SSOT-Werkzeug**, nutzt die bestehende Maschinerie:
1. **Anker bestimmen:** erste `user`-Nachricht in `turns` →
   `document_id = compute_document_id(source, first_user_content)` (§6).
2. **RawEvents bauen:** lineare Kette über die Turns. `key = str(index)`,
   `parent_key = str(index-1)` (erster Turn: `parent_key = None`); alle mit demselben
   `document_id`, `role` je Turn, `ts = None` (→ Fallback auf `ingested_at` in `finalize`),
   `ts_source = "ingest"`, `meta` = server-seitige Zusatzinfo (Titel/Client; **nicht** identitäts-
   relevant, §6).
3. **`ingest.build_events(raws, ingested_at)`** — übersetzt `parent_key` → content-hash-`prev_id`,
   validiert (dangling parent / duplicate key / child-doc-id≠parent — letzteres kann hier nie
   auftreten, da alle Turns dieselbe `document_id` teilen) und `validate_event`.
4. **`EventLog.append(events)`** — idempotent (`INSERT OR IGNORE` auf `UNIQUE(id)`; Immutability-
   Trigger verbieten UPDATE/DELETE). Gibt die Zahl neu eingefügter Events zurück.

`WriteResult` = `{document_id, turns_received, events_new}`. Liefert genug, dass der Server eine
Bestätigung formulieren kann; `document_id` ist zugleich der Keim für einen späteren
Continuation-Token-/Inkrement-Handshake (§14).

**Validierungs-/Reject-Regeln (Hartfehler → saubere Exception, kein partieller Append):** leere
`turns`; keine `user`-Nachricht (kein Anker bestimmbar); leerer Turn-`content`; `role` ∉
{`user`,`assistant`}. Pro-`save`-Atomarität analog zur Pro-Datei-Atomarität im Bulk-Ingest.

## 5. `save`-Tool-Schema

- **Input (strukturierte Turns, kein Text-Blob):**
  - `conversation: list[{role: "user"|"assistant", content: str}]` — die **ganze** Konversation,
    **verbatim**.
  - `title?: str` — optional, landet in `meta`.
- **Tool-Beschreibung trägt die Capture-Policy** (Client-seitig, §10): „Sende die *vollständige*
  Konversation **wortgetreu** — nicht zusammenfassen, nicht umformatieren, keine Turns auslassen."
  Das ist der einzige Hebel für Reproduktions-Treue (§8).
- **Output:** kurze Bestätigung + strukturierte Felder (`document_id`, `turns_received`,
  `events_new`, `status`). Begründung strukturiert: liefert dem Modell eine prüfbare Rückmeldung und
  bereitet den Inkrement-Handshake vor.
- **Strukturierte Turns statt Blob**, weil sie Rollen-Grenzen sauber erhalten und genau das sind,
  was ein späterer Honcho-Sink (Sessions/Messages) braucht. Ein Markdown-Blob würde einen fragilen
  Re-Parser erzwingen — **verworfen**.

## 6. Identität, Anker & Idempotenz

**Content-Hash-Identität (aus `spine/schema.py`, unverändert):**
`id = sha256([source, document_id, role, content, prev_id])`. **Nur diese fünf Felder** bilden die
Identität. `ts`, `ts_source`, `ingested_at`, `meta`, `offset` sind **nicht** im Hash.

**SSOT-Spalten-Mapping für den Live-`/save`-Pfad:**

| Spalte | im Identity-Hash? | Live-`/save`-Wert |
|---|:--:|---|
| `id` | *ist* der Hash | `sha256([source, document_id, role, content, prev_id])` |
| `source` | ✅ | `X-Spine-Source`-Header (§9) |
| `document_id` | ✅ | `{source}:{sha256(nfc(first_user_content))[:32]}` |
| `prev_id` | ✅ | aus `build_events`-Verkettung |
| `role` | ✅ | je Turn (`user`/`assistant`) |
| `content` | ✅ | je Turn, verbatim |
| `ts` | ❌ | `= ingested_at` (Empfangszeit) |
| `ts_source` | ❌ | `"ingest"` |
| `ingested_at` | ❌ | Server-Empfangszeit (ISO8601, UTC) |
| `meta` | ❌ | server-gesetzt (Titel/Client) — frei |
| `offset` | ❌ | SQLite-Auto-PK |
| `schema_version` | ❌ | `1` |

**Anker = inhaltsbasiert** (erste `user`-Nachricht), wie Perplexity — es gibt live keine Provider-id.
Kein Wall-Clock-Anteil im Anker (das hielte Re-`/save` idempotent ↔ würde es sonst brechen).
**Erste User-Nachricht geändert ⇒ neue Konversation** (neue `document_id`).

**Idempotenz-Reichweite (wichtig, ehrlich):** Sauberes Dedup beim erneuten `/save` verlangt die
**wortgetreue Reproduktion der *ganzen* Konversation**, nicht nur der ersten Zeile:
- Die erste `user`-Nachricht bestimmt die `document_id` (Konversations-Gruppierung). Drift hier ⇒
  *komplett neue* Konversation (Voll-Duplikat). **Unwahrscheinlichste** Drift: kurz, menschen-
  verfasst, zuerst kopiert.
- **Jeder** Turn-`content` steckt in der Hash-Kette. Drift in einem *späteren* Turn ⇒ dieser Turn
  und alles danach bekommen neue ids, die denselben Eltern-Knoten teilen ⇒ **spurious Fork** ab dem
  Divergenzpunkt (every-fork-wins behält beide ⇒ duplizierter Schwanz im Recall).

Siehe §8 für Wahrscheinlichkeit, Blast-Radius und Mitigation.

## 7. Zeitstempel — server-seitig

Die Konversation trägt **keine verlässlichen Pro-Turn-Zeitstempel** (das Modell kennt keine Wall-
Clock-Sendezeiten; Claude Desktop exponiert sie nicht). Daher: `ts = ingested_at` (Empfangszeit),
`ts_source = "ingest"`. Das Schema ist genau dafür gebaut (`finalize`: `ts = raw.ts if raw.ts else
ingested_at`; `"ingest"` ist einer der zwei legalen `ts_source`-Werte).

Da `ts`/`ingested_at` **nicht** im Identity-Hash liegen, bricht eine Empfangszeit das Re-`/save`-
Dedup **nicht**: zweimal `/save` ⇒ identische ids ⇒ zweites wird `INSERT OR IGNORE`-d, der
Zeitstempel des **ersten** Saves bleibt (Immutability-Trigger verbieten Overwrite).

**Caveat (dokumentiert):** Alle Turns eines `/save` teilen **einen** Empfangs-Zeitstempel (pro-
`save`-, nicht pro-Turn-Granularität). Reihenfolge hängt nicht an `ts`, sondern an der `prev_id`-
Kette + `offset`. Bei späterem `/save` einer gewachsenen Konversation behalten alte Turns ihren
Erst-Save-`ts` (dedupliziert), neue Turns bekommen die neue Zeit ⇒ `ts` ≈ „zuerst gesehen" pro Turn.
Echte Pro-Turn-Zeiten liefert erst der Inkrement-Modus (§14).

## 8. Reproduktions-Treue & Idempotenz-Grenzen

`/save` ist eine **Kopier**-Aufgabe (die ganze Konversation steht im Kontext) — Modelle kopieren weit
besser als sie generieren. Mit einer Tool-Beschreibung, die Wortgetreue erzwingt (§5):
- **Kurze bis mittlere Chats:** ≈ sicheres, sauberes Dedup.
- **Lange Chats = das eigentliche Risiko:** Output-Längendruck ⇒ Modell kürzt, lässt Turns weg oder
  reproduziert eigene lange Antworten leicht abweichend. Auch Whitespace/Quotes/Markdown können den
  Hash kippen (wir machen nur NFC + NUL-Strip, **kein** Whitespace-Collapse — bewusst, §3.4 des
  Phase-2-Specs).

**Warum tolerierbar, nicht alarmierend:**
1. **Blast-Radius bounded & projektkonform:** spurious Fork = duplizierter *Schwanz*, **per Replay
   behebbar** (export→edit→import). Junk ist wegwischbar.
2. Die Fork-on-Drift-Mechanik ist **dieselbe**, die echte Edits/Regenerate korrekt als Forks
   erkennt — ohne stabile Pro-Turn-id vom Client lässt sich „User hat regeneriert" nicht von „Modell
   hat Turn 7 mit Komma-Diff getippt" unterscheiden.
3. Diese stabile Pro-Turn-id liefert **genau der vertagte Inkrement-Modus** (Continuation-Token /
   letzte-2-Zeilen-Parent): jeder Turn wird einmal gespeichert, im Moment seines Entstehens, ohne
   Ganz-Transkript-Reproduktion. **Lange-Chat-Treue ist präzise das, was Inkrement später löst.**

**v1-Haltung:** Ganz-Konversation-`/save` ist der einfache, bewiesene Pfad (exzellent für kurze/
mittlere Chats; degradiert auf langen Chats *graceful* — zusätzliche Forks, **nie** Datenverlust).
**Nicht** in v1: aggressivere Live-Anker-Normalisierung (Whitespace-Collapse/Casefold) — sie höbe nur
den seltensten Fehler (Erst-Zeilen-Drift) und erhöht das Kollisionsrisiko zwischen verschiedenen
Chats. Bewusst verworfen.

## 9. Source-Identität — vom Client durchgereicht

Der `source` kommt aus der **Client-MCP-Konfiguration, nicht vom Modell**: ein Pro-Request-
**Custom-Header** `X-Spine-Source`, gesetzt neben dem Bearer in der MCP-Config jedes Clients (genau
dort, wo schon der `Authorization`-Header sitzt). Der Server liest ihn pro Request und nutzt ihn als
`source`.

- **Warum Header statt Tool-Parameter:** ein Tool-Parameter wäre **modell-geliefert** — das Modell
  könnte ihn call-zu-call variieren; da `source` im Anker steckt, bräche ein inkonsistenter Wert
  still die Idempotenz. Ein Header ist **Connection-Level-Config** — deterministisch, einmal pro
  Client deklariert, für das Modell unsichtbar.
- **Multi-Client by Configuration:** neuer Client (OpenWebUI, zweite Maschine) = reine Konfiguration
  — auf den Mini zeigen, eigenen Bearer + eigenen `X-Spine-Source` setzen. Kein Code, kein Redeploy.
  Verschiedene Clients mit gleicher erster Zeile kollidieren **nicht** (Anker enthält `source`); ein
  Client, der denselben Chat erneut speichert, bleibt idempotent.
- **Fehlender Header:** optionaler `SPINE_DEFAULT_SOURCE` (Config); ist er gesetzt, dient er als
  Fallback; ist er nicht gesetzt **und** der Header fehlt ⇒ Reject (Schutz vor stillem Anker-Drift).

## 10. Auth / Transport / Deploy

- **Auth:** **ein** konfigurierbarer **Bearer-Token** gatet den Zugriff (Env). Pro-Client-Tokens
  sind eine triviale spätere Erweiterung; die „pluggable Multi-Auth" des alten Designs ist vertagt.
- **Transport:** FastMCP **streamable-HTTP**. Claude Desktop verbindet über die **Developer-Config**
  (`claude_desktop_config.json`) mit `Authorization: Bearer …` + `X-Spine-Source: …` —
  **spiegelt den bereits funktionierenden Hindsight-Read-Eintrag**, nur anderer Port auf dem Mini.
  Das ist der §7-Escape-Hatch des alten Designs: Bearer via Developer-Config funktioniert für Desktop
  (≠ die OAuth-gegatete Connectors-GUI). Web/iPhone (ohne Developer-Config) bleiben vertagt (OAuth-
  Spec).
- **Deploy:** auf dem Mini, venv oder kleiner Container mit `mcp`/`fastmcp` + Lese-/Schreibzugriff
  auf `spine.db`. An LAN-Interface gebunden; VPN für off-LAN. Reiht sich in den offenen Punkt
  „Deploy-Skripte versionieren" (`deploy/`) ein.
- **TLS** im Heimnetz optional (nginx/Certbot bereits vorhanden); Bearer-über-LAN-HTTP ist für
  v1 im Heimnetz akzeptabel.

## 11. Bulk vs Live / Per-Source-Exklusivität

**Entscheidung:** **Live-MCP besitzt die Anthropic-Chats ab Cutover.** Der claude.ai-Bulk-Import ist
ein **einmaliger historischer Bootstrap** für die Zeit *vor* dem Live-Capture; **mit dem MCP wird
der Bulk gestoppt** (ursprüngliche Nutzer-Absicht, hier bestätigt).

**Begründung (Ground Truth):** `/save` und der Bulk-Export erzeugen **nicht** dieselbe
`document_id` — der Bulk-claude-chat-Normalizer ankert auf claude.ais Konversations-`uuid`; der Live-
Pfad kann diese Backend-id nicht sehen (sie steht nicht im Modell-Kontext) und ankert auf dem
Content-Hash der ersten Nachricht. Verschiedene Anker ⇒ verschiedene `document_id` ⇒ **kein cross-
path Dedup**. Beide Pfade auf dieselben Chats laufen zu lassen ⇒ Voll-Duplikate im Recall.

**Cutover-Naht (Caveat):** Eine Konversation, die im letzten Bulk-Export liegt *und* danach live
gespeichert wird, dupliziert ihre frühen Turns über die zwei Sources. Klein und per Replay behebbar
(claude-chat-Source-Dokumente via export→edit→import prunen) — bei Bedarf.

## 12. Durability

**Bereits gelöst.** Die im OAuth-Design als neu-load-bearing markierte Anforderung ist erfüllt: SSOT-
Datei *und* Bulk-Dateien auf dem Mini sind gebackupt (§2). Die vorhandene `export`→JSONL-Schiene
bleibt der Korrektur-/Restore-Weg unter append-only.

## 13. Security-Posture / Blast-Radius

Heikelste Fläche (es *ist* die SSOT), aber Blast-Radius bounded: **append-only** (kein Delete/
Overwrite exponiert), **content-hash-idempotent**, **single-writer**, **replay-rebuildbar**, SSOT-
Datei hinter dem Server. **Lokal/LAN/VPN statt öffentlich** ⇒ deutlich kleinere Angriffsfläche als
das OAuth-Design. Ein geleakter Bearer ⇒ höchstens Junk-Events (per Replay wegwischbar). Härtung:
Request-Size-Cap, optional Rate-Limit; TLS optional im Heimnetz.

## 14. Scope / Non-Goals (v1)

**Drin:** `spine/write.py`-Seam; FastMCP-HTTP-Server mit einem `save`-Tool (ganze Konversation);
Bearer-Auth; `X-Spine-Source`-Header; Server-seitige Zeitstempel; Unit-/Integrationstests.

**Draußen (spätere, additive Zyklen über denselben Seam):** Inkrementelles/Pro-Turn-Capture +
Continuation-Token/letzte-2-Zeilen-Parent (folgt direkt als nächster Zyklus); OAuth/Public/Web/iPhone
(deprecated Spec); Per-Client-Policy-Matrix; Passive-Proxy/OpenWebUI-Pipeline; Web-Frontend; Pro-
Client-Tokens; Delete/Overwrite (append-only bleibt).

## 15. Offene Ground-Truth-Checks beim Bau (nicht-blockierend)

Projekt-Lektion: **verifizieren, nicht annehmen.**
1. **FastMCP:** (a) statischer Bearer über streamable-HTTP (Token-Verifier-/`auth`-API); (b) Pro-
   Request-Header (`X-Spine-Source`) im Tool-Handler lesbar (Context/Request-Zugriff). Beide sehr
   wahrscheinlich — gegen die laufende FastMCP-Version prüfen.
2. **Claude Desktop Developer-Config:** erlaubt einen **zweiten** Custom-Header neben
   `Authorization` — durch Spiegeln des funktionierenden Hindsight-Read-Eintrags verifizieren.
3. **Whole-Chat-Reproduktions-Treue** auf langen Chats real beobachten (§8) — informiert, wie früh
   der Inkrement-Zyklus nötig wird.

## 16. Entscheidungs-Log (diese Session, 2026-06-15)

- **Pivot vom OAuth/Public-Design** (`2026-06-07`, jetzt DEPRECATED) zu **local-first + Bearer +
  LAN/VPN**. Grund: Bearer via Claude-Desktop-Developer-Config funktioniert (Read-Pfad zu Hindsight
  bereits so verbunden) ⇒ OAuth/Public fällt für v1 weg.
- **In-process** (MCP → `spine.write` → `build_events` → `append`); **kein** FastAPI-Layer.
- **v1 = `//save` ganze Konversation**, on demand; Inkrement folgt als nächster Zyklus.
- **Anker = erste User-Nachricht** (content-hash); kein Zeit-Anteil ⇒ idempotent. Volle
  Idempotenz verlangt verbatim-Reproduktion der ganzen Konversation; lange Chats degradieren
  graceful (Forks, kein Verlust).
- **Zeitstempel server-seitig** (`ts_source="ingest"`, pro-`save`-Granularität); nicht im Hash ⇒
  idempotenz-sicher.
- **`source` via `X-Spine-Source`-Header** aus der Client-Config (nicht Tool-Param); multi-client by
  configuration.
- **Mini als Host**; SSOT + Backup bereits dort ⇒ Durability erfüllt.
- **Live besitzt Anthropic-Chats ab Cutover**; Bulk = historischer Bootstrap, danach gestoppt.
