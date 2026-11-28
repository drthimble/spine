# MCP-Write / Live-Ingest — Design (Brainstorm-Mitschrift)

> ⚠️ **DEPRECATED / VERTAGT (2026-06-15) — als Referenz behalten, NICHT löschen.** Für **v1** durch
> einen **local-first, bearer-token Write-MCP** abgelöst (Claude-Desktop *Developer-Config* → HTTP-MCP
> über LAN/VPN; **kein OAuth, keine öffentliche Exposition**). Grund: Bearer über die Developer-Config
> funktioniert für Claude Desktop (≠ die OAuth-gegatete Connectors-GUI, §7) — damit fällt die ganze
> OAuth-2.1-/Public-Entscheidung für v1 weg. **Dieses Dokument bleibt der Plan für die spätere
> öffentliche Exposition** (Claude **Web/iPhone** via OAuth 2.1, die die Developer-Config NICHT haben)
> — dann hierher zurückkehren. Ablöser-Design (v1, local-first/Bearer):
> `docs/superpowers/specs/2026-06-15-write-mcp-design.md`.
>
> Status (historisch): **BRAINSTORM IN ARBEIT (2026-06-07) — noch NICHT final, noch nicht approved.**
> Hält die bisherigen Entscheidungen + den durchdachten Lösungsraum fest, damit nichts verloren
> geht. Nächste Session: offene Punkte (§11) schließen → Design finalisieren → User-Review →
> `writing-plans` → subagent-driven Bau. **Foundation only** (Write-API + MCP-`save`-Tool); Passive-
> Logger, Per-Client-Policy-Matrix, Web-Frontend sind spätere Zyklen.
>
> Komplementär zum **Read-Gateway** (`docs/superpowers/specs/2026-06-05-read-only-memory-gateway.md`): das ist
> die dort benannte **„Ingestion-Ingress"-Fläche** (Schreiben in die SSOT, *nicht* an die Brains).

## 1. Ziel & Motivation

Live-Schreibpfad in die SSOT über ein **MCP-`save`-Tool** → **tägliche Datensammlung**. Die SSOT ist
die *verlustfreie* Quelle für mehrere Sinks (Kern-Feature C, Plurality input-seitig). **Live = der
Routine-Pfad**; **Bulk-Import = Bootstrap/Entwicklung + Fidelity-Backstop** (kooperationsunabhängig).

**MCP zuerst**, weil *ein* Server alle MCP-Clients abdeckt (Claude Desktop/Web/iPhone, OpenWebUI, …)
in einem Rutsch. Haupt-Client: **Claude Desktop** (etwas Web, etwas iPhone).

## 2. Architektur-Entscheidung

- **Generischer Server-Seam (Write-Module)** als Kern: Vertrag =
  `(source, ein-oder-mehrere turns, optionaler expliziter parent-Anker) → normalisieren →
  content-hash → append`. **Schon gebaut & getestet** (`build_events` + content-hash +
  `enumerate_branches`).
- **FastAPI HTTPS-Write-API auf dem Mini** wrappt das Write-Module. Darüber das **MCP-`save`-Tool**
  (offizielles **MCP-SDK / FastMCP**) — **nicht** selbst gestrickt.
- **Core-Spine bleibt stdlib-only**; die **Server-Schicht** (FastAPI + MCP-SDK) trägt die
  Dependencies. Saubere Trennung, Core bleibt rein. („stdlib-only" ist hier **kein** hartes Gebot.)
- **Öffentlich** unter **`mcp.example.com/spine`**, hinter vorhandenem **nginx + Certbot**.
  (Passt zur Read-Gateway-Domain `mcp.example.com`; später `/hindsight`, `/honcho` für Reads.)
- Die **SSOT-Datei bleibt hinter der API** — nie direkt erreichbar.

## 3. Capture-Modell

- **Threaded-fähig (nicht standalone).** Die SSOT muss verlustfrei sein, weil sie *mehrere*
  Projektionen speist; ein Sink wie **Honcho (Sessions/Messages) braucht den Thread**. Threading
  ist am Capture-Zeitpunkt eine **Einbahnstraße** — kann später nicht rekonstruiert werden.
- **Anker = inhaltsbasiert** (erste User-Nachricht), wie **Perplexity** (es gibt live keine
  Provider-id). `conversation_id = compute_document_id(client, sha(first_line) [+ Zeit])`.
  **Erste Zeile geändert ⇒ neuer Chat** — konsistent mit Plattformen *und* Bulk-Import (kein
  Root-Fork; in den realen ChatGPT-Daten lagen alle Forks mitten im Chat).
- **v1-Trigger: explizites `//save` → ganze Konversation senden.** Der Server normalisiert sie wie
  einen Bulk-Import; **Forks fallen über Idempotenz heraus** (Snapshot bei T1 `[A,B1]`, nach
  Regenerieren bei T2 `[A,B2]` → `A` dedupliziert, `B1`/`B2` teilen Parent → Fork). Das ist **genau
  der Perplexity base/-2/-3-Pfad**, schon verifiziert.
- **Inkrementell (parallel/additiv):** Pro-Turn-Payload + **Parent-Fingerprint = letzte zwei
  Zeilen** (n-Gramm → Kollision sinkt drastisch), optional + **Continuation-Token** (Hybrid). Der
  generische Seam nimmt **beide** Payload-Formen (ganze Konversation *oder* Turn+Parent) an.
- **Standalone-Fallback**, wenn kein Anker vorhanden (eigene Wurzel, `role=None`-Vollknoten-Shape —
  schon getestet).

## 4. Der generische Server-Seam (Schlüssel-Entkopplung)

**Stabiler Server-Vertrag ↔ veränderliche Client-Policy.** Payload (1 Turn … ganze Konversation),
Trigger (`//save` … every-turn) und Parent-Mechanik sind **Client-seitige Policy** — sie speisen
alle denselben Server-Seam. So lebt das Unsichere/Wackelige (Modell-Zuverlässigkeit, Willigkeit)
dort, wo Ändern billig ist; der load-bearing Core bleibt fix. **Wir müssen die „perfekte" Capture-
Variante nicht jetzt festlegen.**

## 5. Lösungsraum-Karte (zur Bewahrung der Exploration)

**Drei Knöpfe (Client-Policy) + zwei Escape-Hatches:**

- **Payload:** nur neuer Turn · Turn + letzte Zeile · Turn + erste + letzte Zeile · ganze Konversation · ganze Konversation + letzte Zeile (Stabilitäts-Hybrid)
- **Trigger:** explizites `//save` · confirm-to-save · jeder Turn · alle N Turns · Ende/Idle-Flush
- **Parent-Mechanik:** Content-Fingerprint (letzte-N-Zeilen) · **Continuation-Token** (Server gibt Leaf-id zurück, Modell reicht sie zurück) · Session-open-Handle (Honcho/Zep-Stil) · Transport-Header (**auf Claude n/a**, s. §7) · ganze-Konversation-implizit (kein Parent nötig) · Fuzzy/Embedding-Match (nichtdeterministisch → schlecht für Capture)
- **Escape-Hatches (nicht-kooperativ, kein Modell im Loop):** OpenWebUI **Passive-Proxy** · **Export-Cron + Bulk-Import** · **Claude-Code-Local-Transcripts** (`~/.claude/.../*.jsonl`) per Normalizer lesen — verlustfrei/verbatim, aber **schwach für Desktop** (Storage undokumentiert, keine Hooks).

**Befund:** Innerhalb kooperativem MCP ist der Mechanik-Raum **bounded** — neue Ideen sind
Rekombinationen. Token ↔ Fingerprint-Schlüsselachse: **Token = exakt, muss aber mitgeführt werden**;
**Fingerprint (letzte-2-Zeilen) = unscharf, aber immer aus dem Kontext re-derivierbar** → für lange
Chats oft robuster. Hybrid (Token-Fast-Path + Fingerprint-Fallback) ist das Stabilste.

## 6. Clients & Erreichbarkeit

- **Claude Desktop** (primär) = lokale App → erreicht den Mini im **LAN** direkt. Lokale Transcripts
  undokumentiert + keine Hooks → MCP-Write ist hier der richtige Weg.
- **Claude Web + iPhone** laufen über Anthropics Cloud/off-LAN → brauchen **öffentliche Exposition**.
  → Entscheidung **„online stellen" (Beta, §7)** deckt alle drei Flächen direkt ab.

## 7. Auth — ENTSCHIEDEN: Beta = OAuth 2.1, pluggable

**Ground Truth (2026, neu verifiziert, re-checken beim Bau — aktives Feld):** Claude **Desktop/Web/
mobile** Remote-Connectors unterstützen in der UI **nur OAuth 2.1** (Client-ID/-Secret) — **kein
statisches Bearer, keine Custom-Header** (offener Feature-Request
[claude-ai-mcp #112](https://github.com/anthropics/claude-ai-mcp/issues/112); Token in URL per MCP-
Spec verboten). Nur **Claude Code** (ungenutzt) kann Bearer-Header. Quellen:
[Claude-Connector-Docs](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp),
[OAuth-Analyse](https://sunpeak.ai/blogs/claude-connector-oauth-authentication/).

- **Gewählt: Beta — OAuth 2.1 auf dem öffentlichen MCP-Server.** Desktop *und* Web *und* iPhone
  verbinden sich **direkt** (kein per-Maschine-Shim). 401 → `WWW-Authenticate` → Authorization-Code
  + PKCE / Protected-Resource-Metadata. Schwerer, aber zukunftssicher; FastMCP/MCP-SDK helfen.
- **Pluggable Auth-Layer — mehrere Methoden nebeneinander** (User-Vorgabe „werden vermutlich mehrere
  Auth-Methoden brauchen"): OAuth 2.1 primär (Claude-GUI) **+** registrierbare weitere Validatoren
  (API-Key/Bearer für programmatische/interne/Code-Clients, später ggf. mehr). Auth als **dünne,
  austauschbare Middleware** designen.
- **Verworfen: Alpha (stdio-Shim + Bearer-API)** — war der einfachere v1-Weg (Bearer zwischen
  Shim↔Mini, Claude↔Shim lokal ohne Auth), deckt aber Web/iPhone nicht; Beta gewählt für
  All-Surfaces direkt.
- **Härtung:** TLS (nginx/Certbot), Rate-Limit, Request-Size-Cap, **append-only API** (kein
  Delete/Overwrite exponiert).

## 8. Security-Posture / Blast-Radius / Durability

- **Heikelste Fläche** (es *ist* die SSOT). Öffentlich = bewusster Schritt über die Read-Gateway-
  Empfehlung („Ingestion eher VPN-only") hinaus. **Vertretbar, weil Blast-Radius bounded:**
  append-only, content-hash-idempotent, single-writer, **replay-rebuildbar**, SSOT-Datei hinter der
  API. Ein geleaktes Token ⇒ höchstens Junk-Events (per Replay wegwischbar) — kein Über-Engineering,
  aber solide Auth/TLS/Rate-Limit Pflicht.
- **Durability NEU load-bearing:** Live-Daten sind **unersetzlich** (kein Quell-Export zum Replay).
  → **SSOT-Backup** wird echte Anforderung (vorhandene `export`→JSONL-Schiene nutzen).

## 9. Bulk vs Live (Arbeitsteilung)

- **Per-Source-Exklusivität — NICHT doppeln.** Live + Bulk derselben Quelle ⇒ **echte Duplikate**
  (verschiedene `source`/`document_id` → content-hash dedupliziert *nicht*; Recall doppelt).
- Exportierbare Quellen (ChatGPT, Perplexity) → Bulk; export-lose / Sofort-Bedarf → Live.
- **Bulk bleibt wertvoll** = kooperationsunabhängiger Backstop (kein Modell im Loop) + Fidelity-
  Recovery.

## 10. Kooperations-Limitation (Willigkeit)

Live-Capture ist **inhärent kooperativ** — funktioniert nur so gut, wie Modell/Client mitspielt;
best-effort (prompt-getrieben), Lücken möglich. Auf **Desktop** sind die „always/save"-Hebel:
**Projekt-Custom-Instructions + Tool-Beschreibung** (kein globaler System-Prompt, keine Hooks).
Bulk-Import ist der kooperationsunabhängige Rückfall.

## 11. Offene Punkte & Ground-Truth-Checks (nächste Session)

- **OAuth-2.1-Design** konkretisieren (Authorization- vs Resource-Server; PKCE; Dynamic Client
  Registration?; externes IdP vs FastMCP-eigene Auth) + **pluggable Multi-Auth**-Layer.
- **`save`-Tool-Parameter-Schema** (content, role/speaker, conversation/first_line, optional
  last-two-lines/token; whole-chat-Form).
- **Inkrementell-Modus**-Details (letzte-2-Zeilen + Token-Hybrid; parallel implementieren wenn es
  sauber passt).
- **Cadence ⇄ Fork-Capture**-Kopplung (every-turn fängt Forks, Ende-only nur den aktiven Pfad).
- **Leaf-Tracking + Retry-Idempotenz**-Mechanik (Re-Try darf nicht forken; Idempotency-Key?).
- **Ground Truth verifizieren (nicht annehmen — Projekt-Lektion):** (a) Claude-Connector-Auth/
  Transport real (OAuth-Flow gegen FastMCP); (b) „kein Session-id" (#41836) bestätigen; (c) Whole-
  Chat-Reproduktions-Treue bei langen Chats.
- Domain/Pfad-Trennung Write vs Read final (Read-Gateway wollte Write stärker abschotten).

## 12. Out of Scope (Foundation)

- Passive-Proxy / OpenWebUI-Pipeline; Per-Client-Policy-Matrix; Web-Frontend; Claude-Code-Transcript-
  Normalizer; öffentliche Mehrnutzer-Härtung. Alles spätere, additive Zyklen über denselben Seam.

## Entscheidungs-Log (diese Session)

- **MCP-Write zuerst** (deckt die meisten Clients in einem Rutsch); Haupt-Client Claude Desktop.
- **Generischer Server-Seam + MCP-`save`-Tool**; FastAPI-Write-API auf dem Mini; Core stdlib-only,
  Server-Schicht mit Deps; **Framework ok (FastAPI + MCP-SDK)**.
- **Threaded-fähig**, Anker = erste Zeile (Perplexity-artig) + client + Zeit; erste Zeile ändern =
  neuer Chat.
- **v1 = `//save` ganze Konversation** (server-normalisiert, Forks gratis via Idempotenz);
  inkrementell mit **letzte-2-Zeilen** (+ optional Token) **parallel/additiv**.
- **Auth = Beta (OAuth 2.1), pluggable mehrere Methoden**; öffentlich `mcp.example.com/spine`;
  TLS/Rate-Limit/Size-Cap; SSOT hinter der API.
- **Bulk ≠ Live für dieselbe Quelle** (Duplikate); Bulk = Bootstrap/Backstop, Live = Routine.
- **SSOT-Backup** wird Pflicht (unersetzliche Live-Daten).
