# Read-only Memory-Gateway — Design-Notiz

> Status: **Architektur-Entscheidung getroffen, Bau vertagt** (nötig sobald Memory-Read
> nach außen / an mehrere Clients exponiert wird, Phase 4-ish). Diese Komponente ist Teil
> der Zielarchitektur — nicht optional.

## Zweck
Mehrere Brains (Hindsight, später Honcho u. a.) sollen **read-only** abfragbar sein —
für Clients und ggf. externe Nutzung. Das **Single-writer-Prinzip** (Pipeline = einziger
Schreiber) muss dabei *erzwungen* bleiben: jeder Nicht-Pipeline-Zugriff darf nur lesen.

## Zwei getrennte Flächen (unterschiedliche Security-Posture)
1. **Ingestion-Ingress** (Schreiben in die SSOT): externe Capture-Quellen → **Pipeline `/ingest`**, *nicht* an die Brains. Streng authed, eher VPN-only. Heikelste Fläche (es ist die SSOT).
2. **Query-Gateway** (Lesen): Clients → **Proxy → Brains**, Schreiben unterdrückt. Externer Zugriff bevorzugt via **VPN** statt öffentlich.

**Interner Write-Pfad** (Pipeline → Brains) läuft im internen Netz **am Gateway vorbei** →
Single-writer bleibt gewahrt, egal wie gut der Tool-Filter ist.

## Kern-Erkenntnis: MCP ≠ REST
- **MCP-over-HTTP = JSON-RPC 2.0**, alles per **`POST` an *einen* Endpoint** (`/mcp`). Read vs. Write steht im **Body** (`method:"tools/call"`, `params.name:"…_retain"` vs `"…_recall"`), nicht in Verb/Pfad. → **„POST verbieten" killt auch Reads.** Ein reiner Verb-/Pfad-Proxy kann hier *nicht* trennen.
- **REST-API** (Hindsight `/v1/.../memories…`): pfad-filterbar — aber Achtung, **recall ist auch ein `POST`** (`…/memories/recall`). Also nicht „POST sperren", sondern pfadbasiert allow/deny.

| Surface | Write-Block-Mechanik |
|---|---|
| REST | nginx `location`: erlaube `POST …/memories/recall` + `GET …`; sperre `POST …/memories`, `…/files/retain`, `…/import` |
| MCP (`/mcp`) | **content-aware**: JSON-RPC-Body parsen → `tools/call` mit Write-Tool-Namen ablehnen. nginx+**njs/Lua** oder kleiner MCP-Facade-Service (plain nginx reicht nicht) |

## Write-Suppress braucht ZWEI Ebenen (sonst „irritierte AI")
Wenn nur der Call geblockt wird, der MCP-Server das Write-Tool aber weiter in
`tools/list` **annonciert**, sieht die AI z. B. `hindsight_retain`, versucht es, kriegt
einen Fehler — und rationalisiert/halluziniert (genau das Theater aus Phase 0). Daher:
1. **`tools/list` filtern** → Write-Tools gar nicht anbieten (AI sieht sie nie).
2. **`tools/call` ablehnen** → Defense-in-depth.

→ Erfordert einen **MCP-bewussten** Proxy/Facade, nicht reines Pfad-nginx. Pro Brain
eigene Write-Tool-Liste (jedes Brain annonciert eigene Tools), z. B. Hindsight:
`hindsight_retain` (write) vs `hindsight_recall`/`hindsight_reflect` (read).

## Blast-Radius (Proportionalität)
Der **Log (SSOT) liegt nie auf dieser Fläche** — nur die *rebuildbaren Projektionen*
(Brains). Ein unperfekter Write-Block hat kleinen Schaden: schlimmstenfalls ein
Junk-Memory in einem Brain → per Replay wegwischbar. Also kein Over-Engineering vorab.

## Domain (Geschmack, nicht load-bearing)
Eigene Subdomain bevorzugt: `mcp.example.com` (protokoll-zentrisch, per-Brain-Pfade
`/hindsight`, `/honcho`) oder `memory.example.com` (funktions-zentrisch). SSOT/Ingestion
bleibt von der öffentlichen Subdomain fern (VPN/intern).

## Optionen für die Implementierung (später zu entscheiden)
- **a)** nginx + njs/Lua, das den JSON-RPC-Body inspiziert (`tools/list`-Rewrite + `tools/call`-Block). Nutzt vorhandene nginx-Instanzen.
- **b)** Kleiner dedizierter **MCP-Read-Facade-Service** (eigener MCP-Server, der nur Read-Tools nach upstream proxyt). Sauberste Semantik, mehr Code.
- **c)** Reine REST-Nutzung mit Pfad-nginx (wenn Clients die REST-API statt MCP nutzen) — einfachster Fall, aber verzichtet auf MCP-Komfort.

## Überlegung: Hermes auch über MCP anbinden?
Idee (vertagt): Hermes statt nativem REST-Plugin ebenfalls über die MCP-Gateway-Schicht
anbinden → eine einheitliche, write-supprimierte Lese-Schicht für *alle* Clients.
**Gegenargumente (Stand: eher nicht):**
- **Auto-Injektion ginge verloren.** Native Memory-Provider (hindsight) machen *passive*
  Auto-Recall (Injektion vor jedem Turn). Generische MCP-Anbindung = reines Tool-Use
  (Agent muss aktiv recallen), umgeht Hermes' Memory-Subsystem. Schlechter für Ziel B.
- **Hermes' Write-Block ist der *einfache* Fall:** native Plugin = **REST** → simpler
  **Pfad-Proxy** (recall erlauben, Write-Pfade sperren) gibt harten read-only **und**
  behält Auto-Injektion. Die schwere content-aware MCP-Filterung braucht's nur für
  MCP-Clients. Hermes über MCP würde die *schwere* Variante erzwingen + Auto-Injektion kosten.
- Koppelt Hermes ans (noch nicht gebaute) Gateway; aktuell läuft Hermes nativ.
**Empfehlung:** Hermes nativ (REST) + REST-Pfad-Proxy; MCP-content-aware-Gateway nur für
externe/andere Clients. (Verifizieren: macht Hermes für generische MCP-Memory wirklich
keine Auto-Injektion? — vor finaler Entscheidung prüfen.)

## Offene Fragen für den späteren Design-Brainstorm
- Nutzen die Clients MCP oder REST (oder beide)? Bestimmt a/b/c.
- VPN-Topologie vs. öffentliche Subdomain für Query.
- Per-Brain Tool-Inventar pflegen (Write-Tool-Listen) — wie aktuell halten bei Brain-Updates?
- Auth am Gateway (Bearer wie Hindsight) zusätzlich zum Write-Filter.

## Entscheidung & Konvergenz (2026-06-06, Brainstorm)

> **Bau vertagt hinter „die Basics"** (Normalizer-/Sink-Optimierungen zuerst). Diese
> Sektion hält die getroffenen Entscheidungen fest, damit sie nicht wieder verloren gehen.

**Gewählt: Option A — dedizierter, per-Brain MCP-Read-Facade-Service.** Begründung:
- Die realen Leser sind überwiegend **MCP** (Claude Desktop/Code, OpenWebUI) → der
  content-aware MCP-Fall ist die *eigentliche* Anforderung, nicht der REST-Pfad.
- **Per-Brain, native Tools erhalten** — kein Flatten auf „read/write". Jedes Brain hat
  ein eigenes, unterschiedliches MCP; der Facade reicht die nativen Read-Tools durch und
  nimmt nur die Schreib-Tools heraus. (Eine einheitliche read/write-Fassade über alle
  Provider wurde verworfen — die Tool-Sets sind nicht aufeinander abbildbar.)
- Ist der **lese-seitige Spiegel des Sink-`base`/`provider`-Splits** (generische Engine +
  per-Brain-Config + Registry). Zweites Brain (Honcho) = ein Registry-Eintrag, wie sinkseitig.
- **Lokal-first**; vorhandenes **nginx + Certbot** frontet später eine Subdomain
  (TLS/Auth/Exposure) — kleiner Schritt, kein Umbau. Hermes bleibt nativ (REST), braucht
  das Gateway nicht.

**Verworfen: B (nginx + njs/Lua).** JSON-RPC-/SSE-Bodies in njs umschreiben ist brüchig
und schlecht testbar (Spec sagt selbst „plain nginx reicht nicht"). **C (reiner REST-Pfad-
Proxy)** bleibt optionale spätere Bonus-Fläche für REST-only-Clients.

**Write-Suppress-Policy: default-forward + Denylist bekannter Schreib-Tools + Drift-Guard.**
- Begründung: Schreib-Tools sind wenige/stabil, Recall-Varianten wachsen → eine
  Read-*Allowlist* müsste man ständig pflegen; daher **alles durchreichen, bekannte Writes
  blocken** (auf `tools/list` ausblenden + `tools/call` ablehnen).
- **Drift-Guard gegen das fail-open-Risiko:** Tool-Inventar je Brain snapshotten; bei
  Sync/Start diffen; ein **unbekanntes** (weder als read noch als write klassifiziertes)
  Tool wird **nicht still durchgereicht**, sondern gemeldet/konservativ zurückgehalten, bis
  klassifiziert. Schützt das Single-writer-Prinzip ohne Read-Pflege. (Beantwortet die offene
  Frage „Tool-Inventar aktuell halten bei Brain-Updates".)
- Pro Brain eigene Write-Liste (Hindsight: `*_retain` = write vs `*_recall`/`*_reflect` = read).

**Leser & Protokolle:** Claude (MCP), Hermes (native REST, schon angebunden — braucht kein
Gateway), OpenWebUI (MCP), später extern ChatGPT/Perplexity (Cloud → erzwingt irgendwann
die öffentliche Subdomain).

**Exposure-Stufen:** v1 lokal/LAN → später VPN und/oder öffentliche Subdomain. Blast-Radius
bleibt klein (nur rebuildbare Projektionen exponiert, nie die SSOT).

**Noch offen (für den Bau-Zyklus):** Auth am Gateway (Bearer) zusätzlich zum Filter;
Drift-Guard *block* vs *warn*; native Pass-Through final gegen das **live** `/mcp`-`tools/list`
verifizieren (die REST-API driftete bereits — Ground Truth prüfen, nicht annehmen).

## Vereinfachung (2026-06-10): Client-seitige Tool-Restriction statt Proxy (lokal/persönlich)

**Befund:** MCP-Clients können Write-Tools selbst deaktivieren — der content-aware Proxy
(Approach A) ist für **eigene/lokale** Clients dann nicht nötig; eine **README-Erklärung reicht**.
- **OpenWebUI:** Config → MCP Tools → *restrict tools* → Hindsight-Writes `retain` + `sync-retain`
  deaktivieren; `recall`/`reflect` (Reads) bleiben.
- Deckt die **Kern-Sorge** des Specs (Level 1: die AI sieht Write-Tools nie → kein
  „irritierte-AI"-Theater) — **sofern** die Restriction die Tools aus der `tools/list`-Sicht des
  Modells *entfernt* (verifizieren: entfernt vs. nur Call-Block).

**Caveat — Convenience, nicht Erzwingung:** Das ist **best-effort pro konfiguriertem Client**, NICHT
das oben geforderte *erzwungene* Single-Writer. Ein fehlkonfigurierter/neuer/externer Client kann
`retain` weiter direkt aufrufen (der Server akzeptiert es). **Lokal vertretbar** (Proportionalität:
Brains sind replay-rebuildbar, die SSOT liegt nie auf dieser Fläche → kleiner Blast-Radius).
**Server-seitige Erzwingung (Proxy/Approach A) erst bei untrusted/externer Exposition.**

**Pro-Client prüfen:** OpenWebUI ✓. **Claude (Desktop/Web) — verifizieren** (per-Tool-Toggle pro
Connector?), da Haupt-Client; fehlt das Toggle, bleibt für Claude nur Proxy oder „mit dem sichtbaren
Write-Tool leben". → **Approach A bleibt für die externe Stufe in der Tasche; jetzt: README +
Client-Restriction.**
