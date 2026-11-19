# Übersicht und Lauf-Panel nachvollziehbar – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Jede Zahl auf der Übersicht und im Lauf-Panel sagt, was sie zählt, und alles Zurückgehaltene, Gescheiterte oder Offene sagt, warum – mit einem Wort je Bedeutung, auf Deutsch und Englisch.

**Architektur:** Erst liefert der Kern die fehlenden Daten: `SyncSummary.n_waiting` je Vorbedingung, einen Zähler `[i/n]` über die Chats, die das Zusammenfassen wirklich sendet, und die Codes seiner Texte im Laufprotokoll (`details["messages"]`, JSON in `runs.details`). Dann liest `spine_app/queries/overview.py` diese Daten in `RunInfo`/`SinkRunInfo`. Danach zeigen die Vorlagen sie mit den neuen Texten: zuerst die Karte „Letzter Lauf“, dann Kacheln, Quellen und Ziele, dann das Lauf-Panel und den Hilfetext. Zum Schluss kommen die englische Darstellung und `docs/app.md`.

**Tech Stack:** Python 3.12, Flask + Jinja (server-gerendert, `<details>` statt JS), TOML-Kataloge `spine_app/i18n/{de,en}.toml`, pytest.

**Spec:** [`docs/superpowers/reviews/2026-11-19-uebersicht-nachvollziehbar.md`](../reviews/2026-11-19-uebersicht-nachvollziehbar.md) (freigegeben; §1–§5, §6 ist nicht Teil davon). Die genauen Texte stammen aus dem Inventar [`2026-11-19-uebersicht-inventar.md`](../reviews/2026-11-19-uebersicht-inventar.md); wo Spec und Inventar sich unterscheiden, gilt die Spec. Spec und Plan werden zusammen gelesen.

## Global Constraints

- Arbeitsort: Worktree `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/open-features-questions-29a709`, Zweig `claude/v2-overview-clarity`. Geprüft wird dort, nie im Haupt-Checkout. Kein Push.
- Volle Suite: `uv run --extra app --with pytest pytest -q`. Ohne `--with pytest` werden die App-Tests still übersprungen. Gezielt: `uv run --extra app --with pytest pytest -q tests/<datei>.py::<test>`.
- **Wörter (Spec §1):** „zusammengefasst“ (nie „angereichert“), „noch nicht zusammengefasst“, „zurückgehalten“ + Grund (nie „wartet/warten“), „Freigabe offen“ (das einzige „offen“), „nicht zusammengefasst (Fehler)“ und „nicht übertragen (Fehler)“. Englisch folgt derselben Logik: „summarized“, „not summarized yet“, „held back“, „approval open“, „not summarized (error)“, „not sent (error)“.
- **Kataloge:** Jede Task, die Texte ändert, ändert `de.toml` **und** `en.toml` mit genau denselben Schlüsseln. Die Texte stehen unten im Abschnitt „Texte“. `tests/test_app_i18n.py` prüft gleiche Schlüssel, gleiche Platzhalter und dass jeder Schlüssel wörtlich in `t("…")` oder `text_key("…")` vorkommt. Schlüssel, die erst zur Laufzeit gewählt werden (Befehl, Grund, Zustand), stehen deshalb in einer Tabelle mit `text_key`. Ein Schlüssel, der nicht mehr gebraucht wird, verlässt beide Kataloge.
- **Codierte Meldungen:** Ein neuer Code bekommt seinen englischen Text in `spine/messages.py` `CODES` und `core.<code>` in beiden Katalogen. Gedruckt wird er über `say`, mit einem End-to-End-Test unter `SPINE_MESSAGES=json`.
- **SSOT-Schema unangetastet:** keine neuen Tabellen oder Spalten. Neu im JSON von `runs.details` sind nur `sinks[<name>].n_waiting` (über `asdict`) und `messages` auf oberster Ebene.
- **Pre-v1:** keine Kompatibilitäts-Shims, keine Migrationshinweise. Ältere Laufeinträge zeigen ohne Fehler, was sie haben: ohne `n_waiting` „{n} Chats zurückgehalten“ ohne Grund, ohne `messages` die Texte, wie sie gespeichert sind.
- **Was die App aus der CLI-Ausgabe liest** (`spine_app/actions.next_progress`): die Abschnittszeilen `--- <abschnitt> ---` und die Zählerzeilen `[i/n] <document_id> -> …`, dazu die Zeilen `spine-message: {…}` (`parse_line`). Ihre Form bleibt Byte für Byte gleich. Nur bei `--- enrich ---` ändert sich die Bedeutung von `i/n` (Task 2). Die Zeilen `new_events=…`, `total=…`, `FAILED`, `WARNING:` und `TOTAL` bleiben unverändert.
- **Server-gerendert:** Listen von Gründen und Warnungen stehen aufklappbar in `<details class="reasons">`, nie nur in einem `title`. Ein `title` gibt es nur zusätzlich: der Rückgabewert am Zustand und der Grund am gesperrten Knopf (beides verlangt die Spec so).
- **Einstellbares in der Konfiguration:** Die Zahl „Chats je Aktualisierung“ kommt aus `[app] enrich_batch` (`read_app_settings`) bzw. aus dem `--limit` des Schritts, nie aus einer Konstante.
- Subagenten: Modell opus; nach jeder Task prüft ein Prüfer (opus) den Diff, bevor die nächste beginnt.
- Commit-Texte enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Ein älterer Laufeintrag** ohne `n_waiting` und ohne `messages`, oder ein von Hand kaputt gemachter (`"messages": {"x": 5}`, `"n_waiting": "2"`). Die Übersicht zeigt „{n} Chats zurückgehalten“ ohne Grund und die Texte, wie sie gespeichert sind. Kein 500, kein `db_error`. Test in Task 4: `test_an_older_run_holds_back_without_a_reason`.
2. **Ein Chat, der für zwei Gründe zurückgehalten wird**, und ein Grund, den die App nicht kennt (ein neuerer Kern). Der Chat zählt in beiden Teilen der Zeile. Der unbekannte Grund erscheint als „{n} Chat(s) zurückgehalten“ ohne Grund, nie als roher Name. Test in Task 5: `test_a_chat_held_for_two_reasons_counts_in_both`.
3. **Zusammenfassen mit `--limit` größer als die Zahl der veralteten Chats, ohne `--limit`, oder wenn alle Chats aktuell sind.** `n` im Zähler ist immer die Zahl der Chats, die dieser Lauf sendet. Sind alle aktuell, gibt es keine Zählerzeile. Der Balken wird also voll. Test in Task 2: `test_the_counter_runs_over_the_chats_this_run_sends`.
4. **Ein Grund mit HTML darin und ein gescheiterter Chat, der nicht mehr in der SSOT ist** (gelöscht, oder eine fremde Kennung). Der Grund wird escaped gezeigt, der Chat mit seiner Kennung statt eines Titels. Test in Task 5: `test_failure_reasons_are_escaped_and_name_an_unknown_chat_by_its_id`.
5. **rc ≠ 0 aus verschiedenen Ursachen:** nur Warnungen, ein gescheiterter Chat, ein Absturz (rc 1 mit `error`), oder rc 2 ohne jedes Indiz (ein `check`). Das Zustandswort ist „fertig, mit Warnungen“ bzw. „fertig, mit Fehlern“, auf der Übersicht und im Panel dasselbe. „rc“ steht nur im `title`. Tests in Task 4 (`test_run_outcome`) und Task 7 (`test_the_panel_names_the_state_as_the_overview_does`).

Nach dem Lesen des Codes festgelegt:
- **Die Codes gehen heute beim Speichern verloren.** `RunLog.finish` speichert `json.dumps(details)`, und ein `CodedText` wird dabei ein bloßer String. Die Gründe stehen also im Protokoll, ihre Codes aber nicht. Darum schreibt `_run_recorded` zusätzlich `details["messages"]`: Text → Liste von `{"code", "params"}`. Die App gibt jedem gespeicherten Text damit seine Codes zurück (Task 3).
- **„Codieren, wo noch englischer Freitext“** gilt hier für die Texte, die Spine selbst an fester Stelle schreibt und die die Übersicht neu zeigt: die Warnung über veraltete Bereichsfilter (`areas.sink.stale_tags`) und die Gründe gescheiterter Übertragungen, die ihren Code aus der Kette der Exception behalten. Gründe von außen (HTTP-Fehler, Antworten des Sprachmodells) bleiben englisch und stehen so in der Liste.
- **„Ein Chat, auf den beides zutrifft, zählt in beiden Zeilen“:** Nach der heutigen Verdrahtung kann das nicht vorkommen. `HomeWikiCurrent` ist immer eine *delivery*-Vorbedingung, und `Gate.verdict` hält vor ihr an, solange die Zusammenfassung fehlt. `n_waiting` zählt genau, was der Gate meldet. Die Vorlage kann trotzdem beide Gründe zeigen (Review Focus 2).
- Die Warnung „… conversation(s) wait for …“ im Terminal bleibt, wie sie ist: nur wenn das Ziel nichts übertragen hat. Die App liest sie nicht mehr; sie liest `n_waiting`.
- Im Panel kommt „bis zu {batch} weitere“ aus dem `--limit` des Schritts, also aus der Zahl dieses Klicks. Das spart einen Lesezugriff auf die spine.toml bei jedem Abruf. Die Übersicht liest `enrich_batch` aus den Einstellungen.

---

## Dateistruktur

| Datei | Aufgabe |
|---|---|
| `spine/sink/runner.py` | `SyncSummary.n_waiting`, `Gate.waiting_counts`; Gründe gescheiterter Chats behalten ihren Code |
| `spine/enrich/runner.py` | Zähler `[i/n]` über die gesendeten Chats; kein Fortschritt mehr für „skipped“ |
| `spine/messages.py` | Code `areas.sink.stale_tags`; `record_messages`, `recorded_text` |
| `spine/enrich/areas.py` | `stale_tags_warning` gibt einen codierten Text |
| `spine/cli.py` | `_run_recorded` speichert `messages`; die Stale-Warnung über `say`; Kommentar zu `_enrich_progress` |
| `spine_app/web/language.py` | `_PLACE` kennt den Befehl als Ort (`run: `, …) |
| `spine_app/queries/overview.py` | `Failure`, `run_outcome`, `chat_titles`; neue Felder in `RunInfo`, `SinkRunInfo`, `SinkInfo`, `Overview` |
| `spine_app/web/overview.py` | `COMMAND_LABELS`, `batch`, Grund für den gesperrten Knopf, Titel des Auftrags |
| `spine_app/actions.py` | `Progress.batch`, `Progress.failures` |
| `spine_app/web/run_panel.py` | `job_outcome`, `COUNT_KEYS`, Titel der gescheiterten Chats |
| `spine_app/web/templates/overview.html`, `_run.html`, `_sink_chips.html`, `base.html` | Darstellung |
| `spine_app/i18n/de.toml`, `en.toml` | Texte |
| `docs/app.md` | Abschnitte „The overview“ und „Update now“ |

---

## Texte

Diese Tabelle gilt für alle Tasks. „1/n“ heißt Plural-Tabelle `one`/`other`. Die Tasks nennen nur die Schlüssel.

**Zustand** (gemeinsam für Übersicht und Panel; Task 5, `rc_title` in Task 7)

| Schlüssel | DE | EN |
|---|---|---|
| `run.state.running` | läuft | running |
| `run.state.cancelled` | abgebrochen | cancelled |
| `run.state.unfinished` | nicht beendet (läuft im Terminal oder wurde abgebrochen) | not finished (running in a terminal, or cancelled) |
| `run.state.ok` | fertig, ohne Fehler | finished, no errors |
| `run.state.warnings` | fertig, mit Warnungen | finished, with warnings |
| `run.state.errors` | fertig, mit Fehlern | finished, with errors |
| `run.state.rc_title` | Rückgabewert {rc} | Return code {rc} |
| `run.started` | gestartet {time} | started {time} |

Entfernt: `overview.state.*` (Task 5), `run.state.failed`, `run.state.done` (Task 7).

**Karte „Letzter Lauf“** (Task 5)

| Schlüssel | DE | EN |
|---|---|---|
| `overview.commands.run` | Aktualisierung | Update |
| `overview.commands.ingest` | Quellen eingelesen | Sources read in |
| `overview.commands.sync` | Übertragen | Sending |
| `overview.commands.enrich` | Zusammenfassen | Summarizing |
| `overview.commands.delete` | Löschen | Deleting |
| `overview.commands.wiki` | Wiki-Änderung | Wiki change |
| `overview.commands.approve` | Freigabe | Approval |
| `overview.commands.reject` | Ablehnung | Rejection |
| `overview.commands.import` | Import | Import |
| `overview.commands.restore` | Wiederherstellen | Restore |
| `overview.duration_s` | Dauer {n} s | took {n} s |
| `overview.duration_min` | Dauer {n} min | took {n} min |
| `overview.error` | Abgebrochen mit Fehler: {error} | Stopped with an error: {error} |
| `overview.enriched` 1/n | {count} Chat zusammengefasst / {count} Chats zusammengefasst | {count} chat summarized / {count} chats summarized |
| `overview.left` | {count} noch nicht zusammengefasst, die nächsten {batch} beim nächsten Klick | {count} not summarized yet, the next {batch} with the next click |
| `overview.left_rest` | {count} noch nicht zusammengefasst, beim nächsten Klick | {count} not summarized yet, with the next click |
| `overview.left_plain` | {count} noch nicht zusammengefasst | {count} not summarized yet |
| `run.enrich_failed` 1/n | {count} Chat nicht zusammengefasst (Fehler) / {count} Chats nicht zusammengefasst (Fehler) | {count} chat not summarized (error) / {count} chats not summarized (error) |
| `overview.reasons` | Gründe | Reasons |
| `overview.no_run` | Noch kein Lauf – „Jetzt aktualisieren“ startet den ersten. | No run yet – “Update now” starts the first. |
| `overview.sink.home` | Home-Wiki {name} | Home wiki {name} |
| `overview.sink.named` | {name} ({provider}) | {name} ({provider}) |
| `overview.sink.delivered` 1/n | {count} Chat übertragen / {count} Chats übertragen | {count} chat sent / {count} chats sent |
| `overview.sink.held_enrichment` 1/n | {count} Chat zurückgehalten, noch ohne Zusammenfassung / {count} Chats zurückgehalten, noch ohne Zusammenfassung | {count} chat held back, no summary yet / {count} chats held back, no summary yet |
| `overview.sink.held_home` 1/n | {count} Chat zurückgehalten, noch nicht im Home-Wiki / {count} Chats zurückgehalten, noch nicht im Home-Wiki | {count} chat held back, not in the home wiki yet / {count} chats held back, not in the home wiki yet |
| `overview.sink.held` 1/n | {count} Chat zurückgehalten / {count} Chats zurückgehalten | {count} chat held back / {count} chats held back |
| `overview.sink.unapproved` 1/n | {count} Chat nicht übertragen, Freigabe offen / {count} Chats nicht übertragen, Freigabe offen | {count} chat not sent, approval open / {count} chats not sent, approval open |
| `overview.sink.failed` 1/n | {count} Chat nicht übertragen (Fehler) / {count} Chats nicht übertragen (Fehler) | {count} chat not sent (error) / {count} chats not sent (error) |
| `overview.sink.error` | nicht übertragen (Fehler): {error} | not sent (error): {error} |
| `overview.sink.finish_error` | Abschluss gescheitert: {error} | finishing failed: {error} |
| `overview.sink.publish_failed` | Veröffentlichen gescheitert: {error}. Der nächste Lauf versucht es erneut. | Publishing failed: {error}. The next run tries again. |
| `overview.sink.pushed` | im Zweig {branch} veröffentlicht | published to the branch {branch} |
| `overview.sink.pull_request` | als {pr} veröffentlicht | published as a {pr} |
| `overview.sink.pages_failed` 1/n | {count} Themenseite nicht aktualisiert (Fehler) / {count} Themenseiten nicht aktualisiert (Fehler) | {count} topic page not updated (error) / {count} topic pages not updated (error) |
| `overview.sink.nothing_new` | nichts zu übertragen | nothing to send |

Unverändert: `overview.warnings` 1/n, `overview.sink.protected`. Entfernt: `overview.sink.waiting`.

**Kacheln, Hinweise, Quellen, Ziele, Knopf** (Task 6)

| Schlüssel | DE | EN |
|---|---|---|
| `overview.chats` | Chats in der Datenbank | Chats in the database |
| `overview.this_week` | {n} davon mit neuen Nachrichten in den letzten 7 Tagen | {n} of them with new messages in the last 7 days |
| `overview.approvals_open` 1/n (ersetzt `overview.awaiting_approval`) | {count} Freigabe offen / {count} Freigaben offen | {count} approval open / {count} approvals open |
| `base.nav.approvals_open` 1/n | {count} Freigabe offen / {count} Freigaben offen | {count} approval open / {count} approvals open |
| `overview.topics` | Themenseiten im Wiki „{name}“ | Topic pages in the wiki “{name}” |
| `overview.topics_plain` | Themenseiten | Topic pages |
| `overview.topics_no_wiki` | kein Wiki pflegt Themenseiten | no wiki maintains topic pages |
| `overview.topics_no_pages` | noch keine Themenseite angelegt | no topic page made yet |
| `overview.home_none` (ersetzt `overview.home_missing`) | Es ist kein Home-Wiki eingetragen. Solange halten andere Wikis und Ziele, die Zusammenfassungen brauchen, ihre Chats zurück. Die App legt es beim Start an; scheitert das, steht der Grund in logs/app.log. | There is no home wiki yet. Until there is, other wikis and the sinks that need summaries hold their chats back. The app sets it up when it starts; if that fails, logs/app.log says why. |
| `overview.home_no_copy` | Das Home-Wiki „{name}“ hat keine Arbeitskopie. Solange halten andere Wikis und Ziele, die Zusammenfassungen brauchen, ihre Chats zurück. Die App legt es beim Start an; scheitert das, steht der Grund in logs/app.log. | Home wiki “{name}” has no working copy. Until it has, other wikis and the sinks that need summaries hold their chats back. The app sets it up when it starts; if that fails, logs/app.log says why. |
| `overview.update_locked.running` | Gesperrt, solange ein Lauf läuft | Locked while a run is going on |
| `overview.update_locked.config` | Gesperrt, bis [app] repariert ist | Locked until [app] is fixed |
| `chips.home` | Home-Wiki | Home wiki |
| `chips.direct` | veröffentlicht direkt in {branch} | publishes directly to {branch} |
| `chips.pull_request` | veröffentlicht per {pr} | publishes as a {pr} |
| `chips.summaries` | erhält Zusammenfassungen | gets summaries |
| `chips.whole_chats` | erhält ganze Chats | gets whole chats |
| `chips.manual_open` 1/n | nur freigegebene · {count} Freigabe offen / nur freigegebene · {count} Freigaben offen | approved only · {count} approval open / approved only · {count} approvals open |
| `chips.with_author` | nennt den Autor | names the author |
| `forms.source.missing` | Datei oder Ordner fehlt – wird nicht eingelesen | file or folder missing – not read in |

`forms.with_author` bleibt als Beschriftung des Formulars.

**Lauf-Panel** (Task 7)

| Schlüssel | DE | EN |
|---|---|---|
| `run.progress` 1/n (`count` = total) | {enriched} von {count} Chat zusammengefasst, der eine neue Zusammenfassung brauchte / {enriched} von {count} Chats zusammengefasst, die eine neue Zusammenfassung brauchten | {enriched} of {count} chat summarized that needed a new summary / {enriched} of {count} chats summarized that needed a new summary |
| `run.left` 1/n | {count} Chat ist noch nicht zusammengefasst. Der nächste Klick fasst bis zu {batch} weitere zusammen; bis dahin halten Ziele, die Zusammenfassungen brauchen, ihn zurück. / {count} Chats sind noch nicht zusammengefasst. Der nächste Klick fasst bis zu {batch} weitere zusammen; bis dahin halten Ziele, die Zusammenfassungen brauchen, sie zurück. | {count} chat is not summarized yet. The next click summarizes up to {batch} more; until then, sinks that need summaries hold it back. / {count} chats are not summarized yet. The next click summarizes up to {batch} more; until then, sinks that need summaries hold them back. |
| `run.count_chats` | {done} von {total} Chats | {done} of {total} chats |
| `run.count_files` | {done} von {total} Dateien | {done} of {total} files |
| `run.sections.enrich` | Chats zusammenfassen | Summarizing chats |
| `run.sections.sync` | An die Ziele übertragen | Sending to the sinks |

Entfernt: `run.progress_failed` (das Panel nutzt `run.enrich_failed`). `run.count` bleibt für unbekannte Abschnitte.

**Hilfetext** (Task 8)

| Schlüssel | DE | EN |
|---|---|---|
| `overview.help.title` | Was heißt das? | What does this mean? |
| `overview.help.click` | Ein Klick auf „Jetzt aktualisieren“ liest die Quellen ein, fasst bis zu {batch} Chats zusammen, die noch nicht zusammengefasst sind, und überträgt die Chats an die Ziele. | A click on “Update now” reads the sources in, summarizes up to {batch} chats that are not summarized yet, and sends the chats to the sinks. |
| `overview.help.click_plain` | Ein Klick auf „Jetzt aktualisieren“ liest die Quellen ein, fasst so viele Chats zusammen, wie „Chats je Aktualisierung“ angibt, und überträgt die Chats an die Ziele. | A click on “Update now” reads the sources in, summarizes as many chats as “Chats per update” says, and sends the chats to the sinks. |
| `overview.help.left` | „Noch nicht zusammengefasst“ heißt: Der Chat hat noch keine Zusammenfassung, oder seine Zusammenfassung ist veraltet, weil der Chat seitdem gewachsen ist oder Spine Zusammenfassungen inzwischen anders schreibt. Ziele, die ihn schon haben, haben ihn dann in der alten Fassung, bis er neu zusammengefasst ist. | “Not summarized yet” means: the chat has no summary yet, or its summary is out of date because the chat has grown since or Spine now writes summaries differently. Sinks that have it already keep the old version until it is summarized anew. |
| `overview.help.held` | „Zurückgehalten“ heißt: Ein Ziel gibt einen Chat noch nicht heraus, weil ihm etwas fehlt – seine Zusammenfassung oder seine Datei im Home-Wiki. Das ist kein Fehler: Sobald es da ist, überträgt der nächste Lauf den Chat. | “Held back” means: a sink does not take a chat yet because something is missing – its summary, or its file in the home wiki. That is no error: once it is there, the next run sends the chat. |

**Kern** (Task 3)

| Schlüssel | DE | EN |
|---|---|---|
| `core.areas.sink.stale_tags` | Der Bereichsfilter des Ziels „{name}“ nennt Bereiche, die in keiner Liste stehen: {areas} | The area filter of the sink “{name}” names areas that are in no list: {areas} |

---

### Task 1: Zurückgehaltene Chats je Vorbedingung (`n_waiting`)

**Files:**
- Modify: `spine/sink/runner.py` (`SyncSummary`, `Gate`, `SinkRunner.sync`)
- Test: `tests/test_sink_runner.py`, `tests/test_cli.py`

**Interfaces:**
- Produces:
  - `SyncSummary.n_waiting: dict[str, int] = field(default_factory=dict)`. Jede Vorbedingung des Gates (zuerst `preconditions`, dann `delivery_preconditions`; ein doppelter Name einmal, an seiner ersten Stelle) mit der Zahl der zurückgehaltenen Chats, die auf sie warten, **auch 0**. Ein Chat, der auf zwei wartet, zählt bei beiden. `{}` für einen Gate ohne Vorbedingungen. Wird bei jedem `sync()` gesetzt, unabhängig von `warnings`.
  - `Gate.waiting_counts(self, waiting: Counter[str]) -> dict[str, int]`
  - Im Laufprotokoll: `details["sinks"][<name>]["n_waiting"]` (über `asdict`, ohne Änderung in `cli.py`).

- [ ] **Step 1: Write the failing tests** (Helfer `_Gate`, `_runner`, `_two_docs`, `put_enrichment` gibt es schon)

```python
def test_n_waiting_counts_each_precondition_also_when_chats_went_out(tmp_path, close_after):
    # s:med enriched and in the home wiki -> sent; s:gar not enriched -> held for its enrichment
    home = _Gate({"s:med"}, "home wiki")
    s = _runner(db, log, FakeSink(), close_after, enriched=True,
                delivery_preconditions=[home]).sync()
    assert s.n_items > 0 and s.n_deferred == 1
    assert s.n_waiting == {"enrichment": 1, "home wiki": 0}
    assert s.warnings == []                      # the terminal warning is unchanged

def test_n_waiting_counts_a_chat_for_every_precondition_it_waits_for(tmp_path, close_after):
    s = SinkRunner(log, close_after(CursorStore(db)), FakeSink(), provider="other",
                   gate=Gate(log, preconditions=[_Gate(name="a"), _Gate(name="b")])).sync()
    assert s.n_deferred == 2 and s.n_waiting == {"a": 2, "b": 2}

def test_n_waiting_is_empty_for_a_gate_without_preconditions(tmp_path, close_after):
    assert _runner(db, log, FakeSink(), close_after).sync().n_waiting == {}
```

In `tests/test_cli.py::test_cli_sync_records_failed_documents_and_warnings` kommt für das gefilterte Ziel `med` dazu: `assert counts["n_waiting"] == {"enrichment": 1}`.

- [ ] **Step 2: Run them, expect FAIL** (`AttributeError: … 'n_waiting'`)

Run: `uv run --extra app --with pytest pytest -q tests/test_sink_runner.py -k n_waiting tests/test_cli.py::test_cli_sync_records_failed_documents_and_warnings`

- [ ] **Step 3: Implement.** Das Feld kommt in `SyncSummary`, `Gate.waiting_counts(waiting)` daneben. In `sync()` steht nach `_run_finish` `summary.n_waiting = self.gate.waiting_counts(waiting)`. Die Docstrings von `SyncSummary` und `sync` sagen, dass die App `n_waiting` liest und die `warnings` nur dem Terminal gelten.

- [ ] **Step 4: Run them, expect PASS.** Danach `tests/test_sink_runner.py tests/test_cli.py tests/test_cli_wiki.py tests/test_sink_wiki_home.py` vollständig grün.

- [ ] **Step 5: Commit**

```bash
git add spine/sink/runner.py tests/test_sink_runner.py tests/test_cli.py
git commit -m "feat(sink): record the held-back chats per precondition (n_waiting)"
```

---

### Task 2: Der Zähler beim Zusammenfassen läuft über die gesendeten Chats

**Files:**
- Modify: `spine/enrich/runner.py` (`EnrichRunner.run`, Kommentar zu `ProgressFn`), `spine/cli.py` (Kommentar in `_enrich_progress`)
- Test: `tests/test_enrich_runner.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Produces: `ProgressFn` bekommt nur noch die Zustände `"enriched"` und `"failed"`. Ein aktueller Chat meldet keinen Fortschritt mehr. `index` läuft von 1 bis `total`, und `total` ist die Zahl der Chats, die dieser Lauf an das Sprachmodell sendet: `min(limit, veraltete)`, ohne `limit` alle veralteten. `EnrichSummary` behält Felder und Bedeutung (`n_total` = Kandidaten). Die Zeile `[i/n] <id> -> enriched …` bzw. `-> FAILED: …` behält ihre Form; die App liest sie (`actions._COUNTER_LINE`).

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("limit, sent", [(None, 2), (1, 1), (5, 2)])
def test_the_counter_runs_over_the_chats_this_run_sends(tmp_path, close_after, limit, sent):
    # three candidates: one current (enriched before), two stale
    summary, client, progress = _run(log, store, [VALID] * 2, limit=limit)
    assert [call[:2] for call in progress] == [(i, sent) for i in range(1, sent + 1)]
    assert len(client.calls) == sent and summary.n_left == 2 - sent

def test_no_counter_when_every_chat_is_current(tmp_path, close_after):
    # after one full run
    summary, client, progress = _run(log, store, [], limit=1)
    assert progress == [] and client.calls == [] and summary.n_skipped == summary.n_total
```

Die bestehenden Erwartungen an `_statuses(progress)` werden umgestellt, ohne `"skipped"` und mit `n` = gesendete Chats. Beispiel aus `test_limit_takes_the_newest_stale_chats_and_counts_the_rest`: `[(1, 1, lora, "enriched")]`, dann `[(1, 1, base, "failed")]`, dann `[(1, 1, base, "enriched")]`. Ebenso in `test_skip_leaves_chats_out_of_the_candidates` und den übrigen Tests der Datei mit `"skipped"`. In `tests/test_cli_enrich.py::test_run_limit_enriches_at_most_n_and_records_the_rest` kommt dazu: Die Zählerzeilen der Ausgabe (`re.match(r"\[(\d+)/(\d+)\] ", line)`) haben alle `n == <limit>`, und das letzte `i == n`.

- [ ] **Step 2: Run them, expect FAIL** (der Zähler zählt noch alle Kandidaten)

Run: `uv run --extra app --with pytest pytest -q tests/test_enrich_runner.py tests/test_cli_enrich.py`

- [ ] **Step 3: Implement.** `run(now)` geht in zwei Durchgängen vor. Der erste teilt die Kandidaten in aktuell (`n_skipped`) und veraltet. Er rechnet mit `content_fingerprint(self.log.event_ids_for_document(d))` und `is_current`; `force` macht alle veraltet. Dann gilt `to_send = stale[:limit]` und `n_left = len(stale) - len(to_send)`. Der zweite Durchgang liest für jeden Chat in `to_send` die Events, rechnet den Fingerabdruck daraus neu (gespeichert wird, was gesendet wurde) und meldet `(i, len(to_send), …)`. Die Reihenfolge bleibt: neueste zuerst.

- [ ] **Step 4: Run them, expect PASS.** Danach auch `tests/test_app_actions.py -k progress`: Das Format der Zählerzeile ist unverändert, also bleibt der Test grün.

- [ ] **Step 5: Commit**

```bash
git add spine/enrich/runner.py spine/cli.py tests/test_enrich_runner.py tests/test_cli_enrich.py
git commit -m "feat(enrich): count progress over the chats this run sends"
```

---

### Task 3: Gründe und Warnungen behalten ihre Codes im Laufprotokoll

**Files:**
- Modify: `spine/messages.py` (`CODES`, zwei Funktionen), `spine/enrich/areas.py` (`stale_tags_warning`), `spine/sink/runner.py` (`_deliver`), `spine/cli.py` (`_run_recorded`, die `WARNING`-Zeile in `_sync_one`), `spine_app/web/language.py` (`_PLACE`), `spine_app/i18n/{de,en}.toml` (`[core.areas.sink] stale_tags`)
- Test: `tests/test_messages.py`, `tests/test_enrich_areas.py`, `tests/test_sink_runner.py`, `tests/test_cli.py`, `tests/test_app_i18n.py`

**Interfaces:**
- Produces:
  - `CODES["areas.sink.stale_tags"] = "sink {name!r}: tags filter names area(s) in no area list: {areas}"`. Der englische Text bleibt Zeichen für Zeichen der von heute.
  - `stale_tags_warning(name: str, stale: Sequence[str]) -> str` gibt `coded_text(Message("areas.sink.stale_tags", {"name": name, "areas": ", ".join(stale)}))` zurück.
  - `record_messages(details: dict) -> dict`: eine flache Kopie von `details`, in der `"messages"` dazukommt: `{<text>: [{"code": str, "params": {str: str}}, …]}` für jeden `CodedText` mit Meldungen, der irgendwo in den Werten steht (in dicts, lists und tuples, beliebig tief). Ohne solchen Text fehlt der Schlüssel.
  - `recorded_text(text: str, records: object) -> str`: `CodedText(text, messages)`, wenn `records` ein dict ist und für `text` eine Liste gültiger `{"code": str, "params": dict[str, str]}` hat; sonst `text` selbst. Wirft nie.
  - `SinkRunner._deliver` speichert `coded(str(exc), exc)` als Grund.
  - `_run_recorded` schreibt `record_messages(args._run_details)` statt `args._run_details`.
  - `_PLACE` erkennt zusätzlich `(?:run|ingest|enrich|import|sync): ` als Ort.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_messages.py
def test_record_messages_maps_each_coded_text_to_its_messages():
    w = coded_text(Message("areas.sink.stale_tags", {"name": "x", "areas": "a"}))
    r = CodedText("cut", (Message("enrich.answer_cut", {"limit": ""}),))
    out = record_messages({"warnings": [w], "enrich": {"failed": [("d", r)]}, "error": "plain"})
    assert out["messages"] == {
        str(w): [{"code": "areas.sink.stale_tags", "params": {"name": "x", "areas": "a"}}],
        "cut": [{"code": "enrich.answer_cut", "params": {"limit": ""}}]}
    assert "messages" not in record_messages({"error": "plain"})

@pytest.mark.parametrize("records", [None, [], {"t": 5}, {"t": [{"code": 1}]},
                                     {"t": [{"code": "x", "params": {"a": 1}}]}])
def test_recorded_text_gives_up_quietly(records):
    assert messages_of(recorded_text("t", records)) == ()

def test_recorded_text_gives_the_text_its_messages_back():   # w, out as above; via json
    assert messages_of(recorded_text(str(w), json.loads(json.dumps(out["messages"])))) == (w.messages[0],)

# tests/test_enrich_areas.py
def test_stale_tags_warning_is_coded_and_reads_as_before():
    w = stale_tags_warning("x", ["a", "b"])
    assert w == "sink 'x': tags filter names area(s) in no area list: a, b"
    assert messages_of(w)[0].code == "areas.sink.stale_tags"

# tests/test_sink_runner.py
def test_a_failed_chat_keeps_the_code_of_its_reason(tmp_path, close_after):
    # FakeSink whose upsert raises CodedError("chat_file.missing")
    assert messages_of(s.failed[0][1])[0].code == "chat_file.missing"

# tests/test_cli.py
def test_run_record_keeps_the_codes_of_its_texts(tmp_path, monkeypatch, capsys):
    # the setup of test_sync_warns_on_a_stale_tag_and_still_runs, with SPINE_MESSAGES=json
    details = runs(db)[0].details
    warning = details["warnings"][0]
    assert details["messages"][warning] == [{"code": "areas.sink.stale_tags",
                                             "params": {"name": "<sink>", "areas": "<area>"}}]
    assert '"code":"areas.sink.stale_tags"' in capsys.readouterr().out   # say: its JSON line

# tests/test_app_i18n.py
def test_core_text_takes_off_the_command_before_a_message(app):
    m = Message("areas.sink.no_copy", {"name": "home"})
    with in_request(app, lang="de"):
        assert core_text(coded("run: " + m.text, m)) == t("core.areas.sink.no_copy", name="home")
```

- [ ] **Step 2: Run them, expect FAIL** (Namen fehlen, Code fehlt)

Run: `uv run --extra app --with pytest pytest -q tests/test_messages.py tests/test_enrich_areas.py tests/test_sink_runner.py tests/test_cli.py tests/test_app_i18n.py`

- [ ] **Step 3: Implement.** Die Funktionen kommen nach `coded`/`say` in `spine/messages.py`; dazu der Code mit Kommentar (wo er entsteht, was `name` und `areas` sind). `_sync_one` druckt die Stale-Warnung mit `say(coded(f"  WARNING: {warning}", warning))`. In `language.py` bekommt `_PLACE` die Alternative für den Befehl. Der Kommentar dort sagt, dass die Karte „Letzter Lauf“ den Befehl selbst nennt. `core.areas.sink.stale_tags` kommt nach DE/EN (siehe „Texte“).

- [ ] **Step 4: Run them, expect PASS.** Danach volle Suite: Die bestehenden Tests, die `details` vergleichen (`assert r.details == {…}`), nehmen `messages` dazu, wenn der Lauf einen codierten Text hatte.

- [ ] **Step 5: Commit**

```bash
git add spine/messages.py spine/enrich/areas.py spine/sink/runner.py spine/cli.py \
        spine_app/web/language.py spine_app/i18n tests
git commit -m "feat(runlog): keep the codes of a run's reasons and warnings"
```

---

### Task 4: Die Übersicht liest Gründe, Zustand, Dauer und Namen

**Files:**
- Modify: `spine_app/queries/overview.py`
- Test: `tests/test_app_overview.py`

**Interfaces:**
- Consumes: `n_waiting` (Task 1), `details["messages"]` und `recorded_text` (Task 3).
- Produces (alle `@dataclass(frozen=True)`):
  - `Failure(title: str, reason: str)`: `title` ist der Titel des Chats (`document_overview`), sonst seine Kennung. `reason` ist `recorded_text(<grund>, details.get("messages"))`.
  - `run_outcome(rc: int | None, details: object) -> str` gibt `"ok" | "warnings" | "errors"` zurück. Bei rc 0 ist es `"ok"`. Sonst ist es `"errors"`, wenn `details` (ein dict) eines davon hat: `error`, `enrich.n_failed > 0`, `ingest.n_rejected > 0` oder `ingest.unarchived`, je Ziel `error`, `finish_error`, `n_failed > 0`, `finish.publish_error` oder `finish.pages_failed > 0` bzw. `finish.page_failures`, ein nicht leeres `failed` von `approve`/`reject`. Es ist `"warnings"`, wenn es nur `warnings` oder ein Ziel mit `stale_tags` gibt. Ohne jedes Indiz ist es `"errors"`.
  - `RunInfo`: `n_warnings` entfällt. Neu sind `warnings: tuple[str, ...] = ()` (mit `recorded_text`), `seconds: int | None = None` (`finished_at − started_at`, ganze Sekunden; `None` ohne Ende oder bei einer Zeit, die sich nicht lesen lässt), `enrich_failures: tuple[Failure, ...] = ()` (je Chat einmal, der letzte Grund) und `outcome: str = "ok"` (`run_outcome`). `state` gibt `"unfinished" | "ok" | "warnings" | "errors"` zurück.
  - `SinkRunInfo`: `waiting` heißt jetzt `held: int` (`n_deferred`). Neu sind `held_by: tuple[tuple[str, int], ...] = ()` (die Einträge von `n_waiting` mit Zahl > 0, in gespeicherter Reihenfolge; `()` ohne gültiges `n_waiting`), `unapproved: int = 0`, `failures: tuple[Failure, ...] = ()`, `finish_error: str | None = None` (getrennt von `error`, das nur noch den Aufbau meint), `provider: str | None = None` und `home: bool = False`. Die beiden letzten kommen vom Ziel dieses Namens in der spine.toml von jetzt, wie heute `forge`.
  - `SinkInfo.home: bool = False` (`provider == "wiki" and home`).
  - `Overview.topics_wiki: str | None = None` (der Name des Wikis, das Themenseiten pflegt). `Overview.home_name: str | None = None` ist der Name des Home-Wikis, wenn es eingetragen ist, aber keine Arbeitskopie hat; `home_missing` bleibt.
  - `chat_titles(config_path: Path, document_ids: Collection[str]) -> dict[str, str]`: liest nur, gibt `{}` bei abgelehnter Konfiguration, fehlender DB oder `DB_ERRORS`.

- [ ] **Step 1: Write the failing tests**

```python
def test_last_run_carries_enrich_and_sink_counts(tmp_path):        # updated
    assert run.sinks == (
        SinkRunInfo(name="own", delivered=4, held=2, unapproved=1, failed=1,
                    failures=(Failure("claude-code:x", "boom"),), error=None),
        SinkRunInfo(name="wiki", delivered=3, held=0, failed=0, error=None,
                    finish_error="cannot push"),
        SinkRunInfo(name="gone", delivered=0, held=0, failed=0, error="no bank"))

def test_a_sink_run_names_why_it_held_chats_back(tmp_path):
    # n_deferred 2, n_waiting {"enrichment": 2, "home wiki": 0}
    assert (sink.held, sink.held_by) == (2, (("enrichment", 2),))

def test_an_older_run_holds_back_without_a_reason(tmp_path):        # Review Focus 1
    # values without n_waiting; "messages": {"x": 5}; another sink with "n_waiting": "2"
    assert (sink.held, sink.held_by) == (2, ()) and run.warnings == ("x",)
    assert messages_of(run.warnings[0]) == () and ov.db_error is None

def test_failures_name_the_chat_by_its_title(tmp_path):
    # _ingested SSOT; enrich.failed and sinks.own.failed name its chat and "gone:1"
    assert run.enrich_failures == (Failure(<title of the chat>, "HTTP 500"), Failure("gone:1", "x"))

def test_recorded_codes_come_back_with_the_texts(tmp_path):
    assert messages_of(run.warnings[0])[0].code == "areas.sink.stale_tags"

@pytest.mark.parametrize("rc, details, outcome", [
    (0, {"warnings": ["w"]}, "ok"),
    (2, {"warnings": ["w"]}, "warnings"),
    (2, {"sinks": {"a": {"stale_tags": ["x"]}}}, "warnings"),
    (2, {"enrich": {"n_failed": 1}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"n_failed": 1}}}, "errors"),
    (2, {"sinks": {"a": {"finish": {"publish_error": "x"}}}}, "errors"),
    (2, {"ingest": {"n_rejected": 1}}, "errors"),
    (1, {"error": "Boom"}, "errors"),
    (2, {}, "errors"),
    (2, ["junk"], "errors"),
])
def test_run_outcome(rc, details, outcome):                          # Review Focus 5
    assert run_outcome(rc, details) == outcome

def test_a_finished_run_knows_its_duration(tmp_path):
    # 08:00:00 -> 08:01:00: 60; unfinished: None; finished_at "x": None

def test_sinks_know_the_home_wiki_and_their_provider(tmp_path):
    # spine.toml: wiki "home" (home = true), hindsight "bank"; run sinks home, bank, gone
    assert [s.home for s in ov.sinks] == [True, False]
    assert [(s.provider, s.home) for s in run.sinks] == [("wiki", True), ("hindsight", False),
                                                        (None, False)]

def test_topics_name_their_wiki(tmp_path):          # extends the topics tests
    assert (ov.topics, ov.topics_wiki) == (2, "team")

def test_home_missing_names_the_home_wiki_without_its_copy(tmp_path):   # extends the test
    assert (ov.home_missing, ov.home_name) == (True, "home")            # set, no copy
    assert (ov.home_missing, ov.home_name) == (True, None)              # none set

def test_chat_titles_reads_titles_and_gives_up_quietly(tmp_path):
    assert chat_titles(cfg, [doc, "gone:1"]) == {doc: <its title>}
    assert chat_titles(broken_cfg, [doc]) == {}
```

Die übrigen Tests der Datei, die `SinkRunInfo(…, waiting=…)` oder `n_warnings` nennen, werden auf die neuen Namen umgestellt.

- [ ] **Step 2: Run them, expect FAIL**

Run: `uv run --extra app --with pytest pytest -q tests/test_app_overview.py`

- [ ] **Step 3: Implement.** `read_overview` gibt `_last_run` die Ziele der Konfiguration (`cfg.sinks`) und die Titel (`{c.document_id: c.title for c in chats}`). `_sink_run_info` liest `n_waiting` nur, wenn es ein dict von str auf int ist (kein bool). `delivered` rechnet wie heute. Der Docstring von `SinkRunInfo` sagt, dass die nicht freigegebenen Chats des Laufs jetzt gezeigt werden; der Satz „not shown (plan R2)“ fällt weg.

- [ ] **Step 4: Übergang in `overview.html`, damit die Suite grün bleibt.** Die Vorlage zeigt bis Task 5 dasselbe wie heute. `sink.waiting` wird `sink.held`, `run.n_warnings` wird `run.warnings|length`, die Fehlerzeile zeigt `sink.error or sink.finish_error`, und im dict `states` stehen `"warnings"` und `"errors"` auf `t("overview.state.issues")`. Task 5 ersetzt diese Stellen.

- [ ] **Step 5: Run, expect PASS:** `tests/test_app_overview.py tests/test_app_web.py`

- [ ] **Step 6: Commit**

```bash
git add spine_app/queries/overview.py spine_app/web/templates/overview.html tests/test_app_overview.py
git commit -m "feat(app): the overview reads why chats were held back or failed"
```

---

### Task 5: Die Karte „Letzter Lauf“

**Files:**
- Modify: `spine_app/web/overview.py`, `spine_app/web/templates/overview.html`, `spine_app/web/templates/_run.html` (nur das neue Makro), `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: Task 4 (`RunInfo`, `SinkRunInfo`, `Failure`).
- Produces:
  - `COMMAND_LABELS: dict[str, str]` in `spine_app/web/overview.py` (Befehl → `text_key("overview.commands.<befehl>")`, für die zehn Befehle der Tabelle). Ein anderer Befehl steht roh da.
  - `HELD_KEYS: dict[str, str] = {"enrichment": text_key("overview.sink.held_enrichment"), "home wiki": text_key("overview.sink.held_home")}`. Ein unbekannter Name nimmt `overview.sink.held`.
  - Makro `state_text(state)` in `_run.html` für `running`, `cancelled`, `unfinished`, `ok`, `warnings`, `errors` (Schlüssel `run.state.*`). Die Übersicht importiert es, Task 7 nutzt es im Panel.
  - `overview.page` übergibt zusätzlich `batch: int | None` (`enrich_batch`, `None` bei kaputtem [app]) und `command_labels`, `held_keys`. `_settings_and_command` gibt dafür `(error, command, batch)` zurück.
- Aufbau der Karte, in dieser Reihenfolge:
  1. `v`: der Befehl (`COMMAND_LABELS`).
  2. `s`: `run.started` und, wenn `seconds` gesetzt ist, ` · ` und `overview.duration_s` (unter 60 s) bzw. `overview.duration_min` (`(seconds / 60)|round|int`).
  3. `s`: `state_text` („läuft“, wenn `last_run_runs`).
  4. Warnungen als `<details class="reasons" data-reasons="warnings">`: Die Zusammenfassung ist `overview.warnings`, die Liste `core_text(w)`.
  5. `s err`: `overview.error` mit `core_text(run.error)`.
  6. `s` Zusammenfassen: `overview.enriched`, ` · ` und je nach Lage `overview.left` (left > batch), `overview.left_rest` (left ≤ batch) oder `overview.left_plain` (batch `None`). Dahinter ` · ` und `<span class="err" data-mark="error">run.enrich_failed</span>`, darunter `<details data-reasons="enrich">` mit `Titel: core_text(Grund)`.
  7. Je Ziel eine Zeile `data-sink`. Das Präfix ist `overview.sink.home` (home), `overview.sink.named` (provider bekannt, `provider|provider_name`) oder der Name. Danach kommen die Teile, getrennt durch ` · `: `delivered`; je Eintrag von `held_by` ein `<span class="wait" data-mark="held">`, ohne `held_by` aber mit `held` einer mit `overview.sink.held`; `unapproved`; `failed` (Fehler-Markierung); `pushed`; `pull_request` (`pr=sink.forge|pr_term`, verlinkt wie heute); `protected`; `pages_failed` (Fehler-Markierung). `error` und `finish_error` sind eigene Zeilen `s err` (`overview.sink.error`/`finish_error` mit `core_text`); `publish_failed` bleibt eine eigene Zeile. Ohne jeden Teil steht `nothing_new`. Unter der Zeile steht `<details class="reasons" data-reasons="sink:<name>">` mit den `failures` und `page_failures`. Das Attribut `title` mit den Seitenfehlern entfällt.
  8. Ohne Lauf: `v` „–“ und `overview.no_run`.

- [ ] **Step 1: Write the failing tests** (`_lines`, `_marks`, `_last_run`, `_finished_run` gibt es)

```python
def test_the_last_run_reads_as_the_spec_example(client, inst, secret):
    # spine.toml: wiki "home" (home = true), wiki "my-test-wiki", hindsight "test-install",
    # [enrich], [app] enrich_batch = 5; run: rc 0, 08:00 -> 08:01,
    # enrich {n_enriched: 5, n_left: 84}, each sink {n_conversations: 2, n_deferred: 2,
    # n_waiting: {"enrichment": 2, "home wiki": 0}}
    card = _last_run(page)
    assert card.one(".v").text == "Aktualisierung"
    assert f"gestartet {_started(inst)} · Dauer 1 min" in card.text
    assert "fertig, ohne Fehler" in card.text
    assert ("5 Chats zusammengefasst · 84 noch nicht zusammengefasst, die nächsten 5 beim "
            "nächsten Klick") in card.text
    assert _lines(page, "home") == ["Home-Wiki home: 2 Chats zurückgehalten, noch ohne Zusammenfassung"]
    assert _lines(page, "my-test-wiki") == [
        "my-test-wiki (Wiki): 2 Chats zurückgehalten, noch ohne Zusammenfassung"]
    assert _lines(page, "test-install") == [
        "test-install (Hindsight): 2 Chats zurückgehalten, noch ohne Zusammenfassung"]
    assert _marks(page, "home") == [("held", "2 Chats zurückgehalten, noch ohne Zusammenfassung")]

def test_a_chat_held_for_two_reasons_counts_in_both(client, inst, secret):   # Review Focus 2
    # own: n_deferred 1, n_waiting {"enrichment": 1, "home wiki": 1}; other: {"later": 1}
    assert _lines(page, "own") == ["own: 1 Chat zurückgehalten, noch ohne Zusammenfassung · "
                                   "1 Chat zurückgehalten, noch nicht im Home-Wiki"]
    assert _lines(page, "other") == ["other: 1 Chat zurückgehalten"]

def test_deferred_shows_as_held_not_error(client, inst, secret):     # renamed, older record
    assert _lines(page, "own") == ["own: 3 Chats zurückgehalten"]
    assert _marks(page, "own") == [("held", "3 Chats zurückgehalten")]
    assert "fertig, ohne Fehler" in _last_run(page).text

def test_overview_shows_enrich_and_sink_counts(client, inst, secret):   # updated
    assert "3 Chats zusammengefasst · 7 noch nicht zusammengefasst, beim nächsten Klick" in text
    assert _lines(page, "own") == ["own: 2 Chats übertragen · 2 Chats nicht übertragen, "
                                   "Freigabe offen · 1 Chat nicht übertragen (Fehler)"]
    assert _marks(page, "own") == [("error", "1 Chat nicht übertragen (Fehler)")]

def test_failure_reasons_are_escaped_and_name_an_unknown_chat_by_its_id(client, inst, secret):
    # Review Focus 4: enrich.failed [["gone:1", "<b>HTTP 500</b>"]], sinks.own.failed the same
    assert "&lt;b&gt;HTTP 500&lt;/b&gt;" in raw and "<b>HTTP 500</b>" not in raw
    reasons = page.one('[data-reasons="enrich"]')
    assert reasons.one("summary").text == "Gründe" and "gone:1: <b>HTTP 500</b>" in reasons.text
    assert "1 Chat nicht zusammengefasst (Fehler)" in _last_run(page).text
    assert "gone:1: <b>HTTP 500</b>" in page.one('[data-reasons="sink:own"]').text

def test_the_last_run_lists_its_warnings_in_the_page_language(client, inst, secret):
    # warnings [the stale-tags text], messages {that text: [areas.sink.stale_tags …]}
    box = page.one('[data-reasons="warnings"]')
    assert box.one("summary").text == "1 Warnung"
    assert box.one("li").text == ("Der Bereichsfilter des Ziels „team“ nennt Bereiche, die in "
                                  "keiner Liste stehen: x")

def test_left_without_a_usable_app_table_names_no_number(client, inst, secret):
    # [app] enrich_batch = 0
    assert "84 noch nicht zusammengefasst" in text and "beim nächsten Klick" not in text
```

Die bestehenden Tests werden umgestellt:
- `test_overview_shows_the_state_of_the_last_run`: Der Befehl wird „Übertragen“, dazu „fertig, mit Fehlern“, „Abgebrochen mit Fehler: connection refused“ und die Zusammenfassung „2 Warnungen“. Beim unbeendeten Lauf steht „nicht beendet (läuft im Terminal oder wurde abgebrochen)“.
- `test_sink_error_is_shown`: `["own: nicht übertragen (Fehler): cannot reach <hindsight>"]`, `["wiki: Abschluss gescheitert: push failed"]`.
- `test_overview_says_when_a_sink_had_nothing_to_do`: „own: nichts zu übertragen“.
- `test_the_last_run_says_where_a_wiki_published`: „im Zweig main veröffentlicht“, „als Pull-Request veröffentlicht“.
- `test_the_last_run_shows_a_failed_publish_and_failed_pages_in_red`: „1 Themenseite nicht aktualisiert (Fehler)“, der Grund in `[data-reasons="sink:<name>"]`.
- `test_the_last_run_says_it_runs_while_the_app_runs_a_job`: Das Wort „läuft“ bleibt.

- [ ] **Step 2: Run them, expect FAIL**

Run: `uv run --extra app --with pytest pytest -q tests/test_app_web.py -k "last_run or overview_shows or deferred or sink_error or nothing_to_do or failure_reasons or held or left_without"`

- [ ] **Step 3: Implement** die Vorlage nach dem Aufbau oben und die Texte der Tabelle „Karte Letzter Lauf“ und „Zustand“ (ohne `rc_title`) in DE und EN. `overview.state.*`, `overview.sink.waiting` und die alten Texte von `overview.enriched`/`left` fallen weg.

- [ ] **Step 4: Run them, expect PASS.** Danach `tests/test_app_web.py tests/test_app_overview.py tests/test_app_i18n.py` grün. Bestehende englische Darstellungstests, die diese Task bricht (`test_overview_renders_in_english` u. a.), bekommen hier ihre neuen erwarteten EN-Texte; die Suite bleibt nach jeder Task grün.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests/test_app_web.py tests/test_app_overview.py
git commit -m "feat(app): the last run says what it counted and why chats were held back"
```

---

### Task 6: Kacheln, Hinweise, Quellen, Ziele und der gesperrte Knopf

**Files:**
- Modify: `spine_app/web/overview.py`, `templates/overview.html`, `_sink_chips.html`, `base.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: `Overview.topics_wiki`, `home_name`, `SinkInfo.home` (Task 4).
- Produces: `overview.page` übergibt `locked_reason: str | None` (`"running"` vor `"config"`, sonst `None`; `locked` bleibt `locked_reason is not None`). Der gesperrte Knopf trägt `title` = `t("overview.update_locked.running")` bzw. `t("overview.update_locked.config")`, beide Schlüssel wörtlich in der Vorlage (Katalog-Test).
- Kachel „Chats“: `overview.chats`, `overview.this_week`. `overview.approvals_open` steht nur bei mehr als 0 offenen Freigaben.
- Kachel „Themen“: `k` ist `overview.topics` mit `name=ov.topics_wiki`, ohne Wiki `overview.topics_plain`. Bei „–“ folgt `s` mit `overview.topics_no_wiki` bzw. `overview.topics_no_pages`.
- Hinweis Home-Wiki: `overview.home_no_copy` (mit `home_name`) bzw. `overview.home_none`.
- Chips: `chips.home` direkt nach dem Provider-Chip; `chips.direct`; `chips.pull_request` (`pr=sink.forge|pr_term`) statt des nackten `pr_term`; `chips.summaries`/`whole_chats`; `chips.manual_open` mit `count`; `chips.with_author`. Die Chips gelten auch in den Einstellungen, denn dort steht dasselbe Makro.
- Badge in `base.html`: `title` ist `t("base.nav.approvals_open", count=open_approvals)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_overview_renders_counts(tmp_path, secret, shutdown):          # updated
    assert chats.one(".k").text == "Chats in der Datenbank"
    assert "2 davon mit neuen Nachrichten in den letzten 7 Tagen" in chats.text

@pytest.mark.parametrize("n, text", [(3, "3 Freigaben offen"), (1, "1 Freigabe offen"), (0, None)])
def test_open_approvals_read_as_freigaben_offen(client, inst, secret, n, text):
    # tile line; 0: no line, "Freigabe" not in the tile; badge title the same text

def test_topics_name_their_wiki_or_why_there_is_none(client, inst, secret):
    # "Themenseiten im Wiki „team“" + count; no such wiki: "Themenseiten", "–",
    # "kein Wiki pflegt Themenseiten"; wiki without _meta/pages: "noch keine Themenseite angelegt"

def test_sink_chips_say_what_the_sink_does(client, inst, secret):
    # home wiki: ["Wiki", "Home-Wiki", …]; forge wiki direct: "veröffentlicht direkt in main";
    # pr_only: "veröffentlicht per Pull-Request"; hindsight summary: "erhält Zusammenfassungen";
    # manual with 3 open: "nur freigegebene · 3 Freigaben offen"; with_author: "nennt den Autor"

def test_a_missing_source_says_it_is_not_read_in(client, inst, secret):
    assert chip.text == "Datei oder Ordner fehlt – wird nicht eingelesen"

def test_a_locked_update_button_says_why(run_client, runner, inst):
    # while a job runs: title "Gesperrt, solange ein Lauf läuft";
    # [app] enrich_batch = 0: "Gesperrt, bis [app] repariert ist"; unlocked: no title

def test_overview_says_when_the_home_wiki_is_missing(client, inst, secret):   # updated
    # none set: text starts "Es ist kein Home-Wiki eingetragen."
    # set without copy: "Das Home-Wiki „home“ hat keine Arbeitskopie."
```

Umgestellt werden `test_overview_lists_sources_and_sinks`, `test_overview_links_into_the_chats_the_approvals_and_the_settings` und die Chip-Tests der Einstellungen in `tests/test_app_settings*.py` (falls sie die alten Chip-Texte prüfen; `grep -rn "direkt nach\|ganze Chats\|mit Autor\|offen\"" tests`).

- [ ] **Step 2: Run them, expect FAIL**

Run: `uv run --extra app --with pytest pytest -q tests/test_app_web.py -k "counts or approvals or topics or chips or missing_source or locked or home_wiki or lists_sources"`

- [ ] **Step 3: Implement** nach der Tabelle „Kacheln, Hinweise, Quellen, Ziele, Knopf“ (DE und EN). `overview.awaiting_approval` und `overview.home_missing` fallen weg.

- [ ] **Step 4: Run them, expect PASS**, danach volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests
git commit -m "feat(app): tiles, chips and sources say what they count and do"
```

---

### Task 7: Das Lauf-Panel

**Files:**
- Modify: `spine_app/actions.py` (`Progress`, `update_progress`), `spine_app/web/run_panel.py`, `spine_app/web/overview.py` (Titel des Auftrags), `templates/_run.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_actions.py`, `tests/test_app_web.py`

**Interfaces:**
- Consumes: `run_outcome`, `chat_titles` (Task 4); `recorded_text` (Task 3); `state_text` (Task 5).
- Produces:
  - `Progress(enriched: int, left: int, failed: int, batch: int | None = None, failures: tuple[tuple[str, str], ...] = ())`. `batch` ist der Wert nach `--limit` im argv des Schritts (`None` ohne ihn). `failures` sind `(document_id, grund)` je Chat einmal, der letzte Grund, durch `recorded_text`. `failed == len(failures)`.
  - `job_outcome(job: Job) -> str` in `run_panel.py`: bei `job.rc == 0` `"ok"`. Sonst `"errors"`, wenn ein Schritt mit rc ≠ 0 kein Laufprotokoll hat oder `run_outcome` für einen Schritt `"errors"` gibt; sonst `"warnings"`.
  - `run_context(...)` gibt zusätzlich `outcome: str | None` (nur bei beendetem Auftrag) und `failure_titles: dict[str, str]` zurück. Die Titel kommen aus `chat_titles(app_state().config_path, …)`, nur wenn es `failures` gibt und der Auftrag beendet ist.
  - `COUNT_KEYS = {"enrich": text_key("run.count_chats"), "sync": text_key("run.count_chats"), "archive": text_key("run.count_files")}`. Ein Abschnitt `sink: …` nimmt `run.count_chats`, jeder andere `run.count`.
  - Der Titel des Auftrags in `overview.update` ist `t("overview.commands.run")`.
- Zustand im Panel: `state_text(...)` · `t("run.started", time=…)`. Bei `job.rc` ≠ 0 trägt `[data-state]` `title="{{ t('run.state.rc_title', rc=job.rc) }}"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_app_actions.py
def test_update_with_failures_is_one_portion_too(make_runner, instance):     # updated
    assert update_progress(job) == Progress(enriched=24, left=1, failed=1, batch=25,
                                            failures=(("A", <its reason>),))

def test_update_progress_reads_the_first_step_only():                        # updated
    assert update_progress(job) == Progress(enriched=2, left=1, failed=1, batch=25,
                                            failures=(("B", "r"),))      # B once
# test_malformed_enrich_summaries_count_as_absent: failures == () and failed == 0

# tests/test_app_web.py
def test_update_starts_a_job_and_redirects(run_client, runner, inst):        # updated
    assert job.title == "Aktualisierung" and run.one("h3").text == "Aktualisierung"
    assert _state(run).startswith("fertig, ohne Fehler · gestartet ")
    assert "7 von 7 Chats zusammengefasst, die eine neue Zusammenfassung brauchten" in run.text

@pytest.mark.parametrize("n_left, text", [
    (12, "12 Chats sind noch nicht zusammengefasst. Der nächste Klick fasst bis zu 7 weitere "
         "zusammen; bis dahin halten Ziele, die Zusammenfassungen brauchen, sie zurück."),
    (1, "1 Chat ist noch nicht zusammengefasst. Der nächste Klick fasst bis zu 7 weitere "
        "zusammen; bis dahin halten Ziele, die Zusammenfassungen brauchen, ihn zurück."),
])
def test_update_leaves_the_rest_for_the_next_click(...):                     # updated

def test_progress_counts_failed_chats_in_the_total(run_client, runner, inst):  # updated
    assert ("0 von 1 Chat zusammengefasst, der eine neue Zusammenfassung brauchte · "
            "1 Chat nicht zusammengefasst (Fehler)") in panel.text
    assert "A: HTTP 500" in panel.one('[data-reasons="enrich"]').text

@pytest.mark.parametrize("details, rc, word", [
    ({"warnings": ["w"]}, 2, "fertig, mit Warnungen"),
    ({"enrich": {"n_failed": 1, "failed": [["A", "x"]]}}, 2, "fertig, mit Fehlern")])
def test_the_panel_names_the_state_as_the_overview_does(run_client, runner, inst,
                                                        details, rc, word):    # Review Focus 5
    assert _state(run).startswith(f"{word} · gestartet ")
    assert run.one("[data-state]")["title"] == f"Rückgabewert {rc}" and "rc" not in _state(run)

@pytest.mark.parametrize("argv, progress, text", [
    (("run",), StepProgress("enrich", 3, 7), "Chats zusammenfassen: 3 von 7 Chats"),
    (("run",), StepProgress("archive", 12, 40), "Rohdaten archivieren: 12 von 40 Dateien"),
    (("run",), StepProgress("sink: team", 1, 2), "Übertragen nach team: 1 von 2 Chats"),
    (("run",), StepProgress("sync", 1, 2), "An die Ziele übertragen: 1 von 2 Chats"),
    (("run",), StepProgress("other", 3, 7), "other: 3 von 7")])
def test_the_bar_counts_chats_and_files(app, argv, progress, text):
```

Ebenso umgestellt: jeder Test, der `"fertig · "`, `"angereichert"`, `"gescheitert"` oder `"Zusammenfassungen"` im Panel prüft. Liste: `grep -n "fertig · \|angereichert\|gescheitert\|\"Zusammenfassungen\"" tests/test_app_web.py`.

- [ ] **Step 2: Run them, expect FAIL**

Run: `uv run --extra app --with pytest pytest -q tests/test_app_actions.py tests/test_app_web.py -k "progress or update or panel or bar or state"`

- [ ] **Step 3: Implement** nach den Interfaces und der Tabelle „Lauf-Panel“ (DE und EN). `run.state.failed`, `run.state.done` und `run.progress_failed` fallen weg. Die Liste der Gründe im Panel steht wie auf der Übersicht in `<details class="reasons" data-reasons="enrich">` (`failure_titles.get(id, id): core_text(grund)`). `run.left` bekommt `batch=run.progress.batch`. Der Kommentar oben in `_run.html` und die Docstrings von `Progress` und `run_bar` werden nachgezogen.

- [ ] **Step 4: Run them, expect PASS**, danach volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests
git commit -m "feat(app): the run panel counts chats and files and names its state like the overview"
```

---

### Task 8: Hilfetext „Was heißt das?“

**Files:**
- Modify: `templates/overview.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: `batch` (Task 5), Makro `more` aus `_ui.html`.
- Produces: am Ende der Karte „Letzter Lauf“ `{% call more(t("overview.help.title")) %}` mit drei Absätzen: `overview.help.click` (`batch`) bzw. `overview.help.click_plain` (batch `None`), dann `overview.help.left` und `overview.help.held`. Das `<details>` trägt `data-help="overview"` und ist zu. Es steht nur, wenn `ov.enrich` gilt; ohne Sprachmodell fasst ein Klick nichts zusammen.

- [ ] **Step 1: Write the failing test**

```python
def test_the_overview_explains_its_words(client, inst, secret):
    # [enrich], [app] enrich_batch = 5
    help = page.one('[data-help="overview"]')
    assert help.tag == "details" and not help.has("open")
    assert help.one("summary").text == "Was heißt das?"
    assert "fasst bis zu 5 Chats zusammen, die noch nicht zusammengefasst sind" in help.text
    assert "„Noch nicht zusammengefasst“ heißt:" in help.text
    assert "„Zurückgehalten“ heißt:" in help.text
    # without [enrich]: page.first('[data-help="overview"]') is None
    # [app] enrich_batch = 0: "wie „Chats je Aktualisierung“ angibt" in help.text
```

- [ ] **Step 2: Run it, expect FAIL**

Run: `uv run --extra app --with pytest pytest -q tests/test_app_web.py::test_the_overview_explains_its_words`

- [ ] **Step 3: Implement** nach der Tabelle „Hilfetext“ (DE und EN).

- [ ] **Step 4: Run it, expect PASS**, dazu `tests/test_app_i18n.py`.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests/test_app_web.py
git commit -m "feat(app): the overview explains what a click does and what held back means"
```

---

### Task 9: Englisch auf der Seite und `docs/app.md`

Zusätzlich (Entscheidung des Nutzers zu „Home-Wiki“): `en.toml` sagt app-weit „home wiki“ statt „your own wiki“ / „own wiki“, passend zu `home = true` und den englischen Docs. Tests, die den alten englischen Text festhalten, ziehen mit.


**Files:**
- Modify: `tests/test_app_web.py` (englische Darstellung), `docs/app.md` (Abschnitte „The overview“ und „Update now“)
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: alle Texte (die EN-Spalte war schon in jeder Task dabei).

- [ ] **Step 1: Write/adjust the failing tests**

```python
def test_overview_renders_in_english(client, inst, secret):            # updated
    # the run of test_the_last_run_reads_as_the_spec_example, cookie "en"
    assert _last_run(page).one(".v").text == "Update"
    assert "finished, no errors" in text
    assert "5 chats summarized · 84 not summarized yet, the next 5 with the next click" in text
    assert _lines(page, "home") == ["Home wiki home: 2 chats held back, no summary yet"]
    assert page.one('[data-help="overview"] summary').text == "What does this mean?"

def test_run_panel_renders_in_english(run_client, runner, inst):        # updated
    assert run.one("h3").text == "Update"
    assert "7 of 7 chats summarized that needed a new summary" in run.text

def test_the_bar_names_the_section_in_english(app, argv, progress, text):   # updated params
    # ("enrich", 3, 7) -> "Summarizing chats: 3 of 7 chats"
```

- [ ] **Step 2: Run them.** Da die EN-Texte schon mit den Tasks 3–8 kamen, ist PASS zu erwarten. Ein FAIL zeigt einen fehlenden oder anders lautenden EN-Text; dann wird der Katalog korrigiert, nicht der Test.

Run: `uv run --extra app --with pytest pytest -q tests/test_app_web.py -k english`

- [ ] **Step 3: Docs.** `docs/app.md`, „The overview“: Die Kacheln heißen „Chats in the database“ (n of them with new messages in the last 7 days, approvals open) und „Topic pages in the wiki …“ (with why there is a „–“). Die Karte „Last run“ zeigt, was passiert ist, wann es begann und wie lange es dauerte, mit den sechs Zustandswörtern. Dazu: summarized / not summarized yet with the next click, die Gründe für „held back“ (no summary yet, not in the home wiki yet), „not sent (error)“ und „not summarized (error)“ mit aufklappbaren Gründen, Warnungen als Liste, „What does this mean?“. Außerdem die Chips mit ihren neuen Wörtern und die Quelle „file or folder missing – not read in“. „Update now“: der Titel „Update“, „x of y chats summarized that needed a new summary“, die Zähler mit Substantiv, die Abschnitte „Summarizing chats“ und „Sending to the sinks“, der Satz über den nächsten Klick, „rc“ nur im Tooltip des Zustands. Keine Hinweise der Art „früher hieß das …“.

- [ ] **Step 4: Run.** Erst die englischen Tests, dann die volle Suite `uv run --extra app --with pytest pytest -q`; erwartet: alles grün. Danach eine Wortprüfung: `grep -n "angereichert\|wartet\|warten auf\|offene Freigaben\|mit Meldungen\|gescheitert\"" spine_app/i18n/de.toml` findet in den Abschnitten `[overview*]`, `[run*]`, `[chips]` und `[base.nav]` nichts mehr. Treffer in anderen Abschnitten bleiben; sie sind nicht Teil dieser Spec.

- [ ] **Step 5: Commit**

```bash
git add tests/test_app_web.py docs/app.md
git commit -m "docs(app): the overview and the run panel in the new words"
```
