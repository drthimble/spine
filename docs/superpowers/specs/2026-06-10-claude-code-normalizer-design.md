# Claude-Code-Normalizer (Bulk-Import) — Design

> Status: **Brainstorm-Ergebnis (2026-06-10), bereit zum Review.** Dritter Normalizer
> (nach Perplexity & ChatGPT). Importiert Claude-Code-Session-Logs
> (`~/.claude/projects/<encoded>/<session-id>.jsonl`) in den kanonischen, append-only
> SSOT. Treibt **Kern-Feature C input-seitig** (Plurality der Normalizer) und liefert
> erstmals **agentische** Konversationen (Tool-Use, Thinking, Subagents) als Quelle.
> **Keine Schema-/SSOT-Änderung, kein Eingriff in `ingest`/`sink`** — nur ein neues
> `normalizer/claude_code.py` + 1 Registry-Zeile.
>
> Contract: `docs/superpowers/specs/2026-06-06-basics-normalizer-sink-design.md`. Anleitung:
> `docs/extending.md`. Strukturell das engste Geschwister:
> `docs/superpowers/specs/2026-06-06-chatgpt-normalizer-design.md` (uuid→Record-Index, parent-Map,
> nearest-kept-Threading).

## 1. Ziel & Motivation

Claude Code schreibt je Session eine **JSONL-Datei** (eine JSON-Zeile je Record: Message,
Tool-Call oder Metadatum, gemischt). Das Format ist **undokumentiert und driftet pro
Version** (`version`-Feld). Zwei Treiber:

- **Cross-Tool-Memory:** die Coding-Sessions sind eine der wichtigsten Wissensquellen des
  Nutzers — Diskussionen, Entscheidungen und die dabei generierten Pläne/Specs.
- **Dringlichkeit/Backup:** Claude Code löscht Session-Logs nach ~30 Tagen (im
  Beispielordner war die referenzierte `.jsonl` **bereits gelöscht**). Was nicht
  rechtzeitig in den SSOT wandert, ist weg.

Der SSOT ist ein **normalisiertes role/content/prev_id-Log**, kein Roh-JSON-Speicher
(Schema ist tabu). Der Normalizer projiziert die Session daher auf **konversationellen
Inhalt + generierte Artefakte**, drückt die Baum-Struktur über `key`/`parent_key` aus;
`ingest` löst sie in die content-hash-`prev_id`-Kette auf. **Kein Eingriff in Generisches.**

## 2. Format-Befunde (aus 597 realen Sessions verifiziert, 2026-06-10)

Empirische Introspektion über alle lokalen Sessions (`~/.claude/projects/**/*.jsonl`,
Versionen **2.1.119 – 2.1.165**, **nicht committet**). Befunde, die vom verbreiteten
„Brief"-Modell abweichen, sind **fett** markiert.

| Befund | Wert | Konsequenz fürs Design |
|---|---|---|
| Datei-Form | **JSONL** (1 JSON je Zeile), gemischte Record-Typen | zeilenweise parsen, leere/kaputte Zeilen skippen |
| Record-Typen | `assistant`, `user`, `attachment`, `last-prompt`, `queue-operation`, `system`, `mode`, `custom-title`, `worktree-state` | nur `user`/`assistant`(+`attachment type:file`) behalten; Rest droppen |
| **`summary`-Records** | **0** in 2.1.x (kein `/compact`-Summary-Typ mehr) | Compaction-Fallstrick entfällt; kein Summary-Handling nötig |
| **Sidechains** | **separate Dateien** `<id>/subagents/agent-*.jsonl` (+ `.meta.json`), **nicht** interleaved; `isSidechain:true` nur dort | Subagents per `detect` abweisen (s. §6); raus (§3.4) |
| Subagent-`sessionId` | == Parent-`sessionId` (+ eigene `agentId`) | (wäre selbe `document_id`; moot, da Subagents raus) |
| Pro-Record-Felder | `uuid`, `parentUuid`, `sessionId`, `timestamp`, `cwd`, `version`, `gitBranch`, `isSidechain`, `type`, `message`, `userType`, `entrypoint` | reiche Provenienz → `meta` |
| `parentUuid`-Ordnung | **0** parent-before-child-Verletzungen (504-Record-Session) | Datei-Reihenfolge = topologisch ⇒ Eltern vor Kindern (✓ `build_events`) |
| Forks (`parentUuid` mit >1 Kind) | **50** in einer realen Session (Resume/Edit/Retry) | every-fork-wins bildet das nativ ab |
| `timestamp` | überall ISO-8601 UTC (z. B. `2026-06-05T23:07:06.141Z`) | `ts_source="original"` |
| `assistant` content-Blöcke | `text`, `thinking`, `tool_use` | nur `text` behalten; `thinking`/`tool_use` raus (§3) |
| `user` `message.content` | **String** (Mensch, 702×, bis 194 KB) · `list[tool_result]` (3633×, Plumbing) · `list[text]` (114×, Mensch) | String/`text`-Liste behalten; `tool_result`-Träger droppen |
| **gepasteter Langtext** | inline **im User-String** (27× >3000 Zeichen) | implizit erfasst — keine Zusatzlogik |
| `.md`-`Write`-Tool-Calls | `tool_use.name="Write"`, `input.content` = volles Markdown inline (bis 57 KB) | Artefakt-Events (§3.3) |
| `.md`-`Write` vs `.md`-`Edit` | **7 Writes / 47 Edits** (Doc per Write angelegt, per Edit verfeinert) | nur Write-Snapshot; Edits ignoriert (§3.3) |
| `attachment type:"file"` | **7×**, alle `.md`; Inhalt unter `attachment.content.file.content` (+ `…file.filePath`) | als User-Event behalten (§3.5) |
| übrige `attachment`-Typen | `hook_success`(874), `task_reminder`/`todo_reminder`(351), `skill_listing`, `command_permissions`, `edited_text_file`(Post-Edit-View) … | System-Plumbing → droppen |
| Bilder | **0** `type:"image"`-Blöcke, **0** base64/binäre file-Attachments im Korpus | nur Vorsorge-Guard nötig (§3.5); Bilder projektweit „v2" |

## 3. Entscheidungen (Brainstorm)

### 3.1 Scope = conversation-only (+ generierte Artefakte)
Behalten wird **konversationeller Inhalt** (was der User berührt hat) plus die **generierten
Markdown-Dokumente**. Verworfen: „Konversation + Tool-Aktivität" (groß/verrauscht/Secret-Risiko)
und „Roh-alles" (kollidiert mit dem role/content-Schema). Provenienz pro Event in `meta`.

### 3.2 `thinking` raus
`thinking`-Blöcke werden **verworfen** — Haupt-Secret-Vektor (Tokens/Keys) und Rauschen.
Mit `thinking` + `tool_result` draußen ist eine separate Redaction-Stufe **nicht** nötig
(User-/Assistant-Text wird wie bei den anderen Normalizern nicht gescrubbt). Redaction = YAGNI.

### 3.3 Artefakte = `.md`-`Write`-Snapshots als Assistant-Events
Je `assistant`-`tool_use` mit `name=="Write"` und `file_path` endet auf `.md` → ein
**separates `role=assistant`-Event**, `content = input.content` (volles Markdown), an der
Stelle der Konversation gethreadet, `meta.artifact=true`. **Edits/MultiEdits werden nicht
erfasst:** die *Entwicklung* steckt in der Konversation; die *finale* Version liegt final im
Repo (`docs/superpowers/specs/`, `docs/superpowers/plans/`) — das Log liefert den Erstwurf + den Entstehungskontext.
Replay (Write+Edit byte-genau rekonstruieren) wurde als unnötig komplex verworfen. On-disk
nachlesen scheidet aus: die Writes liefen in ephemeren Worktrees (`.claude/worktrees/…`), die
längst gelöscht sind — nur der JSONL-Inhalt ist verlässlich. (Tool-/Endungs-Set später
konfigurierbar.)

### 3.4 Subagents/Sidechains raus
Subagent-Transcripts (`<id>/subagents/agent-*.jsonl`) werden **nicht** importiert. Ihr Wert
fließt ohnehin auf zwei Wegen in den User-sichtbaren Teil zurück: der Hauptthread-Assistant
fasst das Ergebnis in seinem `text` zusammen, und Dokument-Artefakte fängt der `.md`-Pfad
(§3.3). Der rohe Subagent-Transcript ist überwiegend mechanischer Tool-Dialog → viel Rauschen,
wenig Recall-Mehrwert.

### 3.5 `attachment type:"file"` rein (als `role=user`), mit Bild-Guard
Vom User per `@mention`/Anhang eingebrachte Dateien (selten, aber substanziell, meist `.md`)
sind bewusst eingebrachtes Wissen → behalten als `role=user`-Event, content = eingebetteter
Datei-Inhalt, an den User-Turn gethreadet (`parentUuid`), `meta.attachment=true` + `filename`.
**Bild-/Binär-Guard, dreischichtig:**
1. **try-exemption:** Nested-Extraktion in `try/except` → unverstandene Form ⇒ skippen, kein Crash.
2. **Extension-Blocklist:** `filePath`-Endung in `{.png,.jpg,.jpeg,.gif,.webp,.bmp,.svg,.pdf,.zip,.gz,.tar,.mp4,.mov,.bin,…}` ⇒ skippen.
3. **Content-Sniff:** nur nicht-leeren `str` akzeptieren; skippen bei NUL-Byte oder „sieht binär aus" (≥ N Zeichen mit ~0 Whitespace) ⇒ fängt fehlbenannten/extensionslosen Base64-Klops.

Gepastete User-Strings (§2) werden **nicht** gegated — per Definition vom User getippter/
eingefügter Text. Bilder in `message.content` (`type:"image"`) fallen ohnehin raus (nur
`text`-Blöcke). Bilder projektweit = v2.

### 3.6 `document_id`-Anker = `sessionId`
`document_id = compute_document_id("claude-code", sessionId)`. Stabil, global eindeutig, je
Logik-Session ein Dokument. Resume über mehrere Dateien mit gleicher `sessionId` ⇒ gleiche
`document_id` (pro Datei separat geparst → unabhängige Baum-Wurzeln desselben Dokuments;
`build_events`/`enumerate_branches` erlauben das).

## 4. Algorithmus (`parse` → Baum → `RawEvent`)

`parse(path, text)` liest die JSONL **zeilenweise** und yieldet `RawEvent`s in Datei-Reihenfolge
(= topologisch, Eltern vor Kindern). Pro Datei:

1. **Index bauen:** jede nicht-leere Zeile `json.loads` (Fehler ⇒ Zeile überspringen — deckt
   partielle letzte Zeile + Drift). Records mit `uuid` in `by_uuid: uuid → record` ablegen,
   Reihenfolge merken. `sessionId` aus dem ersten Record mit Feld;
   `document_id = compute_document_id("claude-code", sessionId)`.
2. **`keep(record)` + emittierter Inhalt:**
   - `type=="user"` ∧ `message.content` ist `str` (nicht leer) → `role=user`, content = String.
   - `type=="user"` ∧ `message.content` ist `list` nur aus `text`-Blöcken → `role=user`,
     content = `text`-Blöcke `\n`-gejoint. (`tool_result`-Träger ⇒ **drop**.)
   - `type=="assistant"` ∧ `text`-Blöcke nicht leer → `role=assistant`, content = `text`-Blöcke
     gejoint. (`thinking`/`tool_use` ignoriert fürs Haupt-Event.)
   - `type=="attachment"` ∧ `attachment.type=="file"` ∧ Guard ok (§3.5) → `role=user`,
     content = eingebetteter Datei-Inhalt.
   - sonst ⇒ **drop**.
3. **Artefakt-Events (zusätzlich):** für jeden `assistant`-Record je `tool_use` mit
   `name=="Write"` ∧ `file_path` endet `.md` ⇒ ein weiteres `role=assistant`-Event,
   content = `input.content`. Wird **unmittelbar nach** dem Haupt-Assistant-Event seines Records
   emittiert und an dasselbe ausgegeben (s. Threading).
4. **Threading (nearest-kept):** je emittiertem Event
   - `key = f"{sessionId}:{uuid}"` (Haupt-Event); Artefakte:
     `f"{sessionId}:{uuid}:art:{n}"` (n = Index des Write im Record).
   - `parent_key` = **nächster gehaltener Vorfahr** über `parentUuid` hochlaufen (durch
     gedroppte Records hindurch); keiner ⇒ `None` (Wurzel). Ein Artefakt-Event hat als
     `parent_key` das Haupt-Event seines eigenen Records (bzw. dessen nearest-kept, falls das
     Haupt-Event gedroppt wurde, z. B. text-loser tool_use-only-Turn); mehrere Artefakte eines
     Records ketten in Reihenfolge.
   - **Identisches Namespacing `key`↔`parent_key`** — sonst löst `build_events` nicht auf.
   - Forks (mehrere Kinder je `parentUuid`) ⇒ mehrere Events gleicher `prev_id` ⇒ Branches.

**Skip-to-kept-ancestor** kollabiert gedroppte Records (System/Metadaten/thinking-only/
tool_result) transparent; die Fork-Struktur **unter den gehaltenen** bleibt erhalten.

## 5. Content / Rolle / Timestamp / Meta

- **content:** s. §4.2/§4.3; `\n`-join + `strip()`; leer ⇒ Record gedroppt.
- **role:** `user`/`assistant` wie oben; Artefakt = `assistant`; file-Attachment = `user`.
- **ts:** `record.timestamp` (ISO-8601 UTC) → `ts_source="original"`. Fehlt (Drift) ⇒ `ts=None`
  (`finalize` füllt `ingested_at`), `ts_source="ingest"`.
- **meta (Haupt):** `{sessionId, uuid, parentUuid, version, cwd, gitBranch, isSidechain,
  entrypoint, source_file, record_type}`. **Artefakt:** zusätzlich `{artifact:true, tool:"Write",
  file_path}`. **file-Attachment:** zusätzlich `{attachment:true, filename, file_path}`.

## 6. `detect` + Wiring

- **`detect(path, text)`:** **Subagent-Dateien abweisen** — falls ein Pfadsegment `"subagents"`
  ist (oder Dateiname `agent-*.jsonl`), `False`. Sonst: erste nicht-leere Zeile `json.loads`
  (Fehler ⇒ `False`, weist Nicht-JSONL ab); ist `dict` ∧ hat `sessionId` ∧ `type`. **Korrektur
  aus der Ground-Truth (s. §7):** reale Sessions beginnen oft mit einem `queue-operation`/`mode`-
  Metadaten-Record, der **nur** `sessionId`+`type` trägt (kein `uuid`/`message`). Daher genügt
  und reicht `sessionId`+`type` (beide auf 100 % aller Record-Typen); ein `uuid`/`message`-Zwang
  in der ersten Zeile wies fälschlich **alle** echten Hauptsessions ab. Defensiv gegen unbekannte
  Felder.
- **`files_glob = "**/*.jsonl"`** (rekursiv): findet Hauptsessions, egal ob auf einen
  Projektordner (`<id>.jsonl` Tiefe 1) oder `~/.claude/projects` (Tiefe 2) gezeigt wird; eine
  einzelne `.jsonl` geht direkt (`_iter_files` → `[path]`). Gefundene Subagent-Dateien werden von
  `detect` abgewiesen → erscheinen als `rejected` im `IngestSummary` (benigne; ggf. später ein
  eigener „skipped"-Bucket).
- **Registry:** `ClaudeCodeNormalizer()` in `NORMALIZERS` (`normalizer/__init__.py`).
  `--source`-Choices werden aus `NORMALIZERS` abgeleitet → **kein `cli.py`-Edit**.
- **Doppel-Parse:** `detect` liest 1 Zeile, `parse` liest die Datei erneut zeilenweise —
  akzeptiert (KISS).

## 7. Tests & Fixtures (authentic synthetic)

**Prinzip:** Reale Sessions kommen **nie** ins Repo. `examples/-Users-*` und
`examples/local-only-*` werden gitignored (der vom Nutzer gelieferte Beispielordner
`examples/-Users-me-PycharmProjects-Karl-Agent` bleibt **uncommittet**). Aus realen
Sessions werden **synthetische** `.jsonl`-Fixtures abgeleitet (reale *Strukturen*, erfundener
Inhalt).

Synthetik-Shapes (klein, golden):
- **linearer** Multi-Turn (user-String ↔ assistant-text),
- **Fork/Branch** (zwei Records mit gleichem `parentUuid` = Edit/Retry/Resume),
- **`.md`-Artefakt** (assistant-`tool_use` `Write` auf `*.md` → Artefakt-Event volles Markdown),
- **`attachment type:file`** (eingebettetes `.md` → User-Event) **+ Bild-Attachment**
  (Endung `.png` und/oder Base64-`content` → per Guard gedroppt),
- **Drift/Defensiv** (unbekannter `type` + `thinking`-only-Assistant + `tool_result`-User +
  **partielle letzte Zeile** → alles toleriert, Threading via nearest-kept hält),
- **Subagent-Datei** unter `*/subagents/agent-*.jsonl` (von `detect` abgewiesen).

Test-Fälle (Spiegel `tests/test_normalizer_*` + `tests/test_ingest_*`):
- `detect` true/false (Claude-Code-JSONL vs Subagent-Pfad vs Perplexity-MD vs ChatGPT-JSON),
- golden `parse`: pro Shape die `(role, content, key, parent_key)`-Sequenz,
- `thinking`/`tool_use`/`tool_result`/System raus; `Write`-`.md`-Artefakt rein; file-Attachment
  rein, Bild-Attachment raus,
- `ts_source="original"` aus `timestamp`,
- end-to-end durch `build_events`: Fork erhält Branches; idempotenter Re-Ingest (unveränderter
  Präfix → identische `id`s); Wachstum/Shrink harmlos (Content-Hash-Dedup),
- `enumerate_branches` auf dem Fork-Fixture.

**Ground-Truth-Verifikation (nicht committet):** Normalizer lokal über reale Sessions laufen
lassen; assert plausible Event-Zahlen, **0 Crashes über alle Versionen 2.1.119–2.1.165**, Bild-
/Binär-Guard greift, Subagent-Dateien abgewiesen; Ergebnis hier als Verifikations-Notiz
festhalten; reale Daten bleiben gitignored. (Disziplin wie bei den anderen Normalizern: an
Ground Truth verifizieren, nicht an der Annahme.)

**Verifikations-Ergebnis (2026-06-10, ground truth):** Normalizer lokal über **alle** lokalen
Sessions (`~/.claude/projects/**/*.jsonl`, gitignored, nie committet) gelaufen: **35 erkannte
Hauptsessions, 0 Crashes, 0 leere**, **3067 Events** (830 user / 2237 assistant), **103 `.md`-
Artefakte**, **7 file-Attachments** (alle Text/Markdown — Guard verwarf keine echten), über die
**volle Versionsspanne 2.1.119–2.1.165**; **582/582 Subagent-Dateien** von `detect` abgewiesen.
Dabei der `detect`-Bug gefunden+gefixt (§6): das ursprüngliche `uuid`/`message`-Erfordernis in der
ersten Zeile wies **alle** echten Hauptsessions ab, weil reale Dateien mit einem `queue-operation`/
`mode`-Metadaten-Record (nur `sessionId`+`type`) beginnen. Reale Daten bleiben gitignored.

## 8. Out of Scope

- `thinking`, `tool_use`/`tool_result` als Content; `toolUseResult`-Roh; Attachments außer
  `type:file`.
- **Datei**-Edit-Replay: `Edit`/`MultiEdit`-Tool-Calls auf einer `.md` (Diffs `old→new`),
  aus denen man die Datei-Zwischenstände rekonstruieren könnte. Betrifft **nur die
  Datei-Versionierung eines generierten Dokuments** — **nicht** die Konversations-Forks
  (`parentUuid`-Verzweigungen aus Edit/Retry/Resume), die als Branches **vollständig erhalten**
  bleiben (§2-Tabelle „Forks", §4.4).
- Subagents/Sidechains (§3.4).
- Bilder im Content (→ v2; per Guard gedroppt).
- Redaction/Secret-Scan-Engine (§3.2; mit `thinking`/`tool_result` draußen unnötig).
- Cross-Datei-Auflösung Task-`tool_use`→Subagent als `prev_id`-Kante.
- `sessions-index.json` (kein Transcript; redundant zu `cwd`/`sessionId`).
- Offset/Tailing am Source (Re-Ingest liest ganze Dateien, Content-Hash dedupliziert; Cursor
  lebt sink-seitig).
- SSOT/Schema-, `ingest`-, `sink`-Änderungen (alle byte-gleich).

## 9. Entschieden (Brainstorm-Log)

- **Scope conversation-only** (+ `.md`-Artefakte); nicht „Konversation+Tools", nicht „Roh-alles".
- **Artefakte = `.md`-Write-Snapshots** (Erstwurf), kein Edit-Replay; finale Version lebt im Repo.
- **`thinking` raus** (Secrets/Rauschen) → **keine Redaction-Engine**.
- **Subagents raus** (Wert fließt über Hauptthread + Artefakte zurück).
- **`attachment type:file` rein** (User-eingebrachtes Wissen) mit dreischichtigem Bild-Guard.
- **Pastes** implizit über den User-String erfasst.
- **Anker = `sessionId`**; Threading via nearest-kept `parentUuid`; `ts` aus `timestamp`.
- **Format empirisch** (597 Sessions, 2.1.119–2.1.165): separate Subagent-Dateien, **keine**
  `summary`-Records, kein Offset-Tailing — Abweichungen vom „Brief"-Modell dokumentiert (§2).
- **Authentic-synthetic Fixtures**; reale Daten nie committet, lokal verifiziert.
- **Kein Eingriff in Generisches:** neues Modul + 1 Registry-Zeile; `schema`/`ingest`/`sink`
  unberührt.
