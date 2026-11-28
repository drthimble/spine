# Sprachen der Wikis und ein lesbarer Einstieg (W12) – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Ziel:** Was Menschen im Wiki lesen, kommt aus einem Sprachpaket (`de`, `en`, eigene unter
`languages/<id>/`), die Sprache wählt man als Paket-`<id>` für die Zusammenfassung und je Wiki,
und die `README.md` wird ein kurzer Einstieg neben dem vollen Index `INDEX.md`.

**Architektur:** Ein neues Modul `spine/wiki/language.py` liest und prüft Pakete aus
`spine/wiki/lang/<id>/` und aus `languages/<id>/` im Konfigurationsordner. `load_config` prüft
jede gewählte `<id>`; `config_from_text` bleibt ohne Dateizugriff. Die CLI nimmt aus dem Paket
`llm_language` für die Prompts und `chat.md`, die Verdrahtung eines Wikis `page.md` und hängt das
Paket an `PageSetup`; `spine/wiki/report.py` rendert README, INDEX und Jahreslisten aus den
Paketvorlagen. Danach: Sicherung, die beiden App-Formulare, Doku.

**Tech Stack:** Python 3.12, `tomllib`, `string.Template` (`spine/template.py`), Flask + Jinja
(server-gerendert), TOML-Kataloge `spine_app/i18n/{de,en}.toml`, pytest.

**Spec:** [`docs/superpowers/specs/2026-11-23-v2-sprachen-und-index-design.md`](../specs/2026-11-23-v2-sprachen-und-index-design.md)
(freigegeben 2026-11-23). Spec und Plan werden zusammen gelesen.

## Global Constraints

- Arbeitsort: Worktree `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/open-features-questions-29a709`. Geprüft wird dort, nie im Haupt-Checkout. Kein Push.
- Volle Suite: `uv run --extra app --with pytest pytest -q`. Gezielt: `uv run --extra app --with pytest pytest -q <dateien>`. Ohne `--with pytest` werden die App-Tests still übersprungen.
- TDD: erst der fehlschlagende Test, dann der Code. Jede Task endet grün (volle Suite) mit einem Commit; Commit-Texte im Stil `feat(wiki): …`, `docs: …`, letzte Zeile `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Vor v1, ohne Übergang:** keine Shims, kein Lesen des alten Freitexts, keine Migrationshinweise in Doku oder Code. `language = "German"` wird ein Konfigurationsfehler, der die vorhandenen `<id>` nennt. Tests, die heute `"German"`/`"English"` schreiben, schreiben `"de"`/`"en"`.
- **Fail loud:** ein unbekannter oder ungültiger Wert ist ein Fehler mit Grund, nie ein stiller Rückfall auf ein anderes Paket.
- **Einstellbares in Dateien, nicht im Code:** Wörter, Überschriften, Datumsformat stehen im Paket; die Zahl unter „Zuletzt dazugekommen“ ist `recent_limit` beim Wiki-`[[sink]]` (Rules), nicht eine Konstante.
- **Englisch bleibt:** `_meta/` (auch `review.md`, `render_review` bleibt unverändert), `SCHEMA.md`, `wiki-schema.toml`, Front Matter, Dateinamen, Slugs, CLI-Texte, Meldungen des Kerns.
- **App zweisprachig:** jeder neue oder geänderte Text in `de.toml` **und** `en.toml` mit denselben Schlüsseln und Platzhaltern (`tests/test_app_i18n.py`); ein Schlüssel mit Markup endet auf `_html`; ein nicht mehr gebrauchter Schlüssel verlässt beide Kataloge. Neue Codes des Kerns: Text in `spine/messages.py` `CODES` und `core.<code>` in beiden Katalogen.
- **SSOT-Schema unangetastet** (`spine/schema.py`, Tabelle `events`). Keine neue Tabelle, keine Spalte.
- Server-gerendert, kein neues JS. Doku-Zeilen ≤ 100 Zeichen.
- Ein anderer Agent hat in diesem Worktree gerade `spine/cli.py`, `spine/sink/wiki.py`, `spine/wiki/repo.py`, `spine/messages.py`, die Kataloge und `docs/wiki.md` geändert (Commit a647778). Vor jeder Task die betroffenen Stellen frisch lesen; Zeilennummern im Plan sind Orientierung.
- Subagenten: Modell opus; nach jeder Task prüft ein Prüfer (opus) den Diff, bevor die nächste beginnt.

## Review Focus

1. **Ein alter Freitext** (`[enrich] language = "German"` oder `language = "English"` an einem Wiki). `spine` bricht mit `config.unknown_language` ab und nennt `de, en`; die App zeigt den Konfigurationsfehler, die Auswahl zeigt „German (unbekannt)“ gewählt, und ein Speichern mit `de` repariert die Datei. Tests: Task 2 `test_a_free_text_language_names_the_packs`, Task 6 `test_a_language_outside_the_packs_shows_as_unknown_and_saving_repairs_it`.
2. **Ein kaputtes eigenes Paket** (TOML-Fehler, fehlende `year.md`, unbekannter Platzhalter, Ordner `Fr`, ein Paket `de`, das das mitgelieferte ersetzt und kaputt ist). Nicht gewählt: alles läuft, die App nennt es mit Grund; gewählt: `config.invalid_language` mit Grund, kein Rückfall auf das mitgelieferte `de`. Tests: Task 1 `test_a_broken_pack_is_listed_with_its_reason_and_hides_a_shipped_one`, Task 2 `test_a_broken_pack_fails_only_when_chosen`, Task 6 `test_a_broken_pack_is_named_with_its_reason`.
3. **Sprachwechsel eines Wikis, bei dem eine Seite einen Abschnitt hat, der heißt wie eine Überschrift der neuen Vorlage** (deutsche Seite mit LLM-Abschnitt „Decisions“, Wechsel auf `en`). Nur diese Seite scheitert sichtbar (Problem in `review.md`, alte Datei bleibt), alle anderen wechseln die Überschriften, README/INDEX wechseln. Test: Task 4 `test_switching_a_wiki_to_en_rewrites_lists_and_headings`.
4. **Sicherung und Wiederherstellen mit eigenem Paket.** Die Sicherung nimmt `languages/fr/*` mit, wenn die Konfiguration `fr` wählt; ein Restore auf einem leeren Rechner schreibt sie, danach lädt die Konfiguration. Eine Datei unter `languages/`, die die Konfiguration nicht wählt, verweigert der Restore. Tests: Task 5.
5. **Leeres Wiki und von Hand angelegte `INDEX.md`.** Ohne Chats und Seiten: README mit „keine“, ohne Bereiche, kein `$` im Text. Eine `INDEX.md` von Hand wird überschrieben und mitcommittet; ein Merge-Konflikt in `INDEX.md` nimmt Spines Seite; ein Wiki mit `maintain_pages = false` schreibt keine. Tests: Task 4 `test_an_empty_wiki_has_a_short_readme`, `test_index_md_belongs_to_spine`, Task 4 Step 1 (remote).

## Entscheidungen des Plans (Spec §10)

- **Modul und Orte:** `spine/wiki/language.py`; mitgelieferte Pakete `spine/wiki/lang/de/`, `spine/wiki/lang/en/`. Die heutigen `spine/wiki/templates/chat.md` und `page.md` ziehen nach `lang/de/` um (`git mv`); `templates/` behält `SCHEMA.md` und `wiki-schema.toml`. `pyproject.toml` package-data bekommt `"lang/*/*.md", "lang/*/*.toml"`.
- **`<id>`:** `[a-z][a-z0-9-]*`. Vorgabe `DEFAULT_LANGUAGE = "de"` (wie heute „German“); `EnrichConfig.language` hat sie als Default.
- **`pack.toml`** (genau diese Schlüssel, alle nicht-leere Strings, kein weiterer):

  ```toml
  name = "Deutsch"                 # en: "English"
  llm_language = "German"          # en: "English"
  date = "{day}.{month}.{year}"    # en: "{year}-{month}-{day}"; jedes Feld genau einmal, zweistellig/vierstellig
  none = "keine"                   # en: "none"
  dormant = "ruht"                 # en: "dormant"

  [count]                          # je Art genau one/other, jedes mit {count} und nur {count}
  chats = { one = "{count} Chat", other = "{count} Chats" }
  topics = { one = "{count} Thema", other = "{count} Themen" }       # en: topic/topics
  pages = { one = "{count} Themenseite", other = "{count} Themenseiten" }  # en: topic page/pages
  ```

  Mehrzahl: `one` bei genau 1, sonst `other`.
- **Datumsformat** gilt für README, INDEX und Jahreslisten. Seiten behalten ISO-Daten (`$first`, `$last`, Links nach Chat-Datum), sie sind nicht Teil dieser Spec-Liste.
- **Platzhalter** (erlaubt; *erforderlich* kursiv):
  - `readme.md`: `$wiki` (Name des `[[sink]]`), `$latest`, `$chats`, `$pages`, `$recent`, *`$areas`*.
  - `index.md`: `$latest`, `$chats`, `$topics`, `$pages`, *`$tree`*, `$vocabulary_chats`, `$candidates`, `$fewer_count`, `$fewer`.
  - `year.md`: `$year`, *`$chats`*.
- **„Stand“** ist das Datum des neuesten Chats (wie heute „Latest chat“): die Dateien tragen kein Tagesdatum, ein unverändertes Wiki ergibt dieselben Bytes.
- **Kopfzeile README:** Chats und Themenseiten (die existierenden Seiten); Themen ohne Seite und Kandidaten nur in INDEX.
- **„Zuletzt dazugekommen“:** `recent_limit` (neu in `Rules`, Default 10, ganze Zahl ≥ 1, Schlüssel am Wiki-`[[sink]]` wie `review_limit`). Alle Themen mit Seite (jede Tiefe), nach `topic.last` absteigend, dann id.
- **Bereichszeile:** Themen mit Seite ohne beförderten Vorfahren, nach Linktext (casefold) sortiert, mit ` · ` verbunden; ein Bereich ohne solches Thema fehlt.
- **`INDEX.md`:** kommt in `WIKI_PATHS` (repo.py) und `_GENERATED` (remote.py) und in `SCHEMA.md`. `wiki-schema.toml` bleibt: `README.md` ist dort heute keinem Typ zugeordnet, `INDEX.md` ebenso. Löschen (`WikiSink.delete`, `backup_wiki.is_chat_file`) betrifft nur `chats/`, keine Änderung.
- **Sicherung:** nur die Pakete, die die Konfiguration wählt (`[enrich]` und jedes Wiki), mit ihren sechs Dateien `PACK_FILES`, wenn sie unter `languages/` liegen – wie jede Datei, die `spine.toml` nennt.
- **Prüfung beim Laden:** `load_config` (nicht `config_from_text`) prüft die gewählten Pakete. Ein Restore prüft das Zip mit `config_from_text` und kennt die eigenen Pakete daher noch nicht; was danach fehlt, meldet das nächste Laden.
- **App:** Die Sätze „Gilt für neue und wachsende Chats …“ und „… erst nach `spine wiki regen --all`“ stehen fest unter der Auswahl (server-gerendert), nicht als Meldung nach dem Speichern. Die Sprachauswahl eines Wikis steht im Formular des Wikis; ein lokales Home-Wiki ohne Formular folgt der Sprache der Zusammenfassung (seine Vorgabe). Bei einem gespeicherten `maintain_pages = false` fehlt das Feld, und Speichern lässt `language` stehen, wie es ist.

---

## Dateistruktur

| Datei | Aufgabe |
|---|---|
| `spine/wiki/language.py` (neu) | `LanguagePack`, `PackList`, `list_packs`, `find_pack`, Fehler, Platzhalter der Listenvorlagen |
| `spine/wiki/lang/{de,en}/` (neu) | `pack.toml`, `chat.md`, `page.md`, `readme.md`, `index.md`, `year.md` |
| `spine/config.py` | `Config.languages`, `EnrichConfig.language = "de"`, `recent_limit`, Prüfung in `load_config` |
| `spine/messages.py`, Kataloge | `config.unknown_language`, `config.invalid_language` |
| `spine/cli.py` | `_enrich_setup`: `llm_language` des Pakets |
| `spine/wiring.py`, `spine/wiki/pages.py`, `spine/sink/__init__.py` | Vorlagen und `PageSetup.pack` aus dem Paket, Name des Wikis |
| `spine/wiki/report.py`, `spine/sink/wiki.py`, `spine/wiki/topics.py` | README, INDEX, Jahreslisten aus dem Paket; `Rules.recent_limit` |
| `spine/wiki/repo.py`, `spine/wiki/remote.py`, `spine/wiki/templates/SCHEMA.md` | `INDEX.md` als erzeugte Datei |
| `spine/backup_config.py` | gewählte eigene Pakete im Teil `config` |
| `spine_app/queries/settings.py`, `spine_app/web/settings/{processing,sinks}.py`, `_settings_processing.html`, `_settings_sinks.html` | Auswahllisten, Hinweise |
| `docs/wiki.md`, `docs/enrichment.md`, `docs/app.md`, `spine.toml.example` | Doku |

---

### Task 1: Sprachpakete laden und prüfen

**Files:**
- Create: `spine/wiki/language.py`, `spine/wiki/lang/de/{pack.toml,readme.md,index.md,year.md}`, `spine/wiki/lang/en/{pack.toml,chat.md,page.md,readme.md,index.md,year.md}`
- Move: `spine/wiki/templates/chat.md` → `spine/wiki/lang/de/chat.md`, `spine/wiki/templates/page.md` → `spine/wiki/lang/de/page.md` (`git mv`)
- Modify: `spine/wiki/chatfile.py:34` und `spine/wiki/pagefile.py:31` (`DEFAULT_CHAT_TEMPLATE`/`DEFAULT_PAGE_TEMPLATE` zeigen vorerst auf `lang/de/`; Task 3 entfernt sie), `pyproject.toml` (package-data)
- Test: `tests/test_wiki_language.py` (neu)

**Interfaces:**
- Produces (alles in `spine/wiki/language.py`):
  - `DEFAULT_LANGUAGE = "de"`; `LANGUAGES_DIR = "languages"`; `SHIPPED_LANGUAGES = Path(__file__).parent / "lang"`; `PACK_FILES = ("pack.toml", "chat.md", "page.md", "readme.md", "index.md", "year.md")`
  - `README_PLACEHOLDERS`, `INDEX_PLACEHOLDERS`, `YEAR_PLACEHOLDERS` (Tupel, Reihenfolge wie in den Entscheidungen) und die erforderlichen `("areas",)`, `("tree",)`, `("chats",)`
  - `@dataclass(frozen=True) class LanguagePack`: `id: str`, `name: str`, `llm_language: str`, `folder: Path`, `chat: str`, `page: str`, `readme: str`, `index: str`, `year: str` (geprüfte Vorlagentexte), `date_pattern: str`, `none: str`, `dormant: str`, `counts: Mapping[str, tuple[str, str]]`; Methoden `date(self, iso: str) -> str` (nimmt `iso[:10]`, `YYYY-MM-DD`) und `count(self, kind: str, n: int) -> str`
  - `class PackError(ValueError)` mit `pack_id`; `class UnknownPack(PackError)` mit `valid: tuple[str, ...]`, `str()` = `no language pack '<id>'; available: de, en`; `class BrokenPack(PackError)` mit `why: str`, `str()` = `language pack '<id>' (<folder>): <why>`
  - `@dataclass(frozen=True) class PackList`: `packs: tuple[LanguagePack, ...]` (nach id), `broken: tuple[tuple[str, str], ...]` (id, why; nach id)
  - `list_packs(own: str | Path | None) -> PackList` – mitgelieferte, dann die Ordner in `own` (fehlt `own` oder existiert er nicht: nur mitgelieferte). Ein eigener Ordner ersetzt den mitgelieferten gleicher id, auch wenn er kaputt ist. Nur Ordner, keine versteckten (`.`); ein Ordnername, der keine id ist, steht in `broken`.
  - `find_pack(pack_id: str, own: str | Path | None) -> LanguagePack` – raises `UnknownPack` / `BrokenPack`

- [ ] **Step 1: Write the failing tests** in `tests/test_wiki_language.py` (Helfer `own_pack(tmp_path, id, **changes)` kopiert `SHIPPED_LANGUAGES / "en"` nach `tmp_path / "languages" / id` und überschreibt einzelne Dateien)

```python
def test_the_shipped_packs_are_de_and_en():
    listed = list_packs(None)
    assert [(p.id, p.name, p.llm_language) for p in listed.packs] == [
        ("de", "Deutsch", "German"), ("en", "English", "English")]
    assert listed.broken == ()

def test_a_pack_formats_dates_and_counts():
    de, en = find_pack("de", None), find_pack("en", None)
    assert de.date("2026-11-15T09:30:00Z") == "15.11.2026" and en.date("2026-11-15") == "2026-11-15"
    assert (de.count("chats", 1), de.count("chats", 7)) == ("1 Chat", "7 Chats")
    assert (en.count("pages", 1), en.count("pages", 0)) == ("1 topic page", "0 topic pages")

def test_the_shipped_headings_follow_the_language():
    assert "## Decisions" in find_pack("en", None).chat and "## Entscheidungen" in find_pack("de", None).chat
    assert template_headings(find_pack("en", None).page)[0] == "Current state"

def test_an_own_pack_is_listed_and_replaces_a_shipped_one(tmp_path):
    own_pack(tmp_path, "fr", **{"pack.toml": EN_TOML.replace('"English"', '"Français"', 1)})
    own_pack(tmp_path, "de", **{"pack.toml": EN_TOML.replace('"English"', '"Mein Deutsch"', 1)})
    listed = list_packs(tmp_path / "languages")
    assert [(p.id, p.name) for p in listed.packs] == [("de", "Mein Deutsch"), ("en", "English"), ("fr", "Français")]

@pytest.mark.parametrize("files, why", [
    ({"year.md": None}, "year.md is missing"),
    ({"pack.toml": "name = "}, "pack.toml"),
    ({"pack.toml": EN_TOML + 'extra = "x"\n'}, "unknown key(s): extra"),
    ({"pack.toml": EN_TOML.replace("{day}", "{dy}")}, "date"),
    ({"pack.toml": EN_TOML.replace('one = "{count} chat"', 'one = "chat"')}, "{count}"),
    ({"readme.md": "# $wiki\n"}, "$areas is missing"),
    ({"index.md": "$tree $oops\n"}, "unknown placeholder(s): $oops"),
    ({"page.md": "$overview $state $sections $sources\n"}, "H1"),   # page_template_findings
])
def test_a_broken_pack_is_listed_with_its_reason_and_hides_a_shipped_one(tmp_path, files, why):
    own_pack(tmp_path, "de", **files)                     # None: the file is removed
    listed = list_packs(tmp_path / "languages")
    assert [p.id for p in listed.packs] == ["en"]
    assert listed.broken[0][0] == "de" and why in listed.broken[0][1]
    with pytest.raises(BrokenPack, match=re.escape(why)):
        find_pack("de", tmp_path / "languages")

def test_a_folder_that_is_no_id_is_broken_and_files_are_ignored(tmp_path):
    (tmp_path / "languages" / "Fr").mkdir(parents=True)
    (tmp_path / "languages" / ".hidden").mkdir()
    (tmp_path / "languages" / "notes.txt").write_text("x")
    assert [id for id, _ in list_packs(tmp_path / "languages").broken] == ["Fr"]

def test_an_unknown_id_names_the_available_ones():
    with pytest.raises(UnknownPack, match=r"no language pack 'German'; available: de, en"):
        find_pack("German", None)

def test_every_pack_file_is_package_data():
    patterns = tomllib.loads(Path("pyproject.toml").read_text())["tool"]["setuptools"]["package-data"]["spine.wiki"]
    for file in SHIPPED_LANGUAGES.rglob("*"):
        if file.is_file():
            rel = file.relative_to(SHIPPED_LANGUAGES.parent).as_posix()
            assert any(fnmatch(rel, p) for p in patterns), rel
```

- [ ] **Step 2: Run them, expect FAIL** (`ModuleNotFoundError: spine.wiki.language`)

Run: `uv run --extra app --with pytest pytest -q tests/test_wiki_language.py`

- [ ] **Step 3: Implement.** Die Paketdateien:
  - `de/readme.md` (`en` entsprechend: `# Wiki “$wiki”`, `As of`, `[All pages]`, `[Chats by year]`, `## Recently added`):

    ```
    # Wiki „$wiki“

    Stand $latest · $chats · $pages

    → [Alle Seiten](INDEX.md) · [Chats nach Jahr](chats/)

    ## Zuletzt dazugekommen

    $recent

    $areas
    ```
  - `de/index.md` (`en`: `# All pages`, `As of`, `## Candidates`, `With $vocabulary_chats or more chats: $candidates`, `With fewer chats ($fewer_count)`):

    ```
    # Alle Seiten

    Stand $latest · $chats · $topics · $pages

    $tree

    ## Kandidaten

    Mit $vocabulary_chats oder mehr Chats: $candidates

    <details><summary>Mit weniger Chats ($fewer_count)</summary>

    $fewer

    </details>
    ```
  - `year.md` in beiden: `# Chats $year\n\n$chats\n`.
  - `en/chat.md`: die deutsche Vorlage mit `## Summary`, `## Decisions`, `## State changes`, `## Rejected`, `## Open questions`, `## Hard facts`. `en/page.md`: `$chat_count chats · $first – $last`, `**Related:** $related`, `**Contents:** $contents`, `## Current state`, `## Subtopics`, `## Decisions`, `## Rejected`, `## History`, `## Sources`, sonst gleich.

  Geprüft wird jedes Paket ganz beim Lesen; jeder Grund nennt die Datei (`pack.toml: <TOML-Fehler>`, `year.md is missing`, die Meldung von `load_template` beginnt mit dem Pfad): `pack.toml` wie in den Entscheidungen (unbekannte Schlüssel nennen: `unknown key(s): …`), `chat.md` mit `load_chat_template`, `page.md` mit `load_page_template` und `page_template_findings` (Forgejo-Slug; die Forge-Regel prüft `wiring` weiterhin), die drei Listenvorlagen mit `load_template` und den Platzhaltern oben. `OSError`/`UnicodeDecodeError`/`TOMLDecodeError`/`TemplateFileError` werden `BrokenPack` mit dem Grund (`os_reason` für `OSError`). `date`- und `count`-Muster prüft `string.Formatter().parse`. Die beiden Konstanten in `chatfile.py`/`pagefile.py` zeigen auf `lang/de/…`.

- [ ] **Step 4: Run them, expect PASS**, dann die volle Suite (die Konstanten zeigen auf dieselben Texte, nichts sonst ändert sich).

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/language.py spine/wiki/lang spine/wiki/templates spine/wiki/chatfile.py spine/wiki/pagefile.py pyproject.toml tests/test_wiki_language.py
git commit -m "feat(wiki): language packs de and en with their templates and texts"
```

---

### Task 2: Die Sprache ist eine Paket-`<id>` (Konfiguration und Prompts)

**Files:**
- Modify: `spine/config.py` (`Config`, `EnrichConfig`, `config_from_text`, `load_config`, `_WIKI_RULES`/`_WIKI_POSITIVE`), `spine/wiki/topics.py` (`Rules.recent_limit`), `spine/messages.py` (`CODES`), `spine_app/i18n/{de,en}.toml` (`core.config.*`), `spine/cli.py` (`_enrich_setup`, ~1374), `spine/wiring.py` (`_prepare_wiki` ~208/280, `prepared_sink_for` ~354), `spine/enrich/enricher.py:123`, `spine/wiki/synth.py:194,249` (Default `language`), `spine_app/queries/settings.py` (`GERMAN`)
- Test: `tests/test_config.py`, `tests/test_cli_enrich.py`, `tests/test_cli_wiki.py`, betroffene App-Tests

**Interfaces:**
- Consumes: `find_pack`, `UnknownPack`, `BrokenPack`, `DEFAULT_LANGUAGE`, `LANGUAGES_DIR` (Task 1)
- Produces:
  - `Config.languages: str | None = None` – `config_from_text` setzt `anchor_path(LANGUAGES_DIR, config_dir)`; ohne Datei `None` (nur mitgelieferte Pakete).
  - `EnrichConfig.language: str = DEFAULT_LANGUAGE` – eine id.
  - `Rules.recent_limit: int = 10`, Schlüssel `recent_limit` am Wiki-`[[sink]]` (in `_WIKI_RULES` und `_WIKI_POSITIVE`).
  - Codes `config.unknown_language` = `"{where} language {language!r} is no language pack; available: {valid}"` und `config.invalid_language` = `"{where} language pack {language!r} cannot be used: {why}"`; `where` ist `[enrich]:` bzw. `[[sink]] '<name>':`. Kataloge (`[core.config]`): DE `"{where} Sprache {language} ist kein Sprachpaket; vorhanden: {valid}"` / `"{where} Das Sprachpaket {language} ist nicht benutzbar: {why}"`, EN `"{where} language {language} is no language pack; available: {valid}"` / `"{where} language pack {language} cannot be used: {why}"`.
  - `load_config` prüft nach `config_from_text` `[enrich] language` (wenn `[enrich]` da ist) und das `language` jedes Wikis, das eines setzt, mit `find_pack(id, cfg.languages)`. `config_from_text` liest weiterhin keine Datei.
  - `_prepare_wiki(resolved, enrich, enrich_store, languages: str | None)`; `prepared_sink_for` gibt `cfg.languages`. Die Seiten-Prompts bekommen `find_pack(c.language or enrich.language, languages).llm_language` (die Vorlagen bleiben in dieser Task, wie sie sind).
  - `spine_app.queries.settings.GERMAN` entfällt; die App nimmt `DEFAULT_LANGUAGE` (die Auswahl kommt in Task 6).

- [ ] **Step 1: Write the failing tests** in `tests/test_config.py`

```python
def test_enrich_language_defaults_to_de(tmp_path):
    assert load(tmp_path, ENRICH).enrich.language == "de"

@pytest.mark.parametrize("where, toml", [
    ("[enrich]:", ENRICH + 'language = "German"\n'),
    ("[[sink]] 'wiki':", ENRICH + WIKI + 'language = "English"\n')])
def test_a_free_text_language_names_the_packs(tmp_path, where, toml):
    with pytest.raises(ConfigError) as exc:
        load(tmp_path, toml)
    assert exc.value.message.code == "config.unknown_language"
    assert str(exc.value).startswith(where) and "available: de, en" in str(exc.value)

def test_an_own_pack_can_be_chosen(tmp_path):
    copy_pack(tmp_path / "languages" / "fr")          # SHIPPED_LANGUAGES / "en", copied
    assert load(tmp_path, ENRICH + 'language = "fr"\n').enrich.language == "fr"

def test_a_broken_pack_fails_only_when_chosen(tmp_path):
    copy_pack(tmp_path / "languages" / "xx"); (tmp_path / "languages" / "xx" / "year.md").unlink()
    load(tmp_path, ENRICH + 'language = "en"\n')                          # not chosen: fine
    with pytest.raises(ConfigError, match="year.md is missing") as exc:
        load(tmp_path, ENRICH + 'language = "xx"\n')
    assert exc.value.message.code == "config.invalid_language"

def test_config_from_text_reads_no_pack(tmp_path):
    cfg = config_from_text(ENRICH + 'language = "zz"\n', tmp_path / "spine.toml")
    assert cfg.enrich.language == "zz" and cfg.languages == str(tmp_path / "languages")

def test_wiki_takes_recent_limit(tmp_path):
    assert load(tmp_path, ENRICH + WIKI + "recent_limit = 3\n").sinks["wiki"].wiki_rules == {"recent_limit": 3}
```

`test_wiki_takes_a_language` schreibt `"en"`; die Tupel mit `"German"` (≈ Zeilen 677, 1339) werden `"de"`. In `tests/test_cli_wiki.py` setzen `test_prepare_wiki_writes_pages_in_the_wikis_language` und `…_falls_back_to_the_enrich_language` (≈ 1359–1370) ids (`"de"`, `"en"`) und erwarten weiter „in English“ bzw. „German“ im System-Prompt. In `tests/test_cli_enrich.py`:

```python
def test_enrich_prompts_in_the_packs_llm_language(...):
    # [enrich] language = "en": the system prompt says "in English", not "en"
    assert "Per chat, in English:" in llm.calls[0][0]["content"]
```

- [ ] **Step 2: Run them, expect FAIL** (`EnrichConfig.language == "German"`, kein `config.unknown_language`)

Run: `uv run --extra app --with pytest pytest -q tests/test_config.py tests/test_cli_enrich.py tests/test_cli_wiki.py`

- [ ] **Step 3: Implement.** `load_config` fängt `UnknownPack` → `ConfigError("config.unknown_language", where=…, language=id, valid=", ".join(exc.valid))`, `BrokenPack` → `ConfigError("config.invalid_language", where=…, language=id, why=exc.why)`; Reihenfolge `[enrich]`, dann die Wikis in Deklarationsreihenfolge. Docstrings von `load_config`/`config_from_text` nennen das. `_enrich_setup` holt `find_pack(enrich.language, cfg.languages)` (Fehler: `f"{cmd}: {exc}"`) und gibt `Enricher(..., language=pack.llm_language)`; `_prepare_wiki` ebenso für `PageSetup.build(language=…)`, ein `PackError` wird dort `f"sink {name!r}: {exc}"` (rc 2 wie eine kaputte Vorlage). Die Defaults `language: str = EnrichConfig.language` in `enricher.py`/`synth.py` werden das Literal `"German"` (der LLM-Name von `DEFAULT_LANGUAGE`). Katalogtexte DE/EN für die zwei Codes. In `spine_app` überall `GERMAN` → `DEFAULT_LANGUAGE`; App-Tests, die `"German"`/`"English"` in eine spine.toml schreiben oder erwarten, nehmen `"de"`/`"en"` (z. B. `test_app_settings_web.py` ≈ 1301, 1904, 4076; `_GERMAN_NAMES` vergleicht vorerst mit `{"de"}`, Task 3 entfernt den Hinweis).

- [ ] **Step 4: Run them, expect PASS**, dann die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine/config.py spine/wiki/topics.py spine/messages.py spine/cli.py spine/wiring.py spine/enrich/enricher.py spine/wiki/synth.py spine_app tests
git commit -m "feat(config): language is the id of a language pack, checked when the config loads"
```

---

### Task 3: Chat- und Seitenvorlage aus dem Paket, das Paket am PageSetup

**Files:**
- Modify: `spine/wiring.py` (`_prepare_wiki`), `spine/wiki/pages.py` (`PageSetup`), `spine/sink/__init__.py` (`_build_wiki`), `spine/sink/wiki.py` (`WikiSink.__init__`: `name`), `spine/wiki/chatfile.py`, `spine/wiki/pagefile.py` (Konstanten weg), `spine_app/queries/settings.py`, `_settings_sinks.html` und Kataloge (`language_hint` weg)
- Test: `tests/test_cli_wiki.py`, `tests/wiki_helpers.py`, `tests/test_app_settings_web.py`, die Tests, die die Konstanten importieren (`test_wiki_synth.py`, `test_wiki_chatfile.py`, `test_wiki_pages.py`, `test_wiki_pagefile.py`, `test_config.py`)

**Interfaces:**
- Consumes: `find_pack`, `LanguagePack`, `DEFAULT_LANGUAGE` (Task 1); `Config.languages`, `EnrichConfig.language` (Task 2)
- Produces:
  - `_prepare_wiki(..., languages)` aus Task 2.
  - Home-Wiki: Chatvorlage = `chat_template` (gesetzt) sonst `find_pack(enrich.language if enrich else DEFAULT_LANGUAGE, languages).chat`.
  - Mit `maintain_pages`: Paket des Wikis = `find_pack(c.language or enrich.language, languages)` (ohne `[enrich]`: `c.language or DEFAULT_LANGUAGE`); Seitenvorlage = `page_template` sonst `pack.page`; die Forge-Prüfung `page_template_findings` gilt für beide.
  - `PageSetup.pack: LanguagePack` (neues Feld); `PageSetup.build(client, *, template, page_prompt, split_prompt, pack, chars_per_token, page_rules, slug=…, progress=None)` – `language` entfällt, Writer und Splitter bekommen `pack.llm_language`.
  - `WikiSink(..., name: str = "wiki")`; `_build_wiki` gibt `name=c.name`.
  - `DEFAULT_CHAT_TEMPLATE`, `DEFAULT_PAGE_TEMPLATE` entfallen. `tests/wiki_helpers.py`: `CHAT_TEMPLATE = find_pack("de", None).chat`, `PAGE_TEMPLATE = find_pack("de", None).page`, `page_setup(..., pack=find_pack("de", None))` statt `language=`.
  - `WikiForm.language_hint`, `settings.sinks.wiki.language_hint_html` und die Tests `test_wiki_language_hint*` entfallen (die Pakete bringen die Überschriften mit).

- [ ] **Step 1: Write the failing tests** in `tests/test_cli_wiki.py` (Helfer `_prepared_wiki` gibt es; er bekommt die Sprachen als ids)

```python
def test_prepare_wiki_writes_pages_in_the_wikis_pack(tmp_path, monkeypatch, close_after):
    prepared, error, llm = _prepared_wiki(tmp_path, monkeypatch, close_after, "de", wiki_language="en")
    assert error is None and prepared["pages"].pack.id == "en"
    assert template_headings(prepared["pages"].template)[0] == "Current state"
    assert "all text is in English" in system_prompt(llm)

def test_prepare_wiki_falls_back_to_the_summary_pack(tmp_path, monkeypatch, close_after):
    prepared, error, _ = _prepared_wiki(tmp_path, monkeypatch, close_after, "en", wiki_language=None)
    assert prepared["pages"].pack.id == "en" and "## Decisions" in prepared["chat_template"]

def test_an_own_page_template_wins_over_the_pack(tmp_path, monkeypatch, close_after):
    # page_template = "mine.md" (headings "## Mine"), language = "en"
    prepared, _, _ = _prepared_wiki(..., wiki_language="en", page_template="mine.md")
    assert template_headings(prepared["pages"].template) == ("Mine",) and prepared["pages"].pack.id == "en"

def test_the_home_wikis_chat_files_follow_the_summary_language(tmp_path, ...):
    # [enrich] language = "en", the home wiki's language = "de"; `spine sync` as the existing
    # chat-file tests run it: the chat file has the English headings
    assert "## Summary" in chat_file_text and "## Zusammenfassung" not in chat_file_text
```

- [ ] **Step 2: Run them, expect FAIL** (`TypeError: … unexpected keyword 'pack'` bzw. deutsche Überschriften)

Run: `uv run --extra app --with pytest pytest -q tests/test_cli_wiki.py -k "pack or chat_files_follow"`

- [ ] **Step 3: Implement.** Ein `PackError` beim Laden der Chatvorlage wird wie in Task 2 `f"sink {name!r}: {exc}"`. Docstrings von `_prepare_wiki`, `PageSetup`, `WikiSink` nennen das Paket. Konstanten-Importe in den Tests ersetzen; `test_cli_wiki.py` ≈ 1095 auf ids umstellen.

- [ ] **Step 4: Run them, expect PASS**, dann die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine/wiring.py spine/wiki/pages.py spine/sink spine/wiki/chatfile.py spine/wiki/pagefile.py spine_app tests
git commit -m "feat(wiki): chat and page template from the language packs"
```

---

### Task 4: README als Einstieg, INDEX und Jahreslisten aus dem Paket

**Files:**
- Modify: `spine/wiki/report.py` (`render_readme` neu, `render_index`, `render_year_index`, `_page_line`, `_chat_text`, `_latest`), `spine/sink/wiki.py` (`_write_derived`), `spine/wiki/repo.py` (`WIKI_PATHS`), `spine/wiki/remote.py` (`_GENERATED`), `spine/wiki/templates/SCHEMA.md` (Layout)
- Test: `tests/test_wiki_report.py`, `tests/test_sink_wiki.py`, `tests/test_wiki_remote.py`

**Interfaces:**
- Consumes: `LanguagePack` (Task 1), `Rules.recent_limit` (Task 2), `PageSetup.pack`, `WikiSink.name` (Task 3)
- Produces (`spine/wiki/report.py`):
  - `render_readme(name: str, model: TopicModel, chats: Sequence[ChatRecord], pages: Mapping[str, PageStatus], rules: Rules, pack: LanguagePack) -> str`
  - `render_index(model, chats, pages, rules, pack) -> str` – der heutige Inhalt, Wörter und Daten aus dem Paket
  - `render_year_index(year: str, chats, pack) -> str`
  - Jede fügt die gerenderten Teile mit `Template(pack.<vorlage>).substitute(...)` ein, macht drei und mehr Zeilenenden zu zwei und endet mit genau einem `\n`. Leere Liste: `- {pack.none}`; leerer Kandidatentext und `$latest` ohne Chats: `pack.none`.
  - `_write_derived` schreibt `README.md` (`render_readme(self.name, …, self.pages.pack)`), `INDEX.md`, die Jahreslisten mit `self.pages.pack`; `WIKI_PATHS` und `_GENERATED` enthalten `INDEX.md`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_wiki_report.py` (Daten aus `test_index_is_a_tree_of_pages_with_descriptions`, als Fixture `tree`):

```python
DE, EN = find_pack("de", None), find_pack("en", None)

def test_readme_is_a_short_entry(tree):
    model, chats, pages = tree
    assert render_readme("team-ada", model, chats, pages, Rules(recent_limit=2), DE) == (
        "# Wiki „team-ada“\n\nStand 25.05.2026 · 22 Chats · 5 Themenseiten\n\n"
        "→ [Alle Seiten](INDEX.md) · [Chats nach Jahr](chats/)\n\n"
        "## Zuletzt dazugekommen\n\n"
        "- [Hermes Agent](pages/ai/v.md) · 25.05.2026\n- [Skills](pages/ai/v/s.md) · 25.05.2026\n\n"
        "## ai\n\n[Hermes Agent](pages/ai/v.md) · [V \\[w\\]](pages/ai/v-w.md)\n\n"
        "## garden\n\n[Old garden](pages/garden/old.md)\n\n"
        "## homelab\n\n[homelab/x](pages/homelab/x.md)\n")

def test_an_empty_wiki_has_a_short_readme():
    model = build_model([], TopicsFile({}), {}, Rules(), TODAY)
    text = render_readme("w", model, [], {}, Rules(), EN)
    assert "As of none · 0 chats · 0 topic pages" in text and "## Recently added\n\n- none\n" in text
    assert "$" not in text and text.endswith("- none\n")

def test_index_follows_the_pack(tree):
    model, chats, pages = tree
    de = render_index(model, chats, pages, Rules(), DE)
    assert de.startswith("# Alle Seiten\n\nStand 25.05.2026 · 22 Chats · 7 Themen · 5 Themenseiten\n")
    assert "- [Skills](pages/ai/v/s.md) · 3 Chats · 08.05.2026 – 25.05.2026\n" in de
    assert "· ruht\n" in de and "Mit 2 oder mehr Chats: `web/c` (2)" in de
    assert "- [Old garden](pages/garden/old.md) — Beds. · 3 chats · 2025-01-01 – 2025-01-20 · dormant" \
        in render_index(model, chats, pages, Rules(), EN)

def test_year_list_follows_the_pack():
    # one chat of 2026-11-15, title "T", file chats/2026/c-1.md (built as in the existing year test)
    chats = [year_chat("c:1", "2026-11-15", "T", "chats/2026/c-1.md")]
    assert render_year_index("2026", chats, DE) == "# Chats 2026\n\n- [15.11.2026 T](c-1.md)\n"
    assert render_year_index("2025", chats, EN) == "# Chats 2025\n\n- none\n"

def test_no_word_of_the_lists_is_in_the_code(tmp_path, tree):
    # a pack "xx" whose texts are symbols and whose templates are only placeholders
    pack = symbol_pack(tmp_path)          # none="∅", dormant="⌛", counts "{count}#", date "{day}/{month}/{year}"
    model, chats, pages = tree
    texts = [render_readme("w", model, chats, pages, Rules(), pack),
             render_index(model, chats, pages, Rules(), pack),
             render_year_index("2026", chats, pack)]
    given = words_of(model, chats, pages)   # ids, titles, descriptions, paths, area names, "w"
    for text in texts:
        assert set(re.findall(r"[A-Za-z]{2,}", text)) <= given
```

Die bisherigen `render_index`/`render_year_index`-Tests bekommen `EN` und die neuen Texte; `test_wiki_remote.py`: `assert _GENERATED.fullmatch("INDEX.md")`. In `tests/test_sink_wiki.py`:

```python
def test_index_md_belongs_to_spine(tmp_path, ...):
    # a hand-made INDEX.md is overwritten and committed with README.md
    (repo / "INDEX.md").write_text("mine\n"); run finish
    assert (repo / "INDEX.md").read_text().startswith("# Alle Seiten")
    assert "INDEX.md" in git_ls_files(repo) and "[Alle Seiten](INDEX.md)" in (repo / "README.md").read_text()

def test_a_wiki_without_pages_writes_no_index(tmp_path, ...):    # pages=None
    assert not (repo / "INDEX.md").exists()

def test_switching_a_wiki_to_en_rewrites_lists_and_headings(tmp_path, ...):
    # finish with page_setup(pack=DE): two pages; page data of ai/v gets a section "Decisions"
    # then a WikiSink with page_setup(template=EN.page, pack=EN), UnreachableLLM, finish again
    assert "## Recently added" in readme and "# All pages" in index
    assert "## Current state" in other_page and its overview text is unchanged
    assert "ai/v" page file unchanged and "invalid page" in review_md
```

- [ ] **Step 2: Run them, expect FAIL** (`ImportError: render_readme`)

Run: `uv run --extra app --with pytest pytest -q tests/test_wiki_report.py tests/test_sink_wiki.py tests/test_wiki_remote.py`

- [ ] **Step 3: Implement.** Bereichszeilen, „Zuletzt dazugekommen“ und Kopfzahlen wie in den Entscheidungen; Linktexte mit `escape` wie heute; ein eigenes Thema heißt nach seiner id. `$tree` ist der heutige Teil „je Bereich `## area` und Baum“; `$candidates` die Liste `` `id` (n) `` mit `, `; `$fewer` die Zeilen `` - `id` ``. Der Docstring des Moduls nennt `INDEX.md` und die Pakete; `SCHEMA.md` (Englisch) bekommt im Layout `README.md  entry: newest topics, the top topics per area` und `INDEX.md  index: the topic pages per area as a tree, the topic candidates`, und „Every `README.md` and `INDEX.md` is an index page without front matter“.

- [ ] **Step 4: Run them, expect PASS**, dann die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine/wiki/report.py spine/sink/wiki.py spine/wiki/repo.py spine/wiki/remote.py spine/wiki/templates/SCHEMA.md tests
git commit -m "feat(wiki): README.md is a short entry, INDEX.md the full index, both in the wiki's language"
```

---

### Task 5: Eigene Pakete in der Sicherung

**Files:**
- Modify: `spine/backup_config.py` (`_named_paths`, Docstrings von `config_files`, `allowed_config_names`)
- Test: `tests/test_backup_config.py`

**Interfaces:**
- Consumes: `PACK_FILES` (Task 1), `Config.languages`, die gewählten ids (Task 2)
- Produces: `_named_paths(cfg)` nennt zusätzlich, für jede gewählte id (`[enrich] language`, dann jedes Wiki-`language`, je einmal) und wenn `cfg.languages` gesetzt ist, `Path(cfg.languages) / id / name` für jeden Namen aus `PACK_FILES`. `config_files` nimmt davon, was existiert; `allowed_config_names` erlaubt sie, ob sie existieren oder nicht.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_config_part_takes_the_chosen_own_pack(tmp_path):
    copy_pack(tmp_path / "languages" / "fr"); copy_pack(tmp_path / "languages" / "xx")
    cfg = write_config(tmp_path, ENRICH + 'language = "fr"\n')
    names = [name for name, _ in config_files(cfg, tmp_path / "spine.toml").files]
    assert [n for n in names if n.startswith("languages/")] == [f"languages/fr/{f}" for f in sorted(PACK_FILES)]

def test_a_shipped_pack_brings_no_file(tmp_path):
    cfg = write_config(tmp_path, ENRICH + 'language = "en"\n')
    assert [n for n, _ in config_files(cfg, tmp_path / "spine.toml").files] == ["spine.toml", "areas.txt"]

def test_restore_writes_the_chosen_pack_and_the_config_loads(tmp_path):
    zip_path = backup_of(source_instance_with_pack("fr"), only="config")
    restore_config(BackupZip(zip_path), empty / "spine.toml")
    assert load_config(empty / "spine.toml").enrich.language == "fr"

def test_restore_refuses_a_pack_file_the_config_does_not_choose(tmp_path):
    z = zip_with_config(ENRICH + 'language = "en"\n', extra={"languages/fr/pack.toml": b"x"})
    with pytest.raises(BackupError, match="languages/fr/pack.toml"):
        config_restore_preview(z, target / "spine.toml")
```

(Die Reihenfolge der Namen im Teil folgt der heutigen Logik; der Test vergleicht sortiert, falls sie anders ausfällt.)

- [ ] **Step 2: Run them, expect FAIL** (keine `languages/`-Einträge)

Run: `uv run --extra app --with pytest pytest -q tests/test_backup_config.py`

- [ ] **Step 3: Implement** in `_named_paths`; Modul-Docstring: „… and the files of the language packs it chooses below `languages/`“.

- [ ] **Step 4: Run them, expect PASS**, dann `tests/test_backup*.py tests/test_app_backup.py` und die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine/backup_config.py tests/test_backup_config.py
git commit -m "feat(backup): the config part brings the own language packs the config chooses"
```

---

### Task 6: App – Sprache der Zusammenfassung als Auswahl

**Files:**
- Modify: `spine_app/queries/settings.py` (`SettingsView`, `EnrichForm`), `spine_app/web/settings/processing.py` (`page_context`, `save_enrich`), `spine_app/web/templates/_settings_processing.html`, `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: `list_packs`, `DEFAULT_LANGUAGE`, `LANGUAGES_DIR` (Task 1)
- Produces:
  - `SettingsView.languages: tuple[tuple[str, str], ...]` (id, `name`) und `SettingsView.broken_languages: tuple[tuple[str, str], ...]` (id, why), aus `list_packs(config_dir / LANGUAGES_DIR)`.
  - `language_choices(languages, current: str) -> list[tuple[str, str]]` in `spine_app/web/settings/__init__.py`: die Pakete, und wenn `current` keines ist, zuletzt `(current, t("settings.languages.unknown", id=current))`. Task 7 nutzt sie.
  - Das Template-Makro `broken_languages(view)` in `_settings_processing.html` (ein `note("warning")` je kaputtem Paket mit `settings.languages.broken`); Task 7 ruft es in der Wiki-Karte auf.

**Texte** (DE / EN):

| Schlüssel | DE | EN |
|---|---|---|
| `settings.processing.language_change` | Gilt für neue und wachsende Chats; bestehende Zusammenfassungen bleiben. | Applies to new and growing chats; existing summaries stay as they are. |
| `settings.languages.unknown` | {id} (unbekannt) | {id} (unknown) |
| `settings.languages.broken` | Das Sprachpaket „{id}“ fehlt in der Auswahl: {why} | The language pack “{id}” is not in the list: {why} |
| `settings.processing.more_language_html` (geändert, ohne `{german}`) | <b>Sprache:</b> die der Zusammenfassungen. Zur Wahl stehen die mitgelieferten Sprachpakete und die im Ordner <code>languages/</code> neben <code>spine.toml</code>. | <b>Language:</b> that of the summaries. The choice holds the shipped language packs and those in the folder <code>languages/</code> next to <code>spine.toml</code>. |

`settings.processing.language_line` zeigt den `name` des Pakets (eine unbekannte id als sie selbst).

- [ ] **Step 1: Write the failing tests**

```python
def test_the_language_is_a_choice_of_the_packs(client, inst):
    copy_pack(inst.folder / "languages" / "fr", name="Français")
    select = page(client).select_one("select[name=language]")
    assert [(o["value"], o.text) for o in select.select("option")] == [
        ("de", "Deutsch"), ("en", "English"), ("fr", "Français")]
    assert select.select_one("option[selected]")["value"] == "de"      # no [enrich] yet

def test_saving_a_language_writes_its_id(client, inst, enrich):
    assert save_enrich(client, language="en").status_code == 303
    assert toml(inst)["enrich"]["language"] == "en"

def test_a_language_outside_the_packs_shows_as_unknown_and_saving_repairs_it(client, inst, enrich):
    set_by_hand(inst, enrich_language="German")
    html = page(client)
    assert "German (unbekannt)" == html.select_one("select[name=language] option[selected]").text
    assert "kein Sprachpaket; vorhanden: de, en" in html.text           # the core's config error
    assert save_enrich(client, language="de").status_code == 303 and load_config(inst.config_path)

def test_a_broken_pack_is_named_with_its_reason(client, inst):
    copy_pack(inst.folder / "languages" / "xx"); (inst.folder / "languages" / "xx" / "year.md").unlink()
    assert "Das Sprachpaket „xx“ fehlt in der Auswahl:" in page(client).text and "year.md is missing" in page(client).text

def test_the_language_says_when_it_applies(client, inst):
    assert "Gilt für neue und wachsende Chats; bestehende Zusammenfassungen bleiben." in page(client).text
```

`test_the_language_models_check…`/`test_a_language_change_starts_no_check` und die englischen Texttests (≈ 4046, 4076) auf ids und neue Texte umstellen.

- [ ] **Step 2: Run them, expect FAIL** (ein Textfeld statt `select`)

Run: `uv run --extra app --with pytest pytest -q tests/test_app_settings_web.py -k "language or pack"`

- [ ] **Step 3: Implement.** Das Feld wird `select_field(form, t("settings.processing.language"), "language", language_choices(view.languages, form.language))`, darunter `language_change` als `<p class="d">`. `save_enrich` nimmt den Wert wie gesendet (leer → `DEFAULT_LANGUAGE`); ob er gilt, entscheidet `load_config` beim Schreiben.

- [ ] **Step 4: Run them, expect PASS**, dann `tests/test_app_i18n.py` und die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests/test_app_settings_web.py
git commit -m "feat(app): choose the summaries' language from the language packs"
```

---

### Task 7: App – Sprache eines Wikis als Auswahl

**Files:**
- Modify: `spine_app/web/settings/sinks.py` (`_wiki_form`, `_WikiInput`), `spine_app/web/templates/_settings_sinks.html` (`wiki_fields`, Karte), `spine_app/i18n/{de,en}.toml`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: `language_choices`, `SettingsView.languages`, Makro `broken_languages` (Task 6)
- Produces: `_WikiInput.language: str | None` und `raw_language: str | None` – `None`, wenn das Formular kein Feld `language` hatte; `write` lässt dann `language` in der Tabelle, wie es steht. `""` entfernt den Schlüssel (wie die Zusammenfassung), eine id setzt ihn.

**Texte** (DE / EN):

| Schlüssel | DE | EN |
|---|---|---|
| `settings.sinks.wiki.language` (geändert) | Sprache des Wikis | Language of the wiki |
| `settings.sinks.wiki.language_same` | wie die Zusammenfassung ({name}) | as the summaries ({name}) |
| `settings.sinks.wiki.language_change_html` | <code>README.md</code>, <code>INDEX.md</code>, die Jahreslisten und die Überschriften der Seiten wechseln beim nächsten Lauf. Den Text einer Seite schreibt erst ihr nächster Neubau in der neuen Sprache, alle auf einmal <code>spine wiki regen --all</code>. | <code>README.md</code>, <code>INDEX.md</code>, the year lists and the headings of the pages change with the next run. The text of a page changes when it is next rebuilt, all of them at once with <code>spine wiki regen --all</code>. |
| `settings.sinks.wiki.more_language_html` (geändert) | <b>Sprache des Wikis:</b> die der Themenseiten, der <code>README.md</code>, der <code>INDEX.md</code> und der Jahreslisten. Die Chat-Dateien bleiben in der Sprache ihrer Zusammenfassung. | <b>Language of the wiki:</b> that of the topic pages, the <code>README.md</code>, the <code>INDEX.md</code> and the year lists. The chat files stay in the language of their summary. |

Entfernt: `settings.sinks.wiki.language_placeholder`. (`language_hint_html` ist seit Task 3 weg.)

- [ ] **Step 1: Write the failing tests**

```python
def test_the_wiki_language_offers_same_as_the_summaries_first(client, inst, forge_wiki):
    options = wiki_form(client, "wiki").select("select[name=language] option")
    assert [(o["value"], o.text) for o in options] == [
        ("", "wie die Zusammenfassung (Deutsch)"), ("de", "Deutsch"), ("en", "English")]

def test_saving_a_wiki_language_writes_its_id_and_same_removes_it(client, inst, forge_wiki):
    assert _wiki(client, original_name="wiki", language="en").status_code == 303
    assert sink(inst, "wiki")["language"] == "en"
    assert _wiki(client, original_name="wiki", language="").status_code == 303
    assert "language" not in sink(inst, "wiki")

def test_a_wiki_without_pages_shows_no_language_and_keeps_it(client, inst, forge_wiki):
    set_by_hand(inst, wiki={"maintain_pages": False, "language": "en"})
    assert wiki_form(client, "wiki").select_one("select[name=language]") is None
    form = form_data(wiki_form(client, "wiki"))            # what the page sends: no language field
    assert client.post("/settings/wiki", data=form).status_code == 303
    assert sink(inst, "wiki")["language"] == "en"

def test_the_wiki_language_says_what_changes_when(client, inst, forge_wiki):
    assert "spine wiki regen --all" in wiki_form(client, "wiki").text
```

`test_app_settings_web.py` ≈ 1904 und ≈ 4185 (englischer Hinweistext) anpassen bzw. entfernen.

- [ ] **Step 2: Run them, expect FAIL** (Textfeld, `language` fehlt nie)

Run: `uv run --extra app --with pytest pytest -q tests/test_app_settings_web.py -k "wiki_language or wiki_without_pages"`

- [ ] **Step 3: Implement.** In `wiki_fields` steht die Auswahl nur bei `form.maintain_pages` (dem gespeicherten bzw. gesendeten Wert; ein neues Wiki hat den Default `true`): erste Option `("", t("settings.sinks.wiki.language_same", name=<Name des Pakets der Zusammenfassung>))`, dann `language_choices(view.languages, form.language)` ohne leere id, darunter `language_change_html`. Die Wiki-Karte ruft `broken_languages(view)` auf.

- [ ] **Step 4: Run them, expect PASS**, dann `tests/test_app_i18n.py` und die volle Suite.

- [ ] **Step 5: Commit**

```bash
git add spine_app tests/test_app_settings_web.py
git commit -m "feat(app): choose a wiki's language from the language packs"
```

---

### Task 8: Doku und Beispielkonfiguration

**Files:**
- Modify: `docs/wiki.md`, `docs/enrichment.md`, `docs/app.md`, `spine.toml.example`; vorher `grep -rn "German\|language\|templates/chat\|templates/page\|README.md" docs/*.md README.md spine.toml.example` für weitere Stellen (z. B. `docs/architecture.md`)

**Interfaces:**
- Consumes: alles Vorige; die Doku beschreibt den Stand, nicht den Übergang (kein „früher“, kein „migrate“).

- [ ] **Step 1: `docs/wiki.md`.** Neuer Abschnitt `## Languages` (nach „Topic pages“): was ein Paket ist, `pack.toml` mit seinen Schlüsseln (Block aus „Entscheidungen“), die fünf Vorlagen und ihre Platzhalter, `spine/wiki/lang/<id>/` und `languages/<id>/` neben `spine.toml` (ersetzt gleiche id; kaputt und gewählt = Konfigurationsfehler; die Sicherung nimmt gewählte mit), was dem Paket des Wikis folgt und was der Zusammenfassung, wann ein Wechsel greift (Spec §7). „The repo“-Baum: `INDEX.md`. „Generated: …“: `README.md` als Einstieg (Kopfzeile, `recent_limit`, Bereichszeilen), `INDEX.md` als voller Index, beide gehören Spine. „The end of a run“ (≈ 237, 245): `INDEX.md` in den Listen. „Your own templates and prompts“: Chat- und Seitenvorlage kommen aus dem Paket, `chat_template`/`page_template` gehen vor; der Absatz über `language = "English"` und deutsche Überschriften wird durch einen Verweis auf „Languages“ ersetzt. `review_limit`-Absatz: `recent_limit` daneben.

- [ ] **Step 2: `docs/enrichment.md`** (≈ 6, 33, 58): `[enrich] language` ist die id eines Pakets (`de` Vorgabe, `en`), der Prompt bekommt dessen `llm_language` als `$language`; ein Wechsel gilt für neue und wachsende Chats.

- [ ] **Step 3: `docs/app.md`** (≈ 438, 500): Verarbeitung – **Language** ist eine Auswahl der Pakete mit dem Satz zum Geltungsbereich; Ziele/Wiki – **Language of the wiki** mit „as the summaries“, fehlt bei `maintain_pages = false`; der Absatz zum deutschen Seitenvorlagen-Hinweis entfällt; ein kaputtes Paket wird mit Grund genannt.

- [ ] **Step 4: `spine.toml.example`** (≈ 136, 149, 160, 188, 197): `# language = "de"  # its prose: a language pack (de, en, or languages/<id>/)`, am Wiki `# language = "en"  # its pages, README.md, INDEX.md (default: [enrich] language)`, `# recent_limit = 10  # topics under "recently added" in README.md`; der Hinweis auf deutsche Überschriften der Seitenvorlage entfällt.

- [ ] **Step 5: Prüfen:** `awk 'length > 100' docs/wiki.md docs/enrichment.md docs/app.md` gibt nichts aus; `grep -rn "German headings\|empty means German\|templates/chat.md\|templates/page.md" docs/*.md spine.toml.example` gibt nichts aus; volle Suite grün.

- [ ] **Step 6: Commit**

```bash
git add docs/wiki.md docs/enrichment.md docs/app.md spine.toml.example
git commit -m "docs: language packs, README.md as the entry and INDEX.md"
```

---

## Abschlussmeldung an den Nutzer (nicht in die Doku)

Nach dem Bau sagt die Abschlussmeldung: In `spine.toml` von Hand `[enrich] language` und jedes
Wiki-`language` von „German“/„English“ auf `de`/`en` umstellen (oder die Zeile löschen: Vorgabe
`de`); bis dahin zeigen CLI und App den Konfigurationsfehler. Danach `spine wiki regen --all`, wer
die Seiten eines Wikis sofort ganz in der neuen Sprache haben will.
