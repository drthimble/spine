# Hermes-Normalizer (Bulk-Import) — Design

> Status: **Brainstorm-Ergebnis (2026-06-24), bereit zum Review.** Fünfter Normalizer
> (nach Perplexity, ChatGPT, Claude-Code, Claude-Chat). Importiert die Session-Exporte
> des eigenen Assistenten **Hermes** (`session_export_*.jsonl`) in den kanonischen,
> append-only SSOT. Treibt **Kern-Feature C input-seitig** (Plurality der Normalizer) und
> erschließt erstmals die *eigene*, surface-übergreifende Assistenten-Historie
> (cli/telegram/cron/tui/api_server) als Quelle. **Keine Schema-/SSOT-Änderung, kein
> Eingriff in `ingest`/`sink`/`cli`** — nur ein neues `normalizer/hermes.py` + 1
> Registry-Zeile.
>
> Contract: `docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`. Anleitung:
> `docs/extending.md`. Strukturell die engsten Geschwister:
> `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md` (mehrere Konversationen je Datei)
> und `docs/superpowers/specs/2026-06-10-claude-code-normalizer-design.md` (JSONL, zeilenweise,
> defensiv gegen Drift).

## 1. Ziel & Motivation

Hermes ist der **eigene Assistent** des Nutzers — über mehrere Oberflächen hinweg (CLI,
Telegram, TUI, API-Server, Cron). Sein Session-Export ist eine **JSONL-Datei mit einer
Session je Zeile**: `{"session": {…}, "messages": [...]}`. Treiber:

- **Cross-Tool-Memory:** Gespräche mit dem eigenen Assistenten sind eine erstklassige
  Wissensquelle — Entscheidungen, Recherchen, generierte Reports.
- **Plurality (Kern-Feature C):** ein weiterer unabhängiger Input-Seam, der den
  generischen Contract bestätigt.

Der SSOT ist ein **normalisiertes role/content/prev_id-Log**, kein Roh-JSON-Speicher
(Schema ist tabu). Der Normalizer projiziert jede Session auf ihren
**konversationellen Inhalt** (User-/Assistant-Text), drückt die lineare Reihenfolge über
`key`/`parent_key` aus; `ingest` löst sie in die content-hash-`prev_id`-Kette auf. **Kein
Eingriff in Generisches.**

## 2. Format-Befunde (aus dem realen Export verifiziert, 2026-06-24)

Empirische Introspektion über `session_export_2026-06-24.jsonl` (**74 Sessions, 6104
Nachrichten, nicht committet**). Befunde, die das Design tragen, sind **fett**.

| Befund | Wert | Konsequenz fürs Design |
|---|---|---|
| Datei-Form | **JSONL**, **1 Session je Zeile**: `{"session": {…}, "messages": [...]}` | zeilenweise parsen; je Zeile ein `document_id` |
| `session`-Felder | `id`, `source`, `model`, `started_at`, `ended_at`, `end_reason`, `message_count`, `title`, `archived` | `id` = Anker; `source`/`model`/`title` → `meta` |
| `session.id` | z. B. `20260528_125122_b05b7a` (Datum_Zeit_hex) | stabil, global eindeutig → `document_id`-Anker (§3.5) |
| **`session.source` (Surface)** | `telegram`(40), `cron`(26), `api_server`(4), `cli`(3), `tui`(1) | → `meta.surface` (Umbenennung, kollidiert sonst mit `RawEvent.source`) |
| `session.model` | `ExampleLLM`(59), `LocalLLaMAcpp`(9), `deepseek/deepseek-v4-flash`(1), `null`(4), `ExampleLLM`(1) | → `meta.model` (roh, ungemappt) |
| **Nachrichten linear** | geordnete `messages`-Liste, **kein Parent-Baum** | Reihenfolge **ist** die Lineage (wie Perplexity); `prev_key`-Kette |
| Rollen | `tool`(2959), `assistant`(2699), `user`(414), `session_meta`(32) | nur `user`/`assistant` behalten; `tool`/`session_meta` droppen (§3.1) |
| message-Felder | `id`, `session_id`, `role`, `content`, `timestamp`, `tool_calls`, `tool_call_id`, `tool_name`, `finish_reason`, `reasoning`, `reasoning_content`, `reasoning_details`, `token_count`, `codex_*`, `platform_message_id`, `observed`, `active` | `id`/`content`/`timestamp` tragend; Rest → `meta` oder ignoriert |
| `message.id` | int, je Nachricht eindeutig | `key = f"{session_id}:{id}"` |
| `timestamp` | überall ISO-8601 mit Offset (`2026-05-28T13:07:52.629032+00:00`) | `ts_source="original"` |
| **`assistant` mit `tool_calls`** | `content == ""` (Tool-Call-only-Turn, `finish_reason="tool_calls"`) | leerer content ⇒ Event gedroppt (§3.1) |
| `tool_calls` | JSON-**String** (Liste von Function-Calls) auf Assistant-Turns | ignoriert (Plumbing, §3.1) |
| `reasoning`/`reasoning_content` | gesetzt auf **2671** Assistant-Turns (Chain-of-Thought) | **verworfen** (§3.2; Konvention + Secret-/Rausch-Vektor) |
| `tool`-Rolle content | externe Daten, gewrappt als `<untrusted_tool_result source="…">…` | **verworfen** (§3.1; externe Daten, kein Nutzer-Wissen) |
| `session_meta`-Rolle | `content == null` | gedroppt (kein sichtbarer Inhalt) |
| **Text-Attachments** | **inline im User-content**: `[The user sent a text document: 'X'. … saved at: PATH]` + `[Content of X]:` + Volltext (msg 809: 3 Docs in einem Turn) | **implizit erfasst** — keine Zusatzlogik (§3.3) |
| **Injiziertes System-as-user** | ~46/414 User-Turns sind Hermes-Plumbing unter `user`-Rolle (Tabelle §3.4) | per Prefix-Denylist droppen (§3.4) |
| `[SILENT]`-Outputs | **0** im Export | kein Sonderfall nötig |
| `codex_message_items`/`codex_reasoning_items` | **0** non-null im Export | ignoriert (Vorsorge) |

## 3. Entscheidungen (Brainstorm)

### 3.1 Scope = conversation-only (User-/Assistant-Text)
Behalten wird **konversationeller Inhalt**: `user`- und `assistant`-Turns mit nicht-leerem
Text. **Verworfen:** `tool`-Resultate (externe, als `untrusted_tool_result` markierte
Daten — kein vom Nutzer eingebrachtes Wissen), `tool_calls`/`session_meta` (Plumbing bzw.
leer), sowie text-lose Assistant-Tool-Call-Turns (`content==""`). Identisch zur Policy von
ChatGPT/Claude-Chat (sichtbare Konversation behalten, System/Tools droppen). Provenienz
pro Event in `meta`.

### 3.2 `reasoning` raus
`reasoning`/`reasoning_content` (Chain-of-Thought, auf 2671 Turns) werden **verworfen** —
Konsistenz mit allen anderen Normalizern (Claude-Code droppt `thinking`), Rausch-/
Secret-Vektor, hohes Volumen. Mit `reasoning` + `tool_result` draußen ist eine separate
Redaction-Stufe **nicht** nötig (User-/Assistant-Text wird wie überall nicht gescrubbt).
Redaction = YAGNI.

### 3.3 Text-Attachments = implizit (inline, **nicht** gesplittet)
Vom Nutzer angehängte Textdateien werden von Hermes **inline in den User-Turn** eingebettet
(Marker `[The user sent a text document: '…'. … saved at: PATH]`, gefolgt von
`[Content of …]:` + Volltext). Sie sind damit **als Teil des User-content bereits erfasst**
— keine Zusatzlogik (anders als Claude-Chat/Claude-Code, die strukturierte
`attachments[]` als **separate** Events herauslösen; hier gibt es kein solches Feld). Der
gesamte Turn (Marker + Datei-Inhalt + ggf. getippte Nachricht) bleibt **ein** Event;
die Nutzer-Rahmung um die Datei bleibt erhalten. Der Marker-Vorspann (inkl.
`/opt/data/cache/documents/…`-Pfad) wird **nicht** abgestrippt (KISS, harmlos,
informativ). In diesem Export: nur `text`-Dokumente; keine Bilder/Voice mit
extrahierbarem Text.

### 3.4 Injiziertes System-as-user raus (Prefix-Denylist)
Hermes legt eigenes Laufzeit-Plumbing unter die `user`-Rolle. Das ist **kein** vom Nutzer
Gesagtes (semantisch `system`, nur ohne eigene Rolle) → **droppen**, konsistent mit dem
Droppen von System-Inhalt anderswo. Ein `user`-Turn wird übersprungen, wenn sein
`strip()`-content mit einem der stabilen, von Hermes selbst emittierten Prefixe beginnt
(`_INJECTED_USER_PREFIXES`):

| Prefix | Anzahl | Was |
|---|---|---|
| `[IMPORTANT: You are running as a scheduled cron job` | 26 | Cron-Prompt-Gerüst |
| `[System note:` | ~10 | Laufzeit-Notizen (Turn unterbrochen/wiederaufgenommen) |
| `[CONTEXT COMPACTION` | 4 | Kontext-Handoff-Zusammenfassung (explizit „REFERENCE ONLY") |
| `[Note: model was just switched` | 4 | Modellwechsel-Hinweis |
| `[Your active task list was preserved` | 2 | Task-State-Notiz |
| `[IMPORTANT: Background process` | 1 | Hintergrund-Prozess-Hinweis |

`[The user sent …` ist **bewusst nicht** in der Liste → inline-Attachments (§3.3)
überleben. Die Denylist ist quellspezifisch und vom Nutzer (Hermes-Owner) wartbar; neue
Prefixe lassen sich trivial ergänzen. **Cron-Sessions bleiben drin** — nur der injizierte
Prompt-Turn fällt weg; die autonomen Assistant-Outputs (Reports/Recherche) bleiben
erhalten.

### 3.5 `document_id`-Anker = `session.id`
`document_id = compute_document_id("hermes", session["id"])`. Stabil, global eindeutig, je
Session ein Dokument. Kein Composite — `session.id` reicht (wie ChatGPT/Claude-Chat auf
ihrer Conversation-ID).

## 4. Algorithmus (`parse` → linear → `RawEvent`)

`parse(path, text)` liest die Datei **zeilenweise**; jede Zeile ist eine eigenständige
Session. Pro Zeile:

1. **Zeile laden:** `json.loads` (Fehler ⇒ **Zeile überspringen** — deckt partielle letzte
   Zeile + Drift; andere Sessions ingesten weiter). Kein `dict` mit dict `session` und
   list `messages` ⇒ überspringen.
2. **Anker:** `session_id = session["id"]`; fehlt/leer ⇒ Session überspringen.
   `document_id = compute_document_id("hermes", session_id)`.
3. **Lineare Iteration** über `messages` in Array-Reihenfolge. `prev_key` startet je
   Session bei `None`. Für jede **gehaltene** Nachricht (s. §4-`keep`):
   - `key = f"{session_id}:{message_id}"`
   - `parent_key = prev_key`
   - `yield RawEvent(...)`; danach `prev_key = key`.
   Gedroppte Nachrichten ändern `prev_key` **nicht** → die Kette läuft transparent über
   sie hinweg (wie Perplexitys lineare Kette).
4. **`keep(message)`:**
   - `role == "user"` ∧ `content` ist nicht-leerer `str` ∧ content beginnt **nicht** mit
     einem `_INJECTED_USER_PREFIXES`-Prefix → behalten als `role=user`.
   - `role == "assistant"` ∧ `content` ist nicht-leerer `str` → behalten als
     `role=assistant`. (Tool-Call-only-Turns haben `content==""` → fallen hier raus.)
   - sonst (`tool`, `session_meta`, leerer/`null`-content, injiziertes Prefix) ⇒ **drop**.

Da die Lineage rein linear ist, sind „Eltern vor Kindern" für `build_events` automatisch
erfüllt (gehaltene Events werden in Array-Reihenfolge geyieldet, `parent_key` zeigt stets
auf ein bereits geyieldetes `key`).

## 5. Content / Rolle / Timestamp / Meta

- **content:** `message["content"]` (`str`, `strip()`); leer/`null` ⇒ Nachricht gedroppt.
  Keine Block-Joins nötig (Hermes-content ist bereits flacher Text inkl. inline-Attachment).
- **role:** `user`/`assistant` 1:1; alle anderen Rollen gedroppt.
- **ts:** `message["timestamp"]` (ISO-8601) → `ts_source="original"`. Fehlt ⇒ `ts=None`
  (`finalize` füllt `ingested_at`), `ts_source="ingest"`.
- **meta:** `{session_id, surface, model, title, message_id, finish_reason, source_file}`.
  `surface = session["source"]` (cli/telegram/cron/tui/api_server). `source_file =
  path.name`. Provenienz reicht für Downstream-Routing (Tagger/Sink), ohne den content
  aufzublähen.

## 6. `detect` + Wiring

- **`detect(path, text)`:** erste nicht-leere Zeile `json.loads` (Fehler ⇒ `False`, weist
  Nicht-JSONL/leere Datei ab); ist `dict` ∧ `session` ist `dict` mit `id` ∧ `messages` ist
  `list`. Eindeutig vs Claude-Code (Top-Level `sessionId`+`type`) und ChatGPT/Claude-Chat
  (ganze Datei ist ein JSON-Array/-Objekt, nicht JSONL).
- **`files_glob = "session_export*.jsonl"`** — eng genug, um in einem Verzeichnis-Scan
  keine fremden `.jsonl` einzusammeln; der content-`detect` ist der eigentliche Gate. Eine
  einzelne Datei geht direkt (`_iter_files` → `[path]`). Datierte Exporte
  (`session_export_2026-06-24.jsonl`) matchen.
- **Registry:** `HermesNormalizer()` in `NORMALIZERS` (`normalizer/__init__.py`).
  `--source`-Choices werden aus `NORMALIZERS` abgeleitet → **kein `cli.py`-Edit**.
- **Doppel-Parse:** `detect` liest 1 Zeile, `parse` liest die Datei erneut zeilenweise —
  akzeptiert (KISS, wie die anderen Normalizer).

## 7. Tests & Fixtures (authentic synthetic)

**Prinzip:** Der reale Export kommt **nie** ins Repo. Aus seiner *Struktur* werden
**synthetische** `.jsonl`-Fixtures abgeleitet (reale Shapes, erfundener Inhalt) unter
`tests/fixtures/hermes/`.

Synthetik-Shapes (klein, golden):
- **linear** (`cli`): user-String ↔ assistant-text, mehrere Turns.
- **Attachment** (`telegram`): User-Turn mit inline `[The user sent a text document: '…']`
  + `[Content of …]:` + Body → **ein** User-Event (Inhalt enthalten, nicht gesplittet).
- **injiziertes Framing** (`cron`): User-Turn mit `[IMPORTANT: You are running as a
  scheduled cron job…]` (gedroppt) + `[CONTEXT COMPACTION…]` (gedroppt) + echter
  Assistant-Report (behalten).
- **Plumbing-Noise**: Assistant-Tool-Call-Turn (`content==""`, `tool_calls` gesetzt),
  `tool`-Rolle (`untrusted_tool_result`), `session_meta` (`content=null`),
  Assistant-`reasoning_content` — **alle gedroppt**.
- **Multi-Session-Datei**: ≥2 Zeilen ⇒ ≥2 `document_id`s; plus eine **kaputte Zeile**
  (invalides JSON) → toleriert, andere Sessions ingesten.

Test-Fälle (Spiegel `tests/test_normalizer_*` + `tests/test_ingest_*`):
- `test_normalizer_hermes.py`: `detect` true/false (Hermes-JSONL vs Claude-Code-JSONL vs
  ChatGPT-JSON vs Perplexity-MD vs Nicht-JSON); golden `parse` je Shape die
  `(role, content, key, parent_key)`-Sequenz; `tool`/`session_meta`/`reasoning`/leerer
  Assistant raus; inline-Attachment als **ein** User-Event drin; injizierte Prefixe raus,
  `[The user sent…]` drin; `ts_source="original"` aus `timestamp`; `meta.surface` gesetzt;
  lineare `prev_key`-Kette läuft über gedroppte Nachrichten hinweg.
- `test_ingest_hermes.py`: end-to-end durch `ingest_path`/`build_events` — Multi-Session →
  mehrere Dokumente; kaputte Zeile toleriert; idempotenter Re-Ingest (unveränderter Präfix
  → identische `id`s); leere Session (nur gedroppte Nachrichten) yieldet nichts, kein Crash.

**Ground-Truth-Verifikation (nicht committet):** Normalizer lokal über den realen Export
laufen lassen; assert plausible Event-Zahlen (grob: ~414 user minus ~46 injiziert +
~2699 assistant minus tool-call-leere), **0 Crashes**, Prefix-Denylist greift,
inline-Attachments erhalten; Ergebnis hier als Verifikations-Notiz festhalten; reale Daten
bleiben außerhalb des Repos.

**Verifikations-Ergebnis (2026-06-24, ground truth):** Normalizer lokal über den realen
Export `session_export_2026-06-24.jsonl` (**74 Sessions, nicht committet**) gelaufen:
**0 Crashes**, **66 Dokumente / 1881 Events** (365 user / 1516 assistant) — ausschließlich
`user`/`assistant`, **kein** `tool`/`session_meta` durchgesickert. **`injected_leaked=0`**
(Prefix-Denylist greift), **1 inline-Attachment** erhalten (`[The user sent …]`, das
3-Doc-Mega-Turn). Die **8** Sessions ohne Event sind echte **Leersessions** (`messages: []`,
4× api_server + 4× telegram) — kein Bug. Gedroppte Turns decken sich mit der Introspektion
(§2): ~49 User-Turns weg (≈47 injiziert + leere), ~1183 Assistant-Turns weg
(Tool-Call-only, `content==""`). Surfaces: telegram 1693 / cron 164 / tui 17 / cli 7.
Reale Daten bleiben außerhalb des Repos.

## 8. Out of Scope

- `reasoning`/`reasoning_content`, `tool_calls`, `tool`-Resultate als Content (§3.1/§3.2).
- Attachment-**Splitting** in separate Events (§3.3 — inline erfasst); Marker-Strip.
- Bilder/Voice im Content (keine mit extrahierbarem Text im Export; projektweit v2).
- Modell-Mapping/Normalisierung (`ExampleLLM` vs `examplellm` roh in `meta`).
- Cron-Sessions wholesale-Droppen (verworfen; nur injizierter Prompt-Turn fällt, §3.4).
- Redaction/Secret-Scan (§3.2; mit `reasoning`/`tool` draußen unnötig).
- Offset/Tailing am Source (Re-Ingest liest ganze Dateien, Content-Hash dedupliziert;
  Cursor lebt sink-seitig).
- SSOT/Schema-, `ingest`-, `sink`-, `cli`-Änderungen (alle byte-gleich).

## 9. Entschieden (Brainstorm-Log)

- **Scope conversation-only** (User-/Assistant-Text); `tool`/`session_meta`/`reasoning`/
  Tool-Call-leere Turns raus.
- **`reasoning` raus** (Konvention/Secrets/Rauschen) → **keine Redaction-Engine**.
- **Text-Attachments implizit** (inline im User-Turn), **nicht** gesplittet — Hermes
  inlinet sie bereits; ein Event je Turn.
- **Injiziertes System-as-user raus** via Prefix-Denylist (cron/compaction/system-notes/
  model-switch/task-list); `[The user sent…]` bewusst ausgenommen. Cron-Sessions bleiben.
- **Anker = `session.id`** (kein Composite); Lineage = Array-Reihenfolge (linear,
  `prev_key`-Kette); `ts` aus `timestamp`.
- **Format empirisch** (74 Sessions, 6104 Nachrichten, 2026-06-24): JSONL 1 Session/Zeile,
  lineare Nachrichten, Surface in `session.source`, Tool-Call-Turns mit leerem content.
- **Authentic-synthetic Fixtures**; realer Export nie committet, lokal verifiziert.
- **Kein Eingriff in Generisches:** neues Modul + 1 Registry-Zeile; `schema`/`ingest`/
  `sink`/`cli` unberührt.
