# Fragen des Nutzers in der Zusammenfassung: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jede Zusammenfassung hält fest, was der Nutzer in dem Chat wissen wollte, und zeigt es in der Chat-Datei.

**Architecture:** Ein neues Pflichtfeld `user_questions` (Liste von Strings) im Ergebnis der Anreicherung, erklärt in den ausgelieferten Prompts, und ein neuer Abschnitt in der Chat-Vorlage. `ENRICH_VERSION` steigt, damit alle Chats einmal neu zusammengefasst werden.

**Tech Stack:** Python ≥ 3.14, uv, pytest, ruff; nur die Standardbibliothek im Kern.

**Spec:** „Teil 1: Spine, Neues Feld“ in Dr.Thimbles `docs/superpowers/specs/2026-12-26-colliculus-design.md` (Repo `drthimble`). Die zweite Hälfte von Teil 1, die Quelle für Antworten aus dem Browser, gehört zum Plan der App.

## Global Constraints

- Feldname `user_questions`, null bis drei Sätze, Platzhalter `$user_questions`, Abschnitt „Fragen des Nutzers“ (de) und „User questions“ (en).
- Das Feld steht überall direkt nach `summary`: im Schema, im gespeicherten Ergebnis und in der Chat-Datei.
- `ENRICH_VERSION = 8`, `SCHEMA_VERSION = 3`. Der einmalige Neulauf aller Chats ist gewollt.
- Mehr als drei Fragen sind kein Fehler: Der Prompt begrenzt, der Code kappt nicht.
- Code, Doku, Changelog und Prompts auf Englisch, Zeilen bis 100 Zeichen. Keine privaten Beispiele: Das Repo wird öffentlich gespiegelt.
- Tests: `uv run --extra app --with pytest pytest -q`; Stil: `uvx ruff check`.

## Review Focus

1. Ein gespeichertes Ergebnis der Version 7 kennt das Feld nicht: `spine wiki rewrite` und `sync` überspringen den Chat, statt abzubrechen (Task 3).
2. Ein Chat aus reinen Arbeitsaufträgen: Die Liste ist leer, die Datei zeigt `—` (Task 3), das Modell erfindet nichts (Task 4).
3. Ein Modell liefert leere Strings: Es entsteht keine leere Listenzeile (Task 1).
4. Eine eigene `chat.md` ohne `$user_questions` bleibt gültig; der Abschnitt fehlt dann nur (Task 3).
5. Eine Themenseite nimmt eine Frage nicht als Tatsache (Task 2).

---

### Task 1: Das Feld im Ergebnis

**Files:**
- Modify: `spine/enrich/schema.py` (Konstanten, `validate_result`, `response_format`)
- Modify: `tests/enrich_helpers.py` (`valid_result`)
- Test: `tests/test_enrich_schema.py`

**Interfaces:**
- Produces: `result["user_questions"]: list[str]` nach `summary`; `ENRICH_VERSION = 8`; `SCHEMA_VERSION = 3`. `valid_result()` enthält `"user_questions": ["Where should the summaries live?"]` nach `summary`.

- [ ] **Step 1: Tests anpassen und ergänzen**

In `valid_result()` das Feld wie oben einfügen. In `test_valid_result_is_normalised_in_schema_order` die erwartete Reihenfolge um `"user_questions"` nach `"summary"` ergänzen und `SCHEMA_VERSION == 3` prüfen. Im Schema-Test neben `open_questions`:

```python
    assert props["user_questions"] == {"type": "array", "items": {"type": "string"}}
```

Neu:

```python
def test_user_questions_are_required_strings_without_blanks():
    data = valid_result()
    del data["user_questions"]
    _raises(data, "user_questions: missing")
    _raises(valid_result(user_questions="x"), "user_questions: must be a list")
    _raises(valid_result(user_questions=["ok", 3]), "user_questions[1]: must be a string")
    out = validate_result(valid_result(user_questions=["Is it worth it?", " \n", ""]), TAGS)
    assert out["user_questions"] == ["Is it worth it?"]
    assert validate_result(valid_result(user_questions=[]), TAGS)["user_questions"] == []
    four = ["a?", "b?", "c?", "d?"]     # the prompt asks for three at most; the code cuts nothing
    assert validate_result(valid_result(user_questions=four), TAGS)["user_questions"] == four
```

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q tests/test_enrich_schema.py`
Expected: FAIL, unter anderem `test_user_questions_are_required_strings_without_blanks`.

- [ ] **Step 3: Umsetzen**

`validate_result` übernimmt das Feld nach `summary` mit `_strings` und lässt leere Einträge weg; `response_format` bekommt `array(string())` an derselben Stelle. Beide Versionen erhöhen. Der Docstring von `validate_result` nennt die weggelassenen leeren Einträge.

- [ ] **Step 4: Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q tests/test_enrich_schema.py tests/test_enrich_enricher.py tests/test_enrich_runner.py tests/test_enrich_store.py`
Expected: PASS

- [ ] **Step 5: Commit** `feat(enrich): the user's questions as a field of the result`

---

### Task 2: Die Regeln in den Prompts

**Files:**
- Modify: `spine/enrich/prompts/enrich.md`, `spine/enrich/prompts/merge.md`, `spine/wiki/prompts/page.md`
- Test: `tests/test_enrich_enricher.py`

**Interfaces:**
- Consumes: Feldname `user_questions` aus Task 1.

- [ ] **Step 1: Test schreiben**

```python
def test_shipped_prompts_explain_the_questions():
    enrich, merge = (" ".join(path.read_text(encoding="utf-8").split())
                     for path in (DEFAULT_PROMPT, DEFAULT_MERGE_PROMPT))
    assert "- user_questions: what the user wanted to know in this chat, at most three" in enrich
    assert "- open_questions: what this chat leaves open for the user" in enrich
    assert "- user_questions: the questions of the whole chat, at most three" in merge
```

- [ ] **Step 2: Test laufen lassen**

Run: `uv run --extra app --with pytest pytest -q tests/test_enrich_enricher.py -k explain_the_questions`
Expected: FAIL (AssertionError)

- [ ] **Step 3: `enrich.md`**, nach der Regel „Previous summary“:

```
- user_questions: what the user wanted to know in this chat, at most three, the most lasting
  first. Each is one short question in $language that is understood without the chat. It names
  what the user was after, not the one product or case at hand: "Is there a better cordless drill
  for me by now?", not "Is model X better than model Y?". Stay close to the user's own words.
  Leave out work orders, debugging, how to operate a program, and what only the assistant asked.
  An empty list is a fine answer.
- open_questions: what this chat leaves open for the user, each as one sentence that is
  understood without the chat: a recommendation the user neither took up nor declined, a choice
  made only for now and what it waits for, a question nobody answered. Leave out the next steps
  of work that is simply going on. A recommendation the user did not react to is never a
  decision. An empty list is a fine answer.
```

- [ ] **Step 4: `merge.md`**, vor der Regel „decisions, state_changes, …“:

```
- user_questions: the questions of the whole chat, at most three, the most lasting first; make
  one of those that ask the same. Keep a question a later part answers: the field says what the
  user asked, not what is still open.
```

- [ ] **Step 5: `page.md`**: In der Aufzählung der Chat-Datei nach „summary“ „the user's questions“ ergänzen und danach den Satz: `The user's questions are context: a question is never a fact or a decision.`

- [ ] **Step 6: Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q tests -k "prompt or enricher or page"`
Expected: PASS

- [ ] **Step 7: Commit** `feat(enrich): rules for the user's questions and for open questions`

---

### Task 3: Der Abschnitt in der Chat-Datei

**Files:**
- Modify: `spine/wiki/chatfile.py` (`_PLACEHOLDERS`, Docstring von `load_chat_template`, `render_chat_file`)
- Modify: `spine/wiki/lang/de/chat.md`, `spine/wiki/lang/en/chat.md`
- Test: `tests/test_wiki_chatfile.py`, `tests/test_sink_wiki.py`

**Interfaces:**
- Consumes: `result["user_questions"]` aus Task 1.
- Produces: Platzhalter `$user_questions`; Abschnitte `## Fragen des Nutzers` und `## User questions` direkt nach der Zusammenfassung, eine Zeile `- …` je Frage, sonst `—`.

- [ ] **Step 1: Tests anpassen und ergänzen**

Im Volltext-Test nach der Zusammenfassung erwarten:

```python
        "## Fragen des Nutzers\n"
        "\n"
        "- Where should the summaries live?\n"
        "\n"
```

In `test_chat_template_errors` steht `$user_questions` in `allowed` nach `$summary`. In `test_list_items_stay_one_line` kommt `"user_questions": ["Is it\nworth it?"]` dazu, erwartet wird `"\n- Is it worth it?\n"`. `test_custom_template_is_used` bleibt unverändert: Seine Vorlage hat den Platzhalter nicht und muss gültig bleiben. Neu:

```python
def test_a_chat_without_user_questions_shows_a_dash(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    result = {**enrichment.result, "user_questions": []}
    cf = render_chat_file(dataclasses.replace(enrichment, result=result), events, _default(),
                          author=AUTHOR)
    assert "\n## Fragen des Nutzers\n\n—\n\n## Entscheidungen\n" in cf.text
```

In `tests/test_sink_wiki.py`, nach `test_rewrite_skips_a_grown_chat` und nach dessen Muster: `test_rewrite_skips_a_result_from_before_the_users_questions`. Ein Chat hat schon seine Datei; sein gespeichertes Ergebnis bekommt `ENRICH_VERSION - 1` und verliert den Schlüssel `user_questions`. `rewrite` zählt ihn als übersprungen, wirft nichts, und die Datei bleibt Byte für Byte gleich.

- [ ] **Step 2: Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q tests/test_wiki_chatfile.py tests/test_sink_wiki.py`
Expected: FAIL im Volltext-Test, in `test_chat_template_errors` und in `test_a_chat_without_user_questions_shows_a_dash`. Der Test zu `rewrite` darf schon bestehen: Er sichert vorhandenes Verhalten.

- [ ] **Step 3: Umsetzen**: Platzhalter nach `summary` in `_PLACEHOLDERS`, Ausgabe wie bei `open_questions`, Abschnitt in beiden Vorlagen.

- [ ] **Step 4: Tests laufen lassen**

Run: `uv run --extra app --with pytest pytest -q`
Expected: PASS, die ganze Suite. Weitere Tests, die eine Chat-Datei wörtlich erwarten, bekommen den Abschnitt.

- [ ] **Step 5: Commit** `feat(wiki): the user's questions in the chat file`

---

### Task 4: Probe an 30 echten Chats

Ein Wegwerf-Skript außerhalb des Repos (`colliculus-versuch/p_feld/probe.py`), nichts davon wird committet.

**Interfaces:**
- Consumes: `spine.cli._enrich_setup`, `spine.wiring.previous_summary`, `Enricher.enrich(events, previous=…)`.

- [ ] **Step 1: Skript schreiben.** Es kopiert `spine.db` mit der Backup-Funktion von `sqlite3` in einen Temp-Ordner und arbeitet nur auf der Kopie; Spines Instanz, Wikis und Sinks bleiben unberührt. Es nimmt die 17 Chats, die im Versuch hinter zwei bekannten wiederkehrenden Fragen standen (10 und 7), und 13 zufällige mit festem Seed. Jeder wird mit seiner bisherigen Zusammenfassung angereichert, höchstens drei gleichzeitig. Ausgabe je Chat: Titel, Datum, neue `user_questions`, `open_questions` alt und neu, Zahl der Entscheidungen und Verworfenen alt und neu, Token.

- [ ] **Step 2: Laufen lassen**

Run: `uv run --extra app python <Pfad>/probe.py`
Expected: 30 Ergebnisse, höchstens ein Fehlschlag.

- [ ] **Step 3: Auswerten.** Gut ist der Prompt, wenn
  - mindestens 14 der 17 bekannten Chats eine Frage haben, die im Kern die wiederkehrende ist;
  - keine Frage ein Arbeitsauftrag, eine Fehlersuche oder eine Bedienfrage ist, höchstens zwei Ausreißer;
  - Entscheidungen und Verworfenes in der Summe nicht um mehr als ein Drittel abweichen.

  Sonst nur den Prompt ändern und wiederholen, höchstens dreimal, danach mit dem Befund zum Nutzer.

- [ ] **Step 4: Dem Nutzer die 30 Ergebnisse zeigen und auf sein Ja warten.** Erst danach Task 5.

- [ ] **Step 5: Commit**, falls sich der Prompt geändert hat: `fix(enrich): sharpen the rules for the user's questions`

---

### Task 5: Doku und Changelog

**Files:**
- Modify: `docs/enrichment.md` (Aufzählung der Felder am Anfang), `docs/architecture.md` (dieselbe im Abschnitt „Enrichment“), `docs/wiki-pages.md` (Platzhalter der Chat-Vorlage), `CHANGELOG.md` („Unreleased“)

- [ ] **Step 1: Doku ergänzen.** In den Aufzählungen „the user's questions“ nach der Zusammenfassung, in `wiki-pages.md` `$user_questions` nach `$summary`.

- [ ] **Step 2: Changelog**, oben unter „Unreleased“:

```
- **Every chat is summarized once more.** The summary has a new field, the user's questions: what
  you wanted to know in the chat, shown in the chat file as "User questions". The next run with
  the language model therefore sends every chat to it again, at the cost of a full run. In the
  app, best start it yourself right after the update: **Redo every summary** (under Processing)
  also rewrites the chat files. On the command line: `spine enrich`, `spine wiki rewrite`,
  `spine sync`. Your corrections go along as the previous summary.
- The prompt now says what belongs into the open questions of a chat.
- With prompt files of your own (`[enrich] prompt`, `merge_prompt`), copy the rules for
  `user_questions` and `open_questions` from the shipped ones. With a language pack of your own,
  add `$user_questions` to its `chat.md`; without it the section is missing.
```

- [ ] **Step 3: Alles prüfen**

Run: `uv run --extra app --with pytest pytest -q && uvx ruff check`
Expected: PASS und `All checks passed!`

- [ ] **Step 4: Commit** `docs: the user's questions, and the full run they need`

## Danach

Mergen, Version und Release entscheidet der Nutzer. Nach dem Update startet er **Alles neu zusammenfassen** selbst; an einer Instanz mit rund 1.050 Chats brauchten die bisherigen Zusammenfassungen zusammen 11,3 Mio. Token Eingabe und 1,5 Stunden Modellzeit. Danach folgt der Plan für die App.
