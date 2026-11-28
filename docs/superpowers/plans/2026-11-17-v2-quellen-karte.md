# Quellen-Karte für neue Nutzer: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die Karte „Quellen“ der App ist ohne Vorwissen bedienbar: lesbare Namen, kein Pfad-Feld
außer „Anderer Ordner…“ bei Claude Code, offizieller Export zuerst, Konsolen-Skript zum Kopieren,
Altformate per Upload und erwähnt.

**Architecture:** Der Kern bekommt nur `consume = True` für die drei Altformate. Die App hält die
lesbaren Namen und die Ordner der Instanz (`knowledge/<format>`) je Format, das Formular schickt
einen Pfad nur für Claude Code. Das Konsolen-Skript zieht als statische Datei ins App-Paket, die
Karte bettet es in ein Textfeld, `app.js` kopiert es.

**Tech Stack:** Python 3.11 stdlib (Kern), Flask + Jinja (App), CSS `:has()`, wenig JavaScript in
`spine_app/web/static/app.js`.

**Spec:** docs/superpowers/specs/2026-11-17-v2-quellen-karte-design.md

## Global Constraints

- Der Kern (`spine/`) nutzt nur die Standardbibliothek. Keine neuen Abhängigkeiten.
- Laut scheitern: ein Formular, das etwas nicht kann, antwortet 422 mit deutscher Meldung; nichts
  wird still ignoriert.
- Code, Kommentare und englische Doku sind englisch. Texte in der App sind deutsch.
- Kein Migrations-Code und keine Migrations-Hinweise im Repo.
- Kein `git add -A`. Jede Datei einzeln hinzufügen. Commit-Nachrichten enden mit
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Volle Testsuite: `uv run --extra app --with pytest pytest -q` (ohne `--with pytest` werden die
  App-Tests still übersprungen).
- Nach jedem Testlauf: `git status --short tests/fixtures` ist leer (`consume` löscht sonst
  Fixtures; Tests lesen Kopien über `tests/helpers.copy_to`).
- Echte Daten unter `knowledge/` werden nie gelesen, nie committet.
- Lesbare Namen genau so:
  `claude-chat-export` „claude.ai – offizieller Export“, `claude-chat` „claude.ai – Konsole (mit
  Anhängen)“, `claude-code` „Claude Code“, `chatgpt` „ChatGPT“, `perplexity` „Perplexity“,
  `hermes` „Hermes“. Gruppe der letzten drei: „Ältere Formate“.
- Ordner der Instanz je Upload-Format: `knowledge/<format>` (z. B. `knowledge/chatgpt`).

## Review Focus

1. Ein vorbelegtes, aber verstecktes Pfad-Feld würde bei jedem Upload-Format mitgeschickt → das
   Feld hat keinen `value`, nur einen Platzhalter; ein Pfad bei einem Upload-Format wird mit 422
   abgelehnt (Test in Task 2).
2. Ein Eintrag von Hand mit eigenem Pfad für ein Altformat (z. B. ein Originalordner) zeigt seinen
   Pfad, und die Doku sagt, dass Spine dort nach dem Einlesen löscht (Test in Task 2, Doku Task 1).
3. Zweimal dieselbe Quelle (gleiches Format, gleicher Pfad, auch wenn der erste Eintrag von Hand
   stammt) → 422 „… ist schon eingetragen.“ (Test in Task 2).
4. Tests der Altformate, die Fixtures direkt einlesen, löschen sie nach Task 1 → alle auf Kopien
   umstellen; `git status --short tests/fixtures` leer (Task 1).
5. Das Skript im Textfeld muss Byte für Byte das Skript sein (Jinja-Escaping, keine Kürzung) →
   Test vergleicht den unescapten Inhalt des Textfelds mit der Datei (Task 3).

---

### Task 1: Altformate löschen nach dem Einlesen (Kern)

**Files:**
- Modify: `spine/normalizer/chatgpt.py`, `spine/normalizer/perplexity.py`, `spine/normalizer/hermes.py`
  (je `consume = True` mit dem Kommentar wie in `claude_chat.py:180`; Klassendocstring um einen Satz
  ergänzen, im Stil der Datei)
- Modify: `spine/normalizer/claude_chat.py:177` (veralteter Kommentar „combined baseline + dated
  weekly deltas“ → was das Muster heute findet: die Dateien der Konsole, `claude-export-<Datum>.json`)
- Modify: alle Tests, die Dateien dieser drei Formate über `ingest`/CLI einlesen (finden mit
  `grep -ln "chatgpt\|perplexity\|hermes" tests/*.py`), auf Kopien über `tests/helpers.copy_to`
- Modify: `docs/sources.md` (die Zeilen von Perplexity, ChatGPT, Hermes: Spine löscht die Dateien
  nach dem Einlesen; ein Eintrag, der auf einen Originalordner zeigt, verliert dort seine Dateien)
- Test: `tests/test_ingest.py`

**Interfaces:**
- Produces: `NORMALIZERS[f].consume is True` für `f` in `chatgpt`, `perplexity`, `hermes`,
  `claude-chat`, `claude-chat-export`; `claude-code` bleibt ohne `consume`.

- [ ] **Step 1: Failing test** in `tests/test_ingest.py`:

```python
@pytest.mark.parametrize("fmt", ["chatgpt", "perplexity", "hermes"])
def test_old_formats_remove_their_files_after_ingest(tmp_path, fmt):
    # copy the format's fixture folder to tmp_path (copy_to), ingest it with source=fmt,
    # then: summary.n_removed == number of files, no file of the format's files_glob left,
    # summary.unremoved == []
```

und `assert not getattr(NORMALIZERS["claude-code"], "consume", False)`.

- [ ] **Step 2:** `uv run --extra app --with pytest pytest -q tests/test_ingest.py -k old_formats` → FAIL (`n_removed == 0`).
- [ ] **Step 3:** `consume = True` in den drei Klassen, Docstrings, Kommentar in `claude_chat.py`.
- [ ] **Step 4:** Volle Suite; jeden Test, der jetzt Fixtures löscht oder an einer gelöschten
  Datei scheitert, auf `copy_to` umstellen. Dann `git status --short tests/fixtures` → leer.
- [ ] **Step 5:** `docs/sources.md` anpassen. Commit
  `feat(normalizer): old formats remove their files after ingest`.

### Task 2: Die Karte „Quellen“ (App)

**Files:**
- Modify: `spine_app/queries/settings.py` (Namen, Ordner, `SourceForm`)
- Modify: `spine_app/web/settings_routes.py` (`suggested_paths`, `INSTANCE_FOLDERS`, `add_source`)
- Modify: `spine_app/web/templates/settings.html` (Karte „Quellen“, Formular, Hilfe)
- Modify: `spine_app/web/static/app.css` (`.other-folder`)
- Modify: `docs/app.md` (Abschnitt **Quellen**, Zeilen ~328–360)
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Produces in `spine_app/queries/settings.py`:
  - `FORMAT_NAMES: dict[str, str]` (Format → lesbarer Name, Werte aus Global Constraints)
  - `MAIN_FORMATS = ("claude-chat-export", "claude-chat", "claude-code")`,
    `OLDER_FORMATS = ("chatgpt", "perplexity", "hermes")`
  - `instance_folder(fmt: str) -> str` → `f"knowledge/{fmt}"`
  - `SourceForm.name: str` (lesbarer Name) und `SourceForm.in_instance: bool` (Format nicht in
    `READ_IN_PLACE` und `path == instance_folder(format)`)
- Produces in `settings_routes.py`: `INSTANCE_FOLDERS` = die Ordner aller Formate außer
  `READ_IN_PLACE`; `suggested_paths()` liefert für jedes dieser Formate `instance_folder(fmt)` und
  für `claude-code` wie heute `claude_code_files()["projects"]`. `INSTANCE_CHAT_FOLDER` und
  `INSTANCE_EXPORT_FOLDER` entfallen zugunsten von `instance_folder`.
- Template-Variablen: `format_names`, `main_formats`, `older_formats` statt `formats`.

- [ ] **Step 1: Failing tests** (bestehende Tests, die `formats`, den Pfad in der Zeile oder die
  alte Hilfe prüfen, an das neue Verhalten anpassen, nicht löschen):
  - `test_every_core_format_has_a_name`: `set(FORMAT_NAMES) == set(NORMALIZERS)` und
    `set(MAIN_FORMATS) | set(OLDER_FORMATS) == set(NORMALIZERS)`.
  - `test_the_add_source_form_offers_every_format`: Optionen in genau der Reihenfolge
    `[*MAIN_FORMATS, *OLDER_FORMATS]`, `claude-chat-export` ist `selected`, die letzten drei stehen
    in `<optgroup label="Ältere Formate">`, jede Option zeigt ihren Namen.
  - `test_upload_formats_get_their_instance_folder`: je `fmt` in `["claude-chat", "chatgpt",
    "perplexity", "hermes"]` ohne Pfad hinzufügen → Eintrag `knowledge/<fmt>`, Ordner angelegt.
  - `test_instance_source_row_shows_no_folder`: Zeile einer Quelle mit `knowledge/chatgpt` zeigt
    „ChatGPT“, aber nicht `knowledge/chatgpt` (auch nicht im Kopf der Karte); der Kopf nennt
    „ChatGPT“.
  - `test_hand_written_path_is_shown`: ein Eintrag `{"format": "chatgpt", "path": "<tmp>/v1"}`
    (von Hand in die spine.toml) zeigt seinen Pfad in der Zeile.
  - `test_claude_code_row_shows_its_path`: wie heute.
  - `test_path_for_an_upload_format_is_refused`: `_add(client, "chatgpt", path="/x")` → 422,
    Meldung „Einen anderen Ordner gibt es nur bei Claude Code; die übrigen Quellen bekommen ihre
    Dateien per „Datei hinzufügen“.“, spine.toml unverändert.
  - `test_claude_code_takes_another_folder`: `_add(client, "claude-code", path=str(tmp))` → 303,
    Eintrag mit diesem Pfad; ohne Pfad → der Standardpfad (bestehender Test).
  - `test_same_source_twice_is_refused`: zweimal `_add(client, "chatgpt")` → zweites 422 mit
    „ChatGPT ist schon eingetragen.“; ebenso, wenn der erste Eintrag `knowledge/chatgpt` von Hand
    in der spine.toml steht; `claude-code` mit zwei verschiedenen Ordnern → beide 303.
  - `test_unknown_format_is_refused`: `_add(client, "nope")` → 422 „Bitte eine Quelle wählen.“
  - `test_other_folder_field_has_no_value`: das Feld `name="path"` im Formular hat kein
    `value`-Attribut (außer nach einer Ablehnung, dann den gesendeten Text) und den Standardpfad von
    Claude Code als `placeholder`; es steht in `<details class="other-folder">` mit
    `<summary>Anderer Ordner…</summary>`.
  - `test_help_names_the_ways_in_order`: in der Hilfe stehen die Namen in der Reihenfolge
    „claude.ai – offizieller Export“, „claude.ai – Konsole (mit Anhängen)“, „Claude Code“,
    „Ältere Formate“; „Settings › Privacy › Your data: Export data“ steht drin; ChatGPT,
    `conversations.json`, Perplexity, Hermes und `session_export*.jsonl` stehen drin.
- [ ] **Step 2:** `uv run --extra app --with pytest pytest -q tests/test_app_settings_web.py` → die neuen Tests FAIL.
- [ ] **Step 3: Implementieren.**
  - `add_source`, in dieser Reihenfolge: Format nicht in `FORMAT_NAMES` → 422 „Bitte eine Quelle
    wählen.“; Pfad nicht leer und Format nicht in `READ_IN_PLACE` → 422 (Meldung oben); Pfad =
    gegeben oder Vorschlag, `~` aufgelöst; gibt es schon einen `[[knowledge]]`-Eintrag mit
    gleichem Format und gleichem Pfad (im `change`, auf dem gelesenen Dokument) → 422
    „<Name> ist schon eingetragen.“; sonst wie heute (Ordner der Instanz anlegen, Eintrag anhängen).
  - Formular: `<label class="field">Quelle <select name="format">` mit den Hauptformaten, dann
    `<optgroup label="Ältere Formate">`; danach `<details class="other-folder"{% if given.path %} open{% endif %}>`
    mit `<summary>Anderer Ordner…</summary>` und `<label class="field grow">Ordner von Claude Code
    <input type="text" name="path" placeholder="{{ suggested['claude-code'] }}" …>` (ein `value` nur
    nach einer Ablehnung).
  - CSS in `app.css`: `.other-folder { display: none; }` und
    `form:has(option[value="claude-code"]:checked) .other-folder { display: block; }`.
  - Zeile: Titel `source.name`; die Zeile mit dem Pfad (`<div class="d" …>`) nur, wenn nicht
    `source.in_instance`. Kopf der Karte: die Namen statt der Format-IDs.
  - Hilfe (`<div class="help">`): Der erste Absatz wird zu „Jede Quelle außer Claude Code bekommt
    ihre Dateien über „Datei hinzufügen“; der nächste Lauf liest sie ein und löscht sie danach.
    Claude Code liest Spine dort, wo Claude Code seine Verläufe ablegt.“ Unter `more()` vier
    Absätze in dieser Reihenfolge, je mit dem Namen fett:
    1. **claude.ai – offizieller Export**: „Den Export forderst du bei claude.ai an, unter Settings ›
       Privacy › Your data: Export data. Die Manifest-Datei aus der E-Mail lädst du hier mit
       „Manifest hochladen“ hoch, dann zeigt die App die Links zu den Chat-Dateien; die
       heruntergeladenen Zips kommen über „Datei hinzufügen“ hinein. Anhänge enthält dieser Export
       nicht.“
    2. **claude.ai – Konsole (mit Anhängen)**, der zweite Weg: „Holt dieselben Chats samt ihren
       Text-Anhängen. Ein Skript, eingefügt in die Browser-Konsole eines angemeldeten
       claude.ai-Tabs, lädt <code>claude-export-&lt;Datum&gt;.json</code> herunter; die Datei kommt
       über „Datei hinzufügen“ hinein. Beide Wege lassen sich mischen, ohne dass Chats doppelt
       entstehen.“ Dazu bis Task 3 der heutige Verweis auf `tools/claude_chat_export.js`.
    3. **Claude Code**: der heutige Absatz, beginnend mit „Spine liest <code>{{ suggested["claude-code"] }}</code>“
       statt „Der Vorschlag ist …“, plus „Liegen die Verläufe woanders, gib den Ordner unter
       „Anderer Ordner…“ an.“
    4. **Ältere Formate** (fallen wahrscheinlich weg): „ChatGPT: die <code>conversations.json</code>
       aus dem Zip der E-Mail (Settings › Data controls › Export data). Perplexity: je Chat eine
       <code>.md</code>-Datei; ohne Zeitstempel gilt der Zeitpunkt des Einlesens. Hermes:
       <code>session_export*.jsonl</code>.“
- [ ] **Step 4:** App-Tests grün, dann volle Suite.
- [ ] **Step 5:** `docs/app.md` (Abschnitt **Quellen**) auf das neue Formular: lesbare Namen,
  kein Pfad außer „Anderer Ordner…“ bei Claude Code, `knowledge/<format>` je Upload-Format,
  Zeile ohne Ordner, Ablehnungen (anderer Ordner, schon eingetragen). Commit
  `feat(app): sources card for colleagues: names, no path field, old formats by upload`.

### Task 3: Konsolen-Skript zum Kopieren

**Files:**
- Move: `tools/claude_chat_export.js` → `spine_app/web/static/claude_chat_export.js` (`git mv`; im
  Wheel über `"spine_app.web" = [… "static/*.js"]` in `pyproject.toml`, schon vorhanden)
- Modify: `spine_app/web/settings_routes.py` (liest das Skript für die Seite)
- Modify: `spine_app/web/templates/settings.html` (Zeile der Konsolen-Quelle, Hilfe Absatz 2)
- Modify: `spine_app/web/static/app.js` (Kopieren)
- Modify: `spine/normalizer/claude_chat.py:4,135` (Verweise), `docs/claude-chat-import.md`,
  `docs/sources.md`, `docs/app.md`
- Test: `tests/test_app_settings_web.py`, `tests/test_normalizer_claude_chat.py:358`

**Interfaces:**
- Consumes: Task 2 (Zeile mit `source.name`, Hilfe Absatz 2).
- Produces: `CONSOLE_SCRIPT = "claude_chat_export.js"` in `settings_routes.py`; Template-Variable
  `console_script: str` (Inhalt der Datei, gelesen bei jedem Rendern aus `app.static_folder`).

- [ ] **Step 1: Failing tests:**
  - `test_console_source_offers_the_script`: Zeile einer `claude-chat`-Quelle enthält
    `<details class="script"><summary>Skript zum Kopieren</summary>`, ein `<textarea readonly`,
    dessen Inhalt nach `html.unescape` gleich `(STATIC / "claude_chat_export.js").read_text()` ist,
    und `<button type="button" class="btn plain" data-copy=` mit der `id` des Textfelds.
  - `test_only_the_console_source_offers_the_script`: Zeilen von `claude-chat-export` und
    `claude-code` enthalten kein `class="script"`.
  - `test_script_ships_in_the_package`: die Datei liegt unter `spine_app/web/static/`, und
    `tools/claude_chat_export.js` gibt es nicht mehr.
  - In `test_normalizer_claude_chat.py:358` und `test_app_settings_web.py:1698` den alten Pfad
    durch den neuen Hinweis ersetzen (siehe Step 3).
- [ ] **Step 2:** Tests → FAIL.
- [ ] **Step 3: Implementieren.**
  - `git mv tools/claude_chat_export.js spine_app/web/static/claude_chat_export.js`.
  - Zeile (`source.format == "claude-chat"`): `<details class="script">`, Textfeld
    `id="console-script-{{ source.index }}"`, `rows="8"`, Knopf „Kopieren“ mit
    `data-copy="console-script-{{ source.index }}"`.
  - `app.js`: Klick auf `[data-copy]` → `navigator.clipboard.writeText(textarea.value)`; Erfolg:
    Knopf zeigt „Kopiert“; Fehler oder keine Clipboard-API: Text im Feld markieren
    (`textarea.select()`), damit man ihn von Hand kopiert. Im Stil der bestehenden `app.js`.
  - Hilfe Absatz 2: statt des Verweises aufs Repository „Das Skript steht in der Zeile der Quelle
    unter „Skript zum Kopieren“.“
  - Normalizer-Meldung (Zeile 135) und Docstring (Zeile 4): „the console script (the app's
    settings, Quellen › Skript zum Kopieren; in the package spine_app/web/static/claude_chat_export.js)“.
  - Doku: alle Verweise auf `tools/claude_chat_export.js` auf den neuen Ort und, für neue Nutzer, auf
    „Skript zum Kopieren“ in der App.
- [ ] **Step 4:** `grep -rn "tools/claude_chat_export" --exclude-dir=superpowers docs spine spine_app tests`
  → leer. Volle Suite grün, `git status --short tests/fixtures` leer.
- [ ] **Step 5:** `python3 tools/build_app_zip.py --out-dir <scratch>` und im Wheel
  (`unzip -l`) steht `spine_app/web/static/claude_chat_export.js`. Commit
  `feat(app): copy the console script from the sources card`.
