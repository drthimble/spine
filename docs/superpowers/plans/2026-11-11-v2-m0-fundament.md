# V2 M0: Fundament – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Das LLM-freie Fundament von V2: Chats löschen (bis in Hindsight), V2-Export/Import mit
Löschliste (liest auch V1-Exporte), optionale Sink-Haken `delete()`/`finish()`, ein Laufprotokoll
und Vorbedingungen statt `require_tags`, inklusive Nicht-LLM-Modus.

**Architecture:** `events` behält seine Grundstruktur; neu ist eine Tabelle `deleted_documents`
neben `events`, und der Lösch-Trigger lässt `DELETE` nur noch für Chats auf dieser Liste zu.
Löschen ist ein eigener Befehl außerhalb des Sync-Stroms. Sinks bekommen zwei optionale,
duck-typed Haken (wie heute `render`). Der Runner prüft statt `require_tags` eine Liste von
Vorbedingungen; in M0 ist die einzige Vorbedingung „Tags sind gesetzt“ (`TagsSettled`), M1 ersetzt
deren Quelle durch die Anreicherung.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (`sqlite3`, `urllib`, `json`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (M0 in §5.9; Löschen §5.7;
Export/Import §5.8; Sinks §5.4; Nicht-LLM-Modus §5.6).

**Arbeitszweig:** `v2/m0-foundation`, abgezweigt von `v2/develop`, in eigenem Worktree. Zurück
nach `v2/develop` erst nach dem Abschluss-Review.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete (nur Standardbibliothek, wie heute).
- Die Grundstruktur bleibt: `events` append-only, Hash-Identität, `prev_id`-Kette, `document_id` als
  Anker. M0 ändert an `events` nur die Lösch-Regel.
- Keine Migrations-Shims und keine Migrationshinweise im Repo. V2-Datenbanken entstehen frisch per
  Import; eine direkt geöffnete V1-Datenbank darf beim Löschen laut scheitern.
- Jeder externe Dienst hinter einem Adapter; Konfiguration bleibt TOML (`spine.toml`).
- Laut scheitern statt still ignorieren: entfernte oder nicht erfüllbare Konfiguration ergibt eine
  klare Fehlermeldung und rc 2.
- Der Inhalt, den Hindsight- und radar-Sink rendern, bleibt bitgleich zu V1.
- Code-Kommentare und die englischen Docs (`README.md`, `docs/architecture.md`, `docs/extending.md`)
  auf Englisch; jede Aufgabe aktualisiert die Docs, die sie betrifft.

## Review Focus

1. **Gelöschter Chat kommt gewachsen zurück:** Der nächste Export der Quelle enthält den Chat mit neuen
   Turns (gleiche `document_id`). Erwartung: Er bleibt gelöscht. → Test in Task 1.
2. **Löschen bricht mittendrin ab** (Hindsight nicht erreichbar): Erwartung: Ein zweiter Aufruf
   setzt fort und löscht dieselben Zweig-Dokumente, obwohl die Events schon weg sind. → Test in Task 4.
3. **Dokument-IDs mit `:` und `#`** (Fork-Zweige) im Hindsight-DELETE, und Zweige, die Hindsight nie
   bekommen hat. Erwartung: korrekt URL-kodiert, 404 zählt als erledigt. → Test in Task 3.
4. **V1-Datenbank direkt mit V2 geöffnet:** Der alte Trigger blockt jedes `DELETE`. Erwartung: klare
   Meldung „erst in eine frische V2-Datenbank importieren“, kein roher SQLite-Fehler. → Test in Task 4.
5. **Alte `spine.toml` mit `require_tags`:** Erwartung: klare Fehlermeldung mit Hinweis, nicht still
   ignoriert. → Test in Task 6.

---

### Task 1: Löschliste in der SSOT

**Files:**
- Modify: `spine/log.py`
- Modify: `spine/ingest.py` (`IngestSummary.n_deleted`, Filter vor `append`)
- Modify: `spine/cli.py` (Ingest-Bericht druckt `n_deleted`)
- Test: `tests/test_log_deletions.py` (neu)

**Interfaces:**
- Produces (in `spine/log.py`):
  - `@dataclass(frozen=True) class DeletedDocument: document_id: str; branch_ids: tuple[str, ...]; deleted_at: str`
  - `EventLog.mark_deleted(document_id: str, branch_ids: list[str], deleted_at: str) -> None` – idempotent, ein vorhandener Eintrag bleibt unverändert
  - `EventLog.get_deleted(document_id: str) -> DeletedDocument | None`
  - `EventLog.is_deleted(document_id: str) -> bool`
  - `EventLog.deleted_documents() -> list[DeletedDocument]` – sortiert nach `deleted_at`, dann `document_id`
  - `EventLog.purge_document(document_id: str) -> int` – löscht alle Events eines gelisteten Chats, gibt die Anzahl zurück; bei nicht gelistetem Chat wirft der Trigger `sqlite3.IntegrityError`
  - `EventLog.append(...)` überspringt Events gelisteter Chats
- Produces (in `spine/ingest.py`): `IngestSummary.n_deleted: int` – Events, die verworfen wurden, weil ihr Chat gelöscht ist

DDL (ersetzt den Trigger `events_no_delete` in `_DDL`; kein `DROP` für alte Datenbanken):

```sql
CREATE TABLE IF NOT EXISTS deleted_documents (
  document_id TEXT PRIMARY KEY,
  branch_ids  TEXT NOT NULL,   -- JSON array: branch document ids at deletion time
  deleted_at  TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_delete_only_listed BEFORE DELETE ON events
  WHEN NOT EXISTS (SELECT 1 FROM deleted_documents WHERE document_id = OLD.document_id)
  BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;
```

- [ ] **Step 1: Write the failing tests** in `tests/test_log_deletions.py`

```python
def _ev(doc, content, prev=None):
    return finalize(RawEvent("perplexity", doc, "user", content, None, "ingest", {}),
                    prev_id=prev, ingested_at="2026-11-11T00:00:00+00:00")

def test_purge_removes_only_the_listed_document(tmp_path):
    log = EventLog(tmp_path / "db")
    log.append([_ev("perplexity:a", "x"), _ev("perplexity:b", "y")])
    log.mark_deleted("perplexity:a", ["perplexity:a"], "2026-11-11T00:00:00+00:00")
    assert log.purge_document("perplexity:a") == 1
    assert log.events_for_document("perplexity:a") == []
    assert len(log.events_for_document("perplexity:b")) == 1

def test_purge_unlisted_document_raises(tmp_path): ...       # pytest.raises(sqlite3.IntegrityError)
def test_append_skips_events_of_deleted_document(tmp_path): ...  # mark, then append -> returns 0
def test_mark_deleted_is_idempotent_keeps_first(tmp_path): ...   # 2nd mark with other branch_ids -> get_deleted keeps the first
def test_offsets_not_reused_after_purge(tmp_path): ...          # append a,b; purge b; append c -> c.offset > old max_offset

def test_ingest_skips_deleted_chat_even_when_grown(tmp_path):   # Review Focus 1
    log = EventLog(tmp_path / "db")
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    log.mark_deleted(doc, [doc], ING)
    log.purge_document(doc)
    s = ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    assert s.n_new == 0 and s.n_deleted > 0 and s.n_duplicate == 0
    assert log.events_for_document(doc) == []
```

`FIX`, `BASE`, `GROW`, `ING` wie in `tests/test_sink_runner.py`. Der bestehende
`tests/test_log_immutability.py::test_delete_is_blocked` bleibt unverändert und muss weiter grün sein.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_log_deletions.py -v`
Expected: FAIL (`AttributeError: 'EventLog' object has no attribute 'mark_deleted'`)

- [ ] **Step 3: Implement** the interfaces above in `spine/log.py` and the filter in `ingest_path`
  (drop events whose `document_id` is deleted before `log.append`, count them into `n_deleted`).
  `_ingest_entries` in `spine/cli.py` prints `n_deleted=` in the per-entry and TOTAL lines.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_log_deletions.py tests/test_log_immutability.py tests/test_ingest.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/log.py spine/ingest.py spine/cli.py tests/test_log_deletions.py
git commit -m "feat(log): delete list next to events; DELETE only for listed chats"
```

---

### Task 2: V2-Export und -Import mit Löschliste

**Files:**
- Modify: `spine/export.py`
- Modify: `spine/cli.py` (`_cmd_export`, `_cmd_import`)
- Test: `tests/test_export.py`, `tests/test_import.py`

**Interfaces:**
- Consumes: `EventLog.deleted_documents()`, `EventLog.mark_deleted()` (Task 1)
- Produces:
  - `export_jsonl(log: EventLog, out_path) -> tuple[int, int]` – `(n_events, n_deleted)`
  - `import_jsonl(log: EventLog, in_path) -> tuple[int, int]` – `(n_events_new, n_deleted)`

Format: zuerst je gelöschtem Chat eine Zeile
`{"kind": "deleted", "document_id": ..., "branch_ids": [...], "deleted_at": ...}`, danach die Events
genau wie heute (ohne `kind`-Schlüssel, also identisch zu V1-Zeilen). Beim Import gilt: `kind ==
"deleted"` → `mark_deleted`; kein `kind` → Event wie heute (das ist der V1-Import); jedes andere
`kind` → `NormalizationError(f"line {n}: unknown kind {kind!r}")`. Die ID-Prüfung von heute bleibt.

- [ ] **Step 1: Write the failing tests**

```python
def test_v2_roundtrip_carries_delete_list(tmp_path):
    src = EventLog(tmp_path / "src.db")
    src.append([_ev("perplexity:a", "x"), _ev("perplexity:b", "y")])
    src.mark_deleted("perplexity:b", ["perplexity:b"], "2026-11-11T00:00:00+00:00")
    src.purge_document("perplexity:b")
    assert export_jsonl(src, tmp_path / "d.jsonl") == (1, 1)
    dst = EventLog(tmp_path / "dst.db")
    assert import_jsonl(dst, tmp_path / "d.jsonl") == (1, 1)
    assert dst.is_deleted("perplexity:b")
    assert [e.id for e in dst.read(0)] == [e.id for e in src.read(0)]

def test_export_without_deletions_writes_v1_compatible_lines(tmp_path): ...
    # every line parses as JSON and has no "kind" key
def test_import_rejects_unknown_kind(tmp_path): ...            # NormalizationError mentions "unknown kind"
def test_import_skips_events_of_a_listed_chat(tmp_path): ...   # hand-written dump: deleted record for b + b's event line -> b not imported
```

Bestehende Tests in `tests/test_export.py` und `tests/test_import.py` auf die neuen Rückgabewerte
umstellen (`n, _ = export_jsonl(...)`).

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_export.py tests/test_import.py -v`
Expected: FAIL (return value is an `int`, not a tuple)

- [ ] **Step 3: Implement** both functions; the CLI prints
  `exported events=<n> deleted=<m> -> <out>` and `imported events=<n> deleted=<m> -> <db>`.
  Update the export/import paragraph in `README.md` (format, V1 dumps import unchanged).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_export.py tests/test_import.py tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/export.py spine/cli.py README.md tests/test_export.py tests/test_import.py
git commit -m "feat(export): V2 dump carries the delete list; V1 dumps still import"
```

---

### Task 3: Optionale Sink-Haken `delete()` und `finish()`

**Files:**
- Modify: `spine/sink/base.py` (Protocol-Docstring, `FakeSink`)
- Modify: `spine/sink/hindsight.py`
- Modify: `spine/sink/runner.py`
- Modify: `spine/cli.py` (`_cmd_sync` meldet `finish_error`)
- Modify: `docs/extending.md` (neue optionale Haken)
- Test: `tests/test_sink_runner.py`, `tests/test_sink_hindsight.py` (neu)

**Interfaces:**
- Consumes: `EventLog.is_deleted()` (Task 1)
- Produces:
  - Optionale Sink-Methoden, duck-typed wie `render`:
    - `delete(self, document_ids: list[str]) -> None` – entfernt diese Provider-Dokumente; bereits fehlende zählen als erledigt; wirft bei echtem Fehler
    - `finish(self) -> None` – einmal am Ende von `SinkRunner.sync()`/`replay()`
  - `FakeSink.delete` entfernt aus `docs` und hängt die IDs an `self.deleted: list[str]`; `FakeSink.finish` zählt `self.finish_calls: int`
  - `HindsightSink.delete`: je ID `DELETE {base_url}/v1/default/banks/{bank}/documents/{urllib.parse.quote(id, safe='')}`; 2xx oder 404 = erledigt, sonst `RuntimeError(f"delete failed for {id}: HTTP {status}")`. Pfad gegen die Hindsight-Docs prüfen, die in `docs/superpowers/specs/2026-06-06-phase2-lineage-sink-design.md` verlinkt sind.
  - `SyncSummary.finish_error: str | None = None`
  - Runner: Chats auf der Löschliste werden nie ausgeliefert (aus der Fehlerliste entfernt, übersprungen). Nach der Schleife erst Cursor setzen, dann `finish()` in `try/except`; eine Ausnahme landet in `finish_error`.

- [ ] **Step 1: Write the failing tests**

```python
def test_runner_calls_finish_once_after_upserts(tmp_path): ...       # sink.finish_calls == 1, after the upserts
def test_finish_error_is_reported_and_cursor_still_advances(tmp_path): ...
    # sink subclass whose finish raises RuntimeError("boom") -> summary.finish_error == "boom"; cursor == head
def test_runner_never_upserts_a_listed_chat(tmp_path): ...           # mark_deleted without purge -> sink.calls == 0

def test_hindsight_delete_encodes_ids_and_tolerates_404(monkeypatch):   # Review Focus 3
    seen = []
    def fake_urlopen(req, timeout):
        seen.append((req.get_method(), req.full_url))
        if req.full_url.endswith("%23" + "0" * 16):
            raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
        return _Resp(200)
    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    HindsightSink("http://h:1", "kb").delete(["perplexity:abc", "perplexity:abc#" + "0" * 16])
    assert [m for m, _ in seen] == ["DELETE", "DELETE"]
    assert seen[0][1] == "http://h:1/v1/default/banks/kb/documents/perplexity%3Aabc"
    assert seen[1][1].endswith("/documents/perplexity%3Aabc%23" + "0" * 16)

def test_hindsight_delete_raises_on_server_error(monkeypatch): ...  # HTTPError 500 -> RuntimeError
```

`_Resp` ist ein minimaler Kontextmanager mit `status`, wie im bestehenden
`test_hindsight_sink_still_posts_render_branch_transcript`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_runner.py tests/test_sink_hindsight.py -v`
Expected: FAIL (`AttributeError: ... has no attribute 'delete'` / `finish_calls`)

- [ ] **Step 3: Implement** the interfaces above. `_cmd_sync` prints `  FINISH FAILED: <msg>` and sets
  the overall rc to 2 when `summary.finish_error` is set. Document both hooks in `docs/extending.md`
  next to `render`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_sink_runner.py tests/test_sink_hindsight.py tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/sink/ spine/cli.py docs/extending.md tests/test_sink_runner.py tests/test_sink_hindsight.py
git commit -m "feat(sink): optional delete() and finish() hooks; Hindsight deletes documents"
```

---

### Task 4: Befehle `spine delete` und `spine docs`

**Files:**
- Create: `spine/delete.py`
- Modify: `spine/log.py` (Übersicht für `spine docs`)
- Modify: `spine/cli.py` (zwei Unterbefehle)
- Modify: `README.md` (Abschnitt „Deleting a chat“ mit den Grenzen aus Spec §5.7)
- Test: `tests/test_delete.py` (neu), `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 (`mark_deleted`, `get_deleted`, `purge_document`), Task 3 (`delete()`), `enumerate_branches` aus `spine/sink/branches.py`, `TagStore.prune_orphans`
- Produces:
  - `@dataclass class DeleteReport: document_id: str; branch_ids: tuple[str, ...]; n_events_purged: int; sinks: dict[str, str]` mit Werten `"deleted"`, `"unsupported"` oder `"failed: <grund>"`, und `@property ok -> bool` (kein `failed`)
  - `delete_document(document_id: str, *, log: EventLog, sinks: list[tuple[str, object]], deleted_at: str, tag_store: TagStore | None = None) -> DeleteReport`
  - `@dataclass(frozen=True) class DocumentInfo: document_id: str; source: str; title: str; n_events: int; last_ts: str`
  - `EventLog.document_overview(match: str | None = None, source: str | None = None) -> list[DocumentInfo]` – `title` = `meta["title"]` des ersten Events, sonst die ersten 60 Zeichen seines Inhalts; `match` sucht ohne Groß-/Kleinschreibung in Titel und `document_id`; sortiert nach `last_ts` absteigend

Ablauf von `delete_document` (die Reihenfolge ist tragend):
1. Steht der Chat schon auf der Liste, dessen gespeicherte `branch_ids` nehmen (erneuter Aufruf).
   Sonst Events lesen; keine Events → `LookupError(f"unknown document: {document_id}")`;
   `branch_ids = [b.fork_doc_id for b in enumerate_branches(events)]`; `mark_deleted`.
2. Je Sink: hat er `delete`, diesen mit allen `branch_ids` aufrufen (Ausnahme → `"failed: …"`); sonst `"unsupported"`.
3. `purge_document`. Fängt `sqlite3.IntegrityError` und wirft `RuntimeError("this SSOT still has the V1 append-only trigger; import it into a fresh V2 database first")`.
4. Mit `tag_store`: `prune_orphans(set(log.document_ids()))`.

CLI:
- `spine delete DOCUMENT_ID [--yes] [--sink NAME]` baut die Sinks wie `sync` (`_select_sinks`, `_resolve_one_sink`, `_build_sink`). Der Parser setzt jedes Attribut, das `_sink_flag_snapshot` liest, per `set_defaults` auf seinen Leerwert (`None` bzw. `False`), damit `_resolve_one_sink` allein aus `[[sink]]` auflöst. Ohne `--yes`: Vorschau (Titel, Anzahl Events, Anzahl Zweige, Sinks; bei schon gelöschtem Chat „already deleted, will retry sink deletions“), dann `re-run with --yes to delete` und rc 2. Mit `--yes`: Status je Sink drucken; rc 0 wenn `ok`, sonst 2. `LookupError`/`RuntimeError` → Meldung, rc 2.
- `spine docs [--match TEXT] [--source NAME]` druckt je Zeile `document_id  source  last_ts  n_events  title`.

- [ ] **Step 1: Write the failing tests** in `tests/test_delete.py`

```python
def test_delete_removes_every_branch_everywhere(tmp_path):
    log, sink = _synced(tmp_path, BASE, FORK)          # ingest both fixtures, sync into a FakeSink
    (doc,) = log.document_ids()
    r = delete_document(doc, log=log, sinks=[("hs", sink)], deleted_at=ING)
    assert r.ok and len(r.branch_ids) == 2 and any("#" in b for b in r.branch_ids)
    assert sorted(sink.deleted) == sorted(r.branch_ids) and sink.docs == {}
    assert log.events_for_document(doc) == [] and log.is_deleted(doc)

def test_sink_without_delete_is_reported_unsupported(tmp_path): ...      # r.sinks == {"radar": "unsupported"}, r.ok

def test_rerun_after_sink_failure_uses_stored_branch_ids(tmp_path):     # Review Focus 2
    # 1st call: a sink whose delete raises -> r.ok is False, events already purged
    # 2nd call with a healthy FakeSink -> same branch_ids, n_events_purged == 0, r.ok
    ...

def test_unknown_document_raises_lookup_error(tmp_path): ...

def test_v1_database_fails_loudly(tmp_path):                            # Review Focus 4
    # create the V1 trigger by hand on a fresh DB:
    # CREATE TRIGGER events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'x'); END;
    # delete_document(...) -> RuntimeError whose message contains "fresh V2 database"
    ...
```

In `tests/test_cli.py`: `test_cli_delete_without_yes_previews_and_aborts` (rc 2, Events noch da) und
`test_cli_docs_lists_matching_chats`. Sinks wie in den bestehenden `sync`-Tests über
`monkeypatch.setattr(cli, "_build_sink", ...)` einsetzen.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_delete.py tests/test_cli.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.delete'`)

- [ ] **Step 3: Implement** `spine/delete.py`, `EventLog.document_overview` and both CLI commands
  as specified. README: how to find a chat (`spine docs`), delete it, and what stays behind
  (Hindsight Knowledge Pages/Mental Models until refresh, git history, backups).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_delete.py tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/delete.py spine/log.py spine/cli.py README.md tests/test_delete.py tests/test_cli.py
git commit -m "feat(cli): spine delete removes a whole chat from SSOT and sinks; spine docs lists chats"
```

---

### Task 5: Laufprotokoll

**Files:**
- Create: `spine/runlog.py`
- Modify: `spine/cli.py` (`main` protokolliert; Befehle füllen `args._run_details`; `stats` zeigt den letzten Lauf)
- Test: `tests/test_runlog.py` (neu), `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class RunRecord: run_id: int; command: str; started_at: str; finished_at: str | None; rc: int | None; details: dict`
  - `class RunLog: __init__(self, db_path); start(self, command: str, started_at: str) -> int; finish(self, run_id: int, finished_at: str, rc: int, details: dict) -> None; last(self, n: int = 1) -> list[RunRecord]` (neueste zuerst)`; close(self) -> None`
  - Tabelle in der SSOT-Datei: `runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, command TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, rc INTEGER, details TEXT NOT NULL DEFAULT '{}')`
  - `details`-Form: `{"ingest": {"n_files", "n_new", "n_duplicate", "n_skipped", "n_rejected", "n_deleted"}, "sinks": {<sink name>: {"n_new_events", "n_conversations", "n_items", "n_deferred", "n_excluded", "n_failed", "finish_error"}}, "delete": {"document_id", "n_events_purged", "sinks"}}`; nur vorhandene Teile

Protokolliert werden `ingest`, `sync`, `run` und `delete`, und zwar genau einmal pro Aufruf in
`main` (`run` ruft `sync` intern auf und darf keinen zweiten Eintrag erzeugen). Ein Lauf mit rc 2
wird ebenfalls protokolliert.

- [ ] **Step 1: Write the failing tests**

```python
def test_runlog_roundtrip(tmp_path):
    rl = RunLog(tmp_path / "db")
    rid = rl.start("sync", "2026-11-11T06:00:00+00:00")
    rl.finish(rid, "2026-11-11T06:05:00+00:00", 0, {"sinks": {"main": {"n_items": 3}}})
    (r,) = rl.last()
    assert (r.command, r.rc, r.details["sinks"]["main"]["n_items"]) == ("sync", 0, 3)

def test_last_returns_newest_first(tmp_path): ...
def test_cli_run_records_exactly_one_entry_with_ingest_and_sink_counts(tmp_path, monkeypatch): ...
def test_cli_failed_command_is_recorded_with_rc_2(tmp_path, monkeypatch): ...
def test_cli_stats_prints_last_run(tmp_path, capsys): ...      # output contains "last_run: sync" or "last_run: none"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_runlog.py tests/test_cli.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.runlog'`)

- [ ] **Step 3: Implement** `spine/runlog.py` and the wiring. `_cmd_stats` prints
  `last_run: <command> <started_at> rc=<rc>` or `last_run: none`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_runlog.py tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/runlog.py spine/cli.py tests/test_runlog.py tests/test_cli.py
git commit -m "feat: run log in the SSOT file; stats shows the last run"
```

---

### Task 6: Vorbedingungen statt `require_tags`, Nicht-LLM-Modus

**Files:**
- Create: `spine/sink/preconditions.py`
- Modify: `spine/sink/runner.py`, `spine/sink/hindsight.py`, `spine/config.py`, `spine/cli.py`
- Modify: `spine.toml.example`, `README.md` (Tag-Routing), `docs/architecture.md`
- Test: `tests/test_sink_preconditions.py` (neu), `tests/test_sink_runner.py`, `tests/test_config.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `TagStore.is_settled`, `content_fingerprint` (`spine/tagger/store.py`), `load_taxonomy(...).fingerprint`
- Produces:
  - `class Precondition(Protocol): name: str; def ready(self, document_id: str) -> bool: ...`
  - `class TagsSettled` mit `name = "areas"`, `__init__(self, log: EventLog, tag_store: TagStore, taxonomy_fp: str)`, `ready(document_id) -> bool` (gleiche Prüfung wie heute `SinkRunner._settled`)
  - Sink-Klassenattribute, per `getattr` mit Leermenge als Standard gelesen: `requires: frozenset[str]` und `uses: frozenset[str]`. `HindsightSink.uses = frozenset({"areas"})`; radar hat keine.
  - `SinkRunner(..., preconditions: Sequence[Precondition] = ())` ersetzt `require_tags` und `tag_taxonomy_fp`; `_settled` entfällt. Ist eine Vorbedingung nicht erfüllt: Chat auf die Wiederholliste, `n_deferred += 1` (Übergang bis M1; die Spec ersetzt das dort durch die fortlaufende Nummer der Anreicherung).
  - `config.resolve_routing(tags: tuple[str, ...], include_untagged: bool) -> tuple[tuple[str, ...], bool]`; `SinkConfig.require_tags` entfällt
  - `cli._preconditions_for(args, sink, log, tag_store) -> tuple[list[Precondition], str | None]` – `(liste, fehlermeldung)`

Regeln in `_preconditions_for`:
- `needed = sink.requires ∪ ({"areas"} wenn ein Tag-Filter gesetzt ist)`, `used = sink.uses`.
- „areas“ ist verfügbar, wenn `[tagger]` mit `taxonomy` konfiguriert ist.
- `"areas" in needed` und nicht verfügbar → Fehler `sink <name>: filters by tags but no [tagger] is configured (non-LLM mode) — remove the tags filter or configure [tagger]`; `_cmd_sync` druckt ihn und setzt rc 2 für diesen Sink.
- `"areas" in needed ∪ used` und verfügbar → `[TagsSettled(...)]`; sonst `[]`.

Weitere Änderungen: `--require-tags` fällt weg (aus `_SINK_OVERRIDE_FLAGS`, `_SINK_BOOL_FLAGS` und
`add_routing_opts`). Der Schlüssel `require_tags` in `[[sink]]` → `ConfigError("[[sink]] <name>:
require_tags was removed — a tags filter always waits for settled tags; delete the key")`. Die
Runner-Warnung „require_tags is active but no taxonomy is configured“ entfällt (jetzt ein
Konfigurationsfehler); die Warnung „deferred … and none were pushed“ bleibt.

- [ ] **Step 1: Write the failing tests**

```python
def test_tags_settled_ready_only_when_fingerprints_match(tmp_path): ...
def test_unready_precondition_defers_and_cursor_advances(tmp_path): ...   # replaces test_require_tags_defers_unsettled_and_advances_cursor
def test_deferred_chat_is_pushed_once_ready(tmp_path): ...              # replaces test_require_tags_pushes_once_settled_and_clears_revisit
def test_no_preconditions_pushes_immediately(tmp_path): ...

def test_require_tags_key_is_rejected_with_hint(tmp_path):              # Review Focus 5
    p = tmp_path / "spine.toml"
    p.write_text('[[sink]]\nname = "main"\nrequire_tags = true\n')
    with pytest.raises(ConfigError, match="require_tags was removed"):
        load_config(p)

def test_cli_tags_filter_without_tagger_is_a_config_error(tmp_path, monkeypatch, capsys): ...  # rc 2, "non-LLM mode"
def test_cli_hindsight_waits_for_settled_tags_when_tagger_configured(tmp_path, monkeypatch): ...
def test_cli_hindsight_pushes_immediately_without_tagger(tmp_path, monkeypatch): ...
```

Die bisherigen `require_tags`-Tests in `tests/test_sink_runner.py` werden durch die neuen ersetzt;
`test_warns_when_require_tags_but_no_taxonomy` entfällt. Tests in `tests/test_config.py` und
`tests/test_cli.py`, die `require_tags`/`--require-tags` benutzen, werden entsprechend angepasst.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_preconditions.py tests/test_sink_runner.py tests/test_config.py tests/test_cli.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.sink.preconditions'`, plus the config test)

- [ ] **Step 3: Implement** the interfaces and rules above; update `spine.toml.example`, the README
  tag-routing section and `docs/architecture.md` (preconditions replace `require_tags`; non-LLM mode).

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: all tests PASS; `grep -rn "require_tags" spine/` prints only the `ConfigError` hint in `config.py`

- [ ] **Step 5: Commit**

```bash
git add spine/ spine.toml.example README.md docs/architecture.md tests/
git commit -m "feat(sink): preconditions replace require_tags; tag filter without tagger is a config error"
```

---

### Task 7: Tore von M0 gegen echte Daten

Keine neue Produktivlogik; Nachweis der Tore aus Spec §5.9. Python immer aus dem Worktree-Root mit
`PYTHONPATH=$PWD` starten und prüfen, dass `spine.__file__` `.claude/worktrees/` enthält. Sonst misst
man den Code des Haupt-Checkouts. Die echte SSOT-Kopie liegt im Haupt-Checkout unter
`knowledge/spine-new.db`; Zwischenergebnisse in ein Scratch-Verzeichnis außerhalb des Repos.

- [ ] **Step 1: Full suite green**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 2: V1-Export → V2-Import ohne ID-Abweichung**

Im Haupt-Checkout (V1-Code, `main`): `python -m spine export <scratch>/v1.jsonl --db knowledge/spine-new.db`.
Im Worktree: `python -m spine import <scratch>/v1.jsonl --db <scratch>/v2.db`.
Expected: `imported events=<N> deleted=0`, wobei `<N>` gleich der V1-Ausgabe `exported=<N>` ist;
`spine stats` zeigt für beide Datenbanken dieselbe Anzahl je Quelle.

- [ ] **Step 3: Bitgleiches Rendering**

Mit beiden Codeständen über dieselbe Datenbank je Zweig `(document_id, content, context, timestamp)`
aus `render_branch` sowie die Turns aus `RadarSink.render` als JSONL ausgeben (ein kurzes Skript im
Scratch-Verzeichnis, nicht im Repo) und die Dateien vergleichen.
Expected: `cmp` meldet keine Abweichung.

- [ ] **Step 4: Löschen an der Kopie**

`spine docs --match <titel>` → einen Chat wählen; `spine delete <id> --db <scratch>/v2.db` (Vorschau,
rc 2); mit `--yes` gegen einen Sink, der auf eine **Test-Bank** zeigt; danach die Rohdaten der Quelle
erneut einlesen.
Expected: `n_deleted > 0`, `spine docs --match <titel>` findet den Chat nicht mehr.

- [ ] **Step 5: Test-Bank in Hindsight (Nutzer; Pipeline auf dem Laptop, eigene Test-Banken im Hindsight auf dem Mini; Anleitung: `2026-11-11-v2-m0-step5-runbook.md`)**

(a) Für jede `branch_id` aus Step 4 liefert `GET …/banks/<test-bank>/documents/<id>` 404.
(b) Ein Dokument in eine Wegwerf-Bank schicken, Extraktion abwarten, mit gleichem Inhalt und anderen
Tags erneut schicken. Danach in den Hindsight-Logs bzw. an `memory_unit_count` und Zeitstempeln des
Dokuments prüfen, ob neu extrahiert wurde.
Expected: Beides ist dokumentiert. Das Ergebnis von (b) wird in Spec §5.4 eingetragen; es ist die
Grundlage für die Entscheidung des Nutzers vor dem Umstieg.

Ergebnis vom 2026-11-11. Die Pipeline lief auf dem Laptop gegen Hindsight 1.2.0 unter
`http://192.0.2.10:30007`, mit den neuen Wegwerf-Banken `m0_delete_test` und `m0_retag_test`.

- **(a) bestanden.** `claude-chat:2a21698805195c577c94d3598c245269` wurde synchron gesynct, ergab
  2 Zweig-Dokumente (1 und 9 Units) und dauerte 9 s. `GET` lieferte je Zweig-ID vorher 200, auch für
  die ID mit `#`, und nach `spine delete --yes` (rc 0) 404; danach `total=0`. Ein DELETE auf eine
  ID, die Hindsight nie hatte, liefert `404 {"detail":"Document not found"}`, was der Sink als
  erledigt wertet. Ein Wiederholungslauf ergab `events_purged=0`, `deleted`, rc 0. Erneutes
  Einlesen ergab `imported events=0`, der folgende Sync `conversations=0`; die Bank blieb leer, und
  ein Recall fand 0 Treffer.
- **(a) async, Befund und Fix.** `claude-code:c81dc3d0ae1c14802c53985db4884a15` wurde async
  gesynct und sofort gelöscht. Hindsight hatte das Dokument noch nicht angelegt und antwortete mit
  404; der Befehl meldete `deleted`. 16 s später legte die noch laufende Retain-Operation das
  Dokument mit 61 Units wieder an, und ein Recall fand 48 Treffer. Der Fix: `HindsightSink.delete`
  prüft vorher `GET …/operations` (pending/processing) und meldet offene Operationen für die
  Zweig-IDs als Fehler (rc 2). Gegen die Test-Bank bestätigt: Das sofortige Löschen scheitert laut,
  der Wiederholungslauf nach der Extraktion löscht (`GET` 404), und 60 s später ist die Bank
  leer, mit 0 Recall-Treffern.
- **(b) keine Neu-Extraktion bei reiner Tag-Änderung.** Der zweite POST dauerte 0,11 s statt
  2,8 s, bei 0 LLM-Tokens und gleichem `content_hash`. Es blieben 4 Fakten, die jetzt nur die neuen
  Tags tragen. Es lief nur eine Consolidation. Details stehen in Spec §5.4.

- [ ] **Step 6: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md
git commit -m "docs(spec): M0-Tore gegen echte Daten nachgewiesen"
```
