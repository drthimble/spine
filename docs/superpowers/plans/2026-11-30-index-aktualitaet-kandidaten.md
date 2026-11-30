# INDEX.md: Aktualität je Seite, Kandidaten ausgelagert — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jede Themenzeile der INDEX.md zeigt das Datum ihrer Seite und wie viele Chats noch fehlen; die Kandidaten mit wenigen Chats stehen in `_meta/candidates.md` statt in der INDEX.md.

**Architecture:** `report.py` rendert die Zeile mit zwei neuen Teilen aus `PageStatus` (`regenerated`, `behind`) und die neue Datei (`render_candidates`). Die Wörter kommen aus zwei neuen, optionalen Einträgen im Sprachpaket; fehlen sie in einem eigenen Paket, gelten die des ausgelieferten Pakets derselben id, sonst die englischen. Der Sink schreibt die neue Datei; sie zählt zu den erzeugten Dateien.

**Tech Stack:** Python 3.13 stdlib, pytest.

**Spec:** `docs/superpowers/specs/2026-11-30-wiki-einstieg-index-design.md` (Abschnitt „Design: Spine“). Low hanging fruit: nichts darüber hinaus.

**Testlauf:** `uv run --extra app --with pytest pytest -q -p no:cacheprovider` aus dem Worktree-Root. Basis: 4442 grün.

## Global Constraints

- Code, Kommentare, Commit-Messages englisch; Plan deutsch.
- Keine Datum von heute in erzeugten Dateien: ein unveränderter Lauf schreibt dieselben Bytes.
- Ein eigenes Sprachpaket von heute (ohne die neuen Einträge, mit `$fewer` im `index.md`) bleibt gültig und rendert ohne Fehler.
- `_meta/candidates.md` ist englisch wie `review.md`.
- Merge und Push nur auf Wort des Users.

## Review Focus

1. Seite ohne Seitendaten (`regenerated is None`) oder nicht verlinkbar: keine neuen Teile, Zeile wie heute. → Task 1, `test_index_line_without_page_data_is_unchanged`.
2. `behind == 0`: kein „fehlen“-Teil; `behind == 1`: Singular. → Task 1, `test_index_line_shows_page_date_and_missing_chats`.
3. Eigenes Paket ohne `page_from`/`count.missing`: Wörter aus dem ausgelieferten Paket derselben id, bei fremder id aus `en`. → Task 1, `test_own_pack_without_new_words_falls_back`.
4. Eigenes `index.md`, das noch `$fewer` nutzt: rendert weiter die Liste. → Task 2, `test_own_index_template_with_fewer_still_works`.
5. Keine Kandidaten mit wenigen Chats: `_meta/candidates.md` mit `- none`, INDEX-Zeile mit 0. → Task 2, `test_candidates_file_lists_the_single_labels`.

---

### Task 1: Seitendatum und fehlende Chats in der Themenzeile

**Files:**
- Modify: `spine/wiki/language.py` (`_TEXTS`, `_KINDS`, `LanguagePack`, `_pack_toml`, `_check`), `spine/wiki/lang/de/pack.toml`, `spine/wiki/lang/en/pack.toml`, `spine/wiki/report.py` (`_page_line`)
- Test: `tests/test_wiki_language.py`, `tests/test_wiki_report.py`
- Doku: `docs/wiki-pages.md` (Abschnitt pack.toml)

**Interfaces:**
- Produces: `LanguagePack.page_from: str` (Text mit genau `{date}`), `LanguagePack.counts["missing"]` (Singular/Plural mit `{count}`); `pack.page(iso) -> str` = `page_from.format(date=self.date(iso))`.
- Ausgelieferte Wörter: de `page_from = "Seite vom {date}"`, `missing = { one = "{count} Chat fehlt", other = "{count} Chats fehlen" }`; en `page_from = "page of {date}"`, `missing = { one = "{count} chat missing", other = "{count} chats missing" }`.

- [ ] **Step 1: Tests schreiben**

```python
def test_index_line_shows_page_date_and_missing_chats(tree):
    model, chats, pages = tree   # wie test_index_is_a_tree_of_pages_with_descriptions
    # eine verlinkte Seite mit regenerated="2026-05-28", behind=3 und eine mit behind=1 im Fixture setzen
    de = render_index(model, chats, pages, Rules(), DE)
    assert " · Seite vom 28.05.2026 · 3 Chats fehlen\n" in de
    assert " · 1 Chat fehlt" in de
    en = render_index(model, chats, pages, Rules(), EN)
    assert " · page of 2026-05-28 · 3 chats missing\n" in en

def test_index_line_without_page_data_is_unchanged(tree):
    # Seite mit regenerated=None oder linkable=False: Zeile endet wie heute nach dem Zeitraum (bzw. „ruht“)

def test_own_pack_without_new_words_falls_back(tmp_path):
    old_toml = EN_TOML.replace('page_from = "page of {date}"\n', "")  # plus count.missing entfernen
    own_pack(tmp_path, "en", **{"pack.toml": old_toml})
    assert find_pack("en", tmp_path).page("2026-05-28") == "page of 2026-05-28"
    own_pack(tmp_path, "fr", **{"pack.toml": old_toml.replace('"English"', '"Français"', 1)})
    assert find_pack("fr", tmp_path).count("missing", 2) == "2 chats missing"
```

Dazu in der Parametrisierung kaputter Pakete: `page_from` ohne `{date}` → „page_from must use {date}“; leeres `count.missing.one` → wie die anderen Zählformen.

- [ ] **Step 2: Laufen lassen, schlägt fehl** — `uv run --extra app --with pytest pytest -q -p no:cacheprovider tests/test_wiki_language.py tests/test_wiki_report.py` → FAIL (`page` unbekannt, Wörter fehlen).

- [ ] **Step 3: Implementieren.** `page_from` und `count.missing` sind in `pack.toml` erlaubt, aber nicht Pflicht (`_keys` mit Pflicht- und optionalen Schlüsseln). Fehlen sie, nimmt `_check` sie aus dem ausgelieferten Paket derselben id, sonst aus `en` (beide liegen unter `SHIPPED_LANGUAGES`). `_page_line` hängt nur bei `status.linkable` an: ` · {pack.page(status.regenerated)}`, wenn `regenerated`; ` · {pack.count('missing', status.behind)}`, wenn `behind > 0`; nach „ruht“. Doku in `docs/wiki-pages.md` nachziehen. Bestehende Erwartungen in `test_wiki_report.py`, deren Fixture `regenerated` setzt, anpassen.

- [ ] **Step 4: Grün** — gleicher Befehl → PASS; dann die ganze Suite.

- [ ] **Step 5: Commit** — `feat(wiki): index line shows the page date and missing chats`

### Task 2: Kandidaten mit wenigen Chats nach `_meta/candidates.md`

**Files:**
- Modify: `spine/wiki/report.py` (`render_index`, neu `render_candidates`), `spine/wiki/lang/de/index.md`, `spine/wiki/lang/en/index.md`, `spine/sink/wiki.py` (`_write_derived`), `spine/wiki/repo.py` (`WIKI_PATHS`), `spine/wiki/remote.py` (`_GENERATED`)
- Test: `tests/test_wiki_report.py`, `tests/test_wiki_repo.py` (Z. 104), `tests/test_wiki_remote.py` (`_GENERATED`, Z. 643), `tests/test_sink_wiki.py`
- Doku: `docs/wiki-files.md`, `docs/wiki-pages.md` (Platzhalter `$fewer`)

**Interfaces:**
- Produces: `render_candidates(model: TopicModel, rules: Rules) -> str` — englisch, dieselben Kandidaten wie heute `$fewer` (0 < Chats < `rules.vocabulary_chats`), sortiert nach id.

- [ ] **Step 1: Tests schreiben**

```python
def test_candidates_file_lists_the_single_labels():
    # Chats wie test_index_counts_candidates_and_single_labels
    assert render_candidates(model, Rules()) == (
        "# Candidates with fewer than 2 chats\n\n3 topics, by id.\n\n"
        "- `ai/b`\n- `homelab/c`\n- `homelab/c/d`\n")
    assert render_candidates(empty_model, Rules()).endswith("- none\n")

def test_index_links_the_candidates_file():
    text = render_index(model, chats, {}, Rules(), EN)
    assert text.endswith("With fewer chats: 3 · [list](_meta/candidates.md)\n")
    assert "<details>" not in text

def test_own_index_template_with_fewer_still_works(tmp_path):
    # eigenes en-Paket mit dem heutigen index.md (details-Block mit $fewer) → Liste wie bisher

def test_sink_writes_the_candidates_file(...):  # in test_sink_wiki.py nach dem Muster der review.md-Tests
```

`test_index_counts_candidates_and_single_labels` und den leeren Fall auf das neue Ende umstellen; `WIKI_PATHS`- und `_GENERATED`-Tests um `_meta/candidates.md` erweitern.

- [ ] **Step 2: Laufen lassen, schlägt fehl** — `… pytest … tests/test_wiki_report.py tests/test_wiki_repo.py tests/test_wiki_remote.py tests/test_sink_wiki.py` → FAIL.

- [ ] **Step 3: Implementieren.** Ausgelieferte `index.md`: den `<details>`-Block ersetzen durch `Mit weniger Chats: $fewer_count · [Liste](_meta/candidates.md)` (en: `With fewer chats: $fewer_count · [list](_meta/candidates.md)`). `render_index` füllt `$fewer` weiter (für eigene Pakete). `_write_derived` schreibt `_meta/candidates.md` neben `review.md`; `WIKI_PATHS` und `_GENERATED` nehmen die Datei auf. Doku nachziehen.

- [ ] **Step 4: Grün** — ganze Suite → PASS (4442 + neue).

- [ ] **Step 5: Commit** — `feat(wiki): candidates with few chats move to _meta/candidates.md`
