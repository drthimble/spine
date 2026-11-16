# Bereiche aus den Wikis (Umsetzungsplan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jede Wiki darf `_meta/areas.txt` führen. Die wirksame Bereichsliste einer Instanz ist die
eigene `areas.txt` vereinigt mit diesen Dateien, bei jedem Lesen neu gebildet. Ein Filter mit einem
Bereich, der in keiner Liste steht, warnt statt zu stoppen. Die App zeigt die Bereiche der Wikis,
abweichende Beschreibungen und bietet **Aufnehmen** / **Entfernen** an.

**Architecture:**
- **Kern:** `spine/enrich/areas.py` bekommt das Vereinigen (`merge_area_lists`) und das Lesen aller
  Listen aus Pfaden (`read_effective_areas`), ohne `Config`. `wiring.area_list(cfg)` baut daraus die
  Liste für alle heutigen Leser (Sync, Freigabe-Befehle, Anreicherung, `approval_view`, `spine
  check`). Die Prüfung „unknown area“ wandert aus `preconditions_for` in eine Warnung
  (`wiring.stale_tags`).
- **App:** `queries/settings.py` ruft `read_effective_areas` mit den Pfaden aus der rohen TOML auf
  und füllt neue Felder der Ansicht. Zwei neue POST-Routen schreiben `tags` über `edit_config`.

**Tech Stack:** Python ≥ 3.11 (Kern stdlib-only), Flask, tomlkit (nur App), pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-bereiche-aus-wikis-design.md`

## Global Constraints

- Kern `spine/` bleibt stdlib-only und schreibt nie in eine Wiki oder die `spine.toml`. Die App
  schreibt `spine.toml` nur über `spine_app/config_edit.edit_config`; `_meta/areas.txt` schreibt
  niemand.
- Pfad der Wiki-Datei: `_meta/areas.txt` relativ zum `repo` des `[[sink]]`, Konstante
  `WIKI_AREAS_FILE` in `spine/enrich/areas.py`.
- Reihenfolge der wirksamen Liste: eigene Liste, dann jede Wiki in der Reihenfolge der
  `spine.toml`; ein Bereich an der Stelle seines ersten Vorkommens. Beschreibungen in derselben
  Reihenfolge, jede einmal (nach `strip()`), verbunden mit `"; "`.
- Der `tags`-Filter wächst nie von selbst. Nur die Knöpfe der App schreiben ihn.
- Kern-Texte englisch, Oberfläche deutsch, Doku englisch.
- Pre-v1: Ausgaben dürfen sich ändern; Tests, die alte Ausgaben prüfen, werden angepasst.
- Tests: `python3 -m pytest -q` (Kern) und `uv run --extra app --with pytest python -m pytest -q`
  (App), beide grün, ohne Warnungen.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Entscheidungen dieses Plans (nicht in der Spec)

- **Fehlende Arbeitskopie** einer Wiki (auch der eigenen): Sie trägt nichts bei, mit Warnung. Nur
  eine vorhandene, aber unlesbare oder ungültige `_meta/areas.txt` der eigenen Wiki ist ein Fehler.
  Sonst bräche vor dem ersten `spine wiki init` jeder Hindsight-Sink mit Filter ab.
- **Leere `_meta/areas.txt`** (nur Kommentare oder Leerzeilen): trägt nichts bei, keine Warnung.
  `load_areas(..., allow_empty=True)`.

## Review Focus

1. **Derselbe Bereich in drei Listen, eine davon ohne Beschreibung, zwei gleich:** eine Zeile,
   Beschreibungen einmal, in Reihenfolge (Task 1: `test_merge_joins_distinct_hints_in_order`).
2. **Team-Datei kaputt (kein Slug, doppelt):** Warnung mit Sink-Namen, Anreicherung und Sync laufen
   mit den übrigen Listen, rc 2 (Task 2: `test_enrich_warns_on_an_invalid_side_wiki_area_file`).
3. **Team entfernt einen Bereich, den mein Filter nennt:** Sink läuft, filtert wie geschrieben,
   Warnung, rc 2 (Task 3: `test_sync_warns_on_a_stale_tag_and_still_runs`).
4. **Aufnehmen von einer veralteten Seite** (inzwischen schon aufgenommen oder Team-Liste geändert):
   abgelehnt mit `STALE_SINKS`, Datei unverändert (Task 6: `test_take_in_refuses_a_stale_page`).
5. **Wiki noch ohne Arbeitskopie:** keine Bereiche, kein Hinweis an der Zeile, keine Ausnahme in
   der App (Task 5: `test_settings_without_working_copy_shows_no_wiki_areas`).

---

### Task 1: Vereinigen und Lesen der Listen (Kern)

**Files:**
- Modify: `spine/enrich/areas.py`, `spine/enrich/__init__.py` (Exporte), `spine/wiring.py`
  (`read_effective_areas`)
- Test: `tests/test_enrich_areas.py` (Laden, Vereinigen), neu `tests/test_wiring_areas.py`
  (`read_effective_areas`)

**Interfaces:**
- Produces:
  - `AreaList` bekommt das Feld `hints: tuple[tuple[str, ...], ...] = ()` (je Name in `names` die
    Beschreibungen; `()` = keine bekannt, so bleiben die positionalen Konstruktoren der Tests
    gültig). `load_areas` füllt es (je Name 0 oder 1 Beschreibung).
  - `load_areas(path, *, allow_empty: bool = False) -> AreaList` — mit `allow_empty` ergibt eine
    Datei ohne Bereiche `AreaList((), "", ())` statt `AreaListError`.
  - `WIKI_AREAS_FILE = "_meta/areas.txt"`
  - `merge_area_lists(lists: Iterable[AreaList]) -> AreaList`
  - `@dataclass(frozen=True) class AreaSource: label: str; areas: AreaList` — `label` ist
    `"own"` für die eigene Liste, sonst der Sink-Name der Wiki.
  - `@dataclass(frozen=True) class EffectiveAreas: areas: AreaList | None; error: str | None;
    warnings: tuple[str, ...]; sources: tuple[AreaSource, ...]` — `areas` None genau dann, wenn
    `error` gesetzt ist; `sources` in Reihenfolge der Vereinigung, nur Listen, die beitragen.
  - `spine/wiring.py`: `read_effective_areas(own: Path, wikis: Sequence[tuple[str, Path, bool]])
    -> EffectiveAreas` — `wikis` als `(sink_name, repo, is_home)`. Liegt in `wiring` neben
    `area_list`, weil es `wiring.reason` nutzt; die App importiert es von dort.

- [ ] **Step 1: Tests schreiben**

```python
def test_load_areas_keeps_hints(tmp_path):
    a = load_areas(_write(tmp_path, "ai: models\nhomelab\n"))
    assert a.hints == (("models",), ())

def test_empty_list_allowed_on_request(tmp_path):
    assert load_areas(_write(tmp_path, "# nothing\n\n"), allow_empty=True).names == ()

def test_merge_joins_distinct_hints_in_order():
    own = AreaList(("homelab", "ai"), "", (("servers, network",), ()))
    team = AreaList(("kunden", "homelab"), "", (("customers",), ("company servers, VPN",)))
    other = AreaList(("homelab",), "", (("servers, network",),))
    m = merge_area_lists([own, team, other])
    assert m.names == ("homelab", "ai", "kunden")
    assert m.prompt_block == ("- homelab: servers, network; company servers, VPN\n"
                              "- ai\n- kunden: customers")

def test_effective_areas_reads_own_and_wikis(tmp_path):   # own + home + side, one missing file
def test_side_wiki_invalid_file_is_a_warning(tmp_path):   # warning names the sink, list still built
def test_home_wiki_invalid_file_is_the_error(tmp_path):   # error, areas None
def test_missing_working_copy_is_a_warning(tmp_path):     # home and side alike, nothing contributed
def test_own_list_error_is_the_error(tmp_path):           # wording as wiring.area_list today
```

Wortlaut, verbindlich (Kern, englisch):
- Fehler eigene Liste: wie heute `the [enrich] area list {path!r} cannot be read ({reason})` bzw.
  `the [enrich] area list is invalid: {exc}`.
- Fehler eigene Wiki: `sink {name!r}: its area list _meta/areas.txt is invalid: {exc}` bzw.
  `... cannot be read ({reason})`.
- Warnung andere Wiki: dieselben Texte mit `; its areas are left out` am Ende.
- Warnung fehlende Arbeitskopie: `sink {name!r}: no working copy (run spine wiki init); its areas
  are left out`.

- [ ] **Step 2: Laufen lassen, schlägt fehl**

Run: `python3 -m pytest tests/test_enrich_areas.py tests/test_wiring_areas.py -q` — Expected:
FAIL (ImportError).

- [ ] **Step 3: Umsetzen.** `prompt_block` einer vereinigten Liste bildet dieselbe Hilfsfunktion
  wie in `load_areas`. `read_effective_areas` in `wiring` liest Wiki-Dateien mit
  `allow_empty=True`; eine Liste ohne Namen erscheint nicht in `sources`.

- [ ] **Step 4: Tests grün**

Run: `python3 -m pytest tests/test_enrich_areas.py tests/test_wiring_areas.py
tests/test_enrich_enricher.py -q` — PASS.

- [ ] **Step 5: Commit** `feat(enrich): merge the area lists of the wikis into one`

---

### Task 2: Die wirksame Liste für alle Leser im Kern

**Files:**
- Modify: `spine/wiring.py` (`area_list`), `spine/cli.py` (Sync ~Z. 252, Freigabe-Befehle ~Z. 532,
  `_enrich_setup` ~Z. 729), `spine/approval_view.py` (`_built_runner`)
- Test: `tests/test_cli_enrich.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: `read_effective_areas`, `EffectiveAreas` (Task 1); `home_wiki(cfg)` aus `spine.config`.
- Produces: `wiring.area_list(cfg: Config | None) -> EffectiveAreas` — ohne `cfg` oder ohne
  `[enrich]`: `EffectiveAreas(None, None, (), ())`. Die Wikis sind alle `[[sink]]` mit
  `provider = "wiki"` in Reihenfolge der `spine.toml`, `is_home` per `home_wiki(cfg)`.

- [ ] **Step 1: Tests schreiben** (Muster: `test_enrich_sends_the_wikis_vocabulary`,
  `test_an_unreadable_side_wiki_leaves_out_only_its_vocabulary`)

```python
def test_enrich_offers_the_team_wikis_areas(tmp_path, monkeypatch):
    # eigene Liste "ai", Team-Wiki mit _meta/areas.txt "kunden: customers" und topics.toml mit
    # "kunden/projekt-x": System-Nachricht enthält "- kunden: customers" und "kunden/projekt-x"
    # (Vokabular nicht mehr auf die eigene Liste beschnitten); Ergebnis mit areas ["kunden"] gültig.

def test_enrich_warns_on_an_invalid_side_wiki_area_file(tmp_path, monkeypatch, capsys):
    # Team-Datei "Kunden\n": rc 2, Warnung "sink 'team': its area list _meta/areas.txt is
    # invalid: ...; its areas are left out", Anreicherung lief mit "ai".

def test_sync_prints_side_wiki_area_warnings(tmp_path, monkeypatch, capsys):
    # Sync mit derselben kaputten Datei: Warnung einmal, rc 2, Sinks laufen.
```

- [ ] **Step 2: Laufen lassen** — `python3 -m pytest tests/test_cli_enrich.py tests/test_cli.py -q`
  — Expected: die neuen Tests FAIL.

- [ ] **Step 3: Umsetzen.** Alle fünf Aufrufer nehmen `ea = wiring.area_list(cfg)` und reichen
  `ea.areas, ea.error` dorthin, wo heute `area_list, area_error` stehen. Warnungen:
  `_enrich_setup` hängt `ea.warnings` mit Präfix `{cmd}: ` an seine `warnings`; der Sync druckt
  jede einmal vor der Sink-Schleife als `WARNING: …` und setzt `overall_rc = 2`; die
  Freigabe-Befehle geben sie über `_warn(args, …)` aus und nehmen das rc ins Maximum;
  `approval_view` ignoriert sie (keine Ausgabe dort).

- [ ] **Step 4: Alle Kern-Tests grün** — `python3 -m pytest -q` — PASS.

- [ ] **Step 5: Commit** `feat(wiring): every reader takes the areas of the wikis too`

---

### Task 3: Bereich in keiner Liste — Warnung statt Fehler

**Files:**
- Modify: `spine/wiring.py` (`preconditions_for`, neu `stale_tags`), `spine/cli.py` (Sync,
  Freigabe-Befehle)
- Test: `tests/test_cli.py` (Test um Z. 1686 umschreiben), `tests/test_approval_view.py` (Z. 278
  umschreiben)

**Interfaces:**
- Consumes: `wiring.area_list` (Task 2).
- Produces: `wiring.stale_tags(tags: Sequence[str], areas: AreaList | None) -> tuple[str, ...]` —
  die Bereiche aus `tags`, die nicht in `areas.names` stehen, in Reihenfolge von `tags`; `()` wenn
  `areas` None. `wiring.stale_tags_warning(name: str, stale: Sequence[str]) -> str` =
  `sink {name!r}: tags filter names area(s) in no area list: {', '.join(stale)}`.

- [ ] **Step 1: Tests**

```python
def test_sync_warns_on_a_stale_tag_and_still_runs(tmp_path, monkeypatch, capsys):
    # Umbau des Tests bei test_cli.py:1686 (tags = ["Medical"]): rc 2, Warnung einmal in der
    # Ausgabe, der Sink "med" lief (Cursor > 0, er filtert wie geschrieben: 0 Items),
    # details["sinks"]["med"]["stale_tags"] == ["Medical"], "main" lief.

def test_approvals_warn_on_a_stale_tag(tmp_path, capsys):          # spine approvals --sink: rc 2

def test_an_unreadable_own_area_list_still_stops_a_filtered_sink(tmp_path, capsys):
    # unverändert ein Fehler (area_error), Sink läuft nicht.
```
In `tests/test_approval_view.py` wird der Fall „tags filter names unknown area“ aus der Liste der
Ablehnungen genommen; ein neuer Test zeigt, dass `approval_view` den Sink mit veraltetem Bereich
baut.

- [ ] **Step 2: Laufen lassen** — FAIL.

- [ ] **Step 3: Umsetzen.** In `preconditions_for` fällt nur die Prüfung `unknown` weg; die
  Prüfung `area_error` bleibt. Sync: nach erfolgreichem `runner_for` `stale_tags(sink_cfg.tags,
  ea.areas)`, bei Treffern Warnung `  WARNING: …` drucken, `overall_rc = 2`, nach dem Lauf
  `details[...]["stale_tags"] = list(stale)` ergänzen. Freigabe-Befehle: dieselbe Warnung über
  `_warn`.

- [ ] **Step 4: Kern-Tests grün** — `python3 -m pytest -q` — PASS.

- [ ] **Step 5: Commit** `feat(sync): an area in no list warns instead of stopping the sink`

---

### Task 4: `spine check` zeigt die Bereiche

**Files:**
- Modify: `spine/check.py` (`_checks`, neu `_check_areas`, `_check_enrich` nimmt `cfg`)
- Test: `tests/test_check.py`

**Interfaces:**
- Consumes: `wiring.area_list`, `wiring.stale_tags`, `stale_tags_warning`.
- Produces: `_check_areas(cfg: Config) -> CheckResult` mit Subjekt `"areas"`, unter
  `wanted("enrich")` vor `_check_enrich`; ohne `[enrich]` keiner.

- [ ] **Step 1: Tests**

```python
def test_check_areas_counts_own_and_wikis(...):
    # ok, "7 areas (own 5, wiki 'team' 3)" — Zahl der wirksamen Liste, je Quelle ihre Zahl
def test_check_areas_warns_on_side_wiki_and_stale_tags(...):   # warn, beide Texte mit "; "
def test_check_areas_fails_on_the_own_list(...):               # fail, Text wie Task 1
```

- [ ] **Step 2–4:** FAIL, umsetzen (`_check_enrich` prüft die Liste weiter über `wiring.area_list`,
  dessen `error`), `python3 -m pytest tests/test_check.py -q` PASS.

- [ ] **Step 5: Commit** `feat(check): report the effective area list and its warnings`

---

### Task 5: Ansicht der App — Bereiche der Wikis, Abweichungen, Lücken

**Files:**
- Modify: `spine_app/queries/settings.py`, `spine_app/web/settings_routes.py` (nur die zwei
  Aufrufe von `area_names`)
- Test: neu `tests/test_app_settings_areas.py`

**Interfaces:**
- Consumes: `read_effective_areas`, `EffectiveAreas`, `AreaSource` (Task 1).
- Produces (neue Felder, alle mit Vorgabe, damit `locked` weiter passt):
  - `SettingsView.area_names` = Namen der **wirksamen** Liste (None, wenn deren `error` gesetzt
    ist oder die eigene `areas.txt` fehlt); `area_count` = deren Zahl.
  - `SettingsView.wiki_areas: tuple[tuple[str, tuple[str, ...]], ...]` — je Wiki mit Beitrag
    `(sink_name, names)`.
  - `SettingsView.area_warnings: tuple[str, ...]` — `EffectiveAreas.warnings`, wie der Kern sie
    schreibt.
  - `SettingsView.hint_conflicts: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]` — je
    Bereich mit mehr als einer verschiedenen Beschreibung `(area, ((label, hint), ...))`, `label`
    `"own"` oder der Sink-Name.
  - `WikiForm.missing_areas: tuple[str, ...]` — nur bei nicht leerem `tags`: Bereiche aus der
    eigenen `_meta/areas.txt` dieser Wiki, die nicht in `tags` stehen.
  - `WikiForm.home_too: tuple[str, ...]` — davon die, die auch im Filter der eigenen Wiki fehlen,
    wenn diese einen Filter hat und diese Wiki nicht die eigene ist.
  - `WikiForm.stale_areas` und `HindsightForm.stale_areas: tuple[str, ...]` — `tags`, die nicht
    in der wirksamen Liste stehen; `()` solange `area_names` None ist.
  - `SettingsView.home_filtered: bool` — die eigene Wiki hat einen `tags`-Filter (für den Satz im
    Formular **Wiki hinzufügen**).
- Eigene Liste der App bleibt `config_dir / AREAS_FILE`; die Wikis kommen aus der rohen TOML
  (`name`, `anchored(repo)`, `is_home` per `_home_wiki`), Wikis ohne `repo` fallen weg.
- `area_names(config_dir: Path)` wird `area_names(config_path: Path) -> tuple[str, ...] | None`
  und liefert die Namen der **wirksamen** Liste (liest dafür die rohe TOML; ist sie keine TOML,
  nur die eigene Liste). Die Aufrufer in `settings_routes.py` (~Z. 443, 533) übergeben
  `config_path`; so lässt `_set_filter` beim Speichern eines Formulars Team-Bereiche zu.

- [ ] **Step 1: Tests**

```python
def test_settings_lists_the_areas_of_each_wiki(...)          # wiki_areas, area_count wirksam
def test_settings_names_differing_hints(...)                 # hint_conflicts mit "own" und "team"
def test_settings_wiki_row_lists_missing_and_home_too(...)   # home mit Filter ["ai"], team mit
                                                             # ["ai"], team-Datei "ai\nkunden":
                                                             # missing ("kunden",), home_too ("kunden",)
def test_settings_marks_stale_tags_of_any_sink(...)          # Hindsight-Sink mit ["alt"]
def test_settings_without_working_copy_shows_no_wiki_areas(...)  # keine Ausnahme, missing ()
def test_settings_wiki_without_filter_has_no_missing(...)
def test_sink_form_accepts_a_team_area(...)                  # Hindsight-Formular mit "kunden"
                                                             # aus der Team-Wiki: gespeichert
```

- [ ] **Step 2–4:** FAIL, umsetzen, `uv run --extra app --with pytest python -m pytest -q` PASS.

- [ ] **Step 5: Commit** `feat(app): the settings view knows the areas of the wikis`

---

### Task 6: App — Karte Bereiche, Hinweise und die Knöpfe Aufnehmen / Entfernen

**Files:**
- Modify: `spine_app/web/settings_routes.py`, `spine_app/web/templates/settings.html`,
  `spine_app/web/static/app.css` (nur falls nötig)
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: die Felder aus Task 5; `_edit`, `tables`, `_named_sink`, `STALE_SINKS`, `saved`.
- Produces:
  - `POST /settings/sinks/<name>/areas/take-in`, Formularfeld `areas` (mehrfach) = die auf der
    Seite gezeigten `missing_areas`. Schreibt sie ans Ende von `tags` des Sinks und, wenn die
    Seite `home_too` zeigte (Feld `home_too`, mehrfach), auch ans Ende von `tags` der eigenen
    Wiki.
  - `POST /settings/sinks/<name>/areas/remove`, Feld `areas` (mehrfach) = die gezeigten
    `stale_areas`. Nimmt sie aus `tags`; ist `tags` danach leer, fallen `tags` und
    `include_untagged` weg.
  - Beide rechnen die Felder vor dem Schreiben neu (`read_settings`). Stimmen die gesendeten
    Bereiche nicht mehr mit den neu gerechneten überein, `STALE_SINKS`, Datei unverändert.

- [ ] **Step 1: Tests**

```python
def test_take_in_adds_the_areas_to_the_filter(...)          # tags ["ai","kunden"], 303
def test_take_in_adds_to_the_home_wiki_too(...)             # beide Filter erweitert
def test_take_in_refuses_a_stale_page(...)                  # schon aufgenommen: STALE_SINKS
def test_remove_drops_stale_areas(...)
def test_remove_last_area_drops_the_filter(...)             # kein tags, kein include_untagged
def test_page_shows_wiki_areas_conflicts_and_buttons(...)   # Texte unten auf der Seite
def test_add_wiki_form_says_two_steps_when_home_filtered(...)
```

- [ ] **Step 2: FAIL.**

- [ ] **Step 3: Umsetzen.** Texte (deutsch, verbindlich, `{…}` ersetzt):
  - Karte Bereiche, je Wiki: `aus Wiki {name}: {a, b}`.
  - Abweichung: `„{area}“ ist verschieden beschrieben: {label}: {hint} · {label}: {hint}`, wobei
    `label` für `"own"` `eigene Liste` heißt, sonst `Wiki {name}`.
  - Warnungen der Wikis stehen unter der Karte, wie der Kern sie schreibt.
  - Wiki-Zeile, Lücke: `Die Wiki führt Bereiche, die dein Filter nicht enthält: {a, b}`, mit
    `home_too` zusätzlich ` Aufnehmen nimmt {c, d} auch in deine eigene Wiki auf.` Knopf
    **Aufnehmen**.
  - Zeile jedes Sinks, veraltet: `Nicht mehr in der Liste: {a, b}`. Knopf **Entfernen**; bleibt
    kein Bereich übrig, heißt er **Entfernen (Filter fällt weg)** und davor steht `Danach nimmt
    der Sink alle Bereiche.`
  - Formular **Wiki hinzufügen** bei `home_filtered`: `Deine eigene Wiki hat einen Bereichsfilter:
    Wähle zuerst einen gemeinsamen Bereich. Nach „Arbeitskopie anlegen“ bietet die Zeile die
    Bereiche der Wiki zum Aufnehmen an.`
  - Filter-Kästchen: ein Kästchen je Name aus `area_names` (jetzt wirksam); „nicht in der Liste“
    wie bisher für Namen außerhalb.

- [ ] **Step 4:** `uv run --extra app --with pytest python -m pytest -q` PASS; einmal die Seite im
  Browser gegen eine Test-Instanz mit zwei Wikis ansehen (Skill `run`).

- [ ] **Step 5: Commit** `feat(app): wiki areas on the settings page, take in and remove`

---

### Task 7: Doku

**Files:**
- Modify: `docs/wiki.md` (Abschnitt „Several wikis“), `docs/app.md` (Bereiche, Wiki, Sink-Formulare),
  `docs/sinks.md` (Filter: Warnung statt Fehler), `areas.txt.example`,
  `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (§5.3, §5.5.5, Entscheidungsliste)

- [ ] **Step 1:** `docs/wiki.md`: `_meta/areas.txt` (Format, optional, wer sie anlegt — die Person,
  die die Team-Wiki einrichtet, mit den Bereichen des Teams; die App schreibt sie nie), wie die
  Vereinigung wirkt (Reihenfolge, Beschreibungen), dass alte Chats neue Bereiche erst nach
  `spine enrich --all` und `spine sync --replay --sink NAME` bekommen, die Fehler/Warnungen.
- [ ] **Step 2:** `docs/app.md` und `docs/sinks.md` passend zu Task 3 und 6;
  `areas.txt.example`: ein Kommentarsatz, dass Wikis Bereiche über `_meta/areas.txt` beitragen.
- [ ] **Step 3:** V2-Spec: je ein Satz mit Verweis auf die neue Spec in §5.3 und §5.5.5, ein
  Eintrag „Bereiche aus den Wikis (2026-11-16)“ in der Entscheidungsliste.
- [ ] **Step 4:** Alle Tests grün (beide Befehle aus den Global Constraints).
- [ ] **Step 5: Commit** `docs: areas from the wikis`
