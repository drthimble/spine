# ChatGPT-Normalizer (Bulk-Import) — Design

> Status: **Brainstorm-Ergebnis (2026-06-06), bereit zum Review.** Erster **echter**
> Verbraucher des Basics-Reworks (`RawEvent.key`/`parent_key` + `build_events`). Validiert
> Splitting (mehrere Konversationen je Datei) und Forks (Bäume) an **realen** Daten — bisher
> nur synthetische Unit-Tests in `test_ingest_lineage`. Treibt **Kern-Feature C input-seitig**
> (Plurality der Normalizer). **Keine Schema-/SSOT-Änderung, kein Eingriff in `ingest`/`sink`** —
> nur ein neues `normalizer/chatgpt.py` + 1 Registry-Zeile.
>
> Contract: `docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`. Anleitung: `docs/extending.md`.

## 1. Ziel & Motivation

ChatGPT-Exporte (`conversations.json` aus dem offiziellen Daten-Export) sind genau die zwei
Formen, für die der Basics-Rework gebaut wurde:

- **Mehrere Konversationen je Datei** → Splitting (je Konversation eine eigene `document_id`).
- **Bäume** → regenerierte Antworten / edierte Nachrichten = echte Fork-Punkte mit
  Eltern-Zeigern. `build_events` + `enumerate_branches` beherrschen das seit Phase 2.

Der Normalizer drückt die Baum-Struktur über `key`/`parent_key` aus; `ingest` löst sie in die
content-hash-`prev_id`-Kette auf. **Kein Eingriff in Generisches.**

## 2. Format-Befunde (aus realem Export verifiziert, 2026-06-06)

Introspektion eines realen Exports (40 Konversationen, lokal, **nicht committet**):

| Befund | Wert | Konsequenz fürs Design |
|---|---|---|
| Top-Level | JSON-`list` von Konversations-Objekten | `parse` iteriert die Liste |
| `conversation_id` vs `id` | bei allen 40 **vorhanden und gleich** | Anker = `conversation_id or id` |
| Knoten-Felder im `mapping` | nur `id`, `message`, `parent` — **kein `children`** | Kinder durch **Invertieren** der `parent`-Zeiger bilden |
| `parent` dangling | 0 | saubere Bäume |
| Rollen | nur `user`/`assistant` (kein `system`/`tool`) | Rollen-Filter trotzdem defensiv |
| `recipient` | überall `None` | hidden-tool-call-Filter (`recipient ∉ {None,"all"}`) defensiv |
| Forks (Knoten mit >1 Kind) | **3 von 40 Konversationen** (max 3 Kinder) | reale Fork-Daten vorhanden |
| Fork-Form | `user`→2×`assistant` (regenerierte Antwort), `assistant`→3×`user` (edierte Folgefrage) | beide Synthetik-Shapes |
| Fork an der Wurzel | **nein** (kein Multi-Root real) | Multi-Root wird trotzdem unterstützt (s. §4) |
| `content.content_type` | 296× `text`, 1× `multimodal_text` | nur `parts`-Text lesen |
| `parts`-Elemente | 297× `str`, 1× `dict` (`image_asset_pointer`) | Nicht-`str`-Parts (Bild) **überspringen** (v2) |
| leer nach Join | 0 | Bild-only-Knoten wären leer → würden gedroppt |
| `create_time` | überall `float` (Epoch), immutabel | Trunk-Ordnung + `ts_source="original"` |

## 3. Entscheidungen (Brainstorm)

1. **`document_id`-Anker = `conversation_id`** (Fallback `id`). Stabil über Edits/
   Regenerationen/Retitling, global eindeutig → stärkste Idempotenz (der Anker fließt in jeden
   content-hash). `title` ist mutabel/nicht eindeutig → nur in `meta`, **nicht** Anker.
   Verworfen: erste User-Nachricht (Wurzel oft leer/System; Edit der ersten Nachricht erzeugt
   Geschwister-Fork → mehrdeutiger Anker; gleiche Eröffnung in verschiedenen Chats kollidiert).
2. **Knoten-Filter = User + sichtbare Assistant-Antworten.** Gedroppt: Wurzel (`message=null`),
   `role ∉ {user,assistant}` (System/Tool), hidden tool-calls (`recipient ∉ {None,"all"}` oder
   `metadata.is_visually_hidden_from_conversation=true`), leerer Content. **Code in der
   sichtbaren Antwort bleibt verbatim** (steht ohnehin in `parts`).
3. **Geschwister-Ordnung = `create_time` aufsteigend; ältester = Trunk (Main).** Tie-Break:
   `mapping`-Einfügereihenfolge. Forks werden **strukturell** erkannt (Knoten mit >1 Kind), nicht
   über Zeit; `create_time` ordnet nur die Geschwister und entscheidet damit *nur* das kosmetische
   Trunk-Label (saubere `document_id` vs `#suffix`) — **nicht** die Aufbewahrung (every-fork-wins
   behält alle Branches). `create_time` ist das einzige **immutable** Pro-Knoten-Faktum →
   re-export-stabil; `current_node` würde beim bloßen Navigieren flippen → `fork_doc_id`-Churn.

## 4. Algorithmus (`parse` → Baum → `RawEvent`)

`parse(path, text)` lädt das JSON und yieldet je Konversation deren `RawEvent`s (in topologischer
Reihenfolge: Eltern vor Kindern). Pro Konversation:

1. `conv_id = conv["conversation_id"] or conv["id"]`;
   `document_id = compute_document_id("chatgpt", conv_id)`; `title = conv.get("title") or ""`.
2. **Kinder bilden:** `parent`-Zeiger invertieren → `children: parent_id|None → [node_id]`.
3. **Geschwister sortieren:** je `children`-Liste nach `(create_time, mapping_index)` aufsteigend
   (fehlende `create_time` → über `mapping_index`).
4. **`keep(node)`** = `message` vorhanden ∧ `role ∈ {user,assistant}` ∧
   `recipient ∈ {None,"all"}` ∧ **nicht** `is_visually_hidden_from_conversation` ∧ `text(node)`
   nicht leer.
5. **DFS Pre-Order** ab `children[None]` (den Wurzeln), Geschwister in sortierter Reihenfolge.
   Beim Besuch eines Knotens, falls `keep`: ein `RawEvent` emittieren mit
   - `key = f"{conv_id}:{node_id}"` (datei-weit eindeutig über alle 40 Konversationen hinweg),
   - `parent_key = f"{conv_id}:{ancestor_id}"` des **nächsten gehaltenen Vorfahren** (`parent`-
     Zeiger hochlaufen über gedroppte/Wurzel-Knoten; keiner gefunden → `None`, also eine Wurzel).
     **Identisches Namespacing wie `key`** — sonst kann `build_events` `parent_key` nicht auflösen.
   - Content/Rolle/ts/meta s. §5.
   Pre-Order garantiert: Vorfahr ist vor dem Kind emittiert (✓ `build_events`), und der
   früheste-`create_time`-Branch wird zuerst angehängt → Trunk (✓ `enumerate_branches`
   „erstes gesehenes Kind = Trunk").

**Skip-to-kept-ancestor** kollabiert gedroppte Knoten (System/Tool/hidden) transparent: die
Fork-Struktur **unter den gehaltenen Knoten** bleibt erhalten.

**Multi-Root (edierte erste Nachricht):** Wurzel-`null`-Knoten mit 2 Kindern → beide Kinder haben
`parent_key=None` → zwei Wurzeln gleicher `document_id`. `build_events` erlaubt das (doc-Check nur
bei `parent_key≠None`); `enumerate_branches` behandelt `children[None]` als Fork-Punkt (zweite
Wurzel wird divergent). Real nicht vorgekommen, aber **unterstützt** — eigener Synthetik-Fall.

## 5. Content / Rolle / Timestamp / Meta

- **content:** `str`-Elemente aus `content.parts` mit `\n` joinen, `strip()`. **Nicht-`str`-Parts
  (Bild-Pointer) überspringen** (Bilder = v2). Leer ⇒ Knoten wird in `keep` gedroppt.
- **role:** `user`/`assistant` durchgereicht.
- **ts:** `create_time` (Epoch-`float`) → ISO-8601 UTC, `ts_source="original"`. Fehlt
  `create_time` → `ts=None` (`finalize` füllt `ingested_at`), `ts_source="ingest"`.
- **meta:** `{"title": title, "conversation_id": conv_id, "source_file": path.name,
  "node_id": node_id}`. `title` in `meta` (mutabel, nicht im Anker). Kein `default_model_slug`,
  kein `source_sha` (YAGNI; Whole-File-Hash churnt bei jeder Konversationsänderung).

## 6. `detect` + Wiring

- **`detect`:** `json.loads(text)` (Fehler ⇒ `False`, weist Perplexity-Markdown ab); dann
  `isinstance(list)` ∧ nicht leer ∧ `data[0]` ist `dict` mit `"mapping"` ∧ (`"conversation_id"`
  oder `"id"`). Signatur-basiert, robust gegen Datei-Umbenennung. (`parse` lädt das JSON erneut —
  einmaliges Doppel-Parse je Datei, akzeptiert; KISS.)
- **Registry:** `ChatGPTNormalizer()` in `NORMALIZERS` (`normalizer/__init__.py`). `--source`-
  Choices werden seit dem Basics-Rework aus `NORMALIZERS` abgeleitet → **kein `cli.py`-Edit**.
- **Datei-Handling (bekannte Grenze):** `ingest_path._iter_files` globbt für Verzeichnisse `*.md`;
  ChatGPT ist eine `.json`. Daher direkt auf die Datei zeigen:
  `spine ingest <dir>/conversations.json --source chatgpt`. Glob-Erweiterung auf `.json` ist
  **out of scope** (späterer Einzeiler, falls gewünscht).

## 7. Tests & Fixtures (authentic synthetic)

**Prinzip:** Reale Chats kommen **nie** ins Repo (`examples/local-only-*/` ist gitignored). Aus dem
realen Export werden **synthetische** `conversations.json`-Fixtures abgeleitet, die die realen
*Strukturen* mit erfundenem Inhalt reproduzieren.

Synthetik-Shapes (klein, golden):
- linearer Multi-Turn-Chat (User/Assistant alternierend),
- **regenerierte Antwort** (`user`→2×`assistant`; wie real conv23/24),
- **edierte Folgefrage** (`assistant`→3×`user`; wie real conv29),
- **mehrere Konversationen** je Datei (Splitting),
- **multimodal** (Text + `image_asset_pointer` → Bild gedroppt, Text bleibt),
- **gefilterte Knoten** (ein `system`- + ein hidden/`tool`-Knoten, die verschwinden müssen),
- **Multi-Root** (edierte *erste* Nachricht → zwei Wurzeln gleicher `document_id`).

Test-Fälle (Spiegel `tests/test_normalizer_*` + `tests/test_ingest_*`):
- `detect` true/false (ChatGPT-JSON vs Perplexity-Markdown vs Fremd-JSON),
- golden `parse`: pro Shape die `(role, content, key, parent_key)`-Sequenz,
- `document_id` stabil über triviale Drift (Retitling ändert ihn **nicht**),
- end-to-end durch `build_events`: Splitting (mehrere `document_id`s), Fork erhält Branches,
  Multi-Root, idempotenter Re-Ingest (unveränderter Präfix → identische `id`s),
- `enumerate_branches` auf den Fork-Fixtures: ältester Branch = Trunk (`document_id` ohne Suffix).

**Ground-Truth-Verifikation (nicht committet):** Normalizer lokal über den realen Export laufen
lassen; assert **40 Konversationen / 3 Forks / 1 Bild korrekt behandelt / 0 Crashes**; Ergebnis in
diesem Spec als Verifikations-Notiz festhalten; realer Export bleibt gitignored und wird danach
gelöscht. (Disziplin wie Phase-0-e2e: an Ground Truth verifizieren, nicht an der Annahme.)

**Verifikations-Ergebnis (2026-06-06, ground truth):** Normalizer lokal über den realen Export
(`examples/local-only-OpenAI/conversations.json`, gitignored, nie committet) gelaufen
(Worktree-`src` + Main-Checkout-Daten): **40 Konversationen (document_ids)**, **297 Events** (alle
`ts_source=original`), **44 Branches** (40 Trunk + 4 Fork), **3 Fork-Punkte** (`prev_id` mit >1 Kind)
— exakt wie in §2 introspiziert. Keine Crashes; der eine `multimodal_text`-Knoten korrekt behandelt
(Bild-Part übersprungen, Text behalten). Realer Export bleibt gitignored und wird vom Nutzer gelöscht.

## 8. Out of Scope

- Bilder im Content (→ v2; `image_asset_pointer` wird heute übersprungen).
- Tool-/System-Knoten als Content (heute gefiltert).
- `_iter_files`-Glob auf `.json` (heute: direkt auf die Datei zeigen).
- Auto-Routing über mehrere Normalizer per `detect` (heute: `--source` explizit).
- SSOT/Schema-, `ingest`-, `sink`-Änderungen (alle byte-gleich).

## 9. Entschieden (Brainstorm-Log)

- **Anker = `conversation_id`** (nicht erste Nachricht, nicht Titel) — stabilste/eindeutigste
  Idempotenz; „identity an ChatGPT-id statt content" ist für den realen Use-Case (eigener Export)
  vernachlässigbar; Events bleiben content-gehasht, nur der Pro-Konv-Diskriminator kommt vom
  Provider (wie Perplexitys Anker ohnehin ein opaker Hash ist).
- **Knoten-Filter = User + sichtbare Assistant** (Code in der Antwort bleibt; Tool/System/hidden
  raus).
- **Trunk = ältester (`create_time` asc)**; Forks strukturell erkannt; `current_node` verworfen
  (Churn beim Navigieren).
- **Authentic-synthetic Fixtures**; realer Export nie committet, lokal verifiziert, danach gelöscht.
- **Kein Eingriff in Generisches:** neues Modul + 1 Registry-Zeile; `schema`/`ingest`/`sink`
  unberührt.
