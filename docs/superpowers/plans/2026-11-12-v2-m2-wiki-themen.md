# V2 M2: Chat-Dateien und Themen in der eigenen Wiki – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein neuer Sink `provider = "wiki"` schreibt pro Chat eine Datei mit Zusammenfassung in ein
lokales git-Repo. Er bildet die Roh-Labels über `_meta/topics.toml` und `_meta/mapping.toml` auf
Themen ab, zählt die Promotion und pflegt Index und `_meta/review.md`. Die Anreicherung bekommt das
Themen-Vokabular der Wiki, schärfere Themenpfade und harte Fakten mit Kontext. Themenseiten gibt es
noch keine (M3).

**Architecture:** Neues Paket `spine/wiki/`. `topics.py` enthält Zuordnung, Promotion und
Vokabular als reine Funktionen über Chat-Datensätzen. `chatfile.py` schreibt und liest die
Chat-Dateien, `report.py` erzeugt Index und `review.md`, `repo.py` macht git über `subprocess`,
und `state.py` liest den Zustand einer Arbeitskopie. Dazu kommt ein dünner Adapter
`spine/sink/wiki.py`. Der `SinkRunner` bekommt einen Haken `render_chat` (ein Element pro Chat statt
pro Zweig), und `finish()` darf Zählwerte zurückgeben. Das Vokabular rechnet die CLI beim Start der
Anreicherung aus der Arbeitskopie der Wiki aus und gibt es dem `Enricher` als Daten mit;
`spine/enrich` weiß nichts von der Wiki. Keine neue Tabelle in der SSOT-Datei.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek (`tomllib`, `json`, `string.Template`,
`subprocess`), git über die Kommandozeile, pytest.

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md` (M2 in §5.9; Schema §5.2;
Wiki-Sink §5.5; Themen §5.5.1; Repo-Layout §5.5.3; Forge-Adapter §5.5.4). Die Entscheidungen unten
sind dort mit diesem Plan nachgetragen (§5.2, §5.5.1, §9).

**Arbeitszweig:** `v2/wiki-topics`, abgezweigt von `v2/develop`, in eigenem Worktree. Zurück nach
`v2/develop` erst nach dem Abschluss-Review.

## Entscheidungen des Nutzers (2026-11-12)

- **Vokabular aus der Arbeitskopie der Wiki.** Beim Start von `spine enrich` (und `--enrich`) liest
  die CLI `_meta/topics.toml`, `_meta/mapping.toml` und die Chat-Dateien der Wiki und rechnet daraus
  das Vokabular. Es gibt keinen neuen Zustand. Die Verzögerung ist dieselbe wie bei einer Tabelle:
  Was der letzte Wiki-Lauf geschrieben hat, sieht der nächste `enrich`. Verworfen:
  - eine Tabelle in der SSOT-Datei, die die Wiki nach jedem `finish` schreibt (die bisherige
    Spec-Fassung; neuer abgeleiteter Zustand für dieselbe Information);
  - ein Vokabular aus den Roh-Labels der gespeicherten Anreicherungen (braucht keine Wiki, aber
    Korrekturen aus `topics.toml` erreichten das LLM nie).
- **`review.md` ist eine datierte Stand-Ansicht.** Sie wird bei jedem Lauf neu erzeugt. Je Abschnitt
  stehen die neuesten Einträge zuerst, jede Zeile hat ein Datum, und die Länge ist gekappt. Nichts
  muss abgehakt werden. Verworfen: nur die Änderungen des letzten Laufs (wer einen Lauf auslässt,
  sucht in der git-Historie) und offene Punkte bis zur Bestätigung (gespeicherter Status, Dauerlast).
- **Harte Fakten bekommen `scope`, `status` und `origin`.**
  - `scope`: wo der Wert gilt (Host, Instanz, Projekt), leer, wenn unklar.
  - `status`: `confirmed` | `discussed`.
  - `origin`: `observed` | `user` | `assistant` | `recalled`.

  Fakten mit `origin = "recalled"` verwirft der Code, Commit-Hashes verbietet der Prompt. Verworfen
  wurden zwei schmalere Fassungen: nur `scope` und `status` (dann schlösse allein der Prompt
  Zurückgerufenes aus) und nur ein geschärfter Prompt.
- **Tor: chronologisch ab April.** Die rund 350 Chats seit 2026-04 der SSOT-Kopie vom 10.09. werden
  in Monatsfenstern angereichert, nach jedem Fenster folgt ein Wiki-Lauf. Das Vokabular wächst wie
  im Betrieb. Verworfen: nur die 112 Chats aus M1 (zeigt kein Einpendeln über die Zeit) und alle 736
  (346 Perplexity-Chats mit demselben Datum, doppelte Kosten).

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- **`topics.toml` kennt eine Art Korrektur: Aliase je Thema.** Damit gehen Override (Roh-Label →
  Thema), Umbenennen (neue ID, alte als Alias), Zusammenlegen (Aliase) und Aufteilen (einzelne
  Roh-Labels als Alias des neuen Themas). Ein Thema ohne Schlüssel (`[topics."ai/x"]`) ist
  kanonisch und steht im Vokabular. `see_also` wird schon gelesen und geprüft; genutzt wird es in M3.
- **`mapping.toml` enthält nur `roh-label = thema`**, für jedes Roh-Label der Chat-Dateien, das
  `topics.toml` nicht abdeckt. Einmal zugeordnet, bleibt ein Label dort. Geschrieben wird das
  wirksame Ziel; zeigt ein alter Eintrag auf eine ID, die inzwischen Alias ist, steht danach die
  neue ID da.
- **Unterthemen hängen am zugeordneten Elternthema.** Zeigt `ai/hindsight` auf `homelab/hindsight`,
  wird ein neues `ai/hindsight/tags` zu `homelab/hindsight/tags`. Wird ein Elternthema in
  `topics.toml` umbenannt, wandern seine Unterthemen mit, auch solche, die `mapping.toml` schon
  festhält. Elternthemen entstehen auch ohne eigenes Label, sobald ein Unterthema sie braucht.
- **`review.md` rechnet aus dem Endstand, nicht aus dem Verlauf eines Laufs.** „Über den Pfad ohne
  Bereich zugeordnet“ ist jedes Label, dessen Ziel einen anderen Bereich, aber denselben Rest hat.
  Statt „mehrdeutiger Labels“ zeigt `review.md` Gruppen von Themen mit gleichem Rest in
  verschiedenen Bereichen. Beides bleibt so über beliebig viele Läufe sichtbar.
- **Vokabular nur innerhalb der Bereichsliste.** Der `Enricher` lässt Themen und Aliase weg, deren
  Bereich nicht in der Bereichsliste steht. Sonst schlüge das LLM ein Thema vor, das die Prüfung
  ablehnt.
- **Mehrdeutig wird nicht geraten.** Passt der Pfad ohne Bereich auf mehrere bestehende Themen,
  bleibt das Label ein eigener Kandidat; die Themen mit gleichem Rest stehen in `review.md` unter
  „Same path in several areas“.
- **Ins Vokabular kommen** alle Themen aus `topics.toml` und jedes Thema mit mindestens
  `vocabulary_chats` (2) Chats, einschließlich der Chats seiner Unterthemen. Als Aliase stehen nur
  die aus `topics.toml` im Prompt. `known` heißt: Das Roh-Label ist eine ID oder ein Alias des
  Vokabulars.
- **Schwellen am `[[sink]]` der Wiki**, mit diesen Vorgaben: `promote_chats = 3`,
  `promote_days = 14`, `dormant_days = 182`, `vocabulary_chats = 2`, `merge_overlap = 0.6`,
  `review_limit = 30`.
- **Eine neue Anreicherung schreibt keine Chat-Datei neu** (Spec §5.5). Die Roh-Labels alter
  Chat-Dateien bleiben deshalb, wie sie sind, und das Mapping fängt sie auf. Für das Tor wird die
  Wiki frisch aufgebaut.
- **`topic` jedes Eintrags in `decisions`, `state_changes`, `rejected` und `hard_facts` muss eines
  der Themen des Chats sein**, bei einem Chat ohne Themen `""`. Ein Verstoß gilt als ungültig und
  löst die Reparatur-Runde aus („prüfen statt raten“ wie in M1).
- **`$topics` ist im Hauptprompt Pflicht**, sonst bliebe ein Vokabular still ungenutzt. Ohne Wiki
  steht dort `(none yet)`. Im Zusammenführungs-Prompt ist `$topics` erlaubt, aber keine Pflicht.
- **Der Text der Chat-Dateien kommt aus einer Vorlagen-Datei** wie die Prompts (`chat_template` am
  Sink; mitgeliefert `spine/wiki/templates/chat.md` mit deutschen Überschriften, passend zur
  Vorgabe `language = "German"`). Das Front Matter schreibt der Code, eine Zeile `key: <JSON>` je
  Schlüssel; das ist gültiges YAML. Index und `review.md` sind Werkzeug-Ausgaben und englisch wie
  die CLI.
- **Dateiname** `chats/<jahr>/<source>-<8 hex>.md`: Das Jahr stammt aus dem ältesten Event des
  Chats und bleibt deshalb stabil, auch wenn der Chat wächst. Die 8 Zeichen sind der Anfang der
  ID nach dem `:`. Liegt unter dem Pfad die Datei eines anderen Chats, scheitert dieser Chat laut.
- **Nur lokal:** M2 prüft, dass `repo` die Wurzel eines git-Arbeitsbaums ist, und committet einmal
  pro Lauf. Es gibt keinen Push, keine Forge-API und keine Bearbeiten-Links; `mode`, `SCHEMA.md` und
  `wiki-schema.toml` kommen mit M3. Committet werden nur `chats/`, `README.md`,
  `_meta/mapping.toml` und `_meta/review.md`, nie `topics.toml` oder `notes/`, auch wenn der Nutzer
  sie gestaged hat. Ein Lauf ohne Änderung erzeugt keinen Commit; deshalb tragen Index und
  `review.md` kein Tagesdatum, sondern das Datum des neuesten Chats. Name und E-Mail des Commits
  kommen aus der git-Konfiguration. Die Umgebungsvariablen `GIT_DIR`, `GIT_WORK_TREE` und
  `GIT_INDEX_FILE` werden für jeden git-Aufruf entfernt, damit `-C <repo>` wirklich dieses Repo
  meint.
- **Genau ein Wiki-Sink bis Projekt 2.** Ein zweiter oder einer mit `approval = "manual"` ist ein
  Konfigurationsfehler mit Verweis auf Projekt 2.

## Nicht in M2

- Themenseiten, Fortschreiben, Neuerzeugen, Validator, „siehe auch“ in Seiten, Löschen in der
  Wiki, Forgejo-Push mit Bearbeiten-Links, Lesen über den knowledge-proxy (alles M3). `spine delete`
  meldet den Wiki-Sink bis dahin als „cannot delete“; die Chat-Datei bleibt.
- Hindsight mit `content = "summary"` (§6). Laut Spec ist noch offen, was das Team genau bekommt;
  das braucht einen eigenen Plan.
- Vorschläge zum Aufteilen (brauchen die Seitengröße, M3).

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete: kein YAML-, TOML-Schreib- oder git-Paket. git läuft über
  `subprocess`.
- `events` bleibt unverändert, und es gibt keine neue Tabelle. Die Wiki hat keine eigene Datenbank;
  ihr Zustand liegt im Repo (§5.5).
- Roh-Labels werden nie verändert. Korrigiert wird in `topics.toml`, und das gewinnt immer (§5.5.1).
- Prompts, Vorlagen und Schwellen sind Konfiguration oder Dateien, kein Code.
- Keine Migrations-Shims und keine Migrationshinweise im Repo.
- Laut scheitern: Ungültige Konfiguration, ein ungültiges `topics.toml` und ein Repo-Pfad, der nicht
  Wurzel eines git-Arbeitsbaums ist, ergeben eine klare Meldung und rc 2, nie einen Traceback und
  nie einen Commit an falscher Stelle.
- Struktur immer Englisch (JSON-Schlüssel, Slugs, Front Matter, Dateinamen); Fließtext in
  `[enrich] language`.
- Code-Kommentare und die englischen Docs (`README.md`, `docs/*.md`, `spine.toml.example`) auf
  Englisch; jede Aufgabe aktualisiert die Docs, die sie betrifft.
- V2 läuft nur auf dem Laptop gegen SSOT-Kopien und Test-Repos (§5.10).

## Review Focus

1. **`repo` liegt in einem anderen git-Repo**, etwa im Checkout der knowledge-pipeline oder in einem
   Dotfiles-Repo unter `$HOME`. Erwartung: Fehler „not the top of a git work tree“, rc 2, kein
   Commit im fremden Repo. → Test in Task 6.
2. **Der Nutzer hat eine Chat-Datei bearbeitet**, danach läuft `spine enrich --all` (oder die
   `ENRICH_VERSION` steigt). Erwartung: Die Datei bleibt unverändert. Erst wenn der Chat selbst
   wächst, wird sie neu geschrieben. → Tests in Task 6.
3. **`topics.toml` ist kaputt** (TOML-Fehler, ein Alias bei zwei Themen, ein unbekannter Schlüssel).
   Erwartung: Der Wiki-Lauf meldet `FINISH FAILED` mit Datei und Grund und schreibt weder
   `mapping.toml` noch Index noch `review.md`. Die Chat-Dateien des Laufs committet der nächste Lauf.
   `spine enrich` bricht mit rc 2 ab, bevor das LLM gefragt wird. → Tests in Task 2, Task 6, Task 7.
4. **Zwei Chats teilen den Dateinamen** (gleiche 8 Zeichen), oder das Front Matter einer Datei ist
   von Hand zerstört. Erwartung: Der betroffene Chat scheitert mit Pfad und Grund und wird beim
   nächsten Lauf erneut versucht. Nichts wird überschrieben. Eine unlesbare Datei steht in
   `review.md` und zählt nicht mit. → Tests in Task 4 und Task 6.
5. **Umbenennen über `topics.toml`:** Die alte ID wird Alias einer neuen, während `mapping.toml`
   noch auf die alte zeigt. Erwartung: Alle Labels landen beim neuen Thema, keines zählt doppelt,
   `mapping.toml` nennt danach die neue ID, und die alte ID verschwindet aus Index und Vokabular.
   → Test in Task 2.

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine/enrich/vocabulary.py` | `Vocabulary`: Themen samt Aliasen fürs Prompt und für `known` |
| `spine/enrich/schema.py`, `spine/enrich/enricher.py`, `spine/enrich/prompts/*.md` | Version 2: `known`, `topic`-Prüfung, Fakten mit Kontext, `$topics` |
| `spine/wiki/topics.py` | `topics.toml`, `mapping.toml`, Zuordnung, Promotion, Vorschläge, Vokabular |
| `spine/wiki/chatfile.py`, `spine/wiki/templates/chat.md` | Chat-Dateien schreiben und lesen, Vorlage |
| `spine/wiki/report.py` | `README.md` (Index) und `_meta/review.md` |
| `spine/wiki/repo.py` | git: Arbeitsbaum prüfen, committen |
| `spine/wiki/state.py` | Zustand einer Arbeitskopie lesen; Vokabular für die Anreicherung |
| `spine/sink/wiki.py` | `WikiSink` |
| `spine/sink/runner.py`, `spine/sink/base.py` | Haken `render_chat`; `finish()` gibt Zählwerte zurück |
| `spine/config.py`, `spine/cli.py`, `spine/sink/__init__.py` | Wiki-Schlüssel, Bau des Sinks, Vokabular in `_enrich_setup` |
| `docs/wiki.md` (neu), `docs/enrichment.md`, `docs/architecture.md`, `docs/extending.md`, `README.md`, `spine.toml.example`, `pyproject.toml` | Docs, Beispiel, Paketdaten |

---

### Task 1: Anreicherung, Version 2

**Files:**
- Create: `spine/enrich/vocabulary.py`
- Modify: `spine/enrich/schema.py`, `spine/enrich/enricher.py`, `spine/enrich/prompts/enrich.md`,
  `spine/enrich/prompts/merge.md`, `spine/enrich/__init__.py`, `spine/cli.py` (`_enrich_setup`:
  Pflicht-Platzhalter), `tests/enrich_helpers.py`, `docs/enrichment.md`
- Test: `tests/test_enrich_vocabulary.py` (neu), `tests/test_enrich_schema.py`,
  `tests/test_enrich_enricher.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Produces (in `spine/enrich/vocabulary.py`):
  - `@dataclass(frozen=True) class Vocabulary: topics: tuple[tuple[str, tuple[str, ...]], ...] = ()`.
    Die Paare sind `(id, aliases)`, nach `id` sortiert.
  - `Vocabulary.labels -> frozenset[str]`: alle IDs und Aliase.
  - `Vocabulary.prompt_block -> str`: eine Zeile je Thema, `- homelab/reverse-proxy (also:
    homelab/caddy, homelab/nginx)` bzw. `- ai/hindsight`; leer → `(none yet)`.
  - `Vocabulary.within(areas: Iterable[str]) -> Vocabulary`: nur die Themen und Aliase, deren erstes
    Segment in `areas` liegt.
- Produces (in `spine/enrich/schema.py`):
  - `ENRICH_VERSION = 2`, `SCHEMA_VERSION = 2`
  - `FACT_STATUS = ("confirmed", "discussed")`, `FACT_ORIGIN = ("observed", "user", "assistant", "recalled")`
  - `validate_result(data, areas: AreaList, vocabulary: Vocabulary | None = None) -> dict`
- Produces (in `spine/enrich/enricher.py`):
  - `load_prompt(path, *, required: frozenset[str] = frozenset({"areas"})) -> str`; erlaubte
    Platzhalter sind `$areas`, `$language` und `$topics`
  - `PROMPT_REQUIRED = frozenset({"areas", "topics"})`, `MERGE_PROMPT_REQUIRED = frozenset({"areas"})`
  - `Enricher(client, areas, *, language="German", max_input_tokens=100_000, chars_per_token=3.0, prompt=None, merge_prompt=None, vocabulary: Vocabulary | None = None)`.
    Der Enricher nutzt `vocabulary.within(areas.names)`. `$topics` wird zu dessen `prompt_block`
    (ohne Vokabular `(none yet)`), und jede Prüfung bekommt es. Die Teilergebnisse, die in den
    Zusammenführungs-Aufruf gehen, verlieren `known` wie schon `schema_version`.
  - Platzhalter-Fehler, wörtlich (die bisherigen Texte nennen `$topics` jetzt mit):
    - `f"{path}: invalid placeholder (use $language, $areas, $topics; $$ for a literal $)"`
    - `f"{path}: unknown placeholder(s): {names}; allowed: $areas, $language, $topics"`
    - `f"{path}: ${name} is missing ({why})"`, für den ersten fehlenden in der Reihenfolge `areas`,
      `topics`

Regeln von `validate_result`, zusätzlich zu M1:
- **Themen:** Jedes Objekt in `topics` wird zu `{raw, role, known}`. `known` ist
  `raw in vocabulary.labels`, ohne Vokabular `False`. Ein `known` vom LLM wird verworfen.
- **Themenpfade:** Die Meldung für einen ungültigen Pfad endet auf `(at most three segments)`.
- **`topic`-Felder:** In `decisions`, `state_changes`, `rejected` und `hard_facts` muss `topic` eines
  der `raw` dieses Chats sein, bei leeren `topics` genau `""`. Sonst
  `f"{key}[{i}].topic: {topic!r} is not one of this chat's topics"`.
- **Felder von `hard_facts`:** `topic, kind, key, value, scope, status, origin`. `scope` ist ein
  String und darf leer sein. `status` muss in `FACT_STATUS` liegen, sonst
  `f"hard_facts[{i}].status: must be 'confirmed' or 'discussed'"`. `origin` muss in `FACT_ORIGIN`
  liegen, sonst `f"hard_facts[{i}].origin: must be one of observed, user, assistant, recalled"`.
  Nach der Prüfung entfallen alle Fakten mit `origin == "recalled"`.
- **`response_format`:** `status` und `origin` als `enum`, `scope` als String. `topics.items`
  bleibt `{raw, role}`, denn `known` setzt der Code.

Regeln, die die mitgelieferten Prompts zusätzlich enthalten (Wortlaut frei, Englisch):
- `enrich.md`, Themen:
  - ein Themenpfad hat höchstens drei Segmente `area/topic/subtopic`, nie tiefer; Feineres gehört
    in die Zusammenfassung;
  - ein Block „Known topics“ mit `$topics`: ein passendes Thema daraus wiederverwenden, einen neuen
    Pfad nur vorschlagen, wenn keines passt, und keinen Chat in ein Thema zwängen;
  - `topic` jedes Eintrags ist eines der Themen dieses Chats.
- `enrich.md`, harte Fakten:
  - nur Nachschlagewerte, die dieser Chat selbst festhält;
  - `scope`, `status` und `origin` wie oben, mit Beispielen;
  - nie Commit-Hashes oder andere Einmal-IDs;
  - Werte aus einem Gedächtnis, der Facts-Wiki oder früheren Notizen sind `recalled`;
  - höchstens etwa 10 Fakten.
- `merge.md`: Themen vereinigen und dabei bekannte Themen (`$topics`) bevorzugen; Fakten mit
  Kontext übernehmen.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_enrich_vocabulary.py
def test_prompt_block_lists_ids_with_aliases_sorted(): ...    # "- ai/x\n- homelab/rp (also: homelab/caddy)"
def test_empty_vocabulary_says_none_yet(): ...
def test_labels_are_ids_and_aliases(): ...

# tests/test_enrich_schema.py
def test_known_is_set_from_the_vocabulary():
    vocab = Vocabulary((("ai/topic-layer", ("ai/topics",)),))
    out = validate_result(valid_result(), AREAS, vocab)
    assert [t["known"] for t in out["topics"]] == [True, False]
def test_known_from_the_llm_is_ignored_and_false_without_vocabulary(): ...
def test_four_segments_say_at_most_three(): ...               # "ai/a/b/c" -> match "at most three segments"
def test_record_topic_must_be_one_of_the_chats_topics(): ...  # decisions[0].topic "honcho/ports" -> ResultError
def test_record_topic_is_empty_when_the_chat_has_no_topics(): ...  # topics [] and topic "" -> valid; "ai/x" -> error
def test_fact_status_and_origin_are_checked(): ...            # status "maybe", origin "web" -> errors
def test_recalled_facts_are_dropped(): ...                    # one recalled, one observed -> one fact left
def test_response_format_has_fact_enums(): ...
```

  Anpassungen bestehender Tests:
  - `valid_result()` in `tests/enrich_helpers.py` bekommt `scope`, `status` und `origin` am Fakt,
    dazu `topic = "ai/hindsight"` (eines der eigenen Themen). Wird `topics` überschrieben, die
    Einträge aber nicht, setzt `valid_result` das `topic` jedes Eintrags auf das erste `raw` der
    neuen Themen, bei leeren Themen auf `""`. So bleiben `test_topic_areas_are_added_to_areas`,
    `test_duplicates_are_dropped`, `test_empty_areas_and_topics_are_valid`, `test_topic_must_be_a_slug_path`,
    `HOMELAB` in `tests/test_cli_enrich.py` und die Fälle in `tests/test_enrich_enricher.py` gültig.
  - Tests, die das Ergebnis mit `valid_result()` vergleichen (etwa
    `test_valid_result_is_normalised_in_schema_order`, `test_unknown_keys_are_dropped`), erwarten
    `known: False` an jedem Thema.
  - Die Tests aus M1, die gegen den alten Wortlaut der Vorgaben prüfen (byte-gleich zu
    `SYSTEM`/`MERGE_SYSTEM`), prüfen jetzt, dass die Vorgaben die Platzhalter `$areas`, `$language`
    und `$topics` enthalten und mit `PROMPT_REQUIRED` laden.
  - Die Platzhalter-Meldungen in `tests/test_cli_enrich.py` und `tests/test_enrich_enricher.py`
    bekommen den neuen Wortlaut.
  - Eigene Prompts in Tests (etwa `test_enrich_sends_the_configured_prompts…`) bekommen `$topics`.

```python
# tests/test_enrich_enricher.py
def test_topics_placeholder_gets_the_vocabulary(tmp_path): ...  # system message contains vocab.prompt_block
def test_without_vocabulary_topics_says_none_yet(tmp_path): ...
def test_vocabulary_outside_the_area_list_is_left_out(tmp_path): ...  # "garden/x" not in prompt, known False
def test_merge_input_has_no_known(tmp_path): ...
def test_main_prompt_without_topics_is_an_error(tmp_path): ...  # load_prompt(p, required=PROMPT_REQUIRED) -> "$topics is missing"
def test_merge_prompt_may_omit_topics(tmp_path): ...

# tests/test_cli_enrich.py
def test_custom_prompt_without_topics_is_rc2_before_any_call(tmp_path, monkeypatch, capsys): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_enrich_vocabulary.py tests/test_enrich_schema.py tests/test_enrich_enricher.py tests/test_cli_enrich.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.enrich.vocabulary'`)

- [x] **Step 3: Implement** the interfaces and the prompt rules. `_enrich_setup` lädt `prompt` mit
  `PROMPT_REQUIRED`, `merge_prompt` mit `MERGE_PROMPT_REQUIRED`. Die Fehlermeldung für einen
  fehlenden Pflicht-Platzhalter lautet `f"{path}: ${name} is missing ({why})"`. `why` heißt für
  `areas` wie bisher „the model must see the area list“, für `topics` „the model must see the known
  topics“. `docs/enrichment.md` beschreibt:
  - `$topics` und dass das Vokabular aus der Wiki kommt (Verweis auf `docs/wiki.md`);
  - `known`;
  - die neuen Felder der Fakten und dass `recalled` entfällt;
  - dass `ENRICH_VERSION` 2 jede Anreicherung einmal veralten lässt.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/ spine/cli.py tests/ docs/enrichment.md
git commit -m "feat(enrich): version 2 – topic vocabulary, known, checked record topics, facts with scope/status/origin"
```

---

### Task 2: `topics.toml`, `mapping.toml` und die Zuordnung

**Files:**
- Create: `spine/wiki/__init__.py` (nur Docstring), `spine/wiki/topics.py`, `tests/wiki_helpers.py`
- Test: `tests/test_wiki_topics.py` (neu)

**Interfaces:**
- Produces (in `spine/wiki/topics.py`):
  - `class TopicsFileError(ValueError)`
  - `normalize_label(s: str) -> str`: je Segment Kleinschreibung, `strip()`, Leerraum und `_` →
    `-`, mehrere `-` zu einem, `-` am Rand weg; leere Segmente fallen weg.
  - Gültige Themenpfade prüft `spine.enrich.schema.TOPIC_PATH` (wiederverwendet, kein zweites
    Muster). `spine/wiki` importiert aus `spine.enrich` nur Untermodule (`spine.enrich.schema`,
    `spine.enrich.vocabulary`, `spine.enrich.store`), nie `from spine.enrich import …`: Der Enricher
    importiert `spine.sink`, und `spine.sink` bekommt in Task 6 den Wiki-Sink, sonst entstünde ein
    Import-Zyklus.
  - `@dataclass(frozen=True) class TopicEntry: id: str; aliases: tuple[str, ...] = (); see_also: tuple[str, ...] = ()`
  - `@dataclass(frozen=True) class TopicsFile: entries: dict[str, TopicEntry]`. Dazu gehört
    `lookup(label: str) -> str | None`, das zu einer normalisierten ID oder einem Alias die ID
    liefert.
  - `parse_topics(text: str, where: str = "_meta/topics.toml") -> TopicsFile`,
    `load_topics(path) -> TopicsFile` (mit `where = str(path)`; eine fehlende Datei ergibt eine
    leere `TopicsFile`)
  - `parse_mapping(text: str, where: str = "_meta/mapping.toml") -> dict[str, str]`,
    `load_mapping(path) -> dict[str, str]` (ebenso; fehlt die Datei → `{}`)
  - `@dataclass(frozen=True) class ChatRecord: chat_id: str; path: str; title: str; chat_date: str; labels: tuple[str, ...]`.
    `path` ist relativ zum Repo, mit `/`.
  - `@dataclass(frozen=True) class Assignment: label: str; topic: str; how: str; first_seen: str`.
    `how` ist `"listed"`, `"mapping"`, `"id"`, `"path"`, `"subtopic"` oder `"new"` und dient nur
    Tests und Fehlersuche; `review.md` liest es nicht (Task 5). `first_seen` ist das Datum
    (`YYYY-MM-DD`) des ersten Chats mit dem Label.
  - `canonical(target: str, topics: TopicsFile) -> str`: `topics.lookup(target)`; sonst, bei drei
    Segmenten und `topics.lookup(eltern)` ungleich `eltern`, `lookup(eltern) + "/" + letztes
    Segment`; sonst `target`.
  - `assign_labels(chats: Sequence[ChatRecord], topics: TopicsFile, mapping: Mapping[str, str]) -> dict[str, Assignment]`:
    die Zuordnungen je normalisiertem Label.
  - `render_mapping(assignments: Mapping[str, Assignment]) -> str`

Formate:

```toml
# _meta/topics.toml – by hand; always wins over mapping.toml
[topics."homelab/reverse-proxy"]
aliases = ["homelab/caddy", "homelab/nginx"]   # labels (or old ids) that mean this topic
see_also = ["notes/caddy.md"]                   # used from M3 on

[topics."ai/knowledge-pipeline"]                # listed without keys: canonical, in the vocabulary
```

```toml
# _meta/mapping.toml – written by spine on every wiki run. Corrections go into topics.toml,
# which always wins; a label listed there is dropped from this file.
[labels]
"ai/hindsight" = "homelab/hindsight"
```

`render_mapping` schreibt diesen Kopf und je Zuordnung mit `how != "listed"` eine Zeile, nach Label
sortiert, Schlüssel und Wert per `json.dumps` (für Slugs gültige TOML-Strings).

Fehler (`TopicsFileError`), wörtlich:
- `f"{where}: invalid TOML: {exc}"`
- `f"{where}: unknown top-level key(s): {keys}; valid: topics"` (bei `mapping.toml`: `valid: labels`)
- `f"{where}: [topics.{id!r}] unknown key(s): {keys}; valid: aliases, see_also"`
- `f"{where}: {id!r} is not a topic path area/topic[/subtopic]"` (nach `normalize_label`, für IDs,
  Aliase und beide Seiten von `mapping.toml`)
- `f"{where}: [topics.{id!r}] {key} must be a list of strings"`
- `f"{where}: {label!r} names both {a!r} and {b!r}"`, wenn ein Alias bei zwei Themen steht oder
  ein Alias die ID eines anderen Themas ist
- `f"{where}: [labels] must map labels to topic paths"`

Zuordnung (`assign_labels`), deterministisch:
1. Die Chats werden nach `(chat_date, chat_id)` durchlaufen, die Labels jedes Chats in ihrer
   Reihenfolge, jedes normalisiert. Ein schon zugeordnetes Label wird übersprungen.
2. `known_ids` beginnt mit den IDs aus `topics.toml`; die Ziele aus `mapping.toml` kommen nicht
   vorab hinein. Jede Zuordnung fügt ihr Ziel hinzu und, bei drei Segmenten, auch dessen
   Elternthema.
3. Ein Label wird so aufgelöst; der erste Treffer gewinnt:
   1. `topics.lookup(label)` → `"listed"`.
   2. Ein Eintrag in `mapping` → `"mapping"`, mit dem Ziel `canonical(ziel, topics)`. So wandern
      festgehaltene Unterthemen mit, wenn ihr Elternthema umbenannt wird.
   3. `canonical(label, topics)` ist schon in `known_ids` → `"id"`.
   4. Der Pfad ohne Bereich (alles nach dem ersten `/`) gleicht dem Pfad ohne Bereich genau eines
      Themas in `known_ids` → `"path"`. Bei mehreren Treffern wird nicht geraten: weiter mit 3.6.
   5. Bei drei Segmenten (und keinem Treffer in 3.4): Das Elternlabel (die ersten zwei Segmente)
      wird nach 3.1–3.4 aufgelöst, ohne eigene Zuordnung; ohne Treffer bleibt es, wie es ist. Ziel
      ist dann `eltern + "/" + letztes Segment`. Weicht es vom Label ab → `"subtopic"`.
   6. Sonst ist das Label selbst ein neues Thema → `"new"`.

- [x] **Step 1: Write the failing tests** in `tests/test_wiki_topics.py`.
  `tests/wiki_helpers.py` bekommt `record(chat_id, chat_date, *labels) -> ChatRecord`, mit
  `path = f"chats/{chat_date[:4]}/{chat_id.replace(':', '-')[:20]}.md"` und `title = chat_id`.

```python
def test_normalize_label(): ...                   # " Homelab / Reverse_Proxy " -> "homelab/reverse-proxy"
def test_topics_file_parses_ids_aliases_and_bare_entries(): ...
def test_topics_file_errors(): ...                # each message above, one case each
def test_mapping_roundtrip(): ...                 # render_mapping -> parse_mapping
def test_exact_label_is_a_new_topic_then_an_id(): ...
def test_alias_wins_over_mapping_and_rules(): ...
def test_path_without_area_joins_the_existing_topic():
    a = assign_labels([record("c:1", "2026-05-01", "homelab/hindsight"),
                       record("c:2", "2026-05-02", "ai/hindsight")], TopicsFile({}), {})
    assert (a["ai/hindsight"].topic, a["ai/hindsight"].how) == ("homelab/hindsight", "path")
def test_ambiguous_path_stays_its_own_topic(): ...       # homelab/x + garden/x exist; ai/x -> "new"
def test_subtopic_follows_its_mapped_parent(): ...       # ai/hindsight -> homelab/hindsight; ai/hindsight/tags -> homelab/hindsight/tags ("subtopic")
def test_implied_parent_is_known_for_the_path_rule(): ...  # ai/hindsight/tags first, later homelab/hindsight -> ai/hindsight ("path")
def test_mapping_is_sticky(): ...                        # mapping {"ai/x": "ai/x"}; an earlier-dated homelab/x appears -> ai/x stays
def test_rename_via_alias_moves_every_label(): ...       # Review Focus 5:
    # mapping {"homelab/caddy": "homelab/caddy", "ai/caddy": "homelab/caddy",
    #          "homelab/caddy/tls": "homelab/caddy/tls"};
    # topics.toml [topics."homelab/reverse-proxy"] aliases = ["homelab/caddy"]
    # -> homelab/caddy and ai/caddy at homelab/reverse-proxy, homelab/caddy/tls at
    #    homelab/reverse-proxy/tls; render_mapping has '"ai/caddy" = "homelab/reverse-proxy"' and
    #    '"homelab/caddy/tls" = "homelab/reverse-proxy/tls"' and no line for homelab/caddy
def test_order_is_by_chat_date_then_chat_id(): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_topics.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.wiki'`)

- [x] **Step 3: Implement** `spine/wiki/topics.py` by the rules above (`tomllib` zum Lesen).

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_topics.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/ tests/wiki_helpers.py tests/test_wiki_topics.py
git commit -m "feat(wiki): topics.toml, mapping.toml and the label-to-topic assignment"
```

---

### Task 3: Promotion, Vorschläge und Vokabular

**Files:**
- Modify: `spine/wiki/topics.py`
- Test: `tests/test_wiki_model.py` (neu)

**Interfaces:**
- Consumes: `ChatRecord`, `TopicsFile`, `assign_labels`, `Assignment` (Task 2), `Vocabulary` (Task 1)
- Produces (in `spine/wiki/topics.py`):
  - `@dataclass(frozen=True) class Rules: promote_chats: int = 3; promote_days: int = 14; dormant_days: int = 182; vocabulary_chats: int = 2; merge_overlap: float = 0.6; review_limit: int = 30`
  - `@dataclass(frozen=True) class Topic: id: str; area: str; parent: str | None; chats: tuple[str, ...]; first: str | None; last: str | None; status: str; promoted_on: str | None; listed: bool`.
    - `chats`: die IDs aller Chats des Themas und seiner Unterthemen, nach `(chat_date, chat_id)`.
    - `first`, `last`, `promoted_on`: Daten `YYYY-MM-DD`.
    - `status`: `"topic"`, `"candidate"` oder `"dormant"`.
    - `parent`: die ID ohne letztes Segment bei drei Segmenten, sonst `None`.
  - `@dataclass(frozen=True) class TopicModel: topics: dict[str, Topic]; assignments: dict[str, Assignment]; same_path: tuple[tuple[str, tuple[str, ...], str], ...]; merges: tuple[tuple[str, str, int, float], ...]`
  - `build_model(chats: Sequence[ChatRecord], topics: TopicsFile, mapping: Mapping[str, str], rules: Rules, today: str) -> TopicModel`
  - `vocabulary_of(model: TopicModel, topics: TopicsFile, rules: Rules) -> Vocabulary`

Regeln:
- **Welche Themen es gibt:** jedes Zuordnungsziel, jede ID aus `topics.toml` (auch ohne Chats) und
  das Elternthema jedes Themas mit drei Segmenten. `area` ist das erste Segment.
- **Wer mitzählt:** Ein Chat zählt für das Thema jedes seiner Labels und für dessen Elternthema
  (§5.5.1).
- **Promotion:** Die Chats eines Themas werden der Reihe nach durchgegangen. `promoted_on` ist das
  Datum des ersten Chats, bei dem mindestens `promote_chats` Chats erreicht sind und der Abstand
  zum ersten Chat mindestens `promote_days` Tage beträgt.
- **Status:**
  - `"topic"` mit `promoted_on`;
  - `"dormant"`, wenn zusätzlich `last` mehr als `dormant_days` Tage vor `today` liegt;
  - sonst `"candidate"`.
- **Zusammenlegen:** Infrage kommen Paare von Themen mit Status `topic` oder `dormant`, von denen
  keines Elternthema des anderen ist. `shared` ist die Zahl gemeinsamer Chats, `ratio = shared /
  min(len(a.chats), len(b.chats))`. Vorgeschlagen wird bei `ratio >= merge_overlap`, als
  `(a, b, shared, ratio)` mit `a < b`, nach `ratio` absteigend, dann nach IDs.
- **Gleicher Pfad in mehreren Bereichen** (`same_path`): Themen mit mindestens einem Chat werden
  nach dem Rest ihrer ID ohne Bereich gruppiert. Jede Gruppe mit mehr als einem Thema ergibt
  `(rest, ids sortiert, frühestes first)`, die neueste zuerst. Das ersetzt eine Liste
  „mehrdeutiger Labels“, die nur im ersten Lauf zu sehen wäre.
- **Vokabular:** jedes Thema, das `listed` ist oder mindestens `vocabulary_chats` Chats hat, mit den
  Aliasen aus `topics.toml`, nach ID sortiert.

- [x] **Step 1: Write the failing tests** in `tests/test_wiki_model.py`

```python
def test_three_chats_over_fourteen_days_promote():
    chats = [record(f"c:{i}", d, "ai/x") for i, d in enumerate(["2026-05-01", "2026-05-05", "2026-05-15"])]
    t = build_model(chats, TopicsFile({}), {}, Rules(), "2026-06-01").topics["ai/x"]
    assert (t.status, t.promoted_on, t.first, t.last) == ("topic", "2026-05-15", "2026-05-01", "2026-05-15")
def test_three_chats_within_thirteen_days_stay_a_candidate(): ...
def test_subtopic_chats_count_for_the_parent(): ...      # ai/x/a, ai/x/b, ai/x/c -> ai/x promoted without own label
def test_same_path_groups_topics_across_areas(): ...     # ai/x, homelab/x, garden/x (each with a chat) -> one group
def test_a_chat_counts_once_per_topic(): ...             # labels ai/x and ai/x/a in one chat -> ai/x has 1 chat
def test_dormant_after_six_months(): ...                 # today 183 days after last -> "dormant"
def test_listed_topic_without_chats_exists_as_candidate(): ...
def test_merge_suggested_for_overlapping_topics(): ...   # 4 of 5 shared -> (a, b, 4, 0.8)
def test_no_merge_between_parent_and_subtopic(): ...
def test_rules_come_from_the_arguments(): ...            # Rules(promote_chats=2, promote_days=0)
def test_vocabulary_has_listed_and_two_chat_topics_with_aliases(): ...
def test_vocabulary_drops_a_renamed_old_id(): ...        # Review Focus 5
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_model.py -v`
Expected: FAIL (`ImportError: cannot import name 'build_model'`)

- [x] **Step 3: Implement** `Rules`, `Topic`, `TopicModel`, `build_model`, `vocabulary_of`.
  `build_model` ruft `assign_labels` auf.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_topics.py tests/test_wiki_model.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/topics.py tests/test_wiki_model.py
git commit -m "feat(wiki): promotion, dormant topics, merge suggestions and the vocabulary"
```

---

### Task 4: Chat-Dateien

**Files:**
- Create: `spine/wiki/chatfile.py`, `spine/wiki/templates/chat.md`
- Modify: `pyproject.toml` (`"spine.wiki" = ["templates/*.md"]` in package-data),
  `tests/enrich_helpers.py`: `put_enrichment` bekommt `topics: tuple[str, ...] = ()`, im Ergebnis
  `[{"raw": t, "role": "primary" if i == 0 else "secondary", "known": False}, …]`, und
  `chat_date: str = "2026-06-06T00:00:00+00:00"`
- Test: `tests/test_wiki_chatfile.py` (neu)

**Interfaces:**
- Consumes: `Enrichment` (`spine/enrich/store.py`), `Event`, `ChatRecord`, `normalize_label`
  (Task 2), `TOPIC_PATH` (`spine/enrich/schema.py`)
- Produces (in `spine/wiki/chatfile.py`):
  - `class FrontMatterError(ValueError)`, `class ChatTemplateError(ValueError)`
  - `DEFAULT_CHAT_TEMPLATE = Path(__file__).parent / "templates" / "chat.md"`
  - `load_chat_template(path) -> str`: wie `load_prompt`. Platzhalter sind `$title`, `$source`,
    `$chat_date`, `$summary`, `$decisions`, `$state_changes`, `$rejected`, `$open_questions` und
    `$hard_facts`; `$summary` ist Pflicht. Fehler, wörtlich:
    - `f"{path}: invalid placeholder (use $summary, $title, …; $$ for a literal $)"`
    - `f"{path}: unknown placeholder(s): {names}; allowed: {allowed}"`
    - `f"{path}: $summary is missing"`
  - `chat_path(document_id: str, first_ts: str) -> str` →
    `f"chats/{first_ts[:4]}/{source}-{rest[:8]}.md"` für `document_id = f"{source}:{rest}"`
  - `@dataclass(frozen=True) class ChatFile: path: str; chat_id: str; content_fp: str; text: str`
  - `render_chat_file(e: Enrichment, events: list[Event], template: str) -> ChatFile`
  - `read_front_matter(text: str) -> dict`
  - `scan_chats(repo: Path) -> tuple[list[ChatRecord], list[tuple[str, str]]]`: liest
    `repo.glob("chats/**/*.md")` in sortierter Reihenfolge und liefert die Chat-Datensätze sowie die
    unlesbaren Dateien als `(path, reason)`. Unlesbar ist eine Datei bei `FrontMatterError`,
    `OSError` oder `UnicodeDecodeError`; nichts davon bricht den Scan ab.

Front Matter (Reihenfolge fest, eine Zeile `key: <json.dumps(value, ensure_ascii=False)>`):

```text
---
type: "chat"
chat_id: "claude-chat:2a21698805195c577c94d3598c245269"
source: "claude-chat"
title: "Topic layer for the knowledge-pipeline"
chat_date: "2026-07-14T09:12:00Z"
content_fingerprint: "<e.content_fp>"
areas: ["ai"]
topics: ["ai/topic-layer", "ai/hindsight"]
---
```

- **Werte:** `topics` sind die `raw` der Anreicherung, die `primary`-Themen zuerst. `chat_date`
  stammt aus `e.chat_date`, `source` aus `events[0].source`. Das Jahr im Pfad kommt aus dem
  kleinsten `ts` der Events.
- **Lesen (`read_front_matter`):** Gelesen wird zwischen dem ersten und dem zweiten `---`, jede Zeile
  `key: value`. Der Wert wird als JSON gelesen. Gelingt das nicht, gilt `[a, b]` als Liste ohne
  Anführungszeichen, sonst der Text als String. So bleiben Handänderungen im YAML-Stil lesbar.
- **Lese-Fehler** (`FrontMatterError`): kein Front Matter; fehlendes `chat_id`, `chat_date`,
  `content_fingerprint` oder `topics`; `topics` ist keine Liste von Strings; ein Label passt nach
  `normalize_label` nicht auf `TOPIC_PATH`. Die Meldung nennt Schlüssel bzw. Label.
- **Text:** Der Rest der Datei ist die Vorlage mit eingesetzten Werten. `$chat_date` ist nur das
  Datum. Jede Liste wird zu Zeilen in diesem Format; eine leere Liste wird zu `—`:
  - Entscheidung: `` - `topic` text ``, mit `supersedes` angehängt ` (~~supersedes~~)`
  - Zustandsänderung: `` - `topic` ~~before~~ → after ``
  - Verworfenes: `` - `topic` ~~option~~: reason ``
  - offene Frage: `- frage`
  - harter Fakt: `` - `topic` key: `value` (kind; scope; status; origin) ``; ein leeres `scope`
    entfällt samt `; `
- **Vorlage:** Die mitgelieferte `templates/chat.md` hat `# $title`, darunter `$source · $chat_date`
  und die Abschnitte `## Zusammenfassung`, `## Entscheidungen`, `## Zustandsänderungen`,
  `## Verworfen`, `## Offene Fragen`, `## Harte Fakten`.

- [x] **Step 1: Write the failing tests** in `tests/test_wiki_chatfile.py` (Events über
  `ingest_path` aus den Perplexity-Fixtures wie in `tests/test_sink_runner.py`, Anreicherung über
  `put_enrichment(..., topics=("ai/x",))`)

```python
def test_chat_path_uses_the_first_event_year_and_eight_chars(): ...
def test_rendered_file_roundtrips_through_read_front_matter(tmp_path):
    cf = render_chat_file(enrichment, events, load_chat_template(DEFAULT_CHAT_TEMPLATE))
    fm = read_front_matter(cf.text)
    assert (fm["chat_id"], fm["content_fingerprint"], fm["topics"]) == (doc, enrichment.content_fp, ["ai/x"])
def test_primary_topics_come_first(): ...
def test_body_lines_and_empty_lists(): ...       # decision with supersedes, fact without scope, "—"
def test_yaml_style_hand_edits_are_read(): ...   # 'topics: [ai/x, homelab/y]', 'title: Plain text'
def test_front_matter_errors(): ...              # Review Focus 4: no front matter; missing chat_id; label "ai/a/b/c"
def test_scan_lists_records_and_unreadable_files(tmp_path): ...  # good, broken front matter, invalid UTF-8 -> 1 record, 2 (path, reason)
def test_chat_template_errors(tmp_path): ...     # unknown $foo, missing $summary, stray "$ "
def test_custom_template_is_used(tmp_path): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_chatfile.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.wiki.chatfile'`)

- [x] **Step 3: Implement** `spine/wiki/chatfile.py` and the template.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_chatfile.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/ pyproject.toml tests/enrich_helpers.py tests/test_wiki_chatfile.py
git commit -m "feat(wiki): chat files – front matter, template and scan"
```

---

### Task 5: Index und `review.md`

**Files:**
- Create: `spine/wiki/report.py`
- Test: `tests/test_wiki_report.py` (neu)

**Interfaces:**
- Consumes: `TopicModel`, `Topic`, `Rules`, `ChatRecord` (Tasks 2–3)
- Produces (in `spine/wiki/report.py`):
  - `render_index(model: TopicModel, chats: Sequence[ChatRecord]) -> str`
  - `render_review(model: TopicModel, chats: Sequence[ChatRecord], unreadable: Sequence[tuple[str, str]], rules: Rules) -> str`

Beide tragen kein Tagesdatum, damit ein Lauf ohne Änderung keinen Commit erzeugt; `latest` ist das
Datum des neuesten Chats.

**`README.md` (Index):**
- Kopf: `# Wiki index`, dann
  `f"Latest chat {latest} · {n} chats · {t} topics · {c} candidates with 2+ chats · {s} single-chat candidates"`.
- Je Bereich, alphabetisch, ein Abschnitt `## <area>`. Darin jedes Thema mit Status `topic` oder
  `dormant`, nach ID sortiert:
  - eine Zeile `- **<id>** · <status> · <n> chats · <first> – <last>`;
  - darunter eingerückt jeder seiner Chats, neueste zuerst, als
    `- [<chat_date[:10]> <title>](<path>)` (relativer Link).
- Danach eine Zeile `Candidates (2+ chats): `id` (n), …` und
  `<details><summary>Single-chat candidates (k)</summary>` mit deren IDs.

**`review.md`:**
- Kopf: `# Review` und `Latest chat {latest}. Corrections go into _meta/topics.toml; it always wins.`
- Abschnitte in dieser Reihenfolge, je `## <Name> (<Anzahl>)`, die neuesten Einträge zuerst. Alles
  wird aus dem Endstand des Modells abgeleitet, nicht aus `Assignment.how`, und bleibt deshalb über
  beliebig viele Läufe sichtbar:
  1. `Promoted`: `- <promoted_on> **id** (<n> chats)`
  2. `Mapped by path without area`: jedes Label, das nicht in `topics.toml` steht und dessen Thema
     einen anderen Bereich, aber denselben Rest hat;
     `` - <first_seen> `label` → **topic** ``
  3. `Same path in several areas`: je Gruppe aus `model.same_path`
     `` - <first> `rest`: **a**, **b** ``
  4. `Merge?`: `- **a** + **b**: <shared> shared chats (<ratio:.0%> of the smaller)`, nach `ratio`
  5. `New candidates (2+ chats)`: `- <first chat> **id** (<n> chats)`
  6. `Dormant`: `- <last + dormant_days> **id** (last chat <last>)`
  7. `Unreadable chat files`: `- <path>: <reason>`, immer vollständig
- Abschnitte 1–6 zeigen höchstens `rules.review_limit` Zeilen, danach
  `f"- … and {rest} more"`. Ein leerer Abschnitt zeigt `- none`.

- [x] **Step 1: Write the failing tests** in `tests/test_wiki_report.py` (Modelle über
  `build_model` aus `record(...)`)

```python
def test_index_lists_topics_by_area_with_their_chats(): ...
def test_index_counts_candidates_and_single_labels(): ...
def test_index_links_are_relative_to_the_repo_root(): ...
def test_review_sections_in_order_with_counts(): ...
def test_review_keeps_path_mappings_and_same_paths_on_the_next_run():
    # build_model; mapping = parse_mapping(render_mapping(m1.assignments)); build_model again with it
    # -> render_review of both models lists the same path mapping and the same-path group
def test_unchanged_model_renders_identical_text(): ...  # no date of today anywhere
def test_review_is_newest_first_and_capped(): ...      # review_limit 2, three promoted -> 2 lines + "… and 1 more"
def test_review_lists_every_unreadable_file(): ...
def test_review_says_none_for_empty_sections(): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_report.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [x] **Step 3: Implement** `spine/wiki/report.py`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `pytest tests/test_wiki_report.py -v`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/report.py tests/test_wiki_report.py
git commit -m "feat(wiki): index and the dated review view"
```

---

### Task 6: Repo, Wiki-Sink und der Haken `render_chat`

**Files:**
- Create: `spine/wiki/repo.py`, `spine/wiki/state.py`, `spine/sink/wiki.py`
- Modify: `spine/sink/runner.py`, `spine/sink/base.py` (Docstring), `spine/sink/__init__.py`
  (Export `WikiSink`; der Builder kommt in Task 7)
- Test: `tests/test_wiki_repo.py`, `tests/test_sink_wiki.py` (neu), `tests/test_sink_runner.py`

**Interfaces:**
- Consumes: Tasks 2–5, `Enrichment`, `Vocabulary`
- Produces (in `spine/wiki/repo.py`):
  - `class WikiRepoError(Exception)`
  - `check_repo(path: str | Path) -> Path`: liefert den aufgelösten Pfad. Fehler, wörtlich:
    - `f"wiki repo {path} does not exist (git init or clone it first)"`
    - `f"wiki repo {path} is not a git work tree (git init or clone it first)"`
    - `f"wiki repo {path} is not the top of a git work tree (it lies inside {top})"`
    - `"git not found on PATH (the wiki needs the git command line)"`
    Geprüft wird über `git -C <path> rev-parse --show-toplevel`, verglichen mit `Path.resolve()`.
  - Jeder git-Aufruf läuft mit einer Umgebung ohne `GIT_DIR`, `GIT_WORK_TREE` und `GIT_INDEX_FILE`.
    Ein fehlendes git (`FileNotFoundError`) wird zu dem Fehler oben.
  - `WIKI_PATHS = ("chats", "README.md", "_meta/mapping.toml", "_meta/review.md")`
  - `commit_all(repo: Path, message: str) -> bool`:
    1. `git add -A -- <vorhandene WIKI_PATHS>`;
    2. `git diff --cached --quiet -- <dieselben Pfade>`; ohne Änderung kommt `False` zurück;
    3. sonst `git commit -q -m message -- <dieselben Pfade>` und `True`.

    Die Pfadangabe an allen drei Befehlen hält von Hand Gestagtes wie `topics.toml` aus dem Commit.
    Scheitert git, wird das zu `WikiRepoError(f"git {args[0]} failed: {stderr.strip()}")`.
- Produces (in `spine/wiki/state.py`):
  - `@dataclass(frozen=True) class WikiState: topics: TopicsFile; chats: list[ChatRecord]; unreadable: list[tuple[str, str]]; model: TopicModel`
  - `read_state(repo: Path, rules: Rules, today: str) -> WikiState`: liest `_meta/topics.toml`,
    `_meta/mapping.toml` und `scan_chats`, dann `build_model`. Ein `TopicsFileError` geht nach
    oben.
  - `load_vocabulary(repo: str | Path, rules: Rules) -> Vocabulary`: `check_repo`, `read_state` mit
    dem heutigen Datum, dann `vocabulary_of`.
- Produces (in `spine/sink/wiki.py`):
  - `class WikiSink`:
    - Konstruktor: `__init__(self, repo: str | Path, *, enrichment_of: Callable[[str], Enrichment | None], rules: Rules = Rules(), chat_template: str | None = None, today: Callable[[], str] | None = None)`.
      `chat_template`: der Text, `None` heißt die mitgelieferte Vorlage. `today`: Vorgabe ist das
      UTC-Datum.
    - `requires = frozenset({"summary", "topics"})`; `namespace = str(Path(repo).resolve())`.
    - `render_chat(self, document_id: str, events: list[Event], tags: tuple[str, ...] = ()) -> list[ChatFile]`:
      ohne Events `[]`. Ohne Anreicherung
      `RuntimeError(f"{document_id}: no enrichment to write")` (der Runner zählt den Chat als
      `failed`).
    - `upsert(self, item: ChatFile, *, async_: bool = False) -> None`
    - `finish(self) -> dict`
- Produces (in `spine/sink/runner.py`):
  - `SinkRunner._render(document_id, events, tags)` und `documents(document_id, tags)`: Hat der Sink
    `render_chat`, ist das Ergebnis `sink.render_chat(document_id, events, tags)`, sonst wie bisher
    ein Element je Zweig.
  - `SyncSummary.finish_details: dict | None = None`: Gibt `finish()` ein dict zurück, steht es hier.

`upsert`:
- **Datei fehlt:** Ordner anlegen, die Datei schreiben und als `new` zählen.
- **Datei vorhanden:** das Front Matter lesen.
  - Lesen scheitert → `RuntimeError(f"{item.path}: cannot read its front matter ({exc}); fix or delete the file")`.
  - Anderer `chat_id` → `RuntimeError(f"{item.path} belongs to {other}, not {item.chat_id}")`.
  - Gleicher Fingerprint → nichts schreiben, als `unchanged` zählen.
  - Sonst die ganze Datei neu schreiben und als `rewritten` zählen.

`finish`:
1. `check_repo`.
2. `read_state(repo, rules, today())`. Ein `TopicsFileError` geht als Fehler nach oben, bevor
   etwas geschrieben ist.
3. Schreiben:
   - `_meta/mapping.toml` ← `render_mapping(model.assignments)`;
   - `README.md` ← `render_index(...)`;
   - `_meta/review.md` ← `render_review(...)`.
4. Committen mit
   `f"spine: {new} new, {rewritten} rewritten chats; {topics} topics, {candidates} candidates"`.
   `topics` zählt Themen mit Status `topic` oder `dormant`, `candidates` die übrigen.
5. Rückgabe
   `{"chats_new", "chats_rewritten", "chats_unchanged", "chats", "unreadable", "topics", "candidates", "committed"}`.
   Die Zähler gehen in einem `finally` auf 0 zurück, auch wenn `finish` scheitert, damit die
   nächste Commit-Nachricht nicht doppelt zählt.

- [x] **Step 1: Write the failing tests.** `tests/wiki_helpers.py` bekommt
  `init_repo(path) -> Path`: `git init -q`, dazu `user.name` und `user.email` lokal gesetzt. Alle
  git-Tests laufen nur, wenn `shutil.which("git")` etwas findet (`pytest.mark.skipif`).

```python
# tests/test_wiki_repo.py
def test_check_repo_accepts_the_top_of_a_work_tree(tmp_path): ...
def test_check_repo_refuses_a_missing_or_plain_folder(tmp_path): ...
def test_check_repo_refuses_a_folder_inside_another_repo(tmp_path): ...   # Review Focus 1
def test_commit_all_commits_only_wiki_paths_and_not_topics_toml(tmp_path): ...  # topics.toml staged by hand stays out
def test_git_env_variables_do_not_redirect_the_repo(tmp_path, monkeypatch): ...   # GIT_DIR set to another repo
def test_commit_all_without_changes_makes_no_commit(tmp_path): ...

# tests/test_sink_runner.py
def test_render_chat_hook_gives_one_item_per_chat(tmp_path): ...   # BASE+GROW+FORK -> one upsert
def test_finish_details_are_in_the_summary(tmp_path): ...

# tests/test_sink_wiki.py  (SinkRunner over a real log, put_enrichment with topics, init_repo)
def test_sync_writes_chat_files_index_mapping_review_and_commits(tmp_path): ...
def test_second_sync_without_changes_writes_and_commits_nothing(tmp_path): ...
def test_reenrichment_keeps_an_edited_chat_file(tmp_path):              # Review Focus 2
    # sync; edit the body; put_enrichment again (other title, same fingerprint);
    # sync --replay -> file unchanged, details["chats_unchanged"] == 1
def test_grown_chat_rewrites_its_file(tmp_path): ...                    # ingest GROW, put_enrichment, sync -> "rewritten"
def test_chat_waits_while_its_enrichment_is_stale(tmp_path): ...        # EnrichmentCurrent -> deferred, no file
def test_other_chat_on_the_same_path_fails_loudly(tmp_path): ...        # Review Focus 4: file with another chat_id
def test_unreadable_existing_file_is_not_overwritten(tmp_path): ...     # Review Focus 4: file unchanged, listed in review.md
def test_broken_topics_toml_fails_finish_and_writes_nothing_derived(tmp_path): ...  # Review Focus 3
    # finish_error names the topics.toml path; no README.md, mapping.toml or review.md; no commit;
    # fix it; sync -> committed, details["chats_new"] counts this run only
def test_load_vocabulary_reads_the_working_copy(tmp_path): ...          # two chats with ai/x -> "ai/x" in labels
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_wiki_repo.py tests/test_sink_wiki.py tests/test_sink_runner.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.wiki.repo'`)

- [x] **Step 3: Implement** the interfaces. git always runs as `subprocess.run(["git", "-C", str(repo), …], capture_output=True, text=True)`.
  In `spine/sink/base.py`, the Sink docstring describes `render_chat` and the return value of
  `finish`.

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/ spine/sink/ tests/
git commit -m "feat(wiki): wiki sink – chat files, index, mapping and review in one commit per run"
```

---

### Task 7: Konfiguration, CLI und Vokabular in der Anreicherung

**Files:**
- Modify: `spine/config.py`, `spine/cli.py` (`_resolve_one_sink`, `_runner_for`, `_cmd_sync`,
  `_enrich_setup`), `spine/sink/__init__.py` (`SINK_BUILDERS["wiki"]`)
- Create: `docs/wiki.md`
- Modify: `README.md` (Documentation map, Komponenten), `docs/architecture.md` („Sink path“: der
  Wiki-Sink, `render_chat`, Zählwerte aus `finish`), `docs/extending.md` (Haken `render_chat`),
  `docs/sinks.md` (Verweis auf `docs/wiki.md`), `spine.toml.example` (auskommentierter Wiki-Sink)
- Test: `tests/test_config.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Consumes: `WikiSink`, `check_repo`, `WikiRepoError`, `load_vocabulary`, `Rules`,
  `TopicsFileError`, `load_chat_template`, `ChatTemplateError`, `DEFAULT_CHAT_TEMPLATE`
- Produces (in `spine/config.py`):
  - `_SINK_KEYS` bekommt `repo`, `chat_template`, `promote_chats`, `promote_days`, `dormant_days`,
    `vocabulary_chats`, `merge_overlap`, `review_limit`.
  - `SinkConfig.repo: str | None = None`, `chat_template: str | None = None` (beide am Verzeichnis
    der Config verankert wie `areas`), `wiki_rules: dict = field(default_factory=dict)` (nur die
    angegebenen Schwellen).
  - Fehler (`ConfigError`), wörtlich:
    - `f"[[sink]] {name!r}: {key} must be a non-empty string"` (`repo`, `chat_template`)
    - `f"[[sink]] {name!r}: {key} must be a positive integer"` (`promote_chats`,
      `vocabulary_chats`, `review_limit`)
    - `f"[[sink]] {name!r}: {key} must be a non-negative integer"` (`promote_days`, `dormant_days`)
    - `f"[[sink]] {name!r}: merge_overlap must be a number above 0 and at most 1"`
    - `f'[[sink]] {name!r}: approval = "manual" for a wiki comes with team wikis (project 2)'`
    - `f"[[sink]] {name!r}: only one wiki sink until team wikis (project 2); already {first!r}"`
- Produces (in `spine/cli.py`):
  - `_resolve_one_sink`: Die Pflichtfelder hängen vom Provider ab.
    - `wiki` braucht `repo`, sonst
      `f"{cmd}: sink {name!r}: provider 'wiki' needs repo (set it in [[sink]])"`. Es setzt
      `args.repo`, `args.chat_template_path` und `args.wiki_rules`.
    - `wiki` mit einem Wert für `base_url`, `bank`, `api_key`, `async_sources` oder `timeout` →
      `f"{cmd}: sink {name!r}: {keys} not used by provider 'wiki'"`. Geprüft wird, was Flag oder
      Konfiguration angeben, bevor `timeout` seine Vorgabe 120 bekommt.
    - Jeder andere Provider mit `repo`, `chat_template` oder Schwellen →
      `f"{cmd}: sink {name!r}: {keys} only apply to provider 'wiki'"`.
    - Die anderen Provider behalten ihre bisherigen Pflichtfelder und Meldungen.
  - `_runner_for` für `wiki`, in dieser Reihenfolge nach `_resolve_one_sink` und vor `_build_sink`
    und `_preconditions_for` (ein Test für den Nicht-LLM-Modus braucht also ein gültiges Repo):
    - `check_repo`; ein Fehler wird zu `f"sink {name!r}: {exc}"`;
    - `args.chat_template_text = load_chat_template(args.chat_template_path or DEFAULT_CHAT_TEMPLATE)`,
      mit den Fehlern
      `f"sink {name!r}: the chat template {path!r} cannot be read ({reason})"` und
      `f"sink {name!r}: the chat template is invalid: {exc}"`;
    - `args.enrichment_of = enrich_store.get`, dann `_build_sink(args)`.
    - Der Sink wird übersprungen, die anderen laufen (rc 2).
  - `SINK_BUILDERS["wiki"]`:
    `lambda args: WikiSink(args.repo, enrichment_of=getattr(args, "enrichment_of", None) or (lambda d: None), rules=Rules(**args.wiki_rules), chat_template=getattr(args, "chat_template_text", None))`.
  - `_cmd_sync`: Bei `summary.finish_details` folgt die Zeile
    `"  finish: " + " ".join(f"{k}={v}" for k, v in details.items())`, und `counts["finish"]`
    bekommt die Werte.
  - `_enrich_setup`:
    - **Vokabular:** Gibt es einen Sink mit `provider == "wiki"`, wird
      `load_vocabulary(sink.repo, Rules(**sink.wiki_rules))` an den `Enricher` übergeben; sonst
      `None`.
    - **Fehler** (rc 2, kein LLM-Aufruf): `f"{cmd}: {exc}"` für `WikiRepoError`,
      `f"{cmd}: the wiki's topics are invalid: {exc}"` für `TopicsFileError`.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_config.py
def test_wiki_sink_parses_repo_template_and_rules(tmp_path): ...    # repo anchored to the config dir
def test_wiki_rule_errors(tmp_path): ...                            # promote_chats = 0, merge_overlap = 1.5, promote_days = -1
def test_second_wiki_sink_is_an_error(tmp_path): ...
def test_manual_wiki_is_an_error(tmp_path): ...

# tests/test_cli.py
def test_cli_sync_wiki_writes_and_prints_finish_details(tmp_path, monkeypatch, capsys): ...
def test_cli_wiki_without_enrich_is_the_non_llm_error(tmp_path, capsys): ...   # existing message, rc 2
def test_cli_wiki_repo_inside_another_repo_skips_only_the_wiki(tmp_path, capsys): ...  # Review Focus 1, rc 2
def test_cli_wiki_with_bank_or_hindsight_with_repo_is_an_error(tmp_path, capsys): ...
def test_cli_wiki_bad_chat_template_is_a_sink_error(tmp_path, capsys): ...
def test_cli_delete_lists_the_wiki_as_cannot_delete(tmp_path, capsys): ...

# tests/test_cli_enrich.py
def test_enrich_sends_the_wikis_vocabulary(tmp_path, monkeypatch): ...    # system message lists the topic; known True stored
def test_enrich_without_wiki_says_none_yet(tmp_path, monkeypatch): ...
def test_enrich_with_broken_topics_toml_is_rc2_before_any_call(tmp_path, monkeypatch, capsys): ...  # Review Focus 3
def test_enrich_with_a_missing_wiki_repo_is_rc2(tmp_path, monkeypatch, capsys): ...
```

  Bestehend anpassen:
  - `test_example_config_loads_with_every_commented_key_enabled` deckt den neuen Wiki-Block mit ab
    und erwartet den Wiki-Sink in der Liste der Sinks;
  - Meldungen mit der Liste der Provider (etwa `valid: hindsight, radar` in `tests/test_cli.py`)
    nennen jetzt `hindsight, radar, wiki`.

  `--provider wiki` ohne Konfiguration endet mit der Meldung „needs repo“; ein Flag `--repo` gibt
  es nicht.

- [x] **Step 2: Run the tests to verify they fail**

Run: `pytest tests/test_config.py tests/test_cli.py tests/test_cli_enrich.py -v`
Expected: FAIL

- [x] **Step 3: Implement** the interfaces. `docs/wiki.md` beschreibt:
  - Aufbau des Repos (Layout aus Spec §5.5.3, soweit M2 es schreibt) und den Konfigurationsblock;
  - Format und Regeln von `topics.toml` (Aliase für Override, Umbenennen, Zusammenlegen,
    Aufteilen);
  - dass `mapping.toml` und `README.md` generiert werden;
  - die Abschnitte von `review.md`;
  - die Schwellen mit ihren Vorgaben;
  - dass eine Chat-Datei nur neu geschrieben wird, wenn sich der Chat ändert (Bearbeitungen
    bleiben); wer alle Labels neu haben will, löscht `chats/` und ruft
    `spine sync --replay --sink NAME` auf, wobei Bearbeitungen verloren gehen;
  - woher das Vokabular kommt und wann es wirkt (beim nächsten `spine enrich`);
  - eigene Vorlage über `chat_template`;
  - was erst mit M3 kommt (Seiten, Push, Löschen).

- [x] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/ tests/ docs/ README.md spine.toml.example
git commit -m "feat(cli): wiki sink configuration; enrichment reads the wiki's vocabulary"
```

---

### Task 8: Tor von M2 gegen echte Daten

Keine neue Produktivlogik. Nachweis des Tors aus Spec §5.9, Zeile M2: Der Nutzer würde die
Themenliste so übernehmen, und die Label-Verteilung zeigt, dass sich Themen mit Vokabular
einpendeln und der Long Tail beherrschbar bleibt. Verglichen wird mit dem Ausgangswert aus M1:
112 Chats, 293 Roh-Labels, 265 davon nur einmal, 14/21/22 Themen mit Seite.

Den Lauf führt der Controller mit dem Nutzer durch. Die Pipeline läuft aus dem Worktree mit
`PYTHONPATH=$WT` (prüfen, dass `spine.__file__` `.claude/worktrees/` enthält) und mit
`export SSL_CERT_FILE=/etc/ssl/cert.pem`. `$W` ist der Testbestand aus M1; den Pfad nennt der Nutzer
(in M1 `~/m1-gate`). Dort liegen die SSOT-Kopie vom 10.09., die 112 Anreicherungen, `areas.txt`,
`m1.toml` und die Tokens. Lange Läufe gehen mit `nohup` in ein Log. Hilfsskripte liegen in `$W`,
nicht im Repo.

- [x] **Step 1: Full suite green**

Run: `pytest -q`
Expected: PASS

- [x] **Step 2: SSOT, Wiki-Repo und Konfiguration**

```bash
sqlite3 "$W/m1.db" ".backup '$W/m2.db'"
git init -q "$W/wiki"
```

`$W/m2.toml` entsteht per Heredoc aus `$W/m1.toml`, wie in M1 mit `api_key` aus `$W/.llm-token`
und `chmod 600`. Inhalt:
- `db = "m2.db"`;
- `[enrich]` wie in M1, mit den mitgelieferten Prompts und `areas = "areas.txt"` (`homelab`, `ai`,
  `garden`, `baking`, `gaming`, `diy`);
- ein `[[sink]]` mit `name = "wiki"`, `provider = "wiki"`, `repo = "wiki"`; die Schwellen auf den
  Vorgaben.

Dazu `$W/m1-ids.txt`: die 112 Chats mit Anreicherung aus `$W/m1.db`, als Vergleichsmenge. Das
Skript in Step 3 meldet, wie viele davon in keinem Fenster liegen (etwa die zwei langen Chats, wenn
sie vor April enden). Verglichen wird dann auf der Schnittmenge, und der Ausgangswert aus M1 wird
für dieselbe Schnittmenge aus `$W/m1.db` neu gezählt.

- [x] **Step 3: Fenster**

Ein Skript `$W/windows.py` schreibt je Fenster die nicht gelöschten Chats, deren `last_ts` darin
liegt (wie `document_overview`), nach `$W/w<i>.ids`:

| Fenster | Zeitraum | erwartet |
|---|---|---|
| 1 | 2026-04-01 bis vor 2026-06-01 | 94 |
| 2 | Juni | 131 |
| 3 | Juli | 42 |
| 4 | August | 57 |
| 5 | September (bis 10.09.) | 26 |

- [x] **Step 4: Je Fenster anreichern, dann Wiki-Lauf**

Ein Skript `$W/window.sh <i>` erledigt ein Fenster:
1. `export SSL_CERT_FILE=/etc/ssl/cert.pem`, `cd "$WT"`.
2. `PYTHONPATH=$PWD python3 -u -m spine enrich $(cat "$W/w$i.ids") --config "$W/m2.toml"` nach
   `$W/enrich-w$i.log`.
3. Gibt es `FAILED`-Zeilen, gehen genau diese IDs einmal erneut durch `spine enrich`, nach
   `$W/enrich-w$i-retry.log`.
4. `PYTHONPATH=$PWD python3 -m spine sync --sink wiki --config "$W/m2.toml"` nach
   `$W/sync-w$i.log`.

Ein Fenster dauert bis zu etwa 15 Minuten. Deshalb läuft jedes im Hintergrund, und der Controller
wartet auf das Ende, bevor das nächste beginnt (das Vokabular des nächsten Fensters hängt vom
Wiki-Lauf ab):

```bash
nohup bash "$W/window.sh" 1 > "$W/window-1.out" 2>&1 &
```

Expected:
- Die Summenzeile von `enrich` (mit Nachlauf) hat `enriched` + `failed` = Fensterzahl. Wegen der
  neuen `topic`-Prüfung sind etwa 5 % mehr Reparaturen zu erwarten als in M1: Auf den 112
  Ergebnissen aus M1 hatten 6 Chats einen Eintrag mit fremdem `topic`.
- `sync` zeigt `items` gleich der Zahl der neu angereicherten Chats und
  `finish: … committed=True`.
- `sync` meldet viele `deferred`: alle Chats außerhalb der schon angereicherten Fenster. Sie warten
  auf der Wiederholliste, wie vorgesehen.
- Nach Fenster 1 steht das Vokabular in `wiki/` (Kandidaten mit 2+ Chats im Index). Den Anteil
  `known` je Fenster zählt das Skript in Step 5 aus `m2.db`.

Nach Fenster 5 einmal `spine sync --sink wiki` ohne Änderung: Erwartet `committed=False`, kein
neuer Commit.

- [x] **Step 5: Label-Verteilung**

Ein Skript `$W/m2stats.py` liest `m2.db`, `wiki/` (über `spine.wiki.state.read_state`) und die Logs
und schreibt `$W/m2stats.md`:
- **Je Fenster:** Chats, Labels je Chat, Anteil `known`, neue verschiedene Labels je Chat,
  Reparaturen samt Gründen (aus `repaired:` im Log, insbesondere Pfade mit vier Segmenten und die
  neue `topic`-Prüfung), Themen und Kandidaten (2+) nach dem Wiki-Lauf.
- **Auf den 112 Chats aus `m1-ids.txt`, gegen den Ausgangswert aus M1:** verschiedene Roh-Labels
  (293), davon nur einmal (265), Themen mit Status `topic` (22).
- **Gesamt:** Themen, Kandidaten (2+), Labels mit nur einem Chat; das größte Thema und sein Anteil
  an allen Chats.

Erwartung, ohne harte Schwelle; der Nutzer urteilt:
- Der Anteil `known` steigt ab Fenster 2.
- Verschiedene Labels und Einmal-Labels auf den 112 Chats liegen deutlich unter 293 und 265.
- Kein Thema verklumpt: Die Chats des größten Themas sieht der Nutzer stichprobenartig durch.

- [x] **Step 6: Durchsicht der Themenliste**

Der Nutzer liest `$W/wiki/README.md` und `$W/wiki/_meta/review.md`. Die Frage: „Würde ich diese
Themenliste so übernehmen?“ Korrekturen in `_meta/topics.toml` sind der vorgesehene Weg (Spec
§5.5.1, Schicht 4); sie werden gezählt. Danach `spine sync --sink wiki` (ohne LLM) und die Wirkung
in Index und `review.md` prüfen. Festhalten: Zahl und Art der Korrekturen und das Urteil.

- [x] **Step 7: Harte Fakten und Kosten**

`m2stats.py` zählt die Fakten je Chat (Mittel, Maximum) und die Verteilung von `status`,
`origin` und leerem `scope`. Es schreibt 10 zufällige Chats (`random.Random(20261112)`) mit ihren
Fakten nach `$W/facts.md`. Der Nutzer prüft:
- Ist der Ort angegeben?
- Ist der Status plausibel?
- Fehlen Commit-Hashes und Werte aus der Facts-Wiki?

Kosten je Fenster und gesamt (Tokens, Sekunden) aus den Laufprotokollen. Gesondert festhalten,
wie viele Input-Tokens der `$topics`-Block je Aufruf kostet (Zeichen des `prompt_block` geteilt
durch `chars_per_token`), weil er mit dem Vokabular wächst.

- [x] **Step 8: Ergebnisse festhalten und aufräumen**

Die Ergebnisse kommen unter diesen Task. In Spec §5.9 wird das Tor von M2 als bestanden vermerkt,
mit Datum, Zahlen und Befunden. Scheitert es, entscheidet der Nutzer, was nachgesteuert wird
(Vokabular-Regeln, `vocabulary_chats`, Prompt, Bereiche, Schwellen), bevor M3 beginnt. Ob `$W` für
M3 bleibt oder gelöscht wird (`rm -rf "$W"`, enthält Tokens), entscheidet der Nutzer.

- [x] **Step 9: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md docs/superpowers/plans/2026-11-12-v2-m2-wiki-themen.md
git commit -m "docs(spec): Tor von M2 gegen echte Daten"
```

**Ergebnis (2026-11-12): Tor bestanden.** Zusammenfassung in Spec §5.9. Hier die Einzelheiten.

**Ablauf.** Alles lief aus dem Worktree, mit `$W = ~/m1-gate`, dem gehosteten LLM wie in M1 und den
mitgelieferten Prompts.

- **Fenster:** Die Fenster aus Step 3 ergaben genau die erwarteten Zahlen (94/131/42/57/26). Alle
  112 Chats aus M1 liegen darin, verglichen wird also auf allen 112.
- **Lauf a** mit dem Prompt aus Task 1:
  - SSOT-Kopie `m2.db`, Wiki `~/m1-gate/wiki`.
  - Danach: Prompt geschärft (Commit b716c17).
- **Lauf b** mit dem geschärften Prompt, auf Wunsch des Nutzers alle fünf Fenster neu:
  - frische Kopie `m2b.db`, frische Wiki `~/m1-gate/wiki2`.
  - Fenster 1 hatte das Start-Vokabular gebildet und hätte die Klumpen sonst weitergetragen.

| Lauf | angereichert | gescheitert, im Nachlauf behoben | Reparaturen | Input / Output | s |
|---|---|---|---|---|---|
| a | 350 | 3 (2 × Timeout am Endpunkt, 1 × `length`) | 2 (beide `topic`-Prüfung) | 5,32M / 0,49M | 4.563 |
| b | 350 | 1 | 5 (3 × vier Segmente, 2 × `topic`-Prüfung) | 5,36M / 0,50M | 1.963 |

Ein Wiki-Lauf ohne Änderung erzeugte in beiden Läufen keinen Commit.

**Label-Verteilung:**

| | M1 (ohne Vokabular) | Lauf a | Lauf b |
|---|---|---|---|
| Labels aus dem Vokabular (`known`), Fenster 2–5 | – | 89 / 78 / 86 / 87 % | 59 / 61 / 78 / 72 % |
| neue Labels je Chat, Fenster 2–5 | – | 0,19 / 0,36 / 0,28 / 0,31 | 0,81 / 0,93 / 0,47 / 0,73 |
| Vokabular im Prompt, Fenster 2–5 | – | 22 → 34 Themen, ≈ 140–210 Tokens | 23 → 49 Themen, ≈ 160–320 Tokens |
| 112 M1-Chats: verschiedene Roh-Labels / davon einmal / Themen | 293 / 265 / 22 | 65 / 39 / 20 | 106 / 76 / 20 |
| ganze Wiki: Themen / Kandidaten 2+ / Einzel-Kandidaten | – | 31 / 3 / 202 | 40 / 11 / 324 |
| nach drei Korrekturen in `topics.toml` | – | 28 Themen | 37 Themen |

**Befunde aus Lauf a:**
- **Der Ort wurde zum Thema.** `ai/hermes-agent` stand auf 56 von 84 Hermes-Chats, bei 73 Chats
  als Hauptthema. `ai/claude-code` stand auf 15 von 56 Claude-Code-Chats.
- **Das Vokabular verschluckte Themen.** Ein Thema für Hindsight oder die knowledge-pipeline gab
  es nicht mehr; `ai/llm-wiki` hatte 75 Chats ohne Unterthemen.
- **Backup zersplitterte** in `backup`, `backup-mac`, `backup-script`, `backup-strategy` und
  `backup-verify`.
- **Harte Fakten:** 23 Commit-Hashes standen noch darin, 687 Fakten mit Herkunft `assistant`
  galten als `confirmed`.

Darauf wurde der Prompt geschärft:
- Themen nennen den Gegenstand, nicht den Ort.
- Ein nur verwandtes bekanntes Thema passt nicht.
- Commit-Hashes und andere Einmal-IDs sind keine Fakten.
- Was nur der Assistent sagt, ist `discussed`.

**Befunde aus Lauf b:**
- **Hindsight** ist ein eigenes Thema (`ai/hindsight`, 38 Chats).
- **`ai/llm-wiki`** hat Unterthemen (`sink`, `normalizer`, `hindsight-sink`, `read-gateway`).
- **`ai/claude-code`** steht nur noch auf 5 von 56 Claude-Code-Chats.
- **`ai/hermes-agent`** steht auf 52 von 84 Hermes-Chats. Laut Stichprobe handeln sie fast alle
  wirklich von Hermes: Konfiguration, Updates, Skills, Desktop.
- **Preis:** ein längerer Long Tail, 0,5–0,9 neue Labels je Chat statt 0,2–0,4.
- **Harte Fakten:** 14 Fakten der Art `commit` blieben; als `confirmed` mit Herkunft `assistant`
  galten 544 statt 687.
- **Zusammenlegen:** Die Vorschläge in `review.md` waren bei kleinen Themen Rauschen. Von 9
  Vorschlägen hatten die meisten 2–4 gemeinsame Chats, etwa `crowdsec` und `jellyfin`.

**Entscheidungen des Nutzers:**
- **Lauf b gilt:** Der geschärfte Prompt bleibt die Vorgabe. Die Themenliste übernimmt der Nutzer
  mit den drei Korrekturen in `topics.toml`:
  - `homelab/backup` mit Alias `backup-strategy`;
  - `ai/llm-models` mit `llm-comparison` und `llm-model-eval`;
  - `homelab/hermes` → `ai/hermes-agent`.
- **Fakten der Art `commit`** verwirft der Code, wie schon `recalled`. `ENRICH_VERSION` steigt
  auf 3. Commit: e5919f6.
- **Vorschläge zum Zusammenlegen** brauchen mindestens `merge_min_shared` gemeinsame Chats
  (Vorgabe 5, am Sink einstellbar). Commit: 8fc0f58.

**Offen für später** (nicht M2):
- **Relabel-Befehl, von Hand gestartet** (Idee des Nutzers, sinnvoll vor allem am Anfang): alle
  Chats mit dem gewachsenen Vokabular neu anreichern und nur die Themen im Front Matter der
  Chat-Dateien auffrischen. Der bearbeitete Text bleibt.
- **`ai/hermes-agent`** ist mit 86 Chats groß. Aufteilen schlägt erst M3 anhand der Seitengröße
  vor; Unterthemen entstehen schon.
- **`GIT_LITERAL_PATHSPECS=1`** in der Umgebung ließe Chat-Dateien still unkommittet (aus dem
  Gesamt-Review): beim nächsten Wiki-Commit wie `GIT_DIR` entfernen.
- **Testbestand:** `$W` (`~/m1-gate`, mit SSOT-Kopien und Tokens) bleibt vorerst bestehen. Ob er für M3 bleibt, entscheidet der Nutzer.

**Abweichungen vom Plan**, jeweils mit Grund:
- **Arbeitszweig:** `claude/nice-williams-a85675` statt `v2/wiki-topics`. Den Worktree verwaltet
  die App; in M1 war es ebenso.
- **Step 4:** Je Fenster lief ein Skript `$W/window.sh` (bzw. `window-b.sh`): erst anreichern,
  dann die gescheiterten Chats einmal nachholen, dann der Wiki-Lauf.
- **Zweiter Lauf b:** Er kam nach dem Nachschärfen des Prompts hinzu (Entscheidung des Nutzers,
  siehe oben).
- **Umsetzung:** Die Abweichungen der Umsetzung vom Planwortlaut sind im Ledger der Ausführung als
  Entscheidungen festgehalten und wurden im Abschluss-Review geprüft, zum Beispiel:
  - unter `chats/` werden nur `*.md`-Dateien committet;
  - Gruppen mit gleichem Pfad stehen unter ihrem neuesten Mitglied;
  - neue Kandidaten tragen das Datum ihres zweiten Chats;
  - Unterthemen unter einem Alias-Elternthema sind in `topics.toml` ein Fehler.
