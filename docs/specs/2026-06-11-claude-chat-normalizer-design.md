# Claude-Chat-Normalizer + Fetcher (Bulk-Import aus claude.ai) — Design

> Status: **Brainstorm-Ergebnis (2026-06-11), bereit zum Review.** Vierter Normalizer
> (nach Perplexity, ChatGPT, Claude-Code). Importiert **claude.ai-Web-Chats** in den
> kanonischen, append-only SSOT. Treibt **Kern-Feature B/C input-seitig** (Plurality der
> Normalizer) und schließt die letzte fehlende große Eigen-Wissensquelle des Nutzers
> (die Claude-Chats — gestern beim Testen als Lücke aufgefallen).
>
> **Zwei Teile:**
> - **(A) Beschaffung** — `tools/claude_chat_fetch.py` (**außerhalb** von `spine/`): ein
>   stdlib-`urllib`-Skript, das mit der **eigenen Session-Cookie** die interne claude.ai-API
>   abruft und je Konversation eine `{uuid}.json` nach `knowledge/claude-chat/` schreibt.
> - **(B) Normalizer** — neues `spine/normalizer/claude_chat.py` + **1 Registry-Zeile**.
>   **Keine Schema-/SSOT-/`ingest`-/`sink`-Änderung.**
>
> Contract: `docs/specs/2026-06-06-basics-normalizer-sink-design.md`. Anleitung:
> `docs/extending.md`. Strukturell engste Geschwister: **chatgpt**
> (`docs/specs/2026-06-06-chatgpt-normalizer-design.md` — ein JSON-Blob → `parent`/`children`-
> Baum → iterative DFS → `key`/`parent_key`, nearest-kept-Relink) und **claude-code**
> (`docs/specs/2026-06-10-claude-code-normalizer-design.md` — multi-emit pro Record,
> dreischichtiger Attachment-/Bild-Guard).

## 1. Ziel & Motivation

Der volle offizielle Daten-Export von claude.ai ist **Admin-pflichtig** (Team-/Enterprise-
Org, `example-org.com`) und aktuell **blockiert**. Die Claude-Chats sind aber
eine der wichtigsten Eigen-Wissensquellen — Cross-Tool-Memory ohne sie ist lückenhaft. Wir
brauchen also einen Weg, der **ohne Admin** auskommt und **die eigenen Daten** zieht.

Die referenzierte Lösung [`claude-chat-exporter`](https://github.com/agarwalvishal/claude-chat-exporter)
ist ein **Konsolen-Skript pro Chat, von Hand**: hybrid — es ruft schon Claude's interne API
für *Metadaten* (Titel, Per-Message-Timestamps) ab, **scrapt** den Inhalt aber aus dem **DOM**
(klickt je Nachricht den Copy-Button, fängt `navigator.clipboard.writeText` ab) und lädt **eine
`.md` je Konversation**. Pro Chat: Chat öffnen → DevTools → Skript einfügen → wiederholen.
Markdown-Output **flacht die Struktur ein** (Rollen, Edit-/Regenerate-Branches, Per-Turn-
Timestamps gehen verloren).

**Der Reframe (Kern dieses Designs):** Genau dieses Tool *beweist*, dass die **interne API mit
der eigenen Session erreichbar** ist. Der DOM-Scraping-Teil ist der einzige Grund für „pro Chat,
von Hand" — und den brauchen wir nicht. Die claude.ai-Web-App fährt sich selbst über Endpunkte,
die **alle Konversationen als strukturiertes JSON** liefern — inkl. **Branch-Baum** (Edits/
Regenerationen) und Per-Turn-Timestamps. Das ist fast deckungsgleich mit dem ChatGPT-Pfad
(ein JSON-Blob → `mapping`-Baum → `key`/`parent_key` → every-fork-wins) und **weit besser** als
flaches Markdown.

> **Web vs. Desktop (Frage des Nutzers):** moot. Web und Desktop-App sprechen **dieselbe
> Backend-API**. Der Session-Cookie-Fetcher redet direkt mit dem Backend → ein Fetcher deckt
> beide ab; die Cookie kommt am einfachsten aus der Web-Session.

Der SSOT ist ein **normalisiertes role/content/prev_id-Log**, kein Roh-JSON-Speicher (Schema
ist tabu). Der Normalizer projiziert die Konversation auf **konversationellen Inhalt + Text-
Attachments**, drückt die Baum-Struktur über `key`/`parent_key` aus; `ingest` löst sie in die
content-hash-`prev_id`-Kette auf. **Kein Eingriff in Generisches.**

## 2. Beschaffung — `tools/claude_chat_fetch.py`

**Bewusst außerhalb von `spine/`.** `spine` ist der deterministische, LLM-freie Kern
(normalize/store/move); „die Daten besorgen" ist **vorgelagert** — dieselbe Rolle wie die
manuellen Export-Schritte der anderen Quellen in der README-Tabelle *Getting the data*,
nur skriptbar. **Kein** `spine`-Subkommando (sonst koppelt Netzwerk/Auth/inoffizielle API in
die saubere Pipeline-CLI). stdlib-`urllib` only (kein neuer Dependency, konsistent zum Ethos).

**Auth = eigene Session-Cookie.** `sessionKey` (`sk-ant-sid01-…`) aus DevTools → Application →
Cookies → `claude.ai` → `sessionKey` (~30 s, einmalig; bei Ablauf neu kopieren). Übergabe via
`$CLAUDE_SESSION_KEY` (**bevorzugt** — Arg ist in `ps` sichtbar) oder `--session-key`. Die Cookie
ist ein **Secret**: **nie loggen, nie auf Platte schreiben**.

**Ablauf (sequenziell, höflich):**
1. `GET /api/organizations` → Org-Liste. Eine Org ⇒ auto; mehrere (z. B. persönlich + Enterprise)
   ⇒ `--org <uuid|name>`, sonst sauberer Abbruch mit Auflistung.
2. `GET …/organizations/{org}/chat_conversations` → **alle** Konversations-Metadaten (Liste; ggf.
   paginiert → defensiv durchblättern). Liefert `uuid` je Chat.
3. Je Konversation: `GET …/chat_conversations/{uuid}?tree=True&rendering_mode=raw` → **volle**
   Nachrichten-**Baum**-Struktur. Schreibe roh nach `knowledge/claude-chat/{uuid}.json`.
   Kleiner Delay (`--delay`, Default ~0.3 s) zwischen Fetches.

**Output = eine `{uuid}.json` pro Konversation** (nicht *ein* kombinierter Blob): ein
abgebrochener Lauf **behält das Geholte** (resumierbar), Re-Run **überschreibt sauber**,
`knowledge/*` ist bereits gitignored ⇒ Daten landen **nie** im Repo.

**CLI:** `python tools/claude_chat_fetch.py [--org X] [--out knowledge/claude-chat] [--delay 0.3]`
(`sessionKey` aus Env). Inoffizielle Endpunkte ⇒ Shape kann driften (s. §3 Caveat, §11 Gate);
höflich raten (sequenziell, Delay), eigene Daten/eigene Session.

## 3. Format-Befunde — **ANTIZIPIERT, NOCH NICHT VERIFIZIERT** ⚠️

> **Anders als der claude-code-Spec** (an 597 realen Sessions verifiziert) ist die folgende
> Tabelle **aus dem Gedächtnis der API**, nicht ground-truth-belegt. Feld-/Endpunkt-Namen
> sind **Annahmen**. **Erster Implementierungsschritt = ein realer Pull + Abgleich** (§11).
> Bei Abweichung wird dieser Abschnitt korrigiert (wie der `detect`-Bug bei claude-code).

| Feld/Annahme | Erwartet | Konsequenz fürs Design |
|---|---|---|
| Konversations-Form | **dict** je Datei: `{uuid, name, created_at, updated_at, chat_messages:[…], current_leaf_message_uuid?}` | je Datei = 1 Konversation = 1 Dokument |
| Nachricht | `{uuid, parent_message_uuid, sender, index, created_at, content:[blocks], attachments:[…], files:[…]}` | Baum via `parent_message_uuid`; Rolle aus `sender` |
| `sender` | `"human"` \| `"assistant"` | `human→user`, `assistant→assistant` |
| Baum-Wurzel | `parent_message_uuid` = Sentinel (`00000000-…`) oder `null` | Wurzel = `prev_id IS NULL` |
| `tree=True` | liefert **alle** Branches (Edits/Regenerate); ohne ⇒ nur aktueller Blattpfad | **mit** `tree=True` ziehen → every-fork-wins erhält Forks |
| `content`-Blöcke (raw) | Liste `{type:"text"|"tool_use"|"tool_result"|"thinking", text?…}` | nur `text` behalten; Rest raus (§4.3) |
| Human-`attachments[]` | `{file_name, file_type, file_size, extracted_content}` — **server-extrahierter Text** (PDF/Code/Txt/CSV) | **Text-Attachment → behalten** (§4.3/§5) |
| Human-`files[]` | Bild-/Binär-Uploads, **kein** `extracted_content` (`file_kind:"image"`, `file_uuid`) | **v2** (natürlich ausgeschlossen: Filter keyt auf `extracted_content`) |
| `created_at` | ISO-8601 UTC | `ts_source="original"` |
| Forks | Edit eines Prompts / Regenerate ⇒ ≥2 Kinder je `parent_message_uuid` | every-fork-wins bildet das nativ ab |
| Pagination `chat_conversations` | evtl. `limit`/`offset` | Fetcher blättert defensiv |

## 4. Entscheidungen (Brainstorm)

### 4.1 Zwei Teile, ein Seam
Beschaffung (`tools/`, außerhalb `spine/`) + Normalizer (im etablierten Seam). Der Fetcher
produziert dieselbe Art „Quelldateien auf Platte", die jede andere Quelle auch hat; ab da ist es
der **normale** Ingest-Pfad. **Kein** Eingriff in `schema`/`ingest`/`sink`/`cli` (byte-gleich,
`--source` aus der `NORMALIZERS`-Registry abgeleitet → **kein** `cli.py`-Edit).

### 4.2 Beschaffung = Session-Cookie-Fetcher (nicht DOM, nicht Browser-Automation)
Gewählt gegenüber (a) DOM-Scraping (claude-chat-exporter: pro Chat, manuell, Markdown, struktur-
arm) und (b) Browser-Automation (Claude-in-Chrome-MCP: schwer, langsam, interaktiv-only, fragil).
Der Fetcher ist **all-at-once, strukturiert, headless, stdlib-only** — passt zum local-first-
Ethos. Manueller Rest = **eine Cookie kopieren** (~30 s, bei Ablauf erneut), analog zum manuellen
„Export anstoßen" bei ChatGPT.

### 4.3 Scope = conversation-only **+ Text-Attachments** (Bilder/Binär = v2)
Behalten: **konversationeller Text** (Human + Assistant `text`-Blöcke) **plus Text-Attachments**
(Human-`attachments[].extracted_content`, nicht leer). Wie bei claude-code: vom User bewusst
eingebrachte Dateien sind Wissen → behalten. Verworfen: `tool_use`/`tool_result`/`thinking`
(Rauschen/Secret-Vektor — mit `thinking` draußen **keine** Redaction-Stufe nötig). **Bilder/
Binär-Uploads (`files[]`) = v2** (projektweite Linie); fallen natürlich raus, weil der Filter auf
nicht-leeren `extracted_content` keyt.

### 4.4 `document_id`-Anker = Konversations-`uuid`
`document_id = compute_document_id("claude-chat", conversation_uuid)`. Stabil über Re-Pulls,
eindeutig je Chat. Direktes Analogon zu ChatGPTs `conversation_id`. `name` (Titel) nur in `meta`.

### 4.5 `tree=True` → every-fork-wins
Edits eines Prompts und Regenerationen sind **Forks** im `parent_message_uuid`-Baum. Mit
`tree=True` ziehen wir **alle** Branches; der Normalizer bildet sie wie chatgpt über `key`/
`parent_key` ab → `build_events`/`enumerate_branches` erhalten sie als Branch-Dokumente.

### 4.6 Geteilter Attachment-Guard → `spine/normalizer/_attachments.py`
`_BINARY_EXTS` / `_looks_binary` / `_ext` leben heute in `claude_code.py`. Mit **zweitem
Verbraucher** werden sie in ein kleines geteiltes Modul `spine/normalizer/_attachments.py`
gezogen; **beide** Normalizer importieren sie. Einziger Eingriff in Bestandscode: `claude_code`
importiert statt definiert — **verhaltens-byte-gleich**, von dessen Tests abgedeckt. (Begründung:
zweiter realer Verbraucher rechtfertigt das Extrahieren — gezielte Verbesserung am berührten
Code, kein spekulatives DRY.)

## 5. Algorithmus (`parse` → Baum → `RawEvent`)

`parse(path, text)` liest **eine** Konversations-JSON (ein Dokument) und yieldet `RawEvent`s in
Pre-Order-DFS (Trunk zuerst). Strukturell = chatgpt:

1. **Index/Invertierung:** `json.loads`; `conversation_uuid` = `uuid` (fehlt ⇒ saubere
   `NormalizationError`). `document_id = compute_document_id("claude-chat", uuid)`. Aus
   `chat_messages` `parent_message_uuid → [children]` invertieren; Wurzel = Sentinel/`null`.
   Geschwister nach `created_at` sortieren (**ältester = Trunk**), Tiebreak Listen-Index.
2. **Iterative Pre-Order-DFS** (expliziter Stack — kein Recursion-Limit bei langen Chats;
   Kinder umgekehrt pushen ⇒ ältestes Geschwister zuerst).
3. **Pro Nachricht — multi-emit (Spiegel `claude_code._emit`):**
   - **Haupt-Event:** `text`-Blöcke `\n`-gejoint + `strip()`; nicht leer ⇒ ein Event,
     `role` aus `sender` (`human→user`, `assistant→assistant`).
   - **Text-Attachments (nur Human):** je `attachments[i]` mit nicht-leerem `extracted_content`
     (Guard §6 ok) ⇒ ein **weiteres `role=user`-Event**, content = `extracted_content`,
     `meta.attachment=true` + `file_name`.
   - Reine Attachment-Nachricht (kein Prompt-Text) ⇒ nur die Attachment-Events.
   - Nichts davon ⇒ Nachricht **gedroppt** (tool-only / bild-only / leer).
4. **Threading (nearest-kept + Sub-Keys):**
   - `key` Haupt-Event = `f"{uuid}:{message_uuid}"`; Attachment = `f"{uuid}:{message_uuid}:att:{n}"`.
   - `parent_key` Haupt-Event = **nächster gehaltener Vorfahr** über `parent_message_uuid` hoch
     (durch gedroppte Nachrichten hindurch); keiner ⇒ `None` (Wurzel).
   - **Attachments ketten INLINE in den Trunk** (Prompt-Text → att0 → att1 → …), und **Nachfolger
     hängen an das LETZTE Sub-Event** (`child_anchor[message_uuid] = last_key`).
     **Bewusste Abweichung von claude-code:** dort hängen Artefakte als *Seiten-Blatt* ab
     (`child_anchor = main`), weil ein Artefakt ein **Output** ist. Hier sind Attachments
     **Input/Kontext zum Prompt** und **müssen im Konversations-Branch bleiben** — sonst verlöre
     der Trunk-Branch den Attachment-Kontext. Reihenfolge: Prompt-Text zuerst, dann Attachments.
   - **Identisches Namespacing `key`↔`parent_key`** (sonst löst `build_events` nicht auf). Forks
     (≥2 Kinder je `parent_message_uuid`) ⇒ mehrere Events gleicher `prev_id` ⇒ Branches.

**Skip-to-kept-ancestor** kollabiert gedroppte Nachrichten (tool-only/thinking-only/bild-only)
transparent; die Fork-Struktur **unter den gehaltenen** bleibt erhalten.

## 6. Content / Rolle / Timestamp / Meta / Guard

- **content:** §5.3; `\n`-join + `strip()`; leer ⇒ gedroppt.
- **role:** `sender` (`human→user`, `assistant→assistant`); Attachment = `user`.
- **ts:** `created_at` (ISO-8601 UTC) → `ts_source="original"`. Fehlt ⇒ `ts=None`,
  `ts_source="ingest"` (`finalize` füllt `ingested_at`).
- **meta (Haupt):** `{conversation_uuid, message_uuid, parent_message_uuid, sender, title,
  source_file}`. **Attachment:** zusätzlich `{attachment:true, file_name}`.
- **Attachment-Guard (geteilt, §4.6), Primärfilter + dreischichtig:**
  **(0) Primär:** `extracted_content` ist nicht-leerer `str` (Bilder/Binär in `files[]` haben
  keins ⇒ raus). **(1)** try-exemption (unverstandene Form ⇒ skip, kein Crash). **(2)** Extension-
  Blocklist auf `file_name` (`_BINARY_EXTS`). **(3)** Content-Sniff `_looks_binary`
  (NUL-Byte / lang & ~whitespace-frei). Der bekannte `_looks_binary`-Caveat (über-blockt
  minifiziertes JSON/CSV — STATE „Offene Punkte") trägt sich mit, **beißt hier weniger**:
  `extracted_content` ist bereits server-extrahierter Text, kein Roh-Byte-Blob.

## 7. `detect` + Wiring

- **`detect(path, text)`:** `json.loads` (Fehler ⇒ `False`); ist `dict` (weist ChatGPTs
  Top-Level-**Liste** ab) ∧ hat `uuid` ∧ `chat_messages` (Liste) ∧ Nachrichten tragen `sender`.
  Defensiv gegen unbekannte Felder. **Verifizieren** (§11), sobald reale Shape vorliegt.
- **`files_glob = "*.json"`** — der Fetcher legt `{uuid}.json` je Konversation ab; `--source
  claude-chat` zeigt auf den **Ordner** `knowledge/claude-chat/`. Fremde Geschwister fängt
  `detect` (eine ChatGPT-`conversations.json` ist eine Liste → abgewiesen).
- **Registry:** `ClaudeChatNormalizer()` in `NORMALIZERS` (`normalizer/__init__.py`).
  `--source`-Choices aus Registry → **kein `cli.py`-Edit**.

## 8. Tests & Fixtures (authentic synthetic)

**Prinzip (wie immer):** Reale Pulls kommen **nie** ins Repo (`knowledge/*` gitignored; bei
Bedarf `examples/local-only-*`). Aus einem realen Pull werden **synthetische** `{uuid}.json`-
Fixtures abgeleitet (reale *Struktur*, erfundener Inhalt).

Synthetik-Shapes (klein, golden), **erst nach §11-Verifikation finalisieren**:
- **linearer** Multi-Turn (human ↔ assistant),
- **Edit-Fork** (zwei Human-Nachrichten gleicher `parent_message_uuid`),
- **Regenerate-Fork** (zwei Assistant-Nachrichten gleicher `parent_message_uuid`),
- **Text-Attachment-Turn** (`attachments[].extracted_content` → User-Event, **inline** im Trunk)
  **+ Bild-Turn** (`files[]`/kein `extracted_content` → ausgeschlossen),
- **gefiltert** (`tool_use`/`tool_result`/`thinking`-Nachricht → gedroppt, nearest-kept hält),
- **Defensiv** (unbekannter Block-`type`, fehlendes `created_at`).

Test-Fälle (Spiegel `tests/test_normalizer_chatgpt` + `tests/test_ingest_chatgpt`):
- `detect` true/false (claude-chat-JSON vs ChatGPT-Liste vs Perplexity-MD vs Claude-Code-JSONL),
- golden `parse`: pro Shape die `(role, content, key, parent_key)`-Sequenz,
- Filter: `tool_use`/`tool_result`/`thinking` raus; Text-Attachment rein (inline-gethreadet),
  Bild-Attachment raus,
- `ts_source="original"` aus `created_at`,
- end-to-end durch `build_events`: Edit-/Regenerate-Fork → Branches; idempotenter Re-Ingest
  (unveränderter Präfix → identische `id`s); `enumerate_branches` auf dem Fork-Fixture —
  **Attachment-Kontext ist im Trunk-Branch enthalten** (Kern-Assertion zu §5.4).
- **Fetcher (leicht, optional):** `urlopen` stubben → asserten, dass orgs→list→per-conv
  durchlaufen wird, Pagination geblättert, `{uuid}.json` geschrieben, `sessionKey` **nicht**
  geloggt/persistiert (Spiegel des `urlopen`-Stub-Stils von `HindsightSink`).

## 9. Out of Scope

- Bilder/Binär-Uploads (`files[]`) als Content → **v2** (per Filter ausgeschlossen).
- `tool_use`/`tool_result`/`thinking` als Content; Redaction/Secret-Scan-Engine (mit `thinking`
  draußen unnötig).
- Claude-**Artefakte** (Artifact-Panel) als eigene Events → v2 (analog claude-code-`.md`, aber
  erst nach realem Shape-Befund bewerten).
- Inkrementeller Fetch-Cursor / Offset-Tailing: Re-Pull zieht alles, Content-Hash dedupliziert,
  Sink-Cursor lebt sink-seitig. Re-Run = no-op für Unverändertes.
- Browser-Automation / DOM-Scraping (§4.2 verworfen).
- SSOT/Schema-, `ingest`-, `sink`-, `cli`-Änderungen (alle byte-gleich; `_attachments.py`-Extrakt
  ist verhaltens-byte-gleich, §4.6).

## 10. Entschieden (Brainstorm-Log)

- **Reframe:** interne API statt DOM-Scraping → all-chats, strukturiert, mit Branch-Baum.
- **Beschaffung = Session-Cookie-Fetcher** in `tools/` (außerhalb `spine/`), stdlib-`urllib`,
  per-`{uuid}.json`-Output, höflich/sequenziell; Cookie via Env, Secret-Handling.
- **Web/Desktop = moot** (gleiche Backend-API).
- **Scope conversation-only + Text-Attachments**; Bilder/Binär = v2.
- **Anker = Konversations-`uuid`**; `tree=True` → every-fork-wins; `ts` aus `created_at`.
- **Attachments INLINE im Trunk** (`child_anchor=last`) — bewusste Abweichung von claude-codes
  Artefakt-Seiten-Blatt (Input-Kontext vs. Output).
- **Geteilter Guard** `_attachments.py` (zweiter Verbraucher rechtfertigt Extrakt).
- **Format NICHT verifiziert** — §3 antizipiert; **§11-Gate vor Bau**.
- **Authentic-synthetic Fixtures**; reale Daten nie committet; lokal an Ground Truth verifiziert.
- **Kein Eingriff in Generisches:** neues Modul + 1 Registry-Zeile + neuer Fetcher.

## 11. Verifikations-Gate (VOR der Implementierung des Normalizers) ⚠️

Die §2/§3-Annahmen müssen an **einem realen Pull** belegt werden, bevor `parse` fixiert wird —
Disziplin wie bei claude-code (wo erst Ground Truth den `detect`-Bug zeigte). Konkret:

1. **Fetcher zuerst bauen** (oder minimaler Wegwerf-`curl`/Skript) und **einen** realen
   Pull machen (eigene Session, gitignored).
2. Abgleichen und §3 korrigieren:
   - Endpunkt-Pfade + Auth-Header (reicht `sessionKey`-Cookie? braucht es weitere Header?).
   - `chat_conversations`-**Pagination** (Limit/Offset?).
   - Org-Auswahl bei Enterprise (`example-org`): liefert die Liste die eigenen Chats vollständig?
     (Enterprise-Retention-Settings könnten einschränken.)
   - Feldnamen: `chat_messages`/`sender`/`parent_message_uuid`/`content`-Block-`type`/
     `created_at`.
   - **Baum-Wurzel-Sentinel** (`00000000-…` vs `null`).
   - **Attachment-Shape:** `attachments[].extracted_content` (Text) vs `files[]` (Bild) — wirklich
     getrennt? Wo steht der extrahierte Text?
   - `tree=True&rendering_mode=raw` liefert wirklich alle Branches + rohe Blöcke?
3. **Dann** Fixtures ableiten (§8) + TDD-Plan (`writing-plans`).

**Reihenfolge:** Verifikations-Pull → §3 fixen → Plan. Erst danach Code.
