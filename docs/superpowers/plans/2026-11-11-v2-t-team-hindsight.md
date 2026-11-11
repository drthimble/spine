# V2 T: Team-Hindsight-Probe – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Einzelne Chats gezielt in eine Team-Bank in Hindsight teilen. Ein Sink mit
`approval = "manual"` bekommt nur Chats, die der Autor per CLI freigegeben hat, auf Wunsch mit
seinem Namen im `context`. `spine reject` zieht eine Freigabe zurück, `spine delete` entfernt den
Chat auch aus der Team-Bank.

**Architecture:** Freigaben liegen in einer neuen Tabelle `approvals` der SSOT-Datei: je
`[[sink]]`-Name und Chat die Entscheidung, der Content-Fingerprint zum Zeitpunkt der Entscheidung
und der Zeitpunkt. Sie liegen getrennt von `events` und gehören nicht in den Export. Der
`SinkRunner` bekommt für Sinks mit `approval = "manual"` ein `ApprovalGate` als letzte Stufe nach
Vorbedingungen und Bereichsfilter. Zugestellt wird nur ein Chat, dessen Freigabe zum heutigen
Fingerprint passt. `spine approve` setzt den Chat zusätzlich auf die Wiederholliste des Sinks, damit
der nächste `sync` ihn liefert; das ist ein Übergang bis M1, wie das Zurückstellen der
Vorbedingungen in M0. Den Autornamen setzt `HindsightSink.render` nur bei `with_author = true` in
den `context`, sonst bleibt das Rendering bitgleich.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (`sqlite3`, `urllib`, `json`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (T in §5.9;
„Team-Hindsight“ und „Team-Hindsight-Probe“ in §6; `approval` in §5.4 und §5.5.4; Löschen §5.7;
Entwicklung und Umstieg §5.10).

**Arbeitszweig:** `v2/team-hindsight`, abgezweigt von `v2/develop`, in eigenem Worktree. Zurück
nach `v2/develop` erst nach dem Abschluss-Review.

## Entscheidungen des Nutzers (2026-11-11)

- **Autorname:** einmal je Instanz oben in `spine.toml` (`author = "…"`). Ein Sink verlangt ihn mit
  `with_author = true`. Team-Wikis (Ordner `chats/<autor>/`) nutzen später denselben Namen.
- **Zuordnung:** Der Name steht nur im `context`, wie in Spec §6; die Turns bleiben `User:` und
  `Assistant:`. Ob Hindsight die Fakten dem Namen zuschreibt, hält das Tor fest (Task 6).
- **Freigaben als Tabelle in der SSOT-Datei.** Zwei einfachere Varianten wurden verworfen:
  - Eine Liste `approved = [...]` am Sink in `spine.toml` kennt kein „abgelehnt“ und kein
    „geändert, erneut fragen“, und der Runner erkennt nicht, was neu dazukam.
  - Ein zustandsloses `spine share`, das sofort sendet, kann offene Chats nicht auflisten und baut
    Wiederholung und async doppelt. Zu Team-Wikis mit einem Commit pro Lauf passt es nicht.
- **`spine reject` zieht zurück:** Ein schon zugestellter Chat wird nur aus dieser Team-Bank
  gelöscht. SSOT und andere Sinks bleiben unberührt.
- **OpenWebUI-Pull:** gehört nicht zu T und bekommt einen eigenen Plan.
- **Tor:** wie in M0 auf dem Laptop gegen das Hindsight auf dem Mini
  (`http://192.0.2.10:30007`), nur mit eigenen Wegwerf-Banken.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete (nur Standardbibliothek).
- `events` bleibt unverändert. Freigaben liegen in einer eigenen Tabelle der SSOT-Datei und gehören
  nicht in den V2-Export, so wie Cursor und Wiederholliste.
- Keine Migrations-Shims und keine Migrationshinweise im Repo.
- Laut scheitern statt still ignorieren: Ungültige oder nicht erfüllbare Konfiguration ergibt eine
  klare Meldung und rc 2.
- Ein Chat erreicht einen Sink mit `approval = "manual"` nur, wenn seine Freigabe für genau diesen
  Sink zum heutigen Inhalt passt (Spec §2, Anti-Ziel „ohne ausdrückliche Freigabe“).
- Sinks mit `approval = "auto"` (Standard) verhalten sich wie nach M0. Ohne `with_author` rendert
  der Hindsight-Sink bitgleich zu M0, Inhalt und `context`.
- Code-Kommentare und die englischen Docs (`README.md`, `docs/architecture.md`,
  `docs/extending.md`, `spine.toml.example`) auf Englisch; jede Aufgabe aktualisiert die Docs, die
  sie betrifft.
- V2 läuft nur auf dem Laptop und schreibt nur in eigene Test-Banken, nie in die produktiven
  (Spec §5.10).

## Review Focus

1. **Der Chat wächst nach der Freigabe** (etwa eine fortgesetzte Claude-Code-Session). Erwartung:
   Die neuen Turns erreichen die Team-Bank nicht; die zugestellte Fassung bleibt, und der Chat
   steht in `spine approvals` wieder als `changed`. → Test in Task 3.
2. **Freigabe, die Zustellung scheitert, danach `reject`.** Der Chat steht noch auf der
   Wiederholliste. Erwartung: Er wird nie zugestellt und verschwindet von der Liste. → Test in
   Task 3.
3. **`sync --replay` eines Team-Sinks** in eine frische Bank. Erwartung: Nur aktuell freigegebene
   Chats gehen hinaus. → Test in Task 3.
4. **`reject`, während Hindsight noch extrahiert** (offene async-Operation, Befund aus M0).
   Erwartung: rc 2 mit Meldung; die Entscheidung bleibt `rejected`, der nächste `sync` liefert also
   nicht, und ein erneuter Aufruf entfernt den Chat. → Test in Task 5.
5. **`with_author = true` ohne `author` oder an einem radar-Sink.** Erwartung: Konfigurationsfehler
   statt eines stillschweigend fehlenden Namens. → Tests in Task 1 und Task 4.

---

### Task 1: Konfiguration: `author`, `approval`, `with_author`

**Files:**
- Modify: `spine/config.py`
- Modify: `spine.toml.example` (`author` oben, auskommentierter Team-Sink)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces (in `spine/config.py`):
  - `Config.author: str | None = None`
  - `SinkConfig.approval: str = "auto"` – `"auto"` oder `"manual"`
  - `SinkConfig.with_author: bool = False`
- Fehler, alle als `ConfigError`, wörtlich:
  - ``"`author` must be a non-empty string"`` (kein String oder nur Leerraum)
  - `f'[[sink]] {name!r}: approval must be "auto" or "manual"'`
  - `f"[[sink]] {name!r}: with_author must be a boolean"`
  - `f'[[sink]] {name!r}: with_author = true needs a top-level author = "..." in spine.toml'`
    (geprüft in `load_config`, nachdem alle Sinks gelesen sind)

- [ ] **Step 1: Write the failing tests** in `tests/test_config.py`

```python
def test_author_approval_and_with_author_parse(tmp_path):
    p = tmp_path / "spine.toml"
    p.write_text('author = "Ada Example"\n[[sink]]\nname = "team"\napproval = "manual"\n'
                 'with_author = true\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.author == "Ada Example"
    assert (cfg.sinks["team"].approval, cfg.sinks["team"].with_author) == ("manual", True)

def test_approval_defaults_to_auto_and_author_to_none(tmp_path): ...  # bare [[sink]] -> "auto", False; cfg.author is None
def test_approval_rejects_unknown_value(tmp_path): ...                # approval = "ask" -> match 'approval must be "auto" or "manual"'
def test_with_author_must_be_a_boolean(tmp_path): ...                 # with_author = "yes"
def test_author_must_be_a_non_empty_string(tmp_path): ...             # author = "  " and author = 3, both raise

def test_with_author_without_top_level_author_is_an_error(tmp_path):  # Review Focus 5
    p = tmp_path / "spine.toml"
    p.write_text('[[sink]]\nname = "team"\nwith_author = true\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="needs a top-level author"):
        load_config(p)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_config.py -v`
Expected: FAIL (`AttributeError: 'Config' object has no attribute 'author'`)

- [ ] **Step 3: Implement** the fields and checks. In `spine.toml.example`, `author` goes next to
  `db`, with a comment that only sinks with `with_author = true` send it. Add a commented team sink:

```toml
# [[sink]]
# name        = "team"
# provider    = "hindsight"
# base_url    = "http://192.0.2.10:8989"
# bank        = "team"
# approval    = "manual"   # only chats approved with `spine approve` reach this bank
# with_author = true       # puts the top-level `author` into each document's context
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/config.py spine.toml.example tests/test_config.py
git commit -m "feat(config): instance author, per-sink approval and with_author"
```

---

### Task 2: Freigaben in der SSOT-Datei

**Files:**
- Create: `spine/approvals.py`
- Modify: `spine/delete.py` (Freigaben eines gelöschten Chats entfernen)
- Modify: `spine/cli.py` (`_cmd_delete` übergibt den Store)
- Modify: `README.md` (Abschnitt „Deleting a chat“)
- Test: `tests/test_approvals.py` (neu), `tests/test_delete.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `content_fingerprint` aus `spine/tagger/store.py` (zieht in M1 mit um),
  `EventLog.event_ids_for_document`
- Produces (in `spine/approvals.py`):
  - `@dataclass(frozen=True) class Approval: sink: str; document_id: str; decision: str; content_fp: str; decided_at: str`
  - `class ApprovalStore`: `__init__(self, db_path)`; `get(self, sink: str, document_id: str) -> Approval | None`;
    `set(self, approval: Approval) -> None` (ersetzt eine vorhandene Entscheidung; `ValueError`
    bei `decision` außer `"approved"` und `"rejected"`); `forget(self, document_id: str) -> int`
    (Zeilen aller Sinks, gibt die Anzahl zurück); `close(self) -> None`
  - `class ApprovalGate`: `__init__(self, log: EventLog, store: ApprovalStore, sink: str)`;
    `status(self, document_id: str) -> str`; `approved(self, document_id: str) -> bool`;
    `decide(self, document_id: str, decision: str, decided_at: str) -> Approval | None` –
    speichert die Entscheidung mit dem heutigen Fingerprint und gibt die vorige zurück
  - `status` liefert `"new"` ohne Entscheidung, `"changed"` bei einer Entscheidung mit anderem
    Fingerprint als heute, sonst die Entscheidung (`"approved"` oder `"rejected"`).
    `approved(d)` gilt genau bei `status(d) == "approved"`. Damit kommt ein abgelehnter Chat nicht
    wieder, wird aber erneut gefragt, sobald er sich ändert (Spec §6).
  - `delete_document(..., approvals: ApprovalStore | None = None)`: nach dem Purge
    `approvals.forget(document_id)`

DDL (in `spine/approvals.py`, mit `CREATE TABLE IF NOT EXISTS` wie `CursorStore`):

```sql
CREATE TABLE IF NOT EXISTS approvals (
  sink        TEXT NOT NULL,      -- [[sink]] name
  document_id TEXT NOT NULL,
  decision    TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
  content_fp  TEXT NOT NULL,      -- content_fingerprint of the chat when decided
  decided_at  TEXT NOT NULL,
  PRIMARY KEY (sink, document_id)
);
```

- [ ] **Step 1: Write the failing tests** in `tests/test_approvals.py`

```python
def test_status_new_approved_then_changed_when_the_chat_grows(tmp_path):
    log, db, doc = _one_chat(tmp_path)          # ingest BASE; FIX/BASE/GROW/ING as in test_sink_runner.py
    gate = ApprovalGate(log, ApprovalStore(db), "team")
    assert gate.status(doc) == "new" and not gate.approved(doc)
    assert gate.decide(doc, "approved", ING) is None
    assert gate.status(doc) == "approved" and gate.approved(doc)
    ingest_path(FIX / GROW, source="perplexity", log=log, now=ING)
    assert gate.status(doc) == "changed" and not gate.approved(doc)

def test_rejected_stays_rejected_until_the_chat_changes(tmp_path): ...  # rejected; GROW -> "changed"
def test_decide_returns_the_previous_decision(tmp_path): ...             # approve, then reject -> returns the "approved" Approval
def test_unknown_decision_raises_value_error(tmp_path): ...
def test_decisions_are_per_sink(tmp_path): ...                           # approved for "team" -> "new" for "team2"
def test_forget_drops_the_rows_of_every_sink(tmp_path): ...              # two sinks -> forget(doc) == 2; both "new" again
```

In `tests/test_delete.py`: `test_delete_forgets_the_approvals_of_the_chat` (Freigabe für
`"team"` setzen, `delete_document(..., approvals=store)`, danach `store.get("team", doc) is None`).
In `tests/test_cli.py`: `test_cli_delete_removes_the_chat_from_every_sink_and_forgets_approvals`
mit zwei Sinks (`main`; `team` mit `approval = "manual"`). `_build_sink` liefert je
`args.sink_name` eine eigene `FakeSink`. Nach `delete --yes` stehen die Zweig-IDs in beiden
`deleted`, und die Freigabe ist weg.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_approvals.py tests/test_delete.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.approvals'`)

- [ ] **Step 3: Implement** `spine/approvals.py` and the delete wiring. `_cmd_delete` opens an
  `ApprovalStore(db)` next to the `TagStore` and closes it in the same `finally`. README, section
  „Deleting a chat“: the chat's approvals are dropped too.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_approvals.py tests/test_delete.py tests/test_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/approvals.py spine/delete.py spine/cli.py README.md tests/test_approvals.py tests/test_delete.py tests/test_cli.py
git commit -m "feat: per-sink chat approvals in the SSOT file; delete drops them"
```

---

### Task 3: Freigabe als letzte Stufe im Runner

**Files:**
- Modify: `spine/sink/runner.py`
- Modify: `spine/cli.py` (`_runner_for` aus `_cmd_sync` herausziehen, `unapproved=` ausgeben,
  Laufprotokoll)
- Modify: `docs/architecture.md` (Abschnitt „Sink path“)
- Test: `tests/test_sink_runner.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `ApprovalGate`, `ApprovalStore` (Task 2), `SinkConfig.approval` (Task 1)
- Produces:
  - `SinkRunner(..., approvals: ApprovalGate | None = None)` – `None` heißt `approval = "auto"`
  - `SinkRunner.gate(self, document_id: str) -> tuple[str, tuple[str, ...]]` gibt
    `(verdict, tags)` zurück. Die Prüfreihenfolge legt `verdict` fest: `"deleted"`; `"deferred"`
    (eine Vorbedingung ist nicht bereit); `"excluded"` (Bereichsfilter); `"unapproved"` (Gate
    vorhanden, `approved` falsch); sonst `"deliver"`.
  - `SinkRunner.documents(self, document_id: str, tags: tuple[str, ...]) -> list` – je Zweig das,
    was `upsert` bekommt (`render` des Sinks, sonst `render_branch`)
  - `SinkRunner.enqueue(self, document_id: str) -> None` – setzt den Chat auf die Wiederholliste
    dieses Sinks (`failures_add(self.sink_name, self.sink.namespace, document_id)`); Übergang bis M1
  - `SyncSummary.n_unapproved: int = 0`
  - `cli._runner_for(args, sink_cfg: SinkConfig, flags: dict, *, log: EventLog, cursor: CursorStore, tag_store: TagStore, approval_store: ApprovalStore, taxonomy_fp: str | None, taxonomy_error: str | None, cmd: str = "sync", progress=None) -> tuple[SinkRunner | None, str | None]`
    löst den Sink auf, baut ihn und bestimmt die Vorbedingungen (`_resolve_one_sink`,
    `_build_sink`, `_preconditions_for`). Zurück kommt `(runner, None)` oder
    `(None, fehlermeldung)`. Genau bei `sink_cfg.approval == "manual"` bekommt der Runner
    `ApprovalGate(log, approval_store, sink_cfg.name)`.

`sync` behandelt jeden Chat nach `gate`:
- `deferred`: auf die Wiederholliste, `n_deferred += 1`
- `excluded`: von der Wiederholliste, `n_excluded += 1`
- `unapproved`: von der Wiederholliste, `n_unapproved += 1`
- `deliver`: wie heute

Die heutige Vorab-Prüfung auf gelöschte Chats bleibt. Weil die Freigabe zuletzt geprüft wird,
bedeutet `unapproved` genau „würde mit Freigabe zugestellt“; darauf baut `spine approvals` in
Task 5. Die Ausgabezeile von `sync` hängt ` unapproved=<n>` an. Bei `n_unapproved > 0` folgt die
Zeile `  <n> conversation(s) await approval: spine approvals --sink <name>`. Die Zählwerte im
Laufprotokoll bekommen `n_unapproved`.

- [ ] **Step 1: Write the failing tests** in `tests/test_sink_runner.py`

```python
def _manual(tmp_path):
    db = tmp_path / "t.db"
    log, cursor, sink = EventLog(db), CursorStore(db), FakeSink("team")
    gate = ApprovalGate(log, ApprovalStore(db), "team")
    runner = SinkRunner(log, cursor, sink, sink_name="hindsight", approvals=gate)
    return log, runner, sink, gate, cursor

def test_manual_sink_delivers_nothing_without_approval(tmp_path):
    log, runner, sink, gate, cursor = _manual(tmp_path)
    ingest_path(FIX / BASE, source="perplexity", log=log, now=ING)
    s = runner.sync()
    assert (s.n_unapproved, s.n_items, sink.calls) == (1, 0, 0)
    assert cursor.failures_get("hindsight", "team") == set()

def test_approved_and_enqueued_chat_is_delivered_on_the_next_sync(tmp_path): ...  # sync; decide + enqueue; sync -> n_items == 1
def test_grown_chat_after_approval_waits_for_a_new_approval(tmp_path): ...       # Review Focus 1
    # approve + enqueue + sync (delivered); ingest GROW; sync ->
    # n_unapproved == 1, n_items == 0, sink.docs unchanged, gate.status(doc) == "changed"
def test_rejected_chat_on_the_retry_list_is_never_delivered(tmp_path): ...       # Review Focus 2
    # approve + enqueue; sync with a sink whose upsert raises; reject; sync with a healthy sink
    # -> calls == 0, retry list empty
def test_replay_delivers_only_approved_chats(tmp_path): ...                      # Review Focus 3
    # BASE + LORA ingested, only BASE approved; replay -> set(sink.docs) == {BASE's document_id}
def test_gate_reports_excluded_before_unapproved(tmp_path): ...                  # tags filter that does not match -> gate(doc)[0] == "excluded"
def test_auto_sink_ignores_approvals(tmp_path): ...                              # a "rejected" row in the store, runner without approvals -> delivered
```

In `tests/test_cli.py`:
`test_cli_sync_holds_back_unapproved_chats_for_a_manual_sink_only`. Zwei Sinks, `main` (auto)
und `team` (manual), mit getrennten `FakeSink`s über `args.sink_name`. `main` bekommt den Chat,
`team` nicht. Die Ausgabe enthält `unapproved=1` und `spine approvals --sink team`, und es gilt
`RunLog(db).last()[0].details["sinks"]["team"]["n_unapproved"] == 1`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_runner.py tests/test_cli.py -v`
Expected: FAIL (`TypeError: SinkRunner.__init__() got an unexpected keyword argument 'approvals'`)

- [ ] **Step 3: Implement** the interfaces. `_cmd_sync` builds each runner through `_runner_for`
  and keeps today's error handling: print, record, rc 2, next sink. It opens one
  `ApprovalStore(db)` per run. In `docs/architecture.md`, „Sink path“ gets the gate order and the
  note that an approval puts the chat on the retry list until M1.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/sink/runner.py spine/cli.py docs/architecture.md tests/test_sink_runner.py tests/test_cli.py
git commit -m "feat(sink): manual-approval sinks deliver only approved, unchanged chats"
```

---

### Task 4: Autorname im `context`

**Files:**
- Modify: `spine/sink/render.py` (`author_context`)
- Modify: `spine/sink/hindsight.py` (`author`, `render`)
- Modify: `spine/sink/__init__.py` (`AUTHOR_PROVIDERS`; der Builder übergibt `author`)
- Modify: `spine/cli.py` (`_resolve_one_sink` setzt `args.author` und prüft den Provider)
- Modify: `docs/extending.md` (Sink-Abschnitt: `render`, um nur den `context` zu ändern)
- Test: `tests/test_sink_render.py`, `tests/test_sink_runner.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `Config.author`, `SinkConfig.with_author` (Task 1)
- Produces:
  - `author_context(author: str, title: str | None) -> str` in `spine/sink/render.py`, wörtlich
    `f'Conversation between {author} ("User") and an AI assistant: {title}'`, ohne Titel
    `f'Conversation between {author} ("User") and an AI assistant'`
  - `HindsightSink(base_url, bank, api_key=None, timeout=120.0, author: str | None = None)`
  - `HindsightSink.render(self, branch: Branch, tags: tuple[str, ...] = ()) -> SinkDocument`
    gibt `render_branch(branch, tags)` zurück, bei gesetztem `author` mit
    `context=author_context(author, <title aus render_branch>)` (`dataclasses.replace`)
  - `AUTHOR_PROVIDERS = frozenset({"hindsight"})` in `spine/sink/__init__.py`; der
    `hindsight`-Builder übergibt `author=getattr(args, "author", None)`
  - `_resolve_one_sink` setzt `args.author = cfg.author if sink.with_author else None`. Bei
    `with_author` und einem Provider außerhalb von `AUTHOR_PROVIDERS` gibt es die Meldung
    `f"{cmd}: sink {sink.name!r}: with_author is only supported by provider(s): hindsight"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_author_context_with_and_without_title():
    assert author_context("Ada Example", "Backup plan") == \
        'Conversation between Ada Example ("User") and an AI assistant: Backup plan'
    assert author_context("Ada Example", None) == \
        'Conversation between Ada Example ("User") and an AI assistant'

def test_hindsight_render_without_author_is_render_branch(tmp_path): ...       # every branch of BASE+FORK equals render_branch(b, tags)
def test_hindsight_render_with_author_changes_only_the_context(tmp_path): ...  # document_id, content, timestamp, tags equal
def test_runner_posts_the_author_context_to_hindsight(tmp_path, monkeypatch): ...
    # like test_hindsight_sink_still_posts_render_branch_transcript, with author="Ada Example":
    # posted items[0]["context"] == author_context("Ada Example", <title>)
def test_cli_with_author_on_a_radar_sink_is_an_error(tmp_path, capsys): ...     # Review Focus 5: rc 2, "only supported by provider(s): hindsight"
def test_cli_with_author_hands_the_instance_author_to_the_builder(tmp_path, monkeypatch): ...
    # fake _build_sink records args.author per args.sink_name: team -> "Ada Example", main -> None
```

The first three go to `tests/test_sink_render.py`, the runner test to `tests/test_sink_runner.py`,
the CLI tests to `tests/test_cli.py`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_sink_render.py tests/test_sink_runner.py tests/test_cli.py -v`
Expected: FAIL (`ImportError: cannot import name 'author_context'`)

- [ ] **Step 3: Implement** the interfaces. `docs/extending.md`: a sink can override `render` to
  change only the `context` (HindsightSink with `author` as the example).

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS, including `test_hindsight_sink_still_posts_render_branch_transcript` unchanged

- [ ] **Step 5: Commit**

```bash
git add spine/sink/ spine/cli.py docs/extending.md tests/test_sink_render.py tests/test_sink_runner.py tests/test_cli.py
git commit -m "feat(hindsight): with_author puts the instance author into the context"
```

---

### Task 5: Befehle `spine approvals`, `spine approve`, `spine reject`

**Files:**
- Modify: `spine/cli.py`
- Modify: `README.md` (neuer Abschnitt „Sharing chats with a team bank“)
- Test: `tests/test_cli_approvals.py` (neu)

**Interfaces:**
- Consumes: `_runner_for`, `SinkRunner.gate`, `.documents`, `.enqueue` (Task 3); `ApprovalGate`
  (Task 2); `branch_ids_to_delete` (`spine/delete.py`); `HindsightSink.render` (Task 4);
  `EventLog.document_overview`, `document_title`
- Produces: three subcommands. Each takes `--sink NAME` (required), `--db` and `--config`, but no
  sink override flags; like `delete`, the parser sets them to their empty value via `set_defaults`.
  An unknown sink or a missing `[[sink]]` gives the messages of `_select_sinks`. A sink with
  `approval = "auto"` gives
  `f'{cmd}: sink {name!r} has approval = "auto"; only sinks with approval = "manual" take approvals'`,
  rc 2. None of the three writes a run record (they are decisions, not runs; `decided_at` keeps the
  time).

`spine approvals --sink NAME [--match TEXT] [--source NAME] [--all] [--show DOCUMENT_ID]`
- Lists, newest first (`document_overview(match, source)`), every chat with `gate` verdict
  `"unapproved"` and status `new` or `changed`. One line per chat, fields separated by two spaces
  as in `spine docs`: `document_id  source  last_ts  n_events  status  title`. The last line reads
  `<n> open for <sink>`.
- `--all` adds the decided chats: verdict `"deliver"` (status `approved`) and verdict
  `"unapproved"` with status `rejected`.
- `--show DOCUMENT_ID` prints exactly what the sink would get, item by item from
  `runner.documents(doc, tags)` with the tags from `runner.gate(doc)`. For a `SinkDocument` that is `=== <document_id> ===`,
  `context: <context>`, `timestamp: <timestamp>`, an empty line and the content; any other item is
  printed as `json.dumps(item, ensure_ascii=False, indent=2)`. An unknown chat →
  `f"approvals: unknown document: {doc}"`, rc 2.

`spine approve DOCUMENT_ID... --sink NAME`
- First validate every id; if one fails, nothing is written and rc is 2:
  - unknown: `f"approve: unknown document: {doc}"`
  - deleted: `f"approve: {doc} is deleted"`
  - verdict `"excluded"`:
    `f"approve: {doc} is excluded by the tags filter of sink {name!r} and would never be delivered"`
- Then for each id `gate.decide(doc, "approved", now)` and `runner.enqueue(doc)`, printing
  `approved <doc>  <title>`. The last line reads `next sync delivers <n> chat(s) to <sink>`; rc 0.
  No network.

`spine reject DOCUMENT_ID... --sink NAME`
- Validate the ids as above (unknown, deleted). Per id, first `gate.decide(doc, "rejected", now)`,
  so a failing removal can never be followed by a delivery. Then remove the chat from this sink:
  - with `delete`: call it with `branch_ids_to_delete(doc, log)` → `rejected <doc>: removed from <sink>`
    or `rejected <doc>: removal failed: <reason>`. This runs on every reject, also for a chat that
    was never approved; an id the bank never had counts as done. So a re-run resumes without any
    record of what the bank holds.
  - without `delete`: `rejected <doc>: <sink> cannot delete; a delivered copy stays`
- rc 2 if a removal failed, followed by
  `re-run reject to retry the removal (the chat stays rejected)`; else rc 0.

- [ ] **Step 1: Write the failing tests** in `tests/test_cli_approvals.py`

Setup `_two_sinks(tmp_path, monkeypatch)`: SSOT with BASE and LORA (fixtures as in
`tests/test_delete.py`), `spine.toml` with `author = "Ada Example"`, `main` (auto) and `team`
(`approval = "manual"`, `with_author = true`), `_build_sink` returns one `FakeSink` per
`args.sink_name`. Returns `(db, cfg, sinks_by_name, base_doc, lora_doc)`.

```python
def test_approvals_lists_open_chats_and_approve_lets_the_next_sync_deliver(tmp_path, monkeypatch, capsys):
    db, cfg, sinks, base_doc, lora_doc = _two_sinks(tmp_path, monkeypatch)
    assert main(["approvals", "--sink", "team", "--config", str(cfg)]) == 0
    rows = [l.split("  ") for l in capsys.readouterr().out.splitlines() if l.startswith("perplexity:")]
    assert sorted(r[0] for r in rows) == sorted([base_doc, lora_doc]) and {r[4] for r in rows} == {"new"}
    assert main(["approve", base_doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(sinks["team"].docs) == {base_doc}
    assert set(sinks["main"].docs) == {base_doc, lora_doc}

def test_approvals_on_an_auto_sink_is_an_error(tmp_path, monkeypatch, capsys): ...          # rc 2, 'has approval = "auto"'
def test_approvals_all_shows_decided_chats_with_their_status(tmp_path, monkeypatch, capsys): ...
def test_approvals_show_prints_the_author_context(tmp_path, capsys): ...
    # no _build_sink patch: a real HindsightSink (never contacted); output contains
    # 'context: Conversation between Ada Example ("User") and an AI assistant: '
def test_approve_with_one_unknown_id_writes_nothing(tmp_path, monkeypatch, capsys): ...    # rc 2; the valid id is still "new"
def test_approve_excluded_chat_is_an_error(tmp_path, monkeypatch, capsys): ...
    # [tagger] + taxonomy + settled tags that miss the team sink's `tags` filter (set up like the
    # existing tag-routing CLI tests) -> rc 2, "would never be delivered", nothing written
def test_reject_after_delivery_removes_it_from_this_sink_only(tmp_path, monkeypatch, capsys): ...
    # approve, sync, reject -> team.deleted == branch ids, main still has it, status "rejected";
    # a following sync leaves team empty
def test_reject_failed_removal_rc2_stays_rejected_and_rerun_removes(tmp_path, monkeypatch, capsys): ...  # Review Focus 4
    # team sink whose delete raises RuntimeError("open operations") once -> rc 2, status "rejected",
    # a sync delivers nothing to team; the re-run -> rc 0 and the ids in team.deleted
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_cli_approvals.py -v`
Expected: FAIL (`SystemExit: 2`, argparse: invalid choice `'approvals'`)

- [ ] **Step 3: Implement** the three commands. README section „Sharing chats with a team bank“:
  config (`author`, `approval`, `with_author`), the workflow `approvals` → `--show` → `approve` →
  `sync`, that a grown chat is asked again, `reject` and `delete`. Also that approvals are not part
  of the export; after a rebuild nothing reaches the team bank until it is approved again. And that
  `approve` approves the chat as it is at that moment, so `--show` right before is the check.

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add spine/cli.py README.md tests/test_cli_approvals.py
git commit -m "feat(cli): spine approvals/approve/reject for manual-approval sinks"
```

---

### Task 6: Tore von T gegen echte Daten

Keine neue Produktivlogik; Nachweis der Tore aus Spec §5.9, Zeile T. Die Pipeline läuft auf dem
Laptop aus dem Worktree, nie auf dem Mini. Sie schreibt in zwei neue Wegwerf-Banken im Hindsight
auf dem Mini, `t_own_test` (Sink `own`, auto) und `t_team_test` (Sink `team`, manual, mit Autor),
nie in produktive Banken. Python immer aus dem Worktree-Root mit `PYTHONPATH=$PWD` starten und
prüfen, dass `spine.__file__` `.claude/worktrees/` enthält. Den Token legt der Nutzer selbst in
`$W/.token` ab; er erscheint nie im Chat. Zwischenergebnisse liegen in `$W`, außerhalb des Repos.

Die beiden Chats sind synchrone Quellen, damit das Tor nicht auf async-Extraktion warten muss:
- `A = claude-chat:2a21698805195c577c94d3598c245269`: 3 Events, 2 Zweige (eine ID mit `#`), aus M0 bekannt
- `B = claude-chat:85ed2d0345dc8c7dbd20858954bd1356`: 2 Events, 1 Zweig

- [ ] **Step 1: Full suite green**

Run: `pytest -q`
Expected: PASS

- [ ] **Step 2: Zwei-Chat-SSOT und Konfiguration**

```bash
export WT=<V2-Worktree auf v2/team-hindsight>
export MAIN=/Users/me/PycharmProjects/knowledge-pipeline
export W=$HOME/t-gate; mkdir -p "$W"; chmod 700 "$W"     # der Nutzer legt $W/.token an
export HS=http://192.0.2.10:30007 TOKEN=$(cat "$W/.token")
export A=claude-chat:2a21698805195c577c94d3598c245269 B=claude-chat:85ed2d0345dc8c7dbd20858954bd1356
AUTH="Authorization: Bearer $TOKEN"
for BK in t_own_test t_team_test; do curl -s -H "$AUTH" "$HS/v1/default/banks/$BK/documents"; echo; done
cp -p "$MAIN"/knowledge/spine-new.db* "$W/"
(cd "$MAIN" && PYTHONPATH=$PWD python3 -m spine export "$W/v1.jsonl" --db "$W/spine-new.db")
python3 -I -c 'import json,sys; keep=set(sys.argv[1:3]); [sys.stdout.write(l) for l in open(sys.argv[3],encoding="utf-8") if json.loads(l).get("document_id") in keep]' "$A" "$B" "$W/v1.jsonl" > "$W/two.jsonl"
cd "$WT" && PYTHONPATH=$PWD python3 -m spine import "$W/two.jsonl" --db "$W/t.db"
```

Dazu `$W/t.toml` per Heredoc mit `author = "<Name des Nutzers>"` und den Sinks `own`
(`bank = "t_own_test"`) und `team` (`bank = "t_team_test"`, `approval = "manual"`,
`with_author = true`), beide mit `base_url = "$HS"` und `api_key = "$TOKEN"`, ohne `async_sources`.
Expected: beide Banken leer oder unbekannt; `imported events=5 deleted=0`.

- [ ] **Step 3: Tor (a), Teil 1: Ohne Freigabe bleibt die Team-Bank leer**

`spine sync --db "$W/t.db" --config "$W/t.toml"`.
Expected: `own` mit `conversations=2 items=3 failed=0`; `team` mit `items=0 unapproved=2` und dem
Hinweis auf `spine approvals --sink team`; rc 0. `GET …/banks/t_team_test/documents` zeigt
`total` 0 (oder die Bank existiert nicht).

- [ ] **Step 4: Auflisten und ansehen**

`spine approvals --sink team …` und `spine approvals --sink team --show "$A" …`.
Expected: A und B mit Status `new`, Schlusszeile `2 open for team`. `--show` zeigt zwei Zweige,
jeweils mit `context: Conversation between <Name> ("User") and an AI assistant: <Titel>`.

- [ ] **Step 5: Tor (b): Freigegeben kommt mit Autor an, Nicht-Freigegebenes nie**

`spine approve "$A" --sink team …`, dann `spine sync …`.
Expected:
- `team` mit `items=2 failed=0`, `own` mit `conversations=0`.
- `GET …/banks/t_team_test/documents` listet genau die zwei Zweig-IDs von A.
- `GET` auf die Zweig-ID von B in `t_team_test` liefert 404.
- Ein Recall (`POST …/banks/t_team_test/memories/recall`, `query` zum Inhalt von A) liefert
  Fakten. Jedes Ergebnis mit einer `document_id` von A trägt im Feld `context` den Namen (das ist
  das Tor „kommt mit Autor an“).
- Zusätzlich festhalten, ob der Fakt-`text` den Namen nennt oder nur „the user“. Nennt er ihn
  nicht, ist das ein Befund für den Nutzer, mit dem Sprecher-Label als Alternative. T gilt dann
  erst nach seiner Entscheidung als abgeschlossen.

- [ ] **Step 6: Zurückziehen**

`spine reject "$A" --sink team …`, dann `spine sync …`; danach `spine approve "$A" …` und
`spine sync …`, damit Step 7 einen geteilten Chat löscht.
Expected: `rejected <A>: removed from team`, rc 0; die Zweig-IDs von A liefern in `t_team_test`
404 und in `t_own_test` 200; der folgende Sync stellt `team` nichts zu. Nach erneuter Freigabe und
Sync sind beide Zweig-IDs wieder in `t_team_test`.

- [ ] **Step 7: Tor (c): Der Lösch-Befehl entfernt den Chat aus der Team-Bank**

`spine delete "$A" --yes …`; danach `spine approvals --sink team --all …`, erneut
`spine import "$W/two.jsonl" …` und `spine sync …`.
Expected: `own: deleted`, `team: deleted`, rc 0. Beide Zweig-IDs liefern in beiden Banken 404.
`--all` listet A nicht mehr. Der Import meldet `imported events=0`, der Sync stellt nichts zu, und
`t_team_test` bleibt leer.

- [ ] **Step 8: Ergebnisse festhalten und aufräumen**

Ergebnisse (HTTP-Codes je Zweig-ID, Ausgaben, Befund zur Zuordnung aus Step 5) unter diesem Task
eintragen. Spec §6, Absatz „Team-Hindsight-Probe“: Tore bestanden, Datum, die Entscheidungen von
oben (Autor je Instanz, `with_author`, `reject` zieht zurück, Freigaben nicht im Export) und den
Befund zur Zuordnung. Mit OK des Nutzers die Banken `t_own_test` und `t_team_test` löschen
(`DELETE …/banks/<bank>`) und `rm -rf "$W"` (enthält SSOT-Kopie und Token).

Ergebnis vom 2026-11-11. Die Pipeline lief auf dem Laptop aus dem Worktree (`spine.__file__` unter
`.claude/worktrees/`) gegen Hindsight unter `http://192.0.2.10:30007`. Die Wegwerf-Banken
waren `t_own_test` (Sink `own`, auto) und `t_team_test` (Sink `team`, manual, `with_author`,
`author = "tcgoellnitz"`); beide gab es vorher nicht (404). Die Zwei-Chat-SSOT meldete
`imported events=5 deleted=0`.

- **Step 3, Tor (a) Teil 1: bestanden.** `own`: `new_events=5 conversations=2 items=3 deferred=0
  excluded=0 failed=0 unapproved=0`. `team`: `conversations=2 items=0 … unapproved=2` und
  `2 conversation(s) await approval: spine approvals --sink team`; rc 0. `t_team_test` existierte
  danach weiterhin nicht (404).
- **Step 4: bestanden.** `approvals` listet A und B mit `new`, Schlusszeile `2 open for team`.
  `--show "$A"` zeigt zwei Zweige, jeweils mit `context: Conversation between tcgoellnitz ("User")
  and an AI assistant: SKILLs in agentischen Systemen` und `tags: (none)`.
- **Step 5, Tor (b): bestanden.** `approve` meldet `next sync delivers 1 chat(s) to team`. Der Sync
  ergab `own` mit `conversations=0` und `team` mit `conversations=1 items=2 failed=0`.
  `GET …/t_team_test/documents` zeigt `total` 2, genau die beiden Zweig-IDs von A. `GET` je ID:

  | ID | `t_team_test` | `t_own_test` |
  |---|---|---|
  | `…2a21698805195c577c94d3598c245269` (A) | 200 | 200 |
  | `…2a21698805195c577c94d3598c245269#aab0ab865de2e386` (A) | 200 | 200 |
  | `…85ed2d0345dc8c7dbd20858954bd1356` (B) | 404 | 200 |

  Ein Recall in `t_team_test` (`types` world/experience) lieferte 11 Fakten, alle mit einer
  `document_id` von A und alle mit dem Namen im `context`.
- **Zuordnung: kein Befund.** Hindsight schreibt die Fakten dem Namen zu, nicht „the user“. Drei
  der 11 Fakten nennen die Person, alle mit Namen: „User tcgoellnitz fragt nach dem Nutzen und den
  Anwendungsfällen von SKILLs …“, „tcgoellnitz hat Hintergrundwissen in LLMs, MCP, ReAct und
  Multi-Agent-Systemen“, jeweils mit `Involving: tcgoellnitz (User)`. Auch die Observations nennen
  den Namen. Zum Vergleich `t_own_test`, wo der `context` nur der Titel ist: „User has a technical
  background involving LLMs, MCP, ReAct …“ mit `Involving: user`. Ein Sprecher-Label in den Turns
  ist damit nicht nötig.
- **Step 6: bestanden.** `reject` meldete `rejected claude-chat:2a21…5269: removed from team`, rc 0.
  Beide Zweig-IDs von A lieferten danach in `t_team_test` 404 und in `t_own_test` 200. Der folgende
  Sync stellte `team` nichts zu (`conversations=0`, `total` 0); ein Recall in `t_team_test` fand 0
  Treffer, auch keine Observations. `--all` zeigte A als `rejected` und `1 open for team`. Nach
  erneutem `approve` und Sync (`team` mit `items=2`) waren beide Zweig-IDs wieder in `t_team_test`.
- **Step 7, Tor (c): bestanden.** `delete "$A" --yes` meldete `events_purged=3 branches=2`,
  `own: deleted`, `team: deleted`, rc 0. Beide Zweig-IDs von A lieferten danach in beiden Banken
  404. `--all` listete nur noch B. Der erneute Import meldete `imported events=0`, der Sync stellte
  nichts zu, `t_team_test` blieb bei `total` 0 mit 0 Recall-Treffern, und die Tabelle `approvals`
  war leer.
- **Zusatz:** `spine approvals --sink team` auf einer V2-Kopie der ganzen SSOT (15138 Events) listet
  736 offene Chats in 0,10 s.

- [ ] **Step 9: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md docs/superpowers/plans/2026-11-11-v2-t-team-hindsight.md
git commit -m "docs(spec): Tore von T gegen echte Daten nachgewiesen"
```
