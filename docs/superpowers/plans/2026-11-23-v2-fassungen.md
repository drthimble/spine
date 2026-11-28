# Frühere Fassungen einer Zusammenfassung – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Die bisherige Zusammenfassung geht in die neue ein, angehakte harte Fakten überstehen
das Neuschreiben, die Chat-Seite zeigt frühere Fassungen aus Git.

**Architektur:** Der Enricher bekommt den bisherigen Text als Parameter, ein von der
Verdrahtung gebautes Callable liefert ihn dem Runner. `keep_ticks` läuft in `WikiSink.upsert`.
`spine/wiki/versions.py` liest Fassungen aus Git; die App zeigt sie im Formular.

**Tech Stack:** Python 3.12, git (`spine/wiki/git.py`), Flask + Jinja, pytest.

**Spec:** [`docs/superpowers/specs/2026-11-23-v2-fassungen-design.md`](../specs/2026-11-23-v2-fassungen-design.md)

## Global Constraints

- Worktree `.claude/worktrees/open-features-questions-29a709`; dort prüfen. Kein Push.
- Volle Suite `uv run --extra app --with pytest pytest -q` (heute 3891 passed, 2 skipped).
- TDD; jede Task endet grün mit einem Commit, letzte Zeile
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Vor v1: keine Shims, keine Migrationshinweise. `ENRICH_VERSION` 5 → 6. Fail loud.
- Prompt-Regeln in den Prompt-Dateien; die Marke in der Nachricht ist Code (wie `PART_HINT`).
- SSOT-Schema unangetastet; keine neue Tabelle, Spalte oder Zustandsdatei.
- Server-gerendert, kein neues JS. App-Texte in `de.toml` und `en.toml`, Schlüssel nur als
  Literal in `t(…)`/`text_key(…)` (`tests/test_app_i18n.py` findet keine zusammengesetzten).
- `spine/enrich` importiert nicht `spine/wiki/chatfile.py`; `spine.config` keinen neuen Import.
- Doku-Zeilen ≤ 100 Zeichen. Subagenten opus, nach jeder Task ein Prüfer (opus).

## Review Focus

1. **Gewachsener Chat mit nicht committeter Handkorrektur:** das Modell bekommt die Arbeitskopie,
   nicht `HEAD`. Test Task 2 `test_previous_is_the_home_file_as_it_is_now`.
2. **Haken-Varianten** (`[X]`, CRLF, Scope `mini (test)`, Fakt ohne Thema, neuer Status bei
   gleichem Wert): Haken und Notiz bleiben. Test Task 3 `test_tick_variants`.
3. **Commits, die nur die Front Matter ändern** (relabel, Split): keine doppelte Fassung, die
   aktuelle nie gelistet. Test Task 4 `test_equal_bodies_are_one_version_dated_by_the_oldest`.
4. **Getippt → übernommen → gespeichert:** Fingerprint bleibt der geladene; eine Fassung außerhalb
   der Liste gibt 422 und lässt den getippten Text. Tests Task 6.
5. **Home-Wiki ohne nutzbares Git:** Feld bleibt, Hinweis statt Liste, kein 500. Test Task 5
   `test_versions_error_keeps_the_field`.

## Entscheidungen (Spec „Dem Builder überlassen“)

- **Quelle:** (1) Home-Wiki und `find_chat_file(home_repo, id, min ts)` findet die Datei →
  `chat_file_body`; (2) sonst die gespeicherte Anreicherung → `result["summary"]` (auch mit
  Home-Wiki, solange die Datei fehlt); (3) sonst keine. Leerraum zählt als keine.
  `READ_ERRORS` → `EnrichError` (Text `chat_file.unreadable` wie `home_chat_file`): der Chat
  scheitert und kommt im nächsten Lauf wieder.
- **Nachricht:** nach `Title/Source/Date`, vor `Conversation:` bzw. `Partial results …`; bei
  einem zerlegten Chat nur im Merge-Aufruf. Zählt nicht gegen `max_input_tokens`.

  ```text
  Previous summary of this chat (possibly corrected by the user; not part of the conversation):
  <previous_summary>
  {previous.strip()}
  </previous_summary>
  ```
- **Prompt-Regel**, gleich in `enrich.md` (nach `summary`) und `merge.md` (nach `summary`):

  ```text
  - Previous summary: the user message may hold an earlier summary of this chat between
    <previous_summary> tags; the user may have corrected it. Keep what the chat still supports,
    in its wording; add what is new; where it differs from your own reading, follow it unless
    the chat clearly contradicts it. Ticked hard facts ([x]) and the notes behind them were
    confirmed by the user: keep such a fact unless the chat gives it another value. Its
    headings and lists are the chat file's layout: summary stays prose, every field follows
    these rules.
  ```
- **Haken** (nur Text, nur Rumpf): eine neue Zeile `- [ ] <rest>`, die auf eine geschlossene
  Klammergruppe endet; Kopf = alles vor dem ` (`, das sie öffnet (von hinten gezählt), also
  `` `topic` key: `value` `` oder ohne Thema `` key: `value` ``. Eine alte Zeile (ohne `\r`)
  passt mit `- [x] `/`- [X] ` + Kopf + ` (` und einer sich schließenden Gruppe (vorwärts
  gezählt); Notiz = Rest dahinter, wie geschrieben; die erste passende gewinnt. Ergebnis
  `- [x] <neuer rest><notiz>`. Nur ein Wiki, das selbst rendert (`self.home is None`).
- **Fassungen:** `git log --format=%x1e%H%x1f%cI%x1f%s -- :(literal)<pfad>` (kein `--follow`:
  Gits Umbenennungs- und Kopie-Erkennung mischt Chats, die eine Vorlage teilen), je
  Commit `git show <sha>:<pfad>` beim Rendern, kein Cache; scheitert `show`
  (Löschung), fällt der Commit weg. Rumpf = `chat_file_body`, ohne Front Matter der getrimmte
  Text. Von neu nach alt: gleich dem aktuellen → weg; gleich dem zuletzt behaltenen → ersetzt
  ihn (der älteste Commit einer Folge, der den Text brachte). Nach `limit` behaltenen und einem
  weiteren verschiedenen: Halt, `more=True`.
- **Art:** beginnt mit `spine: edit ` → `edit`; `spine: keep ` … ` before rewriting it` → `keep`;
  beginnt mit `Restore from backup ` → `restore`; sonst `run`.
- **`[app] summary_versions`:** ganze Zahl 1–100, Vorgabe 10, sonst `[app]`-Fehler
  `app_table.summary_versions` wie `enrich_batch`; kein Formularfeld.
- **Übernehmen:** Submit-Button mit `formaction` im Bearbeiten-Formular (schickt das Feld mit);
  Antwort 200 ohne Redirect: `typed` = Rumpf der Fassung, `typed_fingerprint` = der des
  Formulars, `taken`. Auch bei laufendem Job aktiv (liest nur).
- **Layout:** Feld und `div.versions` im Grid nebeneinander ab 1021 px, schmaler darunter.
  Außen `<details>` „Frühere Fassungen (n)“, je Fassung `<details>` (`when|local_time` · Art,
  `<pre>`, Button). Ohne Fassungen und Fehler kein Abschnitt.

---

### Task 1: Die bisherige Fassung in der Nachricht

**Files:** `spine/enrich/enricher.py`, `prompts/enrich.md`, `prompts/merge.md`, `schema.py`;
Test `tests/test_enrich_enricher.py`

**Interfaces:** Produces `Enricher.enrich(events, *, previous: str | None = None) ->
EnrichOutcome`, `PREVIOUS_HEAD: str`, `ENRICH_VERSION = 6`.

- [ ] **Step 1: Failing tests** (`FakeChatClient`, gesendete Nachrichten):
  `test_previous_sits_between_head_and_conversation` (Reihenfolge `Date:` → `PREVIOUS_HEAD` →
  `<previous_summary>\n# T\n\nAlt.\n</previous_summary>` → `Conversation:`);
  `test_no_previous_no_block` (`None` und `"  \n"`);
  `test_split_chat_gets_previous_only_in_the_merge_call` (2 Teile: nur die Merge-Nachricht, vor
  `Partial results`); `test_shipped_prompts_carry_the_previous_summary_rule` (beide Systemprompts
  enthalten `<previous_summary>` und `Ticked hard facts ([x])`).
- [ ] **Step 2:** Laufen → FAIL (`unexpected keyword argument 'previous'`).
- [ ] **Step 3:** Umsetzen; Kommentar von `ENRICH_VERSION` nennt den Block unter „message
  layout“; Tests, die `5` festschreiben, nachziehen.
- [ ] **Step 4:** Volle Suite → PASS.
- [ ] **Step 5:** Commit `feat(enrich): the previous summary goes into a chat's enrichment`.

### Task 2: Woher die bisherige Fassung kommt

**Files:** `spine/enrich/runner.py`, `spine/wiring.py`, `spine/cli.py` (`_run_enrichment`),
`docs/enrichment.md`; Tests `tests/test_enrich_runner.py`, `tests/test_cli_enrich.py`

**Interfaces:** Consumes Task 1. Produces `PreviousFn = Callable[[str, list[Event]], str | None]`
(runner.py), `EnrichRunner(..., previous_of: PreviousFn | None = None)`,
`wiring.previous_summary(home_repo: Path | None, store: EnrichStore) -> PreviousFn`.

- [ ] **Step 1: Failing tests:** `test_runner_hands_previous_to_the_enricher`;
  `test_previous_error_fails_only_that_chat` (`EnrichError` aus `previous_of` → `n_failed == 1`,
  nichts gespeichert, der nächste Chat läuft); `test_previous_is_the_home_file_as_it_is_now`
  (committet, dann von Hand geändert → geänderter Rumpf ohne Front Matter);
  `test_previous_falls_back_to_the_stored_summary` (ohne Home-Wiki; Home-Wiki ohne Datei);
  `test_no_previous_without_file_or_enrichment`; `test_unreadable_home_file_raises_enrich_error`;
  CLI `test_enrich_sends_the_corrected_summary_of_a_grown_chat` (sync, `spine wiki edit`, Chat
  wächst, `spine enrich` → der korrigierte Satz steht in der Nachricht).
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** `run` ruft `previous_of` im selben `try` wie `enrich`; `_run_enrichment` baut
  es aus `home_wiki(cfg)` und dem offenen Store. `docs/enrichment.md`: Absatz „The previous
  summary“ (Quelle, Merge bei zerlegten Chats, Regel in den Prompt-Dateien), `ENRICH_VERSION`-
  Satz ergänzen.
- [ ] **Step 4:** Volle Suite → PASS.
- [ ] **Step 5:** Commit `feat(enrich): the home wiki's chat file is the previous summary`.

### Task 3: Haken und Notizen überstehen das Neuschreiben

**Files:** `spine/wiki/chatfile.py`, `spine/sink/wiki.py` (`upsert`), `docs/wiki.md` (bei
`$hard_facts` und „A chat file is written once …“); Tests `tests/test_wiki_chatfile.py`,
`tests/test_sink_wiki.py`, `tests/test_sink_wiki_home.py`

**Interfaces:** Produces `keep_ticks(new_text: str, old_text: str) -> str` (beide mit Front
Matter, sonst `FrontMatterError`).

- [ ] **Step 1: Failing tests:** `test_ticked_fact_with_note_keeps_tick_and_note` (alt
  ``- [x] `homelab/x` port: `30009` (port; mini; confirmed; observed) stimmt``, neu `- [ ]` mit
  `discussed` → ``- [x] `homelab/x` port: `30009` (port; mini; discussed; observed) stimmt``);
  `test_changed_value_loses_the_tick` (`30010` → `- [ ]`, keine Notiz); `test_tick_variants`
  (Review Focus 2; eine nicht angehakte alte Zeile setzt nichts; Front Matter unverändert).
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** `upsert` behält den gelesenen alten Text und schreibt beim Neuschreiben, wenn
  `self.home is None`, `keep_ticks(self._keep_splits(item.text, front["topics"]), old_text)`.
- [ ] **Step 4:** Sink-Tests `test_grown_chat_keeps_a_ticked_fact_and_its_note` (von Hand
  angehakt + Notiz, Chat wächst → `[x]` + Notiz; neuer Wert → `[ ]`) und
  `test_a_copy_wiki_takes_ticks_from_home_only`; volle Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): a grown chat keeps its ticked hard facts and notes`.

### Task 4: Fassungen einer Chat-Datei aus Git

**Files:** neu `spine/wiki/versions.py`; `spine/wiki/git.py` (Docstring `run`: liest jetzt auch
Dateiinhalt); Test neu `tests/test_wiki_versions.py` (`tests/wiki_helpers.init_repo`)

**Interfaces:** Produces `ChatVersion(commit, when, kind, body)` und
`ChatVersions(versions: tuple[ChatVersion, ...], more: bool)` (frozen; `when` = `%cI`);
`version_kind(subject: str) -> str`; `chat_versions(repo: Path, path: str, current_body: str,
limit: int) -> ChatVersions` (neueste zuerst; `WikiRepoError`, wenn git scheitert).

- [ ] **Step 1: Failing tests:** `test_version_kind` (je ein Beispiel der vier Arten,
  `spine: 1 new, 0 rewritten chats` → `run`); `test_versions_newest_first_without_the_current`
  (A, B, C committet, Arbeitskopie C → `[B, A]`); Review Focus 3 (A, nur `topics` geändert, B →
  eine Fassung A mit dem Commit, der A brachte); `test_uncommitted_working_copy_lists_head`;
  `test_limit_sets_more` (A–E, Arbeitskopie E: `limit=2` → `[D, C]`, `more`; `limit=4` und `5`
  → vier, nicht `more`); `test_no_repo_raises`.
- [ ] **Step 2:** → FAIL (Modul fehlt).
- [ ] **Step 3:** Umsetzen mit `git.output`.
- [ ] **Step 4:** Volle Suite → PASS.
- [ ] **Step 5:** Commit `feat(wiki): read a chat file's earlier versions from git`.

### Task 5: `[app] summary_versions` und die Fassungen der Chat-Seite

**Files:** `spine_app/app_table.py`, `spine_app/queries/chats.py`, `spine_app/web/chats.py`
(`_render_chat`), `spine_app/i18n/{de,en}.toml`, `spine.toml.example`, `docs/app.md`; Tests bei
den `enrich_batch`-Tests, `tests/test_app_chats.py`

**Interfaces:** Consumes Task 4. Produces `AppSettings.summary_versions: int`
(`DEFAULT_SUMMARY_VERSIONS = 10`, `MAX_SUMMARY_VERSIONS = 100`);
`read_chat_page(config_path, document_id, sink=None, *, versions: int =
DEFAULT_SUMMARY_VERSIONS)`; `ChatPage.versions: ChatVersions | None`,
`ChatPage.versions_error: str | None` (nur mit `editable`).

- [ ] **Step 1: Failing tests:** `test_summary_versions_default_and_bounds` (fehlt → 10; `3` → 3;
  `0`, `101`, `true`, `"5"` → Vorgaben mit Fehler); `test_chat_page_lists_earlier_versions` (zwei
  frühere Rümpfe → zwei, neueste zuerst; `versions=1` → eine, `more`); Review Focus 5
  (`chat_versions` wirft `WikiRepoError` → `editable` da, `versions_error` gesetzt, GET 200).
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** Pfad über `find_chat_file`, dann `chat_versions(home_repo, path,
  editable.body, versions)`; `_render_chat` gibt `read_app_settings(…).summary_versions` weiter.
  Beispielzeile und `docs/app.md` beim `[app]`-Abschnitt.
- [ ] **Step 4:** Volle Suite → PASS.
- [ ] **Step 5:** Commit `feat(app): a chat's page reads its summary's earlier versions`.

### Task 6: Fassungen ansehen und ins Feld übernehmen

**Files:** `spine_app/web/chats.py`, `templates/chat.html`, `static/app.css`, `i18n/{de,en}.toml`,
`docs/app.md` (Summary); Test `tests/test_app_chats.py`

**Interfaces:** Consumes Task 5, `SummaryEdit.of`/`refused`. Produces `POST /chats/take`
(`chats.take`); `VERSION_KINDS = {kind: text_key("chats.chat.version_kinds.<kind>")}`.

- [ ] **Step 1: Failing tests:** `test_versions_fold_beside_the_field` (im Formular
  `/chats/edit`: „Frühere Fassungen (2)“, je Fassung Zeit, „Korrektur“/„Lauf“, `pre`, Button
  `version=<sha>` mit `formaction=/chats/take`; bei `more` der Git-Hinweis; ohne Fassungen kein
  Abschnitt); `test_take_puts_the_version_into_the_field` (`fingerprint=fp0`, `body=getippt` →
  200, Textarea = Fassung mit `data-unsaved`, `fingerprint` = `fp0`, Hinweis `taken`; danach
  `/chats/edit` ruft `wiki edit <id> --fingerprint fp0`);
  `test_take_of_an_unknown_version_keeps_the_typed_text` (`deadbeef` → 422, Feld „getippt“,
  `version_gone`); `test_versions_error_is_a_note`.
- [ ] **Step 2:** → FAIL.
- [ ] **Step 3:** `take` liest die Seite neu und sucht `commit` in `chat_page.versions`;
  sonst `_render_chat(..., 422, **edit.refused(t("chats.chat.version_gone")))`. Schlüssel unter
  `[chats.chat]`: `versions` (one/other), `versions_more`, `versions_error`, `take`, `taken`
  (`{when}`), `version_gone`, `version_kinds.{edit,keep,restore,run}`; `facts_hint` + „Angehakte
  Fakten und ihre Notizen bleiben, wenn der Chat wächst und der Wert gleich bleibt.“ Kommentar-
  kopf von `chat.html` nachziehen.
- [ ] **Step 4:** Volle Suite → PASS; Seite einmal im Browser (breit/schmal, Aufklappen behält
  getippten Text).
- [ ] **Step 5:** Commit `feat(app): view earlier summary versions and take one into the field`.
