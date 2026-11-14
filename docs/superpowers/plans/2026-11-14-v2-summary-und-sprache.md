# V2 Projekt 2: Zusammenfassungen in Hindsight und Sprache je Wiki – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Zwei Features aus Spec §6:
- Ein Hindsight-Sink kann je Chat dessen Zusammenfassung aus der eigenen Wiki bekommen statt der
  Transkripte (`content = "summary"`). Korrekturen dort ersetzen das Dokument beim nächsten Lauf.
- Jede Wiki kann ihre Seiten in einer eigenen Sprache schreiben (`language` am `[[sink]]`;
  Vorgabe: `[enrich] language`).

**Architecture:**
- **Summary-Sink.** `content = "summary"` baut statt `HindsightSink` die Unterklasse
  `HindsightSummarySink`. Sie rendert je Chat ein Dokument (`render_chat`): den Rumpf der
  Chat-Datei aus der Arbeitskopie der eigenen Wiki, ohne Front Matter. Sie wartet wie eine andere
  Wiki über `HomeWikiCurrent` auf diese Datei und löscht die Chat-ID statt der Zweig-IDs.
- **Abgleich am Laufende.** Der Runner holt die Dokumente der Bank (`delivered()`, mit
  `content_hash` = SHA-256 des Textes) und prüft für jeden eigenen, zustellbaren Chat, ob die Bank
  einen anderen Text hat (`outdated`). Ist das so, sendet er neu. Gezählt wird `synced`.
- **Sprache je Wiki.** Die Sprache einer Wiki wählt `_prepare_wiki`: `language` der Wiki, sonst
  `[enrich] language`.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (urllib, hashlib), pytest; Hindsight 1.2.1
(REST) auf dem Mini nur im Abschlusstest, nur in einer Wegwerf-Bank.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md`, §6 (Team-Hindsight:
`content = "chat" | "summary"`; „Sprache je Wiki“; Nahtstelle „eine Sprachangabe je Wiki“),
§5.5.5 (eigene Wiki als Heimat, Abgleich), §5.10 (nur Test-Banken). Dazu die Notiz
`docs/superpowers/specs/2026-11-14-hindsight-summary-recherche.md` (Recherche, Versuch,
Entscheidung).

**Arbeitszweig:** der Session-Zweig `claude/summary-und-sprache-c0b4ad` (Worktree der App),
abgezweigt von `v2/develop` = 404f6d0. Zurück nach `v2/develop` und nach forgejo nur mit OK des
Nutzers. Basis: `python3 -m pytest -q` → 1340 passed.

## Entscheidungen des Nutzers (2026-11-14)

- **`summary` wird gebaut, mit Korrekturen.** Ändert sich die Chat-Datei eines zugestellten Chats
  in der eigenen Wiki, ersetzt der nächste Lauf das Dokument. Verworfen wurde KISS, also nur bei
  Wachstum des Chats oder mit `--replay` neu senden.
- **`chat` bleibt Standard.** Die eigene Bank bleibt bitgleich.
- **Keine Mischform.** Ein Sink, der beides annimmt und bei der Freigabe wählen lässt, wird nicht
  gebaut. Dasselbe leisten zwei `[[sink]]` auf zwei Banken.
- **Sprache je Wiki** wie in Spec §6. Die Chat-Dateien bleiben in der Sprache der Instanz
  (`[enrich] language`). Nur die Seiten folgen der Sprache der Wiki.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- **Was ein Summary-Dokument ist:**
  - `document_id`: die Chat-ID mit Anhang `#summary` (Konstante `SUMMARY_SUFFIX = "#summary"` in
    `spine/sink/hindsight.py`). Das hat der Nutzer bei der Durchsicht des Plans gewünscht: Es ist
    übersichtlicher, und Transkript und Zusammenfassung kommen sich in keiner Bank in die Quere.
    Der Anhang folgt dem Muster der Zweig-IDs (`<chat-id>#<16 hex>`); eine Regel (bis zum ersten
    `#`) führt beide auf die Chat-ID zurück.
  - `content`: der Rumpf der Chat-Datei der eigenen Wiki, also alles nach dem schließenden
    `---`. Normalisiert: CRLF wird LF, vorn und hinten getrimmt, genau ein `\n` am Ende. Das Front
    Matter bleibt draußen: `chat_id`, Fingerprint und Labels wären für die Extraktion nur Rauschen
    (Recherche).
  - `context`: `summary_context(author, title)`, mit dem Titel des Chats wie bei `chat`
    (`events[0].meta.get("title")`).
  - `timestamp`: der jüngste Turn des Chats.
  - `tags`: die Bereiche, wie bei `chat`.
- **Wortlaut von `summary_context`** (in `spine/sink/render.py` neben `author_context`). Mit Autor:
  `Summary of a conversation between <author> ("User") and an AI assistant`. Ohne Autor:
  `Summary of a conversation between a user and an AI assistant`. Mit Titel folgt jeweils
  `: <title>`. Der `context` geht wörtlich in den Extraktionsprompt. Er sagt dem LLM, dass es eine
  Zusammenfassung liest und wer „User“ ist (T: Zuordnung über den `context`).
- **Der Summary-Sink braucht eine eigene Wiki.** Ohne Wiki-Sink ist `content = "summary"` ein
  Konfigurationsfehler. Für seine Bereiche gilt dieselbe Abdeckungsregel wie für andere Wikis:
  Hat die eigene Wiki einen `tags`-Filter, braucht der Summary-Sink einen innerhalb davon, sonst
  wartete ein Chat ewig. Die Fehlermeldungen sagen dort „this sink“ statt „this wiki“.
- **Der Summary-Sink braucht eine Bank für sich allein** (Konfigurationsfehler, wie bei
  `approval = "manual"`). Grund: Cursor und Wiederholliste hängen an Provider und Bank. Ein
  zweiter Sink auf derselben Bank fände nichts mehr zu tun, und der Abgleich bekäme Chats, die
  sein eigener Cursor nie gesehen hat. Eine Misch-Bank (Transkripte und Zusammenfassungen in einer
  Bank) wäre dank `#summary` später möglich; sie bräuchte dann einen eigenen Namensraum des
  Summary-Sinks für den Cursor und eine gelockerte Regel. Geplant ist sie nicht (Nutzer).
- **`async_sources` mit `content = "summary"` ist ein Konfigurationsfehler.** Eine
  Zusammenfassung ist klein und geht synchron hinaus. Das hat einen Grund: Ein asynchron gesendetes
  Dokument zeigt in der Auflistung des nächsten Laufs noch den alten Hash, solange Hindsight
  extrahiert. Der Abgleich sendete es dann erneut, Lauf für Lauf.
- **Eine Bank, die es noch nicht gibt** (Hindsight legt sie beim ersten Retain an), ist für die
  Auflistung leer: 404 → `{}`. Sonst schlüge jeder Lauf vor der ersten Freigabe fehl.
- **Vor dem Lauf** prüft `sink_for` das Repo der eigenen Wiki (`check_repo`), wie für andere Wikis
  (`sink '<name>': the home wiki '<home>': <reason>`), aber nur wenn er ganz vorbereitet (mit
  `enrich_store`). `spine delete` liest die eigene Wiki nicht.
- **`HomeWikiCurrent` und `_home_chat_file` ziehen um,** weil beide Sinks sie brauchen:
  - `HomeWikiCurrent` nach `spine/sink/preconditions.py`;
  - `_home_chat_file` als `home_chat_file` nach `spine/wiki/chatfile.py`.
  Der Code bleibt, wie er ist. Docstrings, die nur von „another wiki“ sprechen, decken danach
  auch den Summary-Sink ab: `HomeWikiCurrent`, `ResolvedSink.home`, der `home`-Satz in
  `_resolve`. Einen Re-Export am alten Ort gibt es nicht. Die Importe in `spine/cli.py`,
  `spine/wiring.py`, `spine/sink/wiki.py`, `tests/test_sink_runner.py` und
  `tests/test_sink_wiki_home.py` werden angepasst.
- **Abgleich (`synced`):**
  - **Ort:** im Runner (`SinkRunner._sync_delivered`), nach der Zustellschleife und dem Cursor,
    vor `finish`. Er läuft nur für Sinks mit `delivered` (nur `HindsightSummarySink`).
  - **Was geprüft wird:** `delivered()` liefert nur die Summary-Dokumente der Bank (ID endet auf
    `#summary`), als `{Chat-ID: content_hash}`; alle anderen Dokumente bleiben außen vor. Geprüft
    wird jeder Chat davon, der
    - in diesem Lauf nicht schon behandelt wurde,
    - in dieser SSOT Events hat (Dokumente anderer Nutzer in einer geteilten Bank fallen so heraus),
    - und dessen `gate` „deliver“ sagt (aktuell, im Filter, freigegeben).
  - **Wann neu gesendet wird:** Der Runner rendert den Chat und sendet neu, wenn
    `sink.outdated(item, content_hash)` gilt.
  - **Wie `outdated` vergleicht:** zuerst SHA-256 von `item.content` mit `content_hash`. Bei
    Abweichung holt `GET …/documents/<id>` den `original_text` und vergleicht beide Texte
    normalisiert (CRLF → LF, getrimmt). So löst ein geändertes Hash-Verfahren oder eine
    Normalisierung bei Hindsight nur GETs aus, nie ein Neu-Einlesen je Lauf.
  - **Fehler:**
    - Scheitert ein einzelner Chat: `failed`, Wiederholliste, wie bei der Zustellung.
    - Scheitert die Auflistung, mit jeder Ausnahme (auch `URLError`, `TimeoutError`; wie beim
      `finish`-Hook): `finish_error = "cannot sync from the home wiki: <reason>"`,
      `FINISH FAILED`, rc 2. Der Summary-Sink hat keinen `finish`-Hook; ein Zusammenführen zweier
      Fehler braucht es nicht.
  - **Ausgabe:** `SyncSummary.n_synced` (None für alle anderen Sinks). Die Summenzeile von `sync`
    hängt nur bei einem Summary-Sink ` synced=<n>` an. Die Warnung „… none were pushed“ kommt
    nur, wenn weder zugestellt (`n_items`) noch neu gesendet (`n_synced`) wurde.
  - **Freigabe:** Wie bei anderen Wikis gilt eine Korrektur ohne neue Freigabe. Ein Chat, der
    gewachsen und noch nicht wieder freigegeben ist, ist nicht „deliver“ und wird nicht abgeglichen.
- **`content` einer Bank wechseln:** Der Cursor der Bank steht hinter allen Chats. Die Bank
  behält also ihre Transkripte und bekommt Zusammenfassungen nur für Chats, die sich danach
  ändern. Die Doku sagt das in einem Satz und nennt den Weg: eine neue Bank (ihr Cursor beginnt
  bei 0). Das ist Bedienungsdoku; einen Migrationshinweis gibt es nicht.
- **`language` an einer Wiki mit `maintain_pages = false`** ist erlaubt. Sie gilt nur für die
  pflegende Instanz, genau wie `page_template`, `page_prompt` und `split_prompt`. Die Pflege lässt
  sich so weiterhin mit einem Schalter übergeben (Spec §6), ohne dass jede Instanz ihre
  Konfiguration ändern muss. Die Doku sagt es; einen Fehler gibt es nicht.
- **Die Vorlagen bleiben deutsch.** Ihre festen Überschriften gehören der Vorlage, nicht der
  Sprache. Eine Wiki in anderer Sprache setzt dazu ihr eigenes `page_template`; die Doku sagt das.

## Global Constraints

- Kern nur Standardbibliothek; keine neue Abhängigkeit.
- SSOT-Schema (`events`) bleibt unangetastet; keine neue Tabelle (der Abgleich liest den Stand aus
  Hindsight).
- Eine Vorgabe an genau einer Stelle: `content` fehlt → `chat` (der Builder baut nur bei
  `"summary"` den Summary-Sink); `language` fehlt → `[enrich] language`, gewählt nur in
  `_prepare_wiki`.
- Laut scheitern: Konfigurationsfehler und Laufzeitfehler mit rc 2 und einer Zeile, nie ein
  Traceback; nie einen `api_key` oder Token ausgeben.
- Keine Migrations-Shims, kein Re-Export am alten Ort, keine Migrationshinweise im Repo.
- Code, Kommentare und englische Docs auf Englisch; Plan und Spec auf Deutsch.
- Kein `git add -A`; jeder Task committet nur seine Dateien. Commit-Nachrichten enden mit
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Tests: `python3 -m pytest -q` aus dem Worktree; am Ende jedes Tasks grün.

## Review Focus

0. **Team-Bank vor der ersten Freigabe** (die Bank gibt es noch nicht, Auflistung 404). Erwartet:
   rc 0, ` synced=0`, kein `FINISH FAILED`. Tests in Task 3:
   `test_delivered_of_a_bank_not_created_yet_is_empty`; in Task 4:
   `test_sync_before_any_approval_is_quiet`.
1. **Chat-Datei mit CRLF oder Leerzeilen am Dateiende in der eigenen Wiki.** Der Inhalt wird
   normalisiert gesendet, und der nächste Lauf sendet nicht erneut. Test in Task 4:
   `test_sync_delivered_does_not_resend_a_crlf_home_file`.
2. **Geteilte Bank mit Dokumenten anderer Instanzen.** Der Abgleich überspringt fremde IDs ohne
   Fehler und ohne GET. Test in Task 4: `test_sync_delivered_skips_documents_this_ssot_does_not_know`.
3. **Gewachsener Chat, noch nicht wieder freigegeben, die Datei der eigenen Wiki schon neu.** Der
   Abgleich darf den unfreigegebenen Stand nicht senden. Test in Task 4:
   `test_sync_delivered_never_sends_an_unapproved_state`.
4. **Hindsight speichert den Text leicht anders**, etwa ohne `\n` am Ende. Dann gibt es GETs, aber
   kein Neu-Einlesen je Lauf. Test in Task 3: `test_outdated_compares_original_text_when_hash_differs`.
5. **Bank nicht auflistbar** (HTTP 500 oder die HTML-Fehlerseite eines Proxys). Erwartet: rc 2 mit
   einer Zeile, Zustellungen und Cursor bleiben. Tests in Task 3:
   `test_delivered_fails_loud_on_unexpected_response`; in Task 4:
   `test_sync_reports_a_listing_failure_as_finish_failed`.

---

### Task 1: Sprache je Wiki

**Files:**
- Modify: `spine/config.py` (SinkConfig, SINK_PROVIDER_KEYS, `_parse_sink`)
- Modify: `spine/wiring.py:251-317` (`_prepare_wiki`)
- Modify: `docs/wiki.md` (Schlüsselliste ~Z. 43–59, ~Z. 292 „in `[enrich] language`“, „Your own page template and prompts“, „Not yet“), `spine.toml.example` (~Z. 120 „in its `language`“, Wiki-Beispiel ~Z. 120–140)
- Test: `tests/test_config.py` (auch `_SINK_VALID` ~Z. 305, die Liste aller `[[sink]]`-Schlüssel), `tests/test_cli_wiki.py` (Wiring-Tests; `_prepare_wiki` hat bisher keinen direkten Test: die Tests bauen `ResolvedSink`, `EnrichConfig` und `EnrichStore` selbst)

**Interfaces:**
- Produces: `SinkConfig.language: str | None = None` (wiki: die Sprache ihrer Seiten; None:
  `[enrich] language`); `"language"` in `SINK_PROVIDER_KEYS["wiki"]`.

- [ ] **Step 1: Write the failing tests**

`WIKI_SINK` and `HINDSIGHT_SINK` stand for small `[[sink]]` snippets. Define them, or use the file's `_write` helper (`tests/test_config.py:15`) as the neighbouring tests do.

```python
def test_wiki_takes_a_language(tmp_path):
    cfg = load_config(toml(tmp_path, WIKI_SINK + 'language = "English"\n'))
    assert cfg.sinks["wiki"].language == "English"

@pytest.mark.parametrize("value", ['""', '"  "', "3"])
def test_wiki_language_must_be_a_non_empty_string(tmp_path, value):
    with pytest.raises(ConfigError, match=r"^\[\[sink\]\] 'wiki': language must be a non-empty string$"):
        load_config(toml(tmp_path, WIKI_SINK + f"language = {value}\n"))

def test_language_is_no_key_of_hindsight(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'hindsight': language"):
        load_config(toml(tmp_path, HINDSIGHT_SINK + 'language = "English"\n'))
```

At the wiring level (a `ResolvedSink` of a wiki on a `git init` repo, an `EnrichConfig` and an `EnrichStore` on a tmp db; patch `wiring.build_llm_client` to a fake client):

```python
def test_prepare_wiki_writes_pages_in_the_wikis_language(...):
    # [enrich] language = "German", wiki language = "English", maintain_pages default
    prepared, error = wiring._prepare_wiki(resolved, enrich, store)
    assert error is None and prepared["language"] == "English"

def test_prepare_wiki_falls_back_to_the_enrich_language(...):
    # no language at the wiki, [enrich] language = "French"
    assert prepared["language"] == "French"

def test_prepare_wiki_without_maintain_pages_takes_no_language(...):
    # language = "English", maintain_pages = false: no LLM, so no language either
    assert "language" not in prepared and "client" not in prepared
```

And one test proving the language reaches the page prompt through the built sink: build the wiki via `wiring.sink_for` with a fake LLM client (as the existing page tests do) and assert that the system prompt of the first page call contains `English` and not `German`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_config.py tests/test_cli_wiki.py -k language`
Expected: FAIL (`unknown key(s): language` / KeyError)

- [ ] **Step 3: Implement**

- `SinkConfig.language`. In `_parse_sink`: `language`, where given, must be a non-empty string,
  else `ConfigError(f"[[sink]] {name!r}: language must be a non-empty string")`. Not stripped
  (like `[enrich] language`).
- `_prepare_wiki`, in the `if enrich is not None:` branch:
  `prepared["language"] = c.language if c.language is not None else enrich.language`. Update
  the docstring: the pages are written in the wiki's `language`, else `[enrich] language`.
- Add `language` to `_SINK_VALID` in `tests/test_config.py`.
- Docs:
  - `docs/wiki.md`: `language` goes into the key list.
  - The `[enrich]` paragraph (~line 58) and the page content sentence (~line 292) now say "in
    the wiki's `language` (default: `[enrich] language`)"; the same in `spine.toml.example`
    ~line 120.
  - Add a short paragraph in "Your own page template and prompts":
    - the shipped templates have German headings, so a wiki in another language sets its own
      `page_template`;
    - only the instance that maintains the pages uses `language`;
    - the chat files keep `[enrich] language`;
    - a new language applies to the pages written from then on (`spine wiki regen --all`).
  - "Not yet" drops "A language of its own per wiki".
  - `spine.toml.example`: one commented line at the wiki example,
    `# language = "English"                 # this wiki's pages (default: [enrich] language); used by the instance that maintains them`.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q`
Expected: all pass (1340 + new)

- [ ] **Step 5: Commit**

```bash
git add spine/config.py spine/wiring.py docs/wiki.md spine.toml.example tests/test_config.py tests/test_cli_wiki.py
git commit -m "feat(wiki): a language of its own per wiki, for the pages it writes (default [enrich] language)"
```

---

### Task 2: Konfiguration `content = "chat" | "summary"`

**Files:**
- Modify: `spine/config.py` (SinkConfig, SINK_PROVIDER_KEYS, `_parse_sink`, `_check_wikis`, the bank check in `load_config` ~Z. 517–529, `load_config` docstring)
- Test: `tests/test_config.py` (auch `_SINK_VALID` ~Z. 305)

**Interfaces:**
- Produces: `CONTENTS = ("chat", "summary")` in `spine/config.py`; `SinkConfig.content: str |
  None = None` (hindsight: what the bank gets; None: chat); `"content"` in
  `SINK_PROVIDER_KEYS["hindsight"]`. Later tasks test `sink.content == "summary"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_hindsight_takes_content(tmp_path):
    cfg = load_config(toml(tmp_path, WIKI_SINK + TEAM_HINDSIGHT + 'content = "summary"\n'))
    assert cfg.sinks["team"].content == "summary"
    assert load_config(toml(tmp_path, HINDSIGHT_SINK)).sinks["main"].content is None

@pytest.mark.parametrize("value", ['"sumary"', '""', "true"])
def test_content_must_be_chat_or_summary(tmp_path, value):
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'main': content must be "chat" or "summary"$"""):
        load_config(toml(tmp_path, HINDSIGHT_SINK + f"content = {value}\n"))

def test_content_is_no_key_of_a_wiki(tmp_path):
    with pytest.raises(ConfigError, match="not taken by provider 'wiki': content"):
        load_config(toml(tmp_path, WIKI_SINK + 'content = "summary"\n'))

def test_summary_needs_a_wiki_sink(tmp_path):
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': content = "summary" needs a wiki sink """
                                          r"""\(its summaries are the chat files of the home wiki\)$"""):
        load_config(toml(tmp_path, TEAM_HINDSIGHT + 'content = "summary"\n'))

def test_summary_sink_lies_within_the_home_wikis_areas(tmp_path):
    # home wiki tags ["ai", "homelab"]; summary sink tags ["garden"]
    with pytest.raises(ConfigError, match=r"^\[\[sink\]\] 'team': areas garden not in the home wiki 'wiki' \(tags ai, homelab\)$"):
        ...

def test_summary_sink_needs_a_filter_when_the_home_wiki_has_one(tmp_path):
    with pytest.raises(ConfigError, match=r"^\[\[sink\]\] 'team': the home wiki 'wiki' takes only the areas ai, homelab; give this sink a tags filter within them$"):
        ...

def test_summary_sink_include_untagged_needs_it_at_home(tmp_path): ...   # message as for wikis

def test_chat_sink_is_free_of_the_home_wikis_areas(tmp_path):
    # content absent or "chat": a filter outside the home wiki's areas loads fine
    ...

def test_summary_sink_needs_a_bank_of_its_own(tmp_path):
    # an auto chat sink "main" and a summary sink "team" on the same bank, either order
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': same provider and bank as 'main'; a sink with content = "summary" needs a bank of its own$"""):
        ...

def test_summary_sink_takes_no_async_sources(tmp_path):
    with pytest.raises(ConfigError, match=r"""^\[\[sink\]\] 'team': async_sources is not used with content = "summary" \(a summary is sent synchronously\)$"""):
        ...
```

The manual-bank message (`… a sink with approval = "manual" needs a bank of its own`) stays word for word where no summary sink is involved. Where both reasons apply, the summary message comes first.

The wiki messages of the existing coverage tests stay word for word ("give this wiki a tags filter within them").

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_config.py -k "content or summary"`
Expected: FAIL

- [ ] **Step 3: Implement**

- `CONTENTS`, `SinkConfig.content`, the key.
- In `_parse_sink`: where given, `content` must be one of `CONTENTS`, else the message from the
  test, with the choices taken from `CONTENTS`.
- In `_check_wikis` (kept under its name, docstring extended), the summary sinks
  (`provider == "hindsight"` and `content == "summary"`) count as copiers of the home wiki:
  - with summary sinks but no wiki: the error above;
  - the coverage loop runs over the other wikis and the summary sinks (`this wiki` / `this sink`
    by provider);
  - the early `return` for fewer than two wikis must not skip summary sinks: with one wiki, that
    wiki is the home wiki.
- In `_parse_sink`: `async_sources` together with `content = "summary"` gives the message from
  the test.
- In the bank check of `load_config`: two sinks of one provider and bank where one has
  `content == "summary"` give the summary message; otherwise the manual one, as today.
- Add `content` to `_SINK_VALID`.
- Extend the `load_config` docstring.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add spine/config.py tests/test_config.py
git commit -m "feat(config): content = \"chat\" | \"summary\" for a Hindsight sink; a summary sink needs the home wiki, a bank of its own and lies within the home wiki's areas"
```

---

### Task 3: `HindsightSummarySink`: ein Dokument je Chat aus der eigenen Wiki

**Files:**
- Modify: `spine/wiki/chatfile.py` (`chat_file_body`, `home_chat_file` hierher)
- Modify: `spine/sink/preconditions.py` (`HomeWikiCurrent` hierher)
- Modify: `spine/sink/wiki.py` (nutzt beide aus ihrem neuen Ort; `_home_chat_file`/`HomeWikiCurrent` dort entfernt)
- Modify: `spine/sink/render.py` (`summary_context`)
- Modify: `spine/sink/hindsight.py` (`HindsightSummarySink`)
- Modify: `spine/sink/__init__.py` (`_build_hindsight`, ResolvedSink-Docstring)
- Modify: `spine/wiring.py` (`_resolve`: `home` auch für den Summary-Sink; `sink_for`: Repo der eigenen Wiki prüfen), `spine/cli.py` (Import von `HomeWikiCurrent`)
- Modify: `spine/sink/base.py` (Doku der optionalen Hooks ~Z. 25–52: `render_chat` gibt es schon; neu `delivered()`, `outdated()` und das Attribut `home`, das `runner_for` liest)
- Modify: `README.md` (~Z. 69–73: was welches Modul enthält: preconditions.py jetzt mit `HomeWikiCurrent`, render.py mit `summary_context`, hindsight.py mit dem Summary-Sink, wiki.py ohne `HomeWikiCurrent`), `docs/architecture.md` (~Z. 327–331 `requires` des Summary-Sinks; ~Z. 424–428 der `context` eines Summary-Dokuments; ~Z. 187/246 wo `HomeWikiCurrent` erwähnt ist), `docs/extending.md` (~Z. 107–130, die optionalen Hooks)
- Test: `tests/helpers.py` oder `tests/cli_helpers.py` (neuer Bank-Fake, s. Step 1), `tests/test_sink_hindsight.py`, `tests/test_wiki_chatfile.py`, `tests/test_sink_render.py`, `tests/test_sink_wiki_home.py`, `tests/test_sink_runner.py` (Importe), `tests/test_cli_wiki.py` (Ende-zu-Ende über `spine sync`, `delete`, `reject`, neben den Mehrere-Wikis-Tests mit `_wiki_setup` ~Z. 64 und `_two_wikis` ~Z. 1213)

**Interfaces:**
- Consumes: `SinkConfig.content` (Task 2).
- Produces:
  - `chat_file_body(text: str) -> str` in `spine/wiki/chatfile.py`
  - `home_chat_file(home: Path, document_id: str, events: list[Event]) -> tuple[str | None, str | None]` in `spine/wiki/chatfile.py` (verbatim the old `_home_chat_file`)
  - `HomeWikiCurrent(log: EventLog, home: Path)` in `spine/sink/preconditions.py` (verbatim)
  - `summary_context(author: str | None, title: str | None) -> str` in `spine/sink/render.py`
  - `class HindsightSummarySink(HindsightSink)` in `spine/sink/hindsight.py` with
    - `__init__(self, base_url: str, bank: str, *, home: str | Path, **kwargs)`: the keywords
      (`api_key`, `timeout`, `author`) go to `super().__init__`, so their defaults stay in one
      place. The attribute `home: Path`.
    - `requires = frozenset({"summary"})`
    - `render_chat(self, document_id: str, events: list[Event], tags: tuple[str, ...] = ()) -> list[SinkDocument]`
    - `delete(self, document_ids: list[str]) -> None`
    - `delivered(self) -> dict[str, str]`: `{chat document_id: content_hash}` of the bank's
      summary documents (ids ending in `SUMMARY_SUFFIX`, the suffix cut off); every other
      document is left out
    - `outdated(self, doc: SinkDocument, content_hash: str) -> bool`
  - `SUMMARY_SUFFIX = "#summary"` in `spine/sink/hindsight.py`
  - Task 4 uses `delivered` and `outdated`; Task 5 uses the attribute `home`.

- [ ] **Step 1: Write the failing tests**

**First, a fake bank for the tests.** `capture_posts` (`tests/helpers.py:79`) reads every
request body as JSON, so it breaks on a GET. The CLI tests need a bank that answers all requests
of the sink. Put an in-memory fake into `tests/cli_helpers.py`, installed with `monkeypatch` on
`hindsight.urllib.request.urlopen`, keyed by bank:
- POST `…/memories` stores `content`, its SHA-256 and the item, and records the call;
- GET `…/documents?limit&offset` answers with pages
  `{"items": [{"id", "content_hash"}], "total"}`;
- GET `…/documents/<id>` answers with `{"original_text"}`, or 404;
- DELETE `…/documents/<id>` removes it (404 if absent);
- GET `…/operations` answers with an empty page;
- a bank without any POST yet answers 404 to every GET, as Hindsight does.

Tasks 4 and 5 use the same fake.

`tests/test_wiki_chatfile.py`:

```python
def test_chat_file_body_is_the_text_after_the_front_matter_normalised():
    text = '---\r\nchat_id: "x:1"\r\n---\r\n\r\n# Titel\r\n\r\nText  \r\n\r\n'
    assert chat_file_body(text) == "# Titel\n\nText\n"

def test_chat_file_body_refuses_a_file_without_front_matter():
    with pytest.raises(FrontMatterError):
        chat_file_body("# no front matter\n")
```

`tests/test_sink_render.py`:

```python
def test_summary_context_names_the_author_and_the_title():
    assert summary_context("Ada", "Caddy") == ('Summary of a conversation between Ada ("User") '
                                              'and an AI assistant: Caddy')
    assert summary_context(None, None) == "Summary of a conversation between a user and an AI assistant"
    assert summary_context(None, "Caddy").endswith("assistant: Caddy")
```

`tests/test_sink_hindsight.py` (home wiki = a tmp dir with a chat file written by `render_chat_file` or by hand; events via the existing helpers):

```python
def test_summary_render_chat_sends_the_home_files_body_once_per_chat(tmp_path):
    # a chat with two branches; the home wiki has its current chat file
    (doc,) = sink.render_chat("claude-chat:abc", events, ("garden",))
    assert doc == SinkDocument("claude-chat:abc#summary", chat_file_body(home_text),
                               summary_context(None, "the chat's title"),
                               max(e.ts for e in events), ("garden",))

def test_summary_render_chat_names_the_author_in_the_context(tmp_path): ...   # author="Ada"

@pytest.mark.parametrize("state", ["missing", "older", "unreadable"])
def test_summary_render_chat_raises_while_the_home_wiki_lacks_the_current_file(tmp_path, state):
    with pytest.raises(RuntimeError, match=r"^claude-chat:abc: "):
        sink.render_chat("claude-chat:abc", events)

def test_summary_render_chat_of_no_events_is_empty(tmp_path): ...

def test_summary_delete_removes_the_chats_summary_document_once(monkeypatch):
    # delete(["claude-chat:abc", "claude-chat:abc#0123456789abcdef"])
    #   -> one DELETE …/documents/claude-chat%3Aabc%23summary (and none for the branch ids)
    ...

def test_delivered_lists_the_summary_documents_with_their_hash_across_pages(monkeypatch):
    # pages of 100 (limit/offset in the query); the bank holds "x:1#summary", "x:1" (a
    # transcript) and "x:1#0123456789abcdef": returns {"x:1": <hash of x:1#summary>} only;
    # a None hash maps to ""
    ...

def test_delivered_stops_on_an_empty_page_when_total_is_stale(monkeypatch): ...

def test_delivered_of_a_bank_not_created_yet_is_empty(monkeypatch):
    # GET …/documents answers 404 {"detail": "Bank 'team' not found"}
    assert sink.delivered() == {}

@pytest.mark.parametrize("body", [b"<html>proxy</html>", b'{"items": "x", "total": 1}', b'{"items": []}'])
def test_delivered_fails_loud_on_unexpected_response(monkeypatch, body):
    with pytest.raises(RuntimeError, match=r"^cannot list the bank's documents: unexpected response$"):
        sink.delivered()

def test_delivered_fails_loud_on_http_error(monkeypatch):
    # 500 -> RuntimeError("cannot list the bank's documents: HTTP 500"), response closed
    ...

def test_outdated_is_false_for_the_same_hash_without_a_request(monkeypatch):
    assert sink.outdated(doc, hashlib.sha256(doc.content.encode()).hexdigest()) is False
    assert requests == []

def test_outdated_compares_original_text_when_hash_differs(monkeypatch):
    # GET …/documents/<quoted id> returns {"original_text": doc.content.rstrip("\n")}
    assert sink.outdated(doc, "other") is False
    # and with another text:
    assert sink.outdated(doc, "other") is True

def test_outdated_is_true_for_a_document_gone_meanwhile(monkeypatch): ...   # GET 404 -> True

def test_builder_builds_the_summary_sink_for_content_summary():
    resolved = ResolvedSink(SinkConfig(name="team", provider="hindsight", base_url="http://h",
                                       bank="team", content="summary"),
                            author="Ada", home=SinkConfig(name="wiki", provider="wiki", repo="/w"))
    sink = SINK_BUILDERS["hindsight"](resolved, {})
    assert isinstance(sink, HindsightSummarySink) and sink.home == Path("/w")
    # and content None / "chat" -> plain HindsightSink (not the subclass)
```

`tests/test_cli_wiki.py` (with the fake bank, and a home wiki written by a real `spine sync` of the wiki sink, as the several-wikis tests there do):
- `test_sync_summary_sink_delivers_the_home_files_after_the_home_wiki`: one `sync` with both
  sinks, the summary sink listed first in `spine.toml`. The home wiki runs first anyway. The
  summary sink then posts one item per chat with `document_id` = `<chat id>#summary` and
  `content` = body.
  The ` synced=` part of the line comes with Task 4.
- `test_sync_summary_sink_waits_for_the_home_wiki`: home wiki not run (`--sink team` only) →
  `deferred`, warning `… wait for the home wiki …`.
- `test_summary_sink_without_a_home_repo_is_skipped`: home `repo` missing → `sink 'team': the home
  wiki 'wiki': wiki repo … does not exist …`, rc 2, the other sinks run.
- `test_delete_and_reject_remove_the_summary_document`: `spine delete <id> --yes` and
  `spine reject <id> --sink team` send exactly one DELETE `…/documents/<chat id>#summary`
  (encoded) to the team bank.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_wiki_chatfile.py tests/test_sink_render.py tests/test_sink_hindsight.py tests/test_cli_wiki.py -k "summary or chat_file_body or delivered or outdated"`
Expected: FAIL (ImportError / AttributeError)

- [ ] **Step 3: Implement**

- **Move first:** `_home_chat_file` → `chatfile.home_chat_file`, `HomeWikiCurrent` →
  `preconditions.py`; adjust the imports. Then run the whole suite: green before anything new.
- **`chat_file_body`:** uses `front_matter_end`. Raises FrontMatterError like `_front_matter`
  does.
- **`HindsightSummarySink.render_chat`:** see "Weitere Festlegungen". Raises
  `RuntimeError(f"{document_id}: {reason}")` with the reason of `home_chat_file`.
- **`delete`:** maps every id to the part before the first `#` plus `SUMMARY_SUFFIX`, each once
  in the given order, and hands those to `super().delete` (which keeps the check for open
  operations).
- **`render_chat`'s `document_id`** is `document_id + SUMMARY_SUFFIX`.
- **`delivered`:**
  - pages `GET {documents_url}?limit=100&offset=N` (constant `_DOCUMENTS_PAGE = 100`) as
    `_open_operations_for` does, with the same strictness: `items` a list of dicts each with a
    string `id`, `total` an int;
  - an empty page ends;
  - a 404 (Hindsight creates a bank on its first retain) is `{}`;
  - any other HTTP error closes the response and raises
    `RuntimeError(f"cannot list the bank's documents: HTTP {code}")`;
  - anything else raises `…: unexpected response`.
- **`outdated`:** see "Weitere Festlegungen". The GET goes to `{documents_url}/{quote(id,
  safe='')}`; a 404 is True; another HTTP error raises
  `RuntimeError(f"cannot read {id} from the bank: HTTP {code}")`; a missing or non-string
  `original_text` is True.
- **Requests:** factor the `Request` + Authorization lines (already three places, two more come)
  into one private helper (`_request(url, method="GET", body=None) -> urllib.request.Request`).
  `upsert` keeps its request exactly; the existing tests pin it.
- **`_build_hindsight`:** `HindsightSummarySink(c.base_url, c.bank, home=resolved.home.repo,
  **_given(...))` when `c.content == "summary"`, else `HindsightSink` as before.
- **`_resolve`:** `home = home_wiki(cfg)` also for `provider == "hindsight"` with
  `config.content == "summary"`. Docstring.
- **`sink_for`:** for a summary sink with `enrich_store`, `check_repo(resolved.home.repo)`; on
  `WikiRepoError`, `f"sink {name!r}: the home wiki {home.name!r}: {exc}"`. Factor it with the
  identical check in `_prepare_wiki` into one helper (`_check_home(resolved) -> str | None`).
- **`runner_for`** needs no change: `getattr(built, "home", None)` already gives the summary sink
  `HomeWikiCurrent`. Mention it in its docstring.
- **Docs:** see Files. Describe only what this task built; the correction pass comes in Task 4,
  the user docs in Task 5.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/chatfile.py spine/sink/preconditions.py spine/sink/wiki.py spine/sink/render.py spine/sink/hindsight.py spine/sink/__init__.py spine/sink/base.py spine/wiring.py spine/cli.py README.md docs/architecture.md docs/extending.md tests/cli_helpers.py tests/test_wiki_chatfile.py tests/test_sink_render.py tests/test_sink_hindsight.py tests/test_sink_wiki_home.py tests/test_sink_runner.py tests/test_cli_wiki.py
git commit -m "feat(hindsight): content = \"summary\" sends one document per chat, the home wiki's chat file without its front matter"
```

(Add `tests/helpers.py` instead of or besides `tests/cli_helpers.py` if the fake lands there.)

---

### Task 4: Abgleich mit der eigenen Wiki am Laufende (`synced`)

**Files:**
- Modify: `spine/sink/runner.py` (`SyncSummary.n_synced`, `SinkRunner._sync_delivered`, Aufruf in `sync`)
- Modify: `spine/cli.py` (`_cmd_sync`: ` synced=<n>`)
- Modify: `docs/architecture.md` (Sync-Schritte ~Z. 209–219: der Abgleich nach dem Cursor, vor `finish`)
- Test: `tests/test_sink_runner.py`, `tests/test_cli_wiki.py` (Ende-zu-Ende mit dem Bank-Fake), `tests/test_cli.py` (die Schlüssel eines Laufeintrags, ~Z. 1524–1527)

**Interfaces:**
- Consumes: `HindsightSummarySink.delivered() -> dict[str, str]`,
  `HindsightSummarySink.outdated(doc, content_hash) -> bool` (Task 3).
- Produces: `SyncSummary.n_synced: int | None = None` (None: the sink does not sync from the home
  wiki); in the run record as `n_synced`.

- [ ] **Step 1: Write the failing tests**

`tests/test_sink_runner.py`. Use a fake sink with `render_chat`, `delivered` (a dict) and
`outdated` (compares against a dict "bank" of stored texts); `upsert` writes into the bank and
updates the hash. Chats via the existing log helpers.

```python
def test_sync_delivered_resends_a_chat_whose_document_differs(...):
    # chat delivered last run (cursor past it); its rendered text now differs from the bank's
    s = runner.sync()
    assert s.n_synced == 1 and s.n_items == 0 and bank["x:1"] == new_text

def test_sync_delivered_leaves_equal_documents_alone(...): ...                 # n_synced == 0, no upsert

def test_sync_delivered_skips_documents_this_ssot_does_not_know(...):
    # the bank also holds "claude-chat:colleague" (no events here): no render, no outdated call
    ...

def test_sync_delivered_never_sends_an_unapproved_state(...):
    # approval = "manual"; the chat was approved and delivered. It grows; one sync sees the
    # growth (unapproved: off the retry list, cursor past it). Then the rendered text changes
    # (the home file is the new state) and a second sync runs: nothing is sent, n_synced == 0.
    # Mutation check: without the gate check in _sync_delivered this test must fail.
    ...

def test_sync_delivered_skips_what_this_run_handled(...):
    # a chat delivered in this run's loop is not compared again (one upsert in all)
    ...

def test_sync_delivered_counts_a_failing_chat_as_failed_and_retries_it(...):
    # outdated raises RuntimeError("boom") -> failed == [(id, "boom")], on the retry list
    ...

def test_sync_reports_a_listing_failure_as_finish_failed(...):
    # delivered raises RuntimeError("cannot list the bank's documents: HTTP 500")
    s = runner.sync()
    assert s.finish_error == "cannot sync from the home wiki: cannot list the bank's documents: HTTP 500"
    assert cursor advanced and the loop's deliveries kept

def test_sync_reports_a_network_error_of_the_listing_as_finish_failed(...):
    # delivered raises urllib.error.URLError("refused"): finish_error set, no exception escapes

def test_a_resend_counts_as_pushed_for_the_waiting_warning(...):
    # one chat deferred, nothing delivered, one chat re-sent: no "none were pushed" warning

def test_sync_of_a_sink_without_delivered_has_no_n_synced(...):
    assert runner.sync().n_synced is None
```

`tests/test_cli_wiki.py`, end to end with the fake bank of Task 3:

```python
def test_sync_before_any_approval_is_quiet(tmp_path, monkeypatch):
    # approval = "manual", nothing approved, the bank does not exist yet (404): rc 0,
    # the team line ends with " synced=0", no FINISH FAILED

def test_a_correction_in_the_home_wiki_replaces_the_summary_document(tmp_path, monkeypatch):
    # sync (home + team) -> team posts the chat; edit the home chat file's summary by hand;
    # sync again -> exactly one POST with the edited body; the line ends with " synced=1"
    # a third sync -> no POST, " synced=0"

def test_sync_delivered_does_not_resend_a_crlf_home_file(tmp_path, monkeypatch):
    # the home chat file rewritten with CRLF line ends and blank lines at its end (inner lines
    # unchanged): the next two syncs post nothing (the body is normalised; hash equal)
```

And the run record of a summary sink has `n_synced` (an int). Every other sink's record has
`n_synced: None`; update the test that pins the record's keys.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_sink_runner.py tests/test_cli_wiki.py -k "synced or delivered or correction or approval_is_quiet or resend"`
Expected: FAIL

- [ ] **Step 3: Implement**

- `SyncSummary.n_synced: int | None = None` with a comment.
- `SinkRunner._sync_delivered(self, summary: SyncSummary, handled: set[str]) -> None`, called in
  `sync` after `self.cursor.set(...)` and before the `finish` hook, with `handled=set(ordered)`.
  The steps are in "Weitere Festlegungen":
  - IDs in sorted order;
  - an item is sent again when `self.sink.outdated(item, stored[document_id])` (the hashes of
    `delivered()` are keyed by chat id);
  - `n_synced` counts chats with at least one item sent again;
  - per-chat exceptions as in the delivery loop (`n_failed`, `failed`, `pending_add`);
  - `upsert(item, async_=False)`: a summary sink has no `async_sources` (Task 2).
- The listing (`delivered()`) is wrapped in `except Exception`, as the finish hook is; a failure
  sets `finish_error` and ends the pass.
- The deferred warnings: `if summary.n_deferred and summary.n_items == 0 and not summary.n_synced`.
- `_cmd_sync`: append `f" synced={summary.n_synced}"` to the summary line when it is not None.
- Docstrings: `SinkRunner.sync`, `SyncSummary`. `docs/architecture.md`: the correction pass as a
  step of `sync`.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add spine/sink/runner.py spine/cli.py docs/architecture.md tests/test_sink_runner.py tests/test_cli_wiki.py tests/test_cli.py
git commit -m "feat(hindsight): a summary sink syncs its documents with the home wiki at the end of every run (synced=)"
```

---

### Task 5: Freigabe-Anzeige, Doku, Spec

**Files:**
- Modify: `spine/cli.py:544-590` (`_show_chat`)
- Modify: `docs/sinks.md` (neuer Abschnitt), `docs/wiki.md` („Several wikis“: auch ein Summary-Sink kopiert aus der eigenen Wiki), `spine.toml.example` (Team-Bank-Beispiel), `README.md` (nur falls dort Hindsight-Schlüssel aufgezählt sind: `grep -n "with_author" README.md`), `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (§6: Umgesetzt und entschieden)
- Test: `tests/test_cli_approvals.py`

**Interfaces:**
- Consumes: `HindsightSummarySink.home` (Task 3), `EnrichmentCurrent.store` (exists).

- [ ] **Step 1: Write the failing tests**

```python
def test_show_of_a_summary_sink_prints_the_document_it_would_get(...):
    # approval = "manual", content = "summary", home wiki has the chat file
    out = run("approvals", "--sink", "team", "--show", ID)
    assert out == (f"=== {ID} ===\ncontext: {summary_context('Ada', TITLE)}\n"
                   f"timestamp: {TS}\ntags: garden\n\n{BODY}")

def test_show_of_a_summary_sink_names_the_enrichment_while_it_waits(...):
    # no enrichment -> "(waiting for the enrichment: <id>: no enrichment to write)"
    # stale enrichment -> "(waiting for the enrichment: <id>: the stored enrichment is not current)"

def test_show_of_a_summary_sink_names_the_home_wiki_while_it_waits(...):
    # enrichment current, no home file -> "(waiting for the home wiki: <id>: no chat file in the home wiki yet)"

def test_approve_for_a_summary_sink_marks_a_chat_that_waits_for_the_home_wiki(...):
    # "approved <id>  <title>  (waits for the home wiki)"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_cli_approvals.py -k summary`
Expected: the enrichment case fails (`HindsightSummarySink` has no `enrichment_of`)

- [ ] **Step 3: Implement**

`_show_chat` reads the stored enrichment for the "waiting for the enrichment" case from the
runner's `EnrichmentCurrent` precondition (`store.get`), not from `runner.sink.enrichment_of`.
That way it works for every sink with a `home`. Docstring.

Docs:
- **`docs/sinks.md`**, a section "What a Hindsight sink gets: `content`" (link it where
  `with_author` and the team bank are described):
  - `chat` (default): one transcript per branch.
  - `summary`: one document per chat, with the id `<chat id>#summary`. Its content is the home
    wiki's chat file without the front matter. The context is `Summary of a conversation between <author> ("User") and an AI
    assistant: <title>` (without `with_author`: "a user"). The rest: its timestamp, its areas as
    tags.
  - Errors when `spine.toml` is loaded: it needs a wiki sink (the home wiki), a bank of its own
    and no `async_sources`, and it lies within the home wiki's areas.
  - Errors of the run: without `[enrich]`, sync skips it (`sink '<name>': needs summary from the
    enrichment but no [enrich] is configured (non-LLM mode)`, rc 2); with a missing home repo
    too.
  - It waits for the home wiki's file (deferred, warning).
  - The home wiki runs first.
  - At the end of every run it replaces the document of every delivered chat whose chat file in
    the home wiki changed: `synced=<n>` on the summary line, no new approval (as for the other
    wikis). A failing listing is `FINISH FAILED: cannot sync from the home wiki: …`, rc 2.
  - `spine delete` and `spine reject` remove the chat's document.
  - `approvals --show` prints exactly that document.
  - Switching an existing bank from `chat` to `summary` keeps its transcripts and adds a summary
    only for chats that change afterwards (the bank's cursor is past the others). Use a new bank.
  - Why `summary`, in two sentences, with a link to the note: less noise and exactly the text
    approved; but less explanatory knowledge, and Hindsight's own advice is to retain the richest
    form. So it suits a team bank, while your own bank keeps `chat`.
- **`docs/wiki.md`** "Several wikis": one sentence that a Hindsight sink with
  `content = "summary"` copies from the home wiki as well (link).
- **`spine.toml.example`**: in the team bank example,
  `# content   = "summary"                 # one document per chat: the home wiki's summary (default "chat": the transcripts)`.
- **Spec §6**, in the Team-Hindsight paragraph after the T paragraph: "Umgesetzt (2026-11-14)",
  in two or three lines: `summary` with the corrections, `chat` remains the default, no mixed
  form, the note. At "Sprache je Wiki": implemented, `language` at the wiki's `[[sink]]`.

- [ ] **Step 4: Run the tests**

Run: `python3 -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add spine/cli.py tests/test_cli_approvals.py docs/sinks.md docs/wiki.md spine.toml.example docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md
git commit -m "docs: content = \"summary\" for a Hindsight sink; approvals --show names the enrichment for every sink with a home wiki"
```

(`README.md` nur, wenn er geändert wurde.)

---

### Task 6: Abschlusstest gegen echte Daten und eine Wegwerf-Bank auf dem Mini

Läuft auf dem Laptop. Echte Daten nur als Kopien aus `~/m1-gate/abschluss-stufe4`. Hindsight auf
dem Mini (`http://192.0.2.10:30007`), nur die neue Bank `v2sum_gate_test`, nie `knowledge`.
Den Token liest der Lauf aus `~/m1-gate/.token` in eine Variable; er erscheint nie in Ausgabe,
Log oder Bericht. Das LLM von `[enrich]` wird höchstens zweimal gerufen (eine Seite in Englisch,
dazu eine Reserve). Alle Befehle setzen `SSL_CERT_FILE=/etc/ssl/cert.pem`. Der Bericht kommt in
den Notizordner der Session (`…/side-session-notes/local_079368fa-…/summary-gate-report.md`), mit
rc, erster Zeile und Kernzahlen je Schritt.

- [ ] **Step 1: Suite** im Worktree: `python3 -m pytest -q` → alle grün; die Zahl notieren.
- [ ] **Step 2: Aufbau**
  - `R=~/m1-gate/summary-gate`, frisch, Modus 700.
  - Den Code per `git archive HEAD` nach `$R/code`; `spine.__file__` liegt unter `$R/code`.
  - `sqlite3 "file:…/abschluss-stufe4/ab.db?immutable=1" ".backup $R/sg.db"`.
  - `home` als `git clone --no-hardlinks …/abschluss-stufe4/home $R/home`; danach
    `git -C $R/home remote remove origin`.
  - `$R/spine.toml`, Modus 600:
    - `[enrich]` aus `…/abschluss-stufe4/spine.toml` übernommen;
    - `author = "tcgoellnitz"`;
    - `[[sink]] home`: wiki, `repo = "home"`, `home = true`, `maintain_pages = false`. Ihr
      Cursor beginnt bei 0; mit Seitenpflege falteten die Läufe alle zurückliegenden Seiten
      über das LLM.
    - `[[sink]] team`: hindsight auf `v2sum_gate_test`, `approval = "manual"`,
      `with_author = true`, `content = "summary"`, `tags = ["garden", "homelab"]`.
  - Vorher bestätigen: `GET …/banks/v2sum_gate_test/documents` gibt 404 („not found“). Die
    Bankliste (`GET /v1/default/banks`) für Step 10 festhalten.
  - **Erster `sync` vor jeder Freigabe:** rc 0; `team` gibt ` synced=0` und meldet `unapproved`;
    kein `FINISH FAILED` (die Bank gibt es noch nicht). `home` macht `page_calls` gar nicht erst
    (`maintain_pages = false`).
- [ ] **Step 3: Konfigurationsfehler**, je rc 2 und genau eine Zeile:
  - `content = "summary"` ohne Wiki-Sink;
  - `content = "sumary"`;
  - `language = ""` an der Wiki;
  - Summary-Sink mit `tags = ["medai"]`, während die eigene Wiki den Filter `["garden"]` hat;
  - Summary-Sink mit `async_sources = ["claude-chat"]`;
  - ein Chat-Sink auf derselben Bank wie der Summary-Sink.
  Die Texte wie in Task 2.
- [ ] **Step 4: Freigabe**
  - `approvals --sink team` listet offene Chats; daraus zwei aus `garden` als G1 und G2 wählen.
    Die eigene Wiki muss deren aktuelle Chat-Datei haben (sonst andere wählen).
  - `--show G1` gibt `context: Summary of a conversation between tcgoellnitz ("User") and an AI
    assistant: …`, dann den Rumpf ohne `---`.
  - `approve G1 G2` gibt `next sync delivers 2 chat(s) to team`.
- [ ] **Step 5: Zustellung**
  - `sync`: `team` gibt `items=2 … synced=0`, rc 0.
  - `GET …/documents` listet genau `<G1>#summary` und `<G2>#summary`.
  - Die Einträge **der Liste** tragen `content_hash`, je SHA-256 des Rumpfs, wie ihn `--show`
    zeigt. Fehlte er in der Liste, liefe jeder Lauf über GETs je Dokument: Befund melden.
  - `memory_unit_count` ist > 0 (synchron eingelesen).
- [ ] **Step 6: Korrektur**
  - In `$R/home` an die Zusammenfassung von G1 einen sachlichen Satz anhängen, etwa „Die
    Pflanze steht seit Oktober im Topf mit 30 cm Durchmesser (Kennung K-4712).“, und committen.
  - `sync`: `team` gibt `items=0 … synced=1`.
  - `GET …/documents/<G1>#summary` (kodiert) hat einen `original_text` mit `K-4712`.
  - Ein Recall in der Bank nach dem Satz dient nur der Information, nicht als Tor: Die Extraktion
    `concise` darf ihn weglassen.
  - Zweiter `sync`: `synced=0`, und `updated_at` von G1 bleibt gleich.
- [ ] **Step 7: Entfernen**
  - `reject G2 --sink team` gibt `rejected <G2>: removed from team`; G2 liefert danach 404.
  - `delete G1 --sink team --yes` gibt `team: deleted`; G1 liefert 404.
  - `stats` zeigt `count` um die Events von G1 verringert.
- [ ] **Step 8: Sprache je Wiki**
  - In einer zweiten Kopie (`$R/home-en`, Klon wie oben) mit eigener `$R/en.toml`: dieselbe
    `[enrich]`, eine Wiki `home-en` mit `language = "English"` und einem englischen
    `page_template` (Kopie von `spine/wiki/templates/page.md` mit englischen Überschriften).
  - Vorher in `$R/home-en/_meta/review.md` prüfen, dass keine Seite zurückliegt; sonst faltete
    `regen` auch diese.
  - `spine wiki regen --sink home-en <topic>` für ein Thema mit 2–4 Chats ohne G1 (wie
    `pick_topic.py` in `abschluss-stufe4`; G1 ist seit Step 7 aus `sg.db` gelöscht).
  - Erwartet: rc 0, `page_calls=1`; Übersicht und Abschnitte der Seite sind englisch. Bei
    `page_calls > 2` abbrechen und melden.
  - Gegenprobe: dieselbe Seite in `$R/home` (ohne `language`) bleibt deutsch (aus dem Bestand,
    ohne LLM-Aufruf).
- [ ] **Step 9: Geheimnisse und Tracebacks:** Logs und Bericht auf Token, `api_key` und
  `Traceback` durchsuchen. Erwartet: nichts gefunden.
- [ ] **Step 10: Aufräumen**
  - `DELETE …/banks/v2sum_gate_test`; die Bankliste ist danach gleich der aus Step 2.
  - Den `api_key` aus `$R/spine.toml` und `$R/en.toml` entfernen. `$R` bleibt liegen (Modus 700)
    und wird im Bericht genannt.
  - Nichts im Worktree ändern außer dem Bericht im Notizordner.

---

## Abschluss

Nach Task 6 kommt ein Gesamt-Review des Zweigs (Opus), dann eine Fix-Welle. Danach legt der
Controller dem Nutzer vor: Commits, Testzahl, Bericht des Abschlusstests. Gemergt oder gepusht
wird nur mit dessen OK.
