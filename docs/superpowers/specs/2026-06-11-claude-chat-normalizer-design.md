# Claude-Chat-Normalizer + Export (Bulk-Import aus claude.ai) — Design

> Status: **Ground-Truth-verifiziert (2026-06-11), bereit für `writing-plans`.** Vierter
> Normalizer (nach Perplexity, ChatGPT, Claude-Code). Importiert **claude.ai-Web-Chats** in den
> kanonischen, append-only SSOT. Treibt **Kern-Feature B/C input-seitig** (Plurality der
> Normalizer) und schließt die letzte fehlende große Eigen-Wissensquelle (die Claude-Chats —
> gestern beim Testen als Lücke aufgefallen).
>
> **Zwei Teile:**
> - **(A) Beschaffung** — `tools/claude_chat_export.js`, ein **Browser-Konsolen-Snippet** (kein
>   Python-Fetcher!): es ruft im **bereits authentifizierten claude.ai-Tab** die interne
>   Web-App-API ab und lädt **eine kombinierte `claude-export.json`** (Array voller
>   Konversationen) herunter. **Keine Extension, kein Cookie-Kopieren, kein TLS-/Cloudflare-Kampf.**
> - **(B) Normalizer** — neues `spine/normalizer/claude_chat.py` + **1 Registry-Zeile**.
>   **Keine Schema-/SSOT-/`ingest`-/`sink`-/`cli`-Änderung, kein Eingriff in Bestandscode** (rein
>   additiv — die Vereinfachung in §4.6 macht selbst den `claude_code`-Helper-Extrakt unnötig).
>
> Contract: `docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`. Anleitung:
> `docs/extending.md`. Strukturell engstes Geschwister: **chatgpt**
> (`docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md` — Array von Konversationen → `parent`/
> `children`-Baum → iterative DFS → `key`/`parent_key`, nearest-kept-Relink, Multi-Root).

## 1. Ziel & Motivation

Der offizielle claude.ai-Daten-Export ist **Admin-pflichtig** (Team-/Enterprise-Org `example-org`)
und aktuell **blockiert**. Die Claude-Chats sind eine der wichtigsten
Eigen-Wissensquellen — Cross-Tool-Memory ohne sie ist lückenhaft. Wir brauchen einen Weg **ohne
Admin**, der **die eigenen Daten** zieht.

Die referenzierte Lösung [`claude-chat-exporter`](https://github.com/agarwalvishal/claude-chat-exporter)
ist ein **Konsolen-Skript pro Chat, von Hand**: hybrid — ruft die interne API für *Metadaten* ab,
**scrapt** den Inhalt aber aus dem **DOM** und lädt **eine `.md` je Konversation**. Markdown
flacht die Struktur ein (Rollen, Edit-/Regenerate-Branches, Per-Turn-Timestamps weg).

**Der Reframe:** dieses Tool *beweist*, dass die interne API mit der eigenen Session erreichbar
ist. Der DOM-Teil ist der einzige Grund für „pro Chat, von Hand" — den brauchen wir nicht. Die
Web-App fährt sich über Endpunkte, die **alle Konversationen als strukturiertes JSON** liefern —
inkl. **Branch-Baum** und Per-Turn-Timestamps. Fast deckungsgleich mit dem ChatGPT-Pfad (Array →
Baum → `key`/`parent_key` → every-fork-wins), **weit besser** als flaches Markdown.

> **Beschaffungs-Realität (am 2026-06-11 verifiziert):** claude.ai steht hinter **Cloudflare**,
> das Nicht-Browser-HTTP-Clients per TLS/JA3-Fingerprint + `cf_clearance`-Cookie abweist —
> stdlib-`urllib` kommt auf **keinem** Netz durch (nicht nur in einem Netz mit TLS-Inspection). Dazu: das verwaltete Gerät
> hat **SSL-Inspection** (Cert-Verify scheitert) und die **Browser-Extension ist per Richtlinie untersagt**.
> Die **Browser-Konsole** umgeht alle drei (Auth, Cloudflare, TLS-Inspection) und braucht kein
> sessionKey-Kopieren. Deshalb ist Teil (A) ein **Konsolen-Snippet**, kein Python-Fetcher.

Der SSOT ist ein **normalisiertes role/content/prev_id-Log**, kein Roh-JSON-Speicher (Schema
tabu). Der Normalizer projiziert auf **konversationellen Text + Text-Attachments**, drückt die
Baum-Struktur über `key`/`parent_key` aus; `ingest` löst sie in die content-hash-`prev_id`-Kette
auf. **Kein Eingriff in Generisches.**

## 2. Beschaffung — `tools/claude_chat_export.js` (Browser-Konsole)

Im eingeloggten claude.ai-Tab DevTools → Console → Snippet einfügen → lädt **eine**
`claude-export.json` (Array voller, mit `tree=True` geholter Konversationen) herunter. Diese
Datei wandert nach `knowledge/claude-chat/` (gitignored) und wird vom Normalizer (B) gelesen.
**Kein** `spine`-Subkommando (Netzwerk/inoffizielle API koppelt nicht in die saubere Pipeline-CLI).

**Endpunkte (verifiziert):**
1. `GET /api/organizations` → Org-Liste (`uuid`, `name`, …). Bei mehreren: die richtige wählen.
2. `GET /api/organizations/{org}/chat_conversations` → **bare Array** aller Konversations-Metadaten
   (94 in einem Schwung, **keine Pagination** beobachtet). Liefert je Chat `uuid` + `project_uuid`.
3. Je Konversation: `GET …/chat_conversations/{uuid}?tree=True&rendering_mode=raw` → **voller
   Nachrichten-Baum**. Das Snippet hängt `project_uuid` aus (2) an das Objekt an und sammelt alle.

**⚠️ Rate-Limiting ist HARTE Vorgabe (Nutzer, 2026-06-11), kein Nachgedanke:** die API hat Rate-
Limits + Security-Monitoring und ist **nicht** für „mal eben alles auslesen" gedacht. Das Snippet
**MUSS** konservativ takten:
- **strikt sequenziell** (nie parallel),
- **großzügige, jitter-behaftete Pause** zwischen Konversations-Fetches (Default-Größenordnung
  **mehrere Sekunden**, oben im Snippet als Konstante einstellbar),
- **`429`/5xx → exponentielles Backoff**, das `Retry-After` respektiert (statt Abbruch → warten),
- Fortschritt loggen.

**Ein langsamerer Export ist ausdrücklich ok.** 94 Chats × mehrere Sekunden = wenige Minuten —
akzeptiert. Spine-seitiger Ingest ist idempotent → ein langsamer/wiederholter Pull ist harmlos
(Re-Run dedupliziert per Content-Hash). Optional (nice-to-have): Zwischenstand in `localStorage`
checkpointen → resumierbar nach Abbruch; primär trägt aber das `429`-Backoff (Lauf heilt sich
selbst und kommt durch).

**Output = eine kombinierte `claude-export.json`** (nicht 94 Einzel-Downloads). Sekret-frei:
**kein** Cookie-Kopieren, **kein** sessionKey im Code/Transcript. `knowledge/*` ist gitignored ⇒
Daten landen nie im Repo. *(Der Verifikations-Probe `tools/claude_chat_probe.py` (Python/urllib)
ist durch Cloudflare tot und wird durch dieses Snippet ersetzt.)*

## 3. Format-Befunde — **VERIFIZIERT (2026-06-11, ganze Org: 94 Konversationen / 1333 Nachrichten)**

In-Browser-Scan über **alle 94** Konversationen der `example-org`-Org (`rendering_mode=raw`; reale
Daten gitignored, nie committet). **Die wichtigste Korrektur ggü. der ursprünglichen Annahme ist
fett.**

| Befund | Wert (verifiziert) | Konsequenz fürs Design |
|---|---|---|
| Org-Zugriff | `example-org` (1 Org), **200**, **alle 94** Chats les­bar | kein Admin nötig; Web-App-API ≠ „offizielle API" (die Org trägt `api_disabled_*`, irrelevant hier) |
| Konversations-Liste | **bare Array**, 94 Items, **keine Pagination** | Snippet/Normalizer brauchen kein Paging (bei Wachstum prüfen) |
| Nachricht-Felder | `uuid, parent_message_uuid, sender, text, created_at, updated_at, index, attachments, files, input_mode, stop_reason, sync_sources, truncated` | Baum via `parent_message_uuid`; Rolle aus `sender`; **Content aus `text`** |
| **Content** | **`with_content_array: 0/1333` — NIE ein `content`-Block-Array; Text steht flach in `m.text`** | **`content = m.text.strip()`**; kein Block-Filtern (kein `tool_use`/`thinking`-Block existiert in dieser Renderung) |
| `sender` | `human` (665) / `assistant` (668) | `human→user`, `assistant→assistant` |
| leerer Text | `text_empty: 12/1333` | leere Turns droppen → nearest-kept-Relink |
| Baum-Wurzel | Sentinel `00000000-0000-4000-8000-000000000000`; `roots: 97` über 94 Chats | Wurzel = `prev_id IS NULL`; **Multi-Root** (≈3 Chats) → wie chatgpt-multiroot behandeln |
| Forks | `forks: 29` (Edit/Regenerate) | every-fork-wins bildet das nativ ab |
| `created_at` | ISO-8601 UTC; `index` als Geschwister-Tiebreak | `ts_source="original"`; Sortierung `(created_at, index)` |
| **Text-Attachments** | `with_attachments: 24` Nachrichten / **44 Attachments, alle 44 mit `extracted_content`**; Felder `{id, file_name, file_size, file_type, extracted_content, created_at}` | **behalten** (§5/§6); Text steht in `extracted_content` |
| `file_type` unzuverlässig | Mix: `txt`(11), `application/x-sh`(8), `text/markdown`(7), `text/x-python-script`(7), `application/json`(1), `""`(10) | **Primär-Gate = `extracted_content` vorhanden**, NICHT Extension/MIME |
| **Binär/Bild-Uploads** | **`files[]`** getrennt von `attachments[]`: `with_files: 23` / 35 Dateien, `file_kind`: `image`(8) / `blob`(25) / `document`(2); **kein `extracted_content`** | **v2** — strukturell ausgeschlossen (Gate keyt auf `extracted_content`); reiche Shape (`preview_url`, `*_asset`, `file_uuid`, …) für v2 notiert |
| `sync_sources` | vorhanden (Web-Such-Zitate?) | **v2** (analog Perplexity-Citations) |
| Projekte | `projects: 9` (Chats mit `project_uuid`) | `project_uuid` in `meta`; keine Sonderbehandlung v1 |

## 4. Entscheidungen (Brainstorm + Ground Truth)

### 4.1 Zwei Teile, ein Seam
Beschaffung (`tools/`, Browser-Konsole) + Normalizer (im Seam). Das Snippet produziert dieselbe
Art Quelldatei wie jede andere Quelle; ab da der **normale** Ingest-Pfad. **Kein** Eingriff in
`schema`/`ingest`/`sink`/`cli` (byte-gleich; `--source` aus `NORMALIZERS`-Registry → **kein**
`cli.py`-Edit).

### 4.2 Beschaffung = Browser-Konsolen-Snippet (nicht urllib, nicht DOM, nicht Extension)
Ground Truth zwang den Pivot: **Cloudflare** wallt `urllib` netz-unabhängig (TLS/JA3 + `cf_clearance`),
TLS-Inspection scheitert beim Cert-Verify, Extension per Richtlinie untersagt. Die Konsole läuft im
Browser-Kontext (Auth + Cloudflare-Clearance + TLS-Inspection bereits gelöst), ruft die **API** (kein
DOM), lädt **ein kombiniertes JSON**. Verworfen: urllib-Fetcher (tot), DOM-Scraping (struktur-arm),
Browser-Automation/Extension (untersagt/fragil).

### 4.3 Scope = conversation-only **+ Text-Attachments** (Bilder/Binär = v2)
Behalten: **Konversations-Text** (`m.text`, Human + Assistant) **+ Text-Attachments**
(`attachments[].extracted_content`). Verworfen: `files[]` (Bilder/Blobs/Doc-Referenzen → v2),
`sync_sources` (→ v2). Kein `tool_use`/`thinking` (existiert in `raw` ohnehin nicht als Block).

### 4.4 `document_id`-Anker = Konversations-`uuid`
`document_id = compute_document_id("claude-chat", uuid)`. Stabil über Re-Pulls, eindeutig je Chat.
Direktes Analogon zu ChatGPTs `conversation_id`. `name` (Titel) nur in `meta`.

### 4.5 `tree=True` → every-fork-wins
Edits/Regenerate = Forks im `parent_message_uuid`-Baum (29 real). Mit `tree=True` alle Branches;
Normalizer bildet sie wie chatgpt über `key`/`parent_key` ab.

### 4.6 **KEIN** geteilter Guard / KEIN Eingriff in `claude_code` (Reversal durch Ground Truth)
Ursprünglich war ein geteiltes `_attachments.py` (`_BINARY_EXTS`/`_looks_binary`) geplant. Der
Scan zeigt: Text vs. Binär ist **strukturell getrennt** (`attachments[].extracted_content` vs.
`files[]` ohne `extracted_content`). claude-chat braucht claude-codes dreischichtigen Guard
**nicht** — das Gate ist schlicht „nicht-leerer `extracted_content`-String" (+ triviale NUL-Probe).
⇒ **Kein** Helper-Extrakt, **`claude_code.py` bleibt unangetastet**, Change ist rein additiv.
(Genau dafür ist das Verifikations-Gate da: erst messen, dann (nicht) abstrahieren — kein
spekulatives DRY.)

## 5. Algorithmus (`parse` → Baum → `RawEvent`)

`parse(path, text)` liest die **kombinierte `claude-export.json`** (Top-Level-**Array**; ein loser
Konversations-`dict` wird zur Robustheit in `[dict]` gewrappt) und yieldet je Konversation
`RawEvent`s in Pre-Order-DFS (Trunk zuerst). Strukturell = chatgpt:

1. **Pro Konversation:** `conversation_uuid = conv["uuid"]` (fehlt ⇒ `NormalizationError`);
   `document_id = compute_document_id("claude-chat", uuid)`; `title = conv.get("name")`. Aus
   `chat_messages` `parent_message_uuid → [children]` invertieren; **Wurzel** = Sentinel
   `00000000-…` *oder* eine `parent`-uuid, die keine echte Nachricht ist (Multi-Root erlaubt).
   Geschwister sortieren nach `(created_at, index)` (**ältester = Trunk**).
2. **Iterative Pre-Order-DFS** (expliziter Stack — kein Recursion-Limit; Kinder reversed pushen ⇒
   ältestes Geschwister zuerst).
3. **Pro Nachricht — multi-emit:**
   - **Haupt-Event:** `content = m["text"].strip()`; nicht leer ⇒ ein Event, `role` aus `sender`
     (`human→user`, `assistant→assistant`).
   - **Text-Attachments (auf Human-Turns):** je `attachments[i]` mit nicht-leerem
     `extracted_content` (Gate §6) ⇒ ein **weiteres `role=user`-Event**,
     content = `extracted_content`, `meta.attachment=true` + `file_name`/`file_type`.
   - Reine Attachment-Nachricht (leerer `text`) ⇒ nur Attachment-Events.
   - Nichts davon ⇒ Nachricht **gedroppt** (leer / nur `files[]`).
4. **Threading (nearest-kept + Sub-Keys):**
   - `key` Haupt-Event = `f"{uuid}:{message_uuid}"`; Attachment = `f"{uuid}:{message_uuid}:att:{n}"`.
   - `parent_key` Haupt-Event = **nächster gehaltener Vorfahr** über `parent_message_uuid` hoch
     (durch gedroppte Nachrichten hindurch); keiner / Sentinel ⇒ `None` (Wurzel).
   - **Attachments ketten INLINE in den Trunk** (Prompt-Text → att0 → att1 → …), **Nachfolger
     hängen ans LETZTE Sub-Event** (`child_anchor[message_uuid] = last_key`). Begründung:
     Attachments sind **Input/Kontext zum Prompt** und müssen im Konversations-Branch bleiben —
     sonst verlöre der Trunk den Attachment-Kontext. (Bewusst anders als claude-codes Artefakte,
     die als Output-Seiten-Blatt hängen.)
   - **Identisches Namespacing `key`↔`parent_key`** (sonst löst `build_events` nicht auf). Forks
     (≥2 Kinder je `parent_message_uuid`) ⇒ mehrere Events gleicher `prev_id` ⇒ Branches.

**Skip-to-kept-ancestor** kollabiert gedroppte Nachrichten transparent; die Fork-Struktur **unter
den gehaltenen** bleibt erhalten.

## 6. Content / Rolle / Timestamp / Meta / Attachment-Gate

- **content:** Haupt = `m["text"].strip()`; Attachment = `extracted_content`; leer ⇒ gedroppt.
- **role:** `sender` (`human→user`, `assistant→assistant`); Attachment = `user`.
- **ts:** `created_at` (ISO-8601 UTC) → `ts_source="original"`. Fehlt ⇒ `ts=None`,
  `ts_source="ingest"`.
- **meta (Haupt):** `{conversation_uuid, message_uuid, parent_message_uuid, sender, title,
  project_uuid, source_file}`. **Attachment:** zusätzlich `{attachment:true, file_name, file_type, id}`.
- **Attachment-Gate (simpel, dank struktureller Trennung):** `extracted_content` ist nicht-leerer
  `str` (Bilder/Binär liegen in `files[]` ohne `extracted_content` ⇒ fallen raus). Einzige
  Defensive: bei NUL-Byte im String skippen. **Kein** Extension-/MIME-Filter (`file_type`
  unzuverlässig, §3), **kein** Whitespace-Sniff (würde server-extrahiertes JSON/CSV über-blocken).

## 7. `detect` + Wiring

- **`detect(path, text)`:** `json.loads` (Fehler ⇒ `False`). Akzeptiert **Array** (Export) *oder*
  losen `dict`; in beiden Fällen muss das (erste) Konversations-Objekt `uuid` ∧ `chat_messages`
  (Liste) haben, und eine Nachricht trägt `sender`. **Weist ChatGPT ab** (dessen Items haben
  `mapping`/`conversation_id`, **kein** `chat_messages`). Defensiv gegen unbekannte Felder.
- **`files_glob = "claude-export.json"`** (exakter Name, wie chatgpts `conversations.json`) →
  `--source claude-chat` zeigt auf den **Ordner** `knowledge/claude-chat/`; fremde Geschwister
  bleiben draußen, `detect` gated zusätzlich.
- **Registry:** `ClaudeChatNormalizer()` in `NORMALIZERS` (`normalizer/__init__.py`).
  `--source`-Choices aus Registry → **kein `cli.py`-Edit**.

## 8. Tests & Fixtures (authentic synthetic)

**Prinzip:** Reale Pulls kommen **nie** ins Repo (`knowledge/*` gitignored; bei Bedarf
`examples/local-only-*`). Aus dem realen Export werden **synthetische** `claude-export.json`-
Fixtures abgeleitet (reale *Struktur*, erfundener Inhalt).

Synthetik-Shapes (klein, golden), als **Array** von Konversationen:
- **linearer** Multi-Turn (human ↔ assistant, `text`-Feld),
- **Edit-Fork** (zwei Human-Nachrichten gleicher `parent_message_uuid`),
- **Regenerate-Fork** (zwei Assistant-Nachrichten gleicher `parent_message_uuid`),
- **Text-Attachment-Turn** (`attachments[].extracted_content` → User-Event, **inline** im Trunk)
  **+ Bild/Binär-Turn** (`files[]`, `file_kind:image`/`blob`, **kein** `extracted_content` →
  ausgeschlossen),
- **leerer-`text`-Turn** (gedroppt, nearest-kept hält) + **Multi-Root**-Konversation,
- **Defensiv** (fehlendes `created_at`; `file_type` als MIME bzw. leer).

Test-Fälle (Spiegel `tests/test_normalizer_chatgpt` + `tests/test_ingest_chatgpt`):
- `detect` true/false (claude-chat-Array/dict vs ChatGPT-`mapping` vs Perplexity-MD vs Claude-Code-JSONL),
- golden `parse`: pro Shape die `(role, content, key, parent_key)`-Sequenz,
- `text`-Content; Text-Attachment rein (inline-gethreadet), `files[]`-Upload raus,
- `ts_source="original"` aus `created_at`; Geschwister-Sortierung `(created_at, index)`,
- end-to-end durch `build_events`: Edit-/Regenerate-Fork → Branches; **Multi-Root** → mehrere
  Branch-Wurzeln; idempotenter Re-Ingest; `enumerate_branches` auf dem Fork-Fixture —
  **Attachment-Kontext ist im Trunk-Branch enthalten** (Kern-Assertion zu §5.4).
- **Export-Snippet (manuell/leichte Prüfung):** an einer Wegwerf-Konversation laufen lassen,
  asserten dass es taktet (Pausen/Backoff greifen) und valides Array-JSON lädt. (Reines
  JS-Snippet → keine pytest-Abdeckung; Verifikation manuell + an synthetischen Fixtures
  spiegelnd für den Normalizer.)

## 9. Out of Scope

- **`files[]`** (Bilder/Blobs/Doc-Referenzen) als Content → **v2** (Shape in §3 notiert).
- **`sync_sources`** (Web-Such-Zitate) → v2 (analog Perplexity-Citations).
- Claude-**Artefakte** (Artifact-Panel) als eigene Events → v2 (in `raw` ohnehin kein Block sichtbar).
- **Projekte:** `project_uuid` nur in `meta`; keine Projekt-Gruppierung/Sonderlogik.
- Inkrementeller Fetch-Cursor: Re-Pull zieht alles, Content-Hash dedupliziert, Sink-Cursor lebt
  sink-seitig. Re-Run = no-op für Unverändertes.
- Python-`urllib`-Fetcher (Cloudflare-tot, §2/§4.2), Browser-Automation/Extension (untersagt),
  DOM-Scraping (verworfen).
- SSOT/Schema-, `ingest`-, `sink`-, `cli`-Änderungen; `claude_code`-Helper-Extrakt (§4.6).

## 10. Entschieden (Brainstorm- + Verifikations-Log)

- **Reframe:** interne API statt DOM → all-chats, strukturiert, mit Branch-Baum.
- **Beschaffung = Browser-Konsolen-Snippet** (`tools/claude_chat_export.js`), kombiniertes
  `claude-export.json`, **konservativ getaktet** (Pausen + `429`-Backoff; langsam ist ok) —
  weil **Cloudflare** `urllib` netz-unabhängig wallt, TLS-Inspection scheitert, Extension per Richtlinie untersagt.
  Python-Probe/Fetcher retired. Siehe Memory `project_claude_chat_acquisition`.
- **Content = flaches `m.text`** (verifiziert `0/1333` Content-Arrays) — kein Block-Filtern.
- **Scope conversation-only + Text-Attachments**; `files[]`/`sync_sources` = v2.
- **Anker = Konversations-`uuid`**; `tree=True` → every-fork-wins; `ts` aus `created_at`;
  Sortierung `(created_at, index)`; **Multi-Root** unterstützt.
- **Attachments INLINE im Trunk** (`child_anchor=last`) — Input-Kontext, nicht Output-Blatt.
- **KEIN geteilter Guard / kein `claude_code`-Eingriff** — strukturelle Text/Binär-Trennung
  (`attachments` vs `files`) macht den Guard überflüssig (Reversal durch Ground Truth, §4.6).
- **Format ground-truth-verifiziert** (94 Konversationen / 1333 Nachrichten / 0 Errors, §3).
- **Authentic-synthetic Fixtures**; reale Daten nie committet.
- **Kein Eingriff in Generisches:** neues Modul + 1 Registry-Zeile + neues Konsolen-Snippet.

## 11. Verifikation — **ABGESCHLOSSEN (2026-06-11, Ground Truth)**

In-Browser-Scan über **alle 94** Konversationen der `example-org`-Org (gitignored, nie committet):
**94/94 ok, 0 Errors, 1333 Nachrichten** (665 human / 668 assistant), **0/1333** Content-Block-
Arrays (Content flach in `text`), **44/44** Attachments mit `extracted_content`, Binär/Bild in
**`files[]`** (image 8 / blob 25 / document 2, kein `extracted_content`), **29 Forks**, **97
Roots** über 94 Chats (Multi-Root), **9** Projekt-Chats. Damit sind §2/§3/§5/§6 belegt; die
ursprüngliche Annahme „Content in `content`-Blöcken" wurde **korrigiert** (flaches `text`), und
der geplante geteilte Guard wurde als **unnötig verworfen** (§4.6).

**Rest-Unschärfen (nicht-blockierend, beim Bau mitnehmen):**
- `files[]`-Inhalts-Download (Bilder/Blobs) → erst v2; v1 schließt strukturell aus.
- Pagination der Konversations-Liste bei deutlich >94 Chats (heute bare Array) → Snippet defensiv.
- Ob ein extrem tool-/thinking-lastiger Chat je doch ein `content`-Array bringt → im Korpus
  **0/1333**; falls künftig: Defensiv-Zweig „wenn `content` Liste, `text`-Blöcke joinen".

**Nächster Schritt:** `writing-plans` → TDD-Plan (Snippet + Normalizer + Fixtures + Tests).
