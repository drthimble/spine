# Mehrsprachigkeit der App (Englisch, Deutsch) – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die App zeigt ihre ganze Oberfläche auf Englisch (Basis) oder Deutsch und deutet Kernmeldungen nur noch
über stabile Codes.

**Architecture:** Der Kern bekommt `spine/messages.py` (Code → englischer Text, `Message`); unter
`SPINE_MESSAGES=json` schreibt die CLI zu jeder codierten Meldung eine zusätzliche Zeile `MESSAGE_LINE + JSON`. Die
App bekommt `spine_app/i18n/` mit zwei TOML-Katalogen und `t()`, wählt die Sprache per Cookie bzw.
`Accept-Language` und übersetzt Seiten und Kerncodes.

**Tech Stack:** Python 3.11+, Flask/Jinja, `tomllib`, pytest. Keine neue Abhängigkeit.

**Spec:** [`docs/superpowers/specs/2026-11-18-v2-mehrsprachigkeit-design.md`](../specs/2026-11-18-v2-mehrsprachigkeit-design.md)

## Global Constraints

- Keine neue Abhängigkeit, kein Kompilierschritt.
- `en.toml` ist die Referenz; `de.toml` hat genau dieselben Schlüssel mit denselben Platzhaltern.
- Ohne Cookie und ohne passendes `Accept-Language`: Englisch.
- Die CLI-Ausgabe im Terminal (ohne `SPINE_MESSAGES`) bleibt byte-gleich; die `THINKING_LINE` bleibt unverändert.
- Eine `MESSAGE_LINE` trägt nur `{"code": …, "params": {…}}`.
- Verschachtelte Gründe (`os_reason`, TOML-Parsefehler, innere Gründe) bleiben englisch, als Parameter eingesetzt.
- Die rohe Laufausgabe im Laufpanel bleibt englisch; `spine check` bekommt keine übersetzte Ergebnisansicht.
- SSOT unangetastet. Server-gerendertes HTML; `app.js` bekommt Texte nur über `data-`-Attribute.
- Katalogtexte sind Text, kein HTML; nur Schlüssel mit Endung `_html` dürfen Markup tragen, ihre Parameter werden
  trotzdem escaped.
- Tests: `uv run --extra app --with pytest pytest -q -x -p no:cacheprovider` (volle Suite ≈160 s).
- Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Ein Parameterwert mit `<script>` oder `{x}`** (Chat-Titel, Pfad, Grund des Kerns) erscheint wörtlich und
   escaped, auch in `_html`-Texten, und `str.format` stolpert nicht über geschweifte Klammern im Wert. → Task 2.
2. **Kaputte `spine.toml`**: Umschalter und alle Seiten funktionieren in beiden Sprachen; die Fehlerseite zeigt den
   Fehler übersetzt (äußerer Satz) mit englischem Grund. → Task 2 (Umschalter), Task 13 (Konfigurationsfehler).
3. **Unbekannter Code** aus einem neueren oder älteren Kern (Code fehlt im Katalog): die App zeigt den englischen
   Text des Kerns, kein leerer Text, keine 500. → Task 10.
4. **Eine `MESSAGE_LINE` mitten im Laufpanel** (Job gestoppt, abgebrochen, Fortschrittszähler, Zeile ohne JSON oder
   mit kaputtem JSON) erscheint nie roh und bricht den Fortschritt nicht. → Task 10.
5. **`Accept-Language` mit Gewichten und Regionen** (`de-AT,de;q=0.9,en;q=0.8`, `fr`, leer, `*`): Deutsch, Englisch,
   Englisch, Englisch, Englisch. → Task 2.

---

## Dateistruktur

- Create `spine/messages.py` – Code-Tabelle des Kerns, `Message`, `CodedError`, `emit`.
- Create `spine_app/i18n/__init__.py` – Kataloge laden, `Catalog.t`, `pick_language`, `LANGUAGES`.
- Create `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml` – die Texte (in `pyproject.toml` als Paketdaten
  aufnehmen, wie die Templates).
- Create `spine_app/web/language.py` – Blueprint mit `POST /language`, Kontextprozessor für `t`/`lang`.
- Create `tests/test_messages.py`, `tests/test_app_i18n.py`.
- Modify die Templates, die App-Module mit deutschen Zeichenketten, `spine_app/actions.py` (Umgebung, Zeilen),
  `spine_app/web/run_panel.py`, `spine_app/web/filters.py`, `spine_app/web/static/app.js`, `tests/app_helpers.py`,
  die Kernstellen der Codes (Tasks 10–13).

---

### Task 1: Meldungs-Codes im Kern

**Files:**
- Create: `spine/messages.py`
- Test: `tests/test_messages.py`

**Interfaces:**
- Produces:
  - `MESSAGE_LINE = "spine-message: "`
  - `MESSAGES_ENV = "SPINE_MESSAGES"` (Wert `"json"` schaltet die Zeilen ein)
  - `CODES: dict[str, str]` – Code → englischer Text mit benannten `{platzhaltern}`
  - `@dataclass(frozen=True) class Message: code: str; params: dict[str, str]` mit `text -> str`
    (`CODES[code].format_map(params)`, Werte vorher `str()`), `json_line() -> str`
  - `class CodedError(Exception)`: `__init__(self, code: str, **params)`, Attribut `message: Message`,
    `str(exc) == exc.message.text`
  - `emit(message: Message, out=sys.stdout) -> None`: schreibt bei `SPINE_MESSAGES=json` zuerst
    `message.json_line()`, dann immer `message.text`, je mit Zeilenende und `flush`.
  - `parse_line(line: str) -> Message | None` (für die App: None bei fremder Zeile, kaputtem JSON, fehlendem `code`,
    `params` kein dict mit str-Werten).

- [ ] **Step 1: Tests schreiben**
  - `test_text_renders_params`: `Message("x.y", {"name": "a"})` mit `CODES` per `monkeypatch` `{"x.y": "hi {name}"}`
    → `.text == "hi a"`.
  - `test_param_with_braces_is_literal`: Wert `"{evil}"` → Text enthält `{evil}` wörtlich.
  - `test_emit_without_env_prints_text_only` / `test_emit_with_env_prints_json_line_first`:
    zweite Zeile ist der Text, erste `MESSAGE_LINE + '{"code":"x.y","params":{"name":"a"}}'` (kompakt,
    `ensure_ascii=False`).
  - `test_parse_line_roundtrip` und `test_parse_line_rejects` (`"other"`, `MESSAGE_LINE + "{"`, ohne `code`,
    `params` als Liste) → None.
  - `test_codes_have_named_placeholders_only`: jeder Text in `CODES` parst mit `string.Formatter`, kein leerer oder
    numerischer Feldname.
  - `test_coded_error_str_is_english_text`.
- [ ] **Step 2:** `uv run --with pytest pytest tests/test_messages.py -q` → FAIL (Modul fehlt).
- [ ] **Step 3:** `spine/messages.py` wie oben implementieren; `CODES` startet leer (Tasks 10–13 füllen es).
- [ ] **Step 4:** Tests → PASS.
- [ ] **Step 5:** Commit `feat(messages): stable message codes in the core`.

### Task 2: Katalog, Sprachwahl, Umschalter

**Files:**
- Create: `spine_app/i18n/__init__.py`, `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`,
  `spine_app/web/language.py`
- Modify: `spine_app/web/__init__.py` (Blueprint registrieren), `spine_app/web/templates/base.html` (`<html
  lang="{{ lang }}">`, Umschalter in der Seitenleiste unter „Beenden“), `tests/app_helpers.py`, `pyproject.toml`
- Test: `tests/test_app_i18n.py`

**Interfaces:**
- Produces:
  - `LANGUAGES = ("en", "de")`, `DEFAULT_LANGUAGE = "en"`, `LANGUAGE_NAMES = {"en": "English", "de": "Deutsch"}`
  - `class Catalog: t(self, key: str, count: int | None = None, **params) -> str`; mit `count` wählt es
    `key.one` (count == 1) bzw. `key.other` und setzt `count` als Parameter. Werte werden mit `str()` eingesetzt,
    `format_map`, geschweifte Klammern in Werten bleiben wörtlich.
  - `catalog(lang: str) -> Catalog` (gecacht, liest `<lang>.toml` per `importlib.resources`)
  - `pick_language(cookie: str | None, accept_language: str | None) -> str`
  - `language_cookie(instance) -> str` = `f"spine_lang_{instance.instance_id}"` (wie `security.cookie_name`)
  - Fehlender Schlüssel: `MissingKey(KeyError)` wenn `app.debug` oder `app.testing`, sonst englischer Text, sonst
    der Schlüssel, je mit `logging.warning`.
  - In Jinja: Global `t(key, count=None, **params)` (Ergebnis `Markup` nur für Schlüssel auf `_html`, Parameter
    vorher `escape`d) und `lang`; in Python: `spine_app.web.language.t(...)` für Request-Code.
  - Route `POST /language` (Formularfeld `lang`, Feld `next` = relativer Pfad der Seite, sonst `/`), setzt den
    Cookie (`SameSite=Strict`, `HttpOnly`, ein Jahr), 303 auf `next`. Ein unbekannter `lang`-Wert → 400; ein `next`,
    das nicht mit `/` beginnt oder mit `//` beginnt → `/`.
- `tests/app_helpers.py`: der Fixture-Client setzt den Sprach-Cookie auf `de`, damit die vorhandenen Tests
  unverändert deutsch prüfen; neue Tests für Englisch setzen `en` ausdrücklich.

- [ ] **Step 1: Tests schreiben** (`tests/test_app_i18n.py`)
  - `test_catalogs_have_the_same_keys` und `test_catalogs_have_the_same_placeholders` (je Schlüssel die Menge der
    Feldnamen aus `string.Formatter().parse`).
  - `test_every_used_key_exists` und `test_no_unused_key`: sammelt `t("…")`/`t('…')` in `spine_app/**/*.py` und
    `spine_app/web/templates/*.html` per Regex; dynamische Schlüssel (`core.<code>`, Präfix in einer Konstanten
    `DYNAMIC_PREFIXES` in `spine_app/i18n/__init__.py`) zählen über die Konstante, `core.*` gegen `spine.messages.CODES`
    (`test_every_core_code_has_a_text`: jeder Code in `CODES` hat `core.<code>` in beiden Katalogen).
  - `test_pick_language` parametrisiert: `(None, None) → en`, `("de", "en") → de`, `("fr", "de") → de`,
    `(None, "de-AT,de;q=0.9,en;q=0.8") → de`, `(None, "fr") → en`, `(None, "") → en`, `(None, "*") → en`,
    `(None, "en;q=0.5,de;q=0.9") → de`.
  - `test_plural`: `t("test.items", count=1)` / `count=2` mit einem Testkatalog.
  - `test_param_is_escaped_in_html_key`: `<script>` im Parameter erscheint als `&lt;script&gt;`.
  - `test_missing_key_raises_in_testing` und `test_missing_key_falls_back_in_production`.
  - Route: `test_switch_sets_cookie_and_redirects_back`, `test_switch_refuses_unknown_language` (400),
    `test_switch_ignores_foreign_next` (`next=//evil.example` → `/`), `test_switch_works_with_broken_spine_toml`,
    `test_page_lang_attribute_follows_cookie` (`<html lang="en">`), `test_switch_needs_app_origin` (ohne
    Origin/Referer → 403 wie jedes Formular).
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3:** Implementieren. Die Kataloge enthalten zunächst nur die Schlüssel des Umschalters und von
  `base.html`.
- [ ] **Step 4:** `tests/test_app_i18n.py` → PASS; volle Suite → PASS (der Cookie `de` hält die alten Tests grün).
- [ ] **Step 5:** Commit `feat(app): catalogs, language choice and switcher`.

### Task 3: Formate und Namen

**Files:**
- Modify: `spine_app/web/filters.py`, beide Kataloge
- Test: `tests/test_app_i18n.py`

**Interfaces:**
- Consumes: `catalog(lang)`, `lang` aus dem Request (Task 2).
- Produces: Filter `long_date(day)` und `local_time(timestamp)` ersetzen `german_date`/`german_time` (Templates
  umstellen); Wochentage und Monate aus Katalog-Listen `format.weekdays`, `format.months`; Muster
  `format.long_date` (`"{weekday}, {day}. {month}"` / `"{weekday}, {month} {day}"`) und `format.time`
  (`"{day}. {month} {year}, {hhmm}"` / `"{day} {month} {year}, {hhmm}"`). `FORMAT_NAMES`, die keine Eigennamen
  sind, bekommen Schlüssel; `FORGE_NAMES`/`PROVIDER_NAMES` bleiben (Eigennamen).

- [ ] **Step 1:** Tests: `test_long_date_en` → `"Saturday, November 14"`, `test_long_date_de` →
  `"Samstag, 14. November"`, `test_local_time_en` (`"14 November 2026, 09:41"` bei fester Zeitzone über
  `monkeypatch.setenv("TZ", …)` + `time.tzset()`), `test_local_time_keeps_non_iso_value`.
- [ ] **Step 2:** FAIL. **Step 3:** implementieren, Templates auf die neuen Filter. **Step 4:** volle Suite PASS.
- [ ] **Step 5:** Commit `feat(app): dates and format names by language`.

### Tasks 4–9: Seiten übersetzen

Jede dieser Aufgaben folgt demselben Muster; die Schlüsselnamen wählt der Bauende (gegliedert nach Seite):

1. Alle sichtbaren Texte der genannten Templates und der deutschen Zeichenketten der genannten Python-Module durch
   `t(…)` ersetzen; Englisch neu formulieren (nicht wörtlich übersetzt, sondern wie die Doku klingt), Deutsch wie
   bisher.
2. Die vorhandenen Tests der Seite bleiben unverändert grün (Cookie `de`).
3. Neuer Test je Seite: `test_<seite>_renders_in_english` – die Seite mit Cookie `en` rendert ohne `MissingKey`,
   enthält einen festen englischen Text der Seite und keinen der Umlaute `äöüß` außerhalb von Nutzerdaten (die
   Fixtures haben keine Umlaute in Daten; wo doch, im Test ausnehmen).
4. Commit `feat(app): <seite> in English and German`.

| Task | Templates | Python-Module |
|---|---|---|
| 4 Rahmen und Lauf | `base.html`, `_ui.html`, `_forms.html`, `_run.html`, `forbidden.html`, `locked.html`, `bye.html`, `quit_running.html`, `overview.html` | `web/__init__.py` (`FORBIDDEN_REASONS`), `web/run_panel.py` (`JOB_ERRORS`, `SECTION_LABELS`, Hinweistexte), `web/overview.py`, `web/session.py`, `queries/overview.py` |
| 5 Freigaben | `approvals.html`, `_sink_chips.html` | `web/approvals.py`, `queries/approvals.py` |
| 6 Chats | `chats.html`, `chat.html`, `_chat.html`, `chats_delete.html` | `web/chats.py`, `web/summary_edit.py`, `queries/chats.py` |
| 7 Einstellungen: Rahmen, Eingang | `settings.html`, `_settings_parts.html`, `_settings_eingang.html` | `web/settings/__init__.py`, `web/settings/eingang.py`, `queries/settings.py` |
| 8 Einstellungen: Verarbeitung, Ziele | `_settings_verarbeitung.html`, `_settings_ziele.html` | `web/settings/verarbeitung.py` (ohne `area_message`, das ist Task 12), `web/settings/ziele.py`, `thinking.py` (`NOTE_*`) |
| 9 Einstellungen: Daten, Wiederherstellen; `app.js` | `_settings_daten.html`, `restore.html` | `web/settings/daten.py`; `static/app.js`: „Kopieren“/„Kopiert“ und übrige Texte aus `data-copy-label`/`data-copied-label` am Knopf (gerendert mit `t`), keine Texte mehr im JS |

Task 9 schließt mit `test_no_german_left_in_app_code`: kein String-Literal mit `äöüÄÖÜß` mehr in
`spine_app/**/*.py` und `spine_app/web/static/app.js` außerhalb von Kommentaren und Docstrings (per `ast` bzw. per
Zeilen-Regex für JS), keine deutsche Wortgrenze aus einer kleinen Liste (`" der "`, `" und "`, `" nicht "`) in
Template-Text außerhalb von `{{ … }}`/`{% … %}`/`{# … #}`.

### Task 10: Codes im Laufpanel (RUN_HINTS)

**Files:**
- Modify: `spine/messages.py` (`CODES`), `spine/wiki/repo.py` (`RUN_WIKI_INIT`), `spine/enrich/llm.py`
  (`LENGTH_MARK`), `spine/check.py` (`_thinking_result`, die zwei Zeilen von RUN_HINTS), die Stellen in `spine/`
  und `spine/cli.py`, die diese Texte ausgeben (über `emit` bzw. `CodedError`); `spine_app/actions.py`;
  `spine_app/web/run_panel.py`; beide Kataloge.
- Test: `tests/test_messages.py`, `tests/test_app_web.py` (bzw. die Laufpanel-Tests), `tests/test_app_actions.py`

**Interfaces:**
- Consumes: `emit`, `CodedError`, `parse_line`, `MESSAGES_ENV` (Task 1); `t` (Task 2).
- Produces:
  - Codes `wiki.no_working_copy`, `enrich.answer_cut`, `check.thinking.direct`, `check.thinking.forced`
    (englische Texte exakt wie heute; der Test vergleicht die CLI-Ausgabe vorher/nachher).
  - `Runner` und `run_spine` setzen `SPINE_MESSAGES=json` in der Umgebung des Kindes.
  - `Job.messages: list[Message]` – `_emit` legt eine Zeile, die `parse_line` erkennt, dort ab statt im Puffer, im
    Fortschritt und in der Logdatei; `run_spine` gibt `(rc, output, messages)` zurück, `output` ohne diese Zeilen
    (alle Aufrufer anpassen).
  - `RUN_HINTS` wird `dict[str, str]`: Code bzw. App-Notiz (`NOTE_*`) → Katalogschlüssel; `hints(job)` liest
    `job.messages` und die eigenen Notizen, nie mehr Teilzeichenketten.
- [ ] **Step 1:** Tests: `test_cli_output_unchanged_without_env` (die vier Meldungen byte-gleich zu den
  bisherigen Konstanten), `test_hint_by_code` je Code, `test_message_line_never_shown` (Job-Puffer und Logdatei
  enthalten keine `MESSAGE_LINE`, auch nach Stopp und Abbruch), `test_broken_message_line_is_shown_as_text`
  (`MESSAGE_LINE + "{"` bleibt eine normale Zeile), `test_progress_ignores_message_lines`,
  `test_unknown_code_shows_core_text` (Code nicht im Katalog → englischer Text der folgenden Zeile, keine 500).
- [ ] **Step 2:** FAIL. **Step 3:** implementieren; die Teilzeichenketten-Suche aus `run_panel` entfernen.
  **Step 4:** volle Suite PASS. **Step 5:** Commit `feat: run panel hints by message code`.

### Task 11: Bestätigungsfragen der Vorschauen

**Files:** `spine/delete.py` (`DELETE_ASK`), `spine/backup.py` (`RESTORE_ASK`), `spine/cli.py:388`, `:906`;
`spine_app/web/chats.py:124`, `spine_app/web/settings/daten.py:135`; Kataloge; Tests der Lösch- und
Wiederherstellungsvorschau.

**Interfaces:** Codes `delete.ask`, `restore.ask`; die App erkennt die Vorschau an `Message.code` in
`messages` (aus Task 10), nicht mehr an `lines[-1]`.

- [ ] **Step 1:** Tests: CLI byte-gleich ohne Umgebung; App erkennt die Vorschau am Code; eine Ausgabe, deren
  letzte Zeile zufällig `re-run with --yes to delete` lautet, ohne Code, ist keine Vorschau.
- [ ] **Steps 2–5:** FAIL, implementieren, PASS, Commit `feat: preview questions by message code`.

### Task 12: Meldungen zu Bereichslisten

**Files:** `spine/enrich/areas.py` (Warnungen und Fehler von `read_effective_areas` als `Message`/`CodedError`),
`spine_app/web/settings/verarbeitung.py` (`area_message` und die fünf Regexe ersetzen), Aufrufer im Kern, die
die Warnungen ausgeben (`stale_tags_warning`, CLI), Kataloge, `tests/test_app_settings_areas.py`.

**Interfaces:** Codes `areas.own.unreadable(file, why)`, `areas.own.invalid(why)`,
`areas.sink.unreadable(name, file, why, left_out)`, `areas.sink.invalid(name, file, why, left_out)`,
`areas.sink.no_copy(name)`; `left_out` als `"1"`/`""` (Params sind Strings). `EffectiveAreas.warnings` wird
`list[Message]`, `error` `Message | None`; die CLI gibt `.text` aus (byte-gleich). `area_message(message: Message)
-> str | None` übersetzt per Code; `areas.sink.no_copy` → None wie heute.

- [ ] **Step 1:** Tests: die bisherigen deutschen Texte der Karte „Bereiche“ bleiben (Cookie `de`), englische
  Fassung, CLI-Ausgabe der Warnungen byte-gleich, `why` bleibt englisch.
- [ ] **Steps 2–5:** FAIL, implementieren, PASS, Commit `feat: area-list messages by code`.

### Task 13: Ablehnungen und Konfigurationsfehler

**Files:** `spine/config.py` (die 52 `ConfigError(…)` werden `ConfigError(code, **params)` mit
`ConfigError(CodedError)`), die Ablehnungen von `spine wiki edit` (`spine/cli.py` `_cmd_wiki_edit` und was es
aufruft), von Sicherung/Wiederherstellung/Löschen (`spine/backup.py`, `spine/delete.py`, die rc-2-Zeilen in
`spine/cli.py`, die die App über einem Formular zeigt), `spine_app/config_edit.py` (`ConfigRejected` trägt die
`Message` des Kerns weiter), die Stellen der App, die `str(exc)` eines `ConfigError` oder die Ausgabe einer
Ablehnung zeigen (`grep -rn "ConfigError\|edit_error\|refused" spine_app`); Kataloge.

**Interfaces:**
- `ConfigError.message: Message`; `str(exc)` bleibt der heutige englische Text (der Kern-Test
  `test_config_messages_unchanged` vergleicht alle bisher in Tests geprüften Texte).
- In der App: `core_text(message: Message) -> str` in `spine_app/web/language.py`: `t("core." + code, **params)`,
  bei unbekanntem Code `message.text`. Jede Stelle, die heute eine Kernmeldung zeigt, nimmt eine `Message` (aus
  einer Ausnahme oder aus `messages` von `run_spine`); ohne `Message` den rohen Text wie heute.
- Codes: Präfix `config.` für `load_config`, `wiki.edit.` für `wiki edit`, `backup.`, `restore.`, `delete.` für die
  übrigen Ablehnungen. Die genauen Namen wählt der Bauende.

- [ ] **Step 1:** Tests: je eine Stichprobe pro Präfix in beiden Sprachen (z. B. `include_untagged` ohne `tags`,
  „the chat changed since“, ein Wiederherstellen ohne Datei), `os_reason`-Grund bleibt englisch im deutschen Satz,
  CLI-Texte unverändert, `test_every_core_code_has_a_text` (Task 2) deckt die Vollständigkeit.
- [ ] **Steps 2–5:** FAIL, implementieren, PASS, Commit `feat: core refusals and config errors by code`.

### Task 14: Doku und Abschluss

**Files:** `docs/app.md` (Sprache, Umschalter, Cookie), `docs/architecture.md` (Meldungs-Codes,
`SPINE_MESSAGES`, `MESSAGE_LINE`), `docs/extending.md` (eine neue Meldung: Code in `CODES`, Text in beiden
Katalogen), `README.md` falls die Oberflächensprache erwähnt ist.

- [ ] **Step 1:** Doku schreiben. **Step 2:** volle Suite PASS. **Step 3:** App lokal starten und jede Seite in
  beiden Sprachen einmal ansehen (Browser-Rundgang, auch 375 px Breite für den Umschalter). **Step 4:** Commit
  `docs: languages of the app and message codes`.
