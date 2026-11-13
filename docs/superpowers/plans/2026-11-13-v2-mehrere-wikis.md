# V2 „Mehrere Wikis“: eigene Wiki und Team-Wikis nebeneinander – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Neben der eigenen Wiki laufen weitere Wiki-Sinks, zuerst eine Team-Wiki mit anderen Nutzern.
Die eigene Wiki ist die Heimat der Zusammenfassungen. Jede andere Wiki kopiert die Chat-Datei aus
ihr, mit Autor, und gleicht ihre Kopien am Ende jedes Laufs mit ihr ab. Die Anreicherung bekommt
das Vokabular aller Wikis. Kollidieren Pushes mehrerer Instanzen, holt die Wiki per Merge und pusht
erneut.

**Architecture:** Die Konfiguration erlaubt mehrere Wiki-Sinks; genau einer trägt `home = true`.
Ein Wiki-Sink mit Heimat (`WikiSink(home=…)`) rendert den Text einer Chat-Datei nicht aus der
Anreicherung. Er sucht die Datei des Chats in der Arbeitskopie der eigenen Wiki
(`find_chat_file`), setzt `author` (`set_author`) und die Roh-Labels der Anreicherung
(`rewrite_topics`) und schreibt sie wie bisher über `upsert`. Ein Chat ohne passende Datei dort
wartet über die neue Vorbedingung `HomeWikiCurrent`, die der Runner erst nach dem Bereichsfilter
prüft. Am Anfang von `finish` gleicht der Sink seine Kopien mit der Heimat ab (`_sync_from_home`):
bei gleichem Fingerprint deren Text, mit der eigenen `topics`-Zeile. `publish` wiederholt einen
Push, den git als „behind“ ablehnt, nach `fetch` und `merge_remote`. Die CLI ordnet die eigene
Wiki im Lauf zuerst ein und vereinigt die Vokabulare aller Wikis (`merge_vocabularies`).

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek, git über die Kommandozeile, pytest (mit
lokalen nackten Repos als `origin`).

**Spec:** `docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md`: §5.5.5 (dieser
Meilenstein), dazu §5.5, §5.5.1 („Welche Wiki“), §5.5.4, §5.9 (Zeile „Mehrere Wikis“), §6
(Konfliktschleife), §9. Die Entscheidungen unten stehen dort schon. Setzt M3a und M3b voraus.

**Arbeitszweig:** der Session-Zweig `claude/v2-mehrere-wikis-6a09c0` (den Worktree verwaltet die
App), abgezweigt von `v2/develop` = 96eb742. Zurück nach `v2/develop` und nach forgejo erst mit OK
des Nutzers.

## Entscheidungen des Nutzers (2026-11-13)

- **Eine Hauptwiki, beliebig viele Nebenwikis, alles nur Konfiguration.** Wörtlich: „Es gibt eine
  Mainwiki, aber beliebig viele Nebenwiki. Eigentlich wollte ich gerne, dass es am Ende alles nur
  eine Frage der Konfiguration ist. Also alle Wikis nach der ersten sind frei konfigurierbar und ob
  es Team oder nicht Team ist, sollte für diese Applikation keinen Unterschied machen.“ Im Code
  gibt es deshalb keinen Team-Sonderfall: Jede Nebenwiki ist ein Wiki-Sink mit Heimat
  (`home` der Hauptwiki) und den üblichen Schaltern. In diesem Plan heißt die Hauptwiki „eigene
  Wiki“ und jede Nebenwiki „andere Wiki“; „Team-Wiki“ steht nur für den ersten Anwendungsfall.
- **Der erste Anwendungsfall ist eine Team-Wiki mit anderen Nutzern**, neben der eigenen Wiki: Freigabe je
  Chat, Autor je Chat, und Korrekturen aus der eigenen Wiki wandern mit.
- **Heimat der Zusammenfassungen:** Andere Wikis bekommen die Chat-Datei aus der eigenen Wiki,
  samt Korrekturen, statt frisch aus der SSOT. Die eigene Wiki muss deshalb alle Bereiche der
  anderen abdecken.
- **Korrekturen: „Immer wie die eigene Wiki“.** Jeder Lauf macht die Kopie gleich der Datei der
  eigenen Wiki, ohne neue Freigabe. Änderungen anderer Nutzer an dieser Kopie gehen beim nächsten
  Lauf verloren. Verworfen: nur eigene Korrekturen übernehmen (mit Merker), und jede Korrektur neu
  freigeben.
- **Vokabular: „Alle Wikis zusammen“.** Die Anreicherung bekommt die Themen aus der eigenen und aus
  jeder Team-Wiki (`topics.toml` und Themen mit genügend Chats), nur in den eigenen Bereichen.
  Verworfen: nur die eigene Wiki; die eigene plus die `topics.toml` der Teams.
- **Ansatz: „Die Team-Wiki holt“.** Jede weitere Wiki kopiert beim Ausliefern aus der eigenen und
  gleicht am Laufende ab; Freigabe, Bereichsfilter und Cursor bleiben je Sink wie heute.
  Verworfen: „Die eigene Wiki verteilt“ (sie müsste Freigabe und Filter je Ziel nachbauen).
- **Tor:** Zwei Instanzen auf dem Laptop, die zweite simuliert einen anderen Nutzer (eigene SSOT-Kopie,
  anderer `author`). Die Team-Wiki liegt auf einem frischen Zweig `team` im Forgejo-Test-Repo
  `Karl/testing-pipeline`. Automatische Prüfungen genügen; eine Stichprobe wird für später
  hingelegt.
- **Autonomie:** Design und Plan legt Claude selbst fest, lässt den Plan von Opus reviewen, setzt
  ihn subagent-driven um und fährt das Tor. Gemergt oder gepusht (nach `v2/develop` oder
  forgejo) wird nur mit OK des Nutzers.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

- **`home = true` kennzeichnet die eigene Wiki.** Ab zwei Wiki-Sinks ist es Pflicht, für genau
  einen. Eine einzelne Wiki ist ohne Angabe die eigene; `home = false` an ihr ist ein Fehler.
- **Prüfungen beim Laden der Konfiguration:**
  - Zwei Wikis auf demselben `repo` sind ein Fehler; sie teilten Cursor und Wiederholliste.
  - Die Bereiche jeder anderen Wiki liegen in denen der eigenen: Hat die eigene einen Filter,
    braucht jede andere einen, dessen Bereiche darin liegen. `include_untagged` geht nur, wenn die
    eigene es auch hat.
  - `chat_template` an einer anderen Wiki ist ein Fehler: Sie kopiert ihre Chat-Dateien.
- **Labels gehören jeder Wiki selbst** (nach dem Prüfer-Befund: Hätten die eigene und die
  Team-Wiki dasselbe Thema verschieden aufgeteilt, ginge die Aufteilung der Team-Wiki sonst bei
  jedem Abgleich verloren). Die `topics`-Zeile einer Kopie sind die Roh-Labels der Anreicherung,
  wie in einer Wiki, die aus der SSOT rendert; `upsert` behält beim Neuschreiben die Labels einer
  Aufteilung dieser Wiki, und `spine wiki relabel --sink <wiki>` geht für jede Wiki. Ein Chat mit
  mehreren Bereichen bringt alle Labels mit, auch die außerhalb der Bereiche der Wiki (wie bisher
  bei einer Wiki mit Filter).
- **Ein Chat ohne passende Datei in der eigenen Wiki wartet** (`deferred`) über die Vorbedingung
  `HomeWikiCurrent` (Name `"home wiki"`). Passend heißt: Die Datei liegt unter einem der Namen des
  Chats (`chat_paths`), ist lesbar, gehört zu diesem Chat, und ihr `content_fingerprint` ist der
  aktuelle des Chats. Der Runner prüft sie **nach dem Bereichsfilter** (neu:
  `delivery_preconditions`); sonst warteten Chats, die die Wiki nie bekommt, für immer auf der
  Wiederholliste. Ein Chat, den eine eigene Wiki mit `approval = "manual"` noch nicht bekommen
  hat, wartet so auch für alle anderen.
- **Der Abgleich am Laufende** übernimmt den Text der eigenen Wiki nur bei gleichem Fingerprint und
  nur in Dateien, die es in dieser Wiki schon gibt, mit `author` und mit der `topics`-Zeile der
  Kopie. Eine Datei, deren `author` ein anderer ist, lässt er stehen. Er läuft auch bei
  `maintain_pages = false` und ruft nie das LLM.
- **Ohne `--sink` meinen `spine wiki regen` und `relabel` die eigene Wiki.**
- **Zweig für Pull Requests:** `spine/<sink-name>` bleibt (M3b). Liefern mehrere Instanzen mit
  `pr_only` oder über den Rückfall in dieselbe Team-Wiki, braucht jede einen eigenen Sink-Namen;
  das sagt die Doku. Eine Instanz allein kann es nicht prüfen.
- **Die Warnung „targets the same … as“** in `_cmd_sync` vergleicht heute `(provider, bank)`, für
  jede Wiki also `("wiki", None)`, und schlüge bei der zweiten Wiki fälschlich an. Sie vergleicht
  künftig `(provider, sink.namespace)`, wie der Cursor.
- **Welcher `author` eine Kopie hat:** der eigene der Wiki (`with_author`), sonst bleibt die
  `author`-Zeile der Datei aus der eigenen Wiki, wie sie ist. Der Abgleich lässt eine Kopie nur
  dann stehen, wenn ihr `author` ein anderer ist als der, den das Ziel hätte.
- **Die Warnung des Runners bei wartenden Chats** schiebt heute jedes Warten auf die Anreicherung.
  Sie nennt künftig, worauf gewartet wird (`waiting_for`): bei „home wiki“ die eigene Wiki.
- **Eine eigene Wiki ohne `repo`** ist an jeder anderen Wiki die Meldung `_wiki_needs_repo` mit
  ihrem Namen, nie ein Traceback. Die Prüfung, ob zwei Wikis dasselbe `repo` haben, vergleicht
  `Path(repo).resolve()` (wie der Cursor) und lässt Sinks ohne `repo` aus.
- **`spine delete` braucht die eigene Wiki nicht** (Löschen liest sie nie): Die Arbeitskopie der
  eigenen Wiki prüft `_prepare_wiki` (sync, approvals, `spine wiki`), nicht
  `_prepare_wiki_forge`.
- **`--provider wiki` macht keinen `[[sink]]` aus `spine.toml` zur Wiki** (eine Wiki steht dort mit
  `provider = "wiki"`): Sonst entginge er allen Prüfungen für mehrere Wikis, auch wenn die Datei
  noch keinen Wiki-Sink hat (Review von Task 1).
- **Keine Absicherung gegen die Datei eines anderen Autors mit derselben `chat_id`** in `upsert` und
  `delete`: Chat-IDs gehören einer Person; zwei Instanzen mit demselben Chat gibt es nur im
  simulierten Tor, und dort hält die Wahl der Bereiche sie auseinander.
  - Ruling: keine Absicherung — Chat-IDs sind je Person eindeutig — kostet, wenn falsch: ein
    `delete` oder `reject` entfernt die gleichnamige Datei eines anderen Nutzers.
- **Die eigene Wiki läuft zuerst.** `spine sync` (und `run`) ordnet sie vor alle anderen Sinks; die
  übrige Reihenfolge bleibt die von `spine.toml`.
- **Wiederholschleife:** nur bei `direct_write`, nur wenn git den Push als „behind“ ablehnt
  (`! [rejected] … (fetch first)` oder `(non-fast-forward)`; nie `[remote rejected]`, das ist ein
  Hook oder ein geschützter Zweig). Dann `fetch`, `merge_remote` und ein neuer Push, höchstens
  `push_attempts`-mal insgesamt (Vorgabe 3, am `[[sink]]`, nur mit Forge). Seiten werden nicht neu
  gerechnet. Ergibt der Merge keinen Unterschied mehr zu `origin/<branch>`, gibt es nichts zu
  veröffentlichen. Die Details nennen `push_retries`, wenn wiederholt wurde.
- **`with_author = true` gibt es auch für Wikis.** Die Chat-Datei bekommt die Zeile
  `author: "<name>"` im Front Matter, in der eigenen Wiki wie in jeder anderen. `read_front_matter`
  verlangt, dass `author` ein String ist, wenn es dasteht.
- **Das Vokabular jeder Wiki** rechnet `load_vocabulary` wie bisher aus ihrer Arbeitskopie mit ihren
  Schwellen. `merge_vocabularies` vereinigt: jedes Thema einmal, die Aliase zusammengelegt. Die
  Beschränkung auf die eigene Bereichsliste macht der Enricher schon (`within`). Kann eine Wiki
  nicht gelesen werden, bricht die Anreicherung ab (rc 2) und nennt den Sink. **Geändert nach dem
  Gesamt-Review (Entscheidung des Nutzers, 2026-11-13):** Nur eine unlesbare Hauptwiki bricht ab;
  eine unlesbare Nebenwiki gibt eine Warnung, ihr Vokabular fehlt, der Lauf geht weiter und endet
  mit rc 2.
- **Meldungen bei wartenden Chats** nennen, worauf sie warten (`runner.waiting_for`): `spine
  approvals --show` und `spine approve` sagen „home wiki“ oder „enrichment“ statt immer
  „enrichment“.
- **Aus den geparkten Kleinigkeiten von M3** kommt nur die Doku-Korrektur zum TLS-Stall mit (er
  endet nach curls 300 s, nicht nach einer Minute), weil Task 7 den Abschnitt zum Veröffentlichen
  ohnehin anfasst. `core.sshCommand`, die im ersten Stapel abgeschnittene neue Seite und P2 mit
  einem gewachsenen Chat gehören nicht in diesen Meilenstein.

## Nicht in diesem Meilenstein

- Eine eigene Sprache je Wiki, GitLab, Hindsight mit `content = "summary"`, die Facts-Wiki, die
  App.
- Mehrere pflegende Instanzen derselben Wiki: Die Schleife ist nur ein Sicherheitsnetz, sie rechnet
  keine Seiten neu.
- Ein Abgleich, der Dateien neu anlegt oder entfernt: Anlegen bleibt dem Ausliefern (Filter,
  Freigabe), Entfernen dem Löschen und `spine reject`.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete.
- `events` bleibt unverändert, und es gibt keine neue Tabelle. Der ganze Zustand einer Wiki liegt
  in ihrem Repo (§5.5).
- Prompts, Vorlagen und Schwellen sind Dateien oder Konfiguration (`push_attempts` am `[[sink]]`),
  kein Code.
- Keine Migrations-Shims und keine Migrationshinweise im Repo. Was der Nutzer von Hand tun muss,
  steht im Abschluss für ihn, nicht im Repo.
- Laut scheitern: Eine ungültige Konfiguration ergibt eine klare Meldung und rc 2, nie einen
  Traceback. Eine Wiki, die nicht geht, wird mit rc 2 übersprungen; die anderen Sinks laufen
  weiter.
- Der Token wird nie ausgegeben, nicht in Meldungen, Logs, `review.md`, dem Laufprotokoll oder
  Tests. Der `api_key` ebenso wenig.
- Jede Datei, die spine schreibt, wird atomar geschrieben (`write_file`), und nur, wenn sich ihr
  Inhalt ändert. Ein Lauf ohne Änderung erzeugt keinen Commit und keinen LLM-Aufruf.
- Chat-Dateien werden als Bytes gelesen und UTF-8 dekodiert (`read_bytes().decode("utf-8")`),
  damit CRLF übersteht.
- `spine.sink` importiert `spine.sink.wiki` nicht; `spine/wiki` importiert aus `spine.enrich` nur
  Untermodule.
- Code, Kommentare und die englischen Docs (`README.md`, `docs/*.md`, `spine.toml.example`) auf
  Englisch; jede Aufgabe aktualisiert die Docs und Docstrings, die sie betrifft.
- V2 läuft nur auf dem Laptop gegen SSOT-Kopien und Test-Repos (§5.10).

## Review Focus

1. **Du korrigierst eine geteilte Zusammenfassung in deiner eigenen Wiki**, der Chat ändert sich
   nicht. Erwartung: Der nächste Lauf übernimmt die Korrektur in die Team-Wiki, ohne LLM-Aufruf
   und ohne neue Freigabe; ein zweiter Lauf ändert nichts mehr. → Tests in Task 4 und Task 6.
2. **Ein geteilter Chat wächst**, die Team-Wiki hat `approval = "manual"`. Erwartung: Die Kopie in
   der Team-Wiki bleibt die alte, bis du den Chat erneut freigibst; der Abgleich übernimmt den
   neuen Text nicht. → Tests in Task 4 und Task 6.
3. **Die pflegende Instanz teilt eine Team-Seite auf** und schreibt dabei die Labels deiner Kopien
   um. Erwartung: Dein nächster Abgleich behält diese Labels; die Labels drehen nicht hin und her.
   → Test in Task 4.
4. **Zwei Instanzen pushen gleichzeitig.** Erwartung: Die zweite holt per Merge und pusht erneut,
   beide Commits kommen an, kein `publish_error`. Ein geschützter `main` geht weiter in den
   Rückfall. → Tests in Task 5.
5. **Die eigene Wiki fehlt im Lauf oder scheiterte** (`spine sync --sink team`, oder ihr Holen
   gab einen Konflikt). Erwartung: Chats ohne passende Datei warten (`deferred`), nichts wird aus
   der SSOT gerendert, und der Lauf meldet das. → Tests in Task 3 und Task 6.

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine/config.py` | `home`, `push_attempts`, Prüfungen für mehrere Wikis, `home_wiki()` |
| `spine/enrich/vocabulary.py` | `merge_vocabularies` |
| `spine/wiki/chatfile.py` | `find_chat_file`, `set_author`, `chat_labels`, `author` im Front Matter |
| `spine/wiki/remote.py` | `behind` |
| `spine/sink/wiki.py` | `home`, `author`, `push_attempts`; Kopieren, `HomeWikiCurrent`, Abgleich, Schleife |
| `spine/sink/__init__.py` | `AUTHOR_PROVIDERS`, `_WIKI_PREPARED` |
| `spine/sink/runner.py` | `delivery_preconditions` (nach dem Filter), `waiting_for` |
| `spine/cli.py` | Vokabular aller Wikis, Reihenfolge, Heimat an den Sink, `spine wiki`, Meldungen |
| `docs/wiki.md`, `docs/enrichment.md`, `docs/sinks.md`, `docs/architecture.md`, `spine.toml.example`, `spine/wiki/templates/SCHEMA.md`, `README.md` | Docs |

---

### Task 1: Konfiguration für mehrere Wikis

**Files:**
- Modify: `spine/config.py`
- Test: `tests/test_config.py` (der Test, der eine zweite Wiki ablehnt, wird ersetzt)

**Interfaces:**
- Produces (in `spine/config.py`):
  - `SinkConfig.home: bool | None = None` (die eigene Wiki) und
    `SinkConfig.push_attempts: int | None = None`.
  - `_SINK_KEYS` bekommt `"home"` und `"push_attempts"`. `WIKI_FORGE_KEYS` bekommt beide; der
    Kommentar sagt „the wiki's forge keys and switches“. So nennt die CLI sie an einem anderen
    Provider wie heute: `only provider 'wiki' takes home`.
  - `_parse_forge`:
    - `home` muss ein Boolean sein: `"home must be a boolean"`.
    - `push_attempts` ist eine ganze Zahl ≥ 1 (kein Boolean): `"push_attempts must be a positive
      integer"`. Ohne `forge` steht es in der Liste von `"… not used without forge and web_url"`.
  - `home_wiki(config: Config) -> SinkConfig | None`: der Wiki-Sink (`provider == "wiki"`) mit
    `home = true`, sonst der einzige Wiki-Sink, sonst `None`.
  - `load_config` ersetzt die Prüfung „only one wiki sink“ durch diese, in dieser Reihenfolge
    (gezählt werden Sinks mit `provider == "wiki"` in der Datei):
    1. Zwei Wikis mit demselben `repo` (`Path(repo).resolve()` gleich; Sinks ohne `repo` zählen
       nicht): `[[sink]] 'b': same repo as 'a'; every wiki needs a repo of its own`.
    2. Zwei oder mehr Wikis ohne `home = true`:
       `wiki sinks 'a', 'b': set home = true on exactly one (your own wiki, the home of the summaries)`.
    3. Mehr als eine mit `home = true`:
       `[[sink]] 'b': home = true on more than one wiki sink (already 'a')`.
    4. Eine einzige Wiki mit `home = false`:
       `[[sink]] 'a': the only wiki sink is the home wiki; drop home = false`.
    5. Eine andere Wiki mit `chat_template`:
       `[[sink]] 'team': chat_template belongs to the home wiki 'own': this wiki copies its chat files`.
    6. Abdeckung, je andere Wiki, wenn die eigene `tags` hat:
       - ohne `tags`: `[[sink]] 'team': the home wiki 'own' takes only the areas ai, garden; give this wiki a tags filter within them`;
       - mit Bereichen außerhalb: `[[sink]] 'team': areas baking not in the home wiki 'own' (tags ai, garden)`;
       - `include_untagged` ohne das an der eigenen:
         `[[sink]] 'team': include_untagged needs include_untagged on the home wiki 'own' too`.
  - Der Docstring von `load_config` nennt die neuen Fehler statt „a second wiki sink“.

- [x] **Step 1: Write the failing tests** in `tests/test_config.py`

```python
def test_several_wiki_sinks_with_one_home(tmp_path): ...     # two wikis, home on the second; home_wiki() is it
def test_several_wiki_sinks_need_exactly_one_home(tmp_path): ...   # none, two
def test_the_only_wiki_sink_is_the_home(tmp_path): ...       # home omitted -> home_wiki(); home = false refused
def test_two_wiki_sinks_on_one_repo_are_refused(tmp_path): ...    # "repo" and "./repo" too
def test_chat_template_only_on_the_home_wiki(tmp_path): ...
@pytest.mark.parametrize(...)                                 # home tags, team tags, untagged -> ok or message
def test_another_wikis_areas_lie_within_the_home(tmp_path, home, team, ok): ...
def test_home_and_push_attempts_are_checked(tmp_path): ...   # home "yes", push_attempts 0/True/"3"; push_attempts without forge
def test_home_wiki_without_wikis_is_none(tmp_path): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_config.py -q`
Expected: FAIL

- [x] **Step 3: Implement** the keys, the checks and `home_wiki`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_config.py tests/test_cli.py -q`
Expected: PASS (ein CLI-Test, der heute an „only one wiki sink“ hängt, wird angepasst)

- [x] **Step 5: Commit**

```bash
git add spine/config.py tests/
git commit -m "feat(config): several wiki sinks, one of them the home wiki"
```

---

### Task 2: Das Vokabular aller Wikis

**Files:**
- Modify: `spine/enrich/vocabulary.py`, `spine/cli.py` (`_enrich_setup`)
- Test: `tests/test_enrich_vocabulary.py`, `tests/test_cli_enrich.py`

**Interfaces:**
- Consumes: `load_vocabulary` (`spine/wiki/state.py`), Task 1 (mehrere Wikis in der Konfiguration)
- Produces:
  - `merge_vocabularies(vocabularies: Iterable[Vocabulary]) -> Vocabulary` in
    `spine/enrich/vocabulary.py`: jedes Thema einmal, die Aliase aller Vokabulare zu diesem Thema
    zusammengelegt; ohne Eingabe `Vocabulary()`.
  - `_enrich_setup` liest das Vokabular **jeder** Wiki (in der Reihenfolge von `spine.toml`) und
    gibt dem Enricher `merge_vocabularies(...)`. Fehler nennen den Sink:
    `f"{cmd}: sink {name!r}: {exc}"` (WikiRepoError) und
    `f"{cmd}: sink {name!r}: the wiki's topics are invalid: {exc}"` (TopicsFileError). Eine Wiki
    ohne `repo` bleibt `_wiki_needs_repo`.
  - Der Docstring von `_enrich_setup` sagt „every wiki [[sink]]“ statt „at most one“.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_enrich_vocabulary.py
def test_merge_vocabularies_unions_topics_and_aliases(): ...   # same id in both: aliases merged; order-independent
def test_merge_of_nothing_is_empty(): ...
# tests/test_cli_enrich.py
def test_enrich_gets_the_vocabulary_of_every_wiki(tmp_path, ...): ...   # a topic only the team wiki has reaches $topics
def test_enrich_stops_on_an_unreadable_second_wiki(tmp_path, ...): ...  # rc 2, names the sink, no LLM call
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_enrich_vocabulary.py tests/test_cli_enrich.py -q`
Expected: FAIL

- [x] **Step 3: Implement** `merge_vocabularies` and the loop in `_enrich_setup`.

- [x] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_enrich_vocabulary.py tests/test_cli_enrich.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/enrich/vocabulary.py spine/cli.py tests/
git commit -m "feat(enrich): the vocabulary of every wiki"
```

---

### Task 3: Kopieren aus der eigenen Wiki, mit Autor

**Files:**
- Modify: `spine/wiki/chatfile.py`, `spine/sink/wiki.py`, `spine/sink/__init__.py`,
  `spine/sink/runner.py`
- Test: `tests/test_wiki_chatfile.py`, `tests/test_sink_wiki_home.py` (neu), `tests/test_sink_runner.py`
  (oder wo die Tests des Runners liegen)

**Interfaces:**
- Consumes: `chat_paths`, `read_front_matter`, `rewrite_topics` (`chatfile.py`), `content_fingerprint`
  (`spine/log.py`)
- Produces (in `spine/sink/runner.py`):
  - `SinkRunner.__init__` bekommt `delivery_preconditions: Sequence[Precondition] = ()`. `gate`
    prüft sie **nach** dem Bereichsfilter und **vor** der Freigabe: Ist eine nicht bereit →
    `"deferred"` (mit den Tags des Chats). Die Reihenfolge in `gate` wird damit: gelöscht,
    `preconditions` → deferred, Filter → excluded, `delivery_preconditions` → deferred, Freigabe →
    unapproved, sonst deliver. Der Docstring von `gate` sagt das.
  - `SinkRunner.waiting_for(document_id) -> list[str]`: die Namen der Vorbedingungen beider Listen,
    die für den Chat nicht bereit sind (`[]`, wenn keine).
  - Die Warnung von `sync`, wenn Chats warten und nichts ausgeliefert wurde (heute immer „wait for
    a current enrichment … run spine enrich“, `runner.py` um Zeile 183), zählt die wartenden Chats
    je `waiting_for`-Name und nennt jeden Grund: für `"enrichment"` wie heute, für
    `"home wiki"` etwa `N conversation(s) wait for the home wiki (no chat file there for their
    current state): run spine sync with the home wiki first`. Die bestehenden Tests dazu
    (`tests/test_sink_runner.py`, `tests/test_cli.py`) werden angepasst.
- Produces (in `spine/wiki/chatfile.py`):
  - `chat_labels(e: Enrichment) -> list[str]`: die Roh-Labels einer Anreicherung, wie
    `render_chat_file` sie ins Front Matter schreibt (das heutige `_labels`, öffentlich).
  - `find_chat_file(repo: Path, document_id: str, first_ts: str) -> tuple[str, str] | None`: von
    den Namen `chat_paths(document_id, first_ts)` in ihrer Reihenfolge die erste Datei, deren Front
    Matter `chat_id == document_id` hat: `(Pfad relativ zum Repo mit "/", Text)`. Gelesen als
    Bytes, UTF-8 dekodiert. `None`, wenn keine. Eine Datei unter einem der Namen, die nicht
    gelesen werden kann, wirft (`FrontMatterError`, `OSError`, `UnicodeDecodeError`), bevor ein
    späterer Name geprüft wird: Sie könnte die des Chats sein (wie in `upsert`).
  - `set_author(text: str, author: str) -> str`: `text` mit der Front-Matter-Zeile
    `author: <JSON>`. Jede vorhandene `author`-Zeile wird ersetzt, sonst kommt eine als letzte
    Zeile vor das schließende `---`. Jedes andere Byte bleibt, CRLF eingeschlossen; eine
    eingefügte Zeile nimmt das Zeilenende der Front Matter. `FrontMatterError` wie
    `rewrite_topics` ohne Front Matter.
  - `read_front_matter` verlangt, dass `author` ein String ist, wenn es dasteht.
- Produces (in `spine/sink/wiki.py`):
  - `WikiSink.__init__` bekommt `home: str | Path | None = None` (die Arbeitskopie der eigenen
    Wiki; `None` heißt: diese Wiki ist die eigene) und `author: str | None = None` (gesetzt in
    jeder Chat-Datei, die diese Wiki schreibt). Öffentlich: `self.home` (`Path | None`).
  - `render_chat(document_id, events, tags)`:
    - ohne Events `[]`;
    - ohne `home` wie heute, dann `set_author`, wenn `author` gesetzt ist;
    - mit `home`: `first_ts = min(e.ts for e in events)`; `find_chat_file(home, …)`. Keine Datei →
      `RuntimeError(f"{document_id}: no chat file in the home wiki yet")`; eine unlesbare →
      `RuntimeError(f"{document_id}: the home wiki's chat file cannot be read ({reason})")`; ein
      `content_fingerprint`, der nicht `content_fingerprint([e.id for e in events])` ist →
      `RuntimeError(f"{document_id}: the home wiki's chat file is of an older state of the chat")`.
      Ohne gespeicherte Anreicherung → `RuntimeError` wie heute. Sonst
      `ChatFile(path, document_id, fp, text, fallbacks)` mit `path, *fallbacks =
      chat_paths(document_id, first_ts)`. `text` ist der Text der eigenen Wiki mit der
      `topics`-Zeile `chat_labels(Anreicherung)` (`rewrite_topics`) und mit dem eigenen `author`
      der Wiki, wenn gesetzt; sonst bleibt die `author`-Zeile der Datei, wie sie ist.
      Die Chat-Vorlage wird dabei nicht gebraucht. (Die Labels einer Aufteilung dieser Wiki behält
      `upsert` beim Neuschreiben wie heute.)
  - `class HomeWikiCurrent` (eine `Precondition`): `name = "home wiki"`,
    `__init__(self, log: EventLog, home: Path)`, `ready(document_id) -> bool`: die Events des
    Chats aus dem Log; wahr genau dann, wenn `find_chat_file` eine Datei findet, sie lesbar ist und
    ihr `content_fingerprint` der aktuelle des Chats ist (`content_fingerprint(
    log.event_ids_for_document(document_id))`). Eine unlesbare Datei ist „nicht bereit“, keine
    Ausnahme.
  - `upsert` bleibt, wie es ist: Eine Kopie mit gleichem Fingerprint bleibt unangetastet (den Text
    gleicht Task 4 ab), eine mit anderem wird neu geschrieben, die Labels einer Aufteilung
    behalten.
- Produces (in `spine/sink/__init__.py`): `AUTHOR_PROVIDERS = {"hindsight", "wiki"}`;
  `_WIKI_PREPARED` bekommt `"home": "wiki_home"` und `"author": "author"`.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_wiki_chatfile.py
def test_find_chat_file_by_name_and_chat_id(tmp_path): ...   # 8 chars taken by another chat -> 12; none -> None
def test_find_chat_file_raises_on_an_unreadable_name(tmp_path): ...
def test_set_author_adds_or_replaces_and_keeps_bytes(): ...  # CRLF kept; second call idempotent
def test_author_must_be_a_string(): ...
# the runner's tests
def test_delivery_preconditions_come_after_the_filter(tmp_path): ...   # excluded wins over waiting for the home
def test_waiting_for_names_the_preconditions_not_ready(tmp_path): ...
def test_the_warning_names_what_deferred_chats_wait_for(tmp_path): ...  # "home wiki" vs "enrichment"
# tests/test_sink_wiki_home.py
def test_another_wiki_copies_the_home_file_with_author(tmp_path): ...   # hand edit in home is in the copy
def test_a_copy_takes_the_labels_of_the_enrichment(tmp_path): ...       # home split label not copied
def test_without_a_home_file_the_chat_fails_and_is_not_ready(tmp_path): ...
def test_a_home_file_of_an_older_state_is_not_ready(tmp_path): ...
def test_an_unreadable_home_file_is_not_ready(tmp_path): ...
def test_the_home_wiki_with_author_writes_the_author_line(tmp_path): ...
def test_a_copy_lands_under_a_longer_name_when_taken(tmp_path): ...   # another author's chat holds the 8-char name
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_wiki_chatfile.py tests/test_sink_wiki_home.py -q`
Expected: FAIL

- [x] **Step 3: Implement**

- [x] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_wiki_chatfile.py tests/test_sink_wiki_home.py tests/test_sink_wiki.py -q` und die Tests des Runners
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/chatfile.py spine/sink/ tests/
git commit -m "feat(wiki): another wiki copies the home wiki's chat file, with the author"
```

---

### Task 4: Abgleich mit der eigenen Wiki am Laufende

**Files:**
- Modify: `spine/sink/wiki.py`
- Test: `tests/test_sink_wiki_home.py`

**Interfaces:**
- Consumes: Task 3 (`home`, `author`, `set_author`), `scan_chats`, `rewrite_topics`
- Produces (in `spine/sink/wiki.py`):
  - `WikiSink._sync_from_home(root: Path) -> int`, nur mit `home`. Für jede lesbare Chat-Datei
    dieser Wiki, zu deren `chat_id` die eigene Wiki eine lesbare Datei hat (`scan_chats(home)`):
    1. Ist ihr `content_fingerprint` ein anderer als der der Datei in der eigenen Wiki: nichts
       (der Chat hat sich geändert; das Ausliefern übernimmt ihn, bei `approval = "manual"` erst
       nach der Freigabe).
    2. Das Ziel: der Text der eigenen Wiki mit der `topics`-Zeile dieser Datei
       (`rewrite_topics(…, ihre Labels)`) und mit `set_author`, wenn die Wiki einen `author` hat
       (sonst bleibt die `author`-Zeile der eigenen Wiki, wie sie ist).
    3. Ist der `author` der Datei (oder sein Fehlen) ein anderer als der des Ziels: nichts (die
       Datei eines anderen).
    4. Weicht das Ziel vom Text der Datei ab: `write_file`, mitzählen.
    - Eine unlesbare Datei auf einer Seite wird übersprungen; die `review.md` der jeweiligen Wiki
      nennt sie schon. Neue Dateien legt der Abgleich nie an, und er entfernt keine.
  - `_finish` ruft `_sync_from_home` nach `check_repo` und vor `read_state` auf, auch in
    `_commit_chats` (`maintain_pages = false`). Die Details bekommen `chats_synced`; die
    Commit-Nachricht nennt sie: `spine: 1 new, 0 rewritten, 2 synced chats; …` (ohne `home` wie
    heute).
  - Der Abgleich ruft nie das LLM und liest weder `topics.toml` noch `mapping.toml`. Ein Lauf, in
    dem nur abgeglichen wird, faltet keine Seite neu (der Fingerprint ist gleich).

- [x] **Step 1: Write the failing tests** in `tests/test_sink_wiki_home.py`

```python
def test_a_correction_in_the_home_is_synced_without_a_call(tmp_path): ...   # Review Focus 1; the chat is on a
    # promoted page with data, the client raises on any call; page_failures == []; second finish: 0
def test_a_home_author_line_stays_on_a_wiki_without_author(tmp_path): ...  # home with_author, copy without: synced, not skipped
def test_a_colleagues_edit_of_the_copy_is_overwritten(tmp_path): ...
def test_a_grown_chat_is_not_synced(tmp_path): ...                          # Review Focus 2
def test_the_copys_topics_line_is_kept(tmp_path): ...                       # Review Focus 3: split labels stay; no flip-flop
def test_another_authors_file_is_left_alone(tmp_path): ...
def test_sync_runs_without_maintain_pages(tmp_path): ...
def test_unreadable_files_are_skipped(tmp_path): ...
def test_the_home_itself_does_not_sync(tmp_path): ...                       # no home: chats_synced absent
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_sink_wiki_home.py -q`
Expected: FAIL

- [x] **Step 3: Implement**

- [x] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_sink_wiki_home.py tests/test_sink_wiki.py tests/test_sink_wiki_remote.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/sink/wiki.py tests/
git commit -m "feat(wiki): another wiki follows the home wiki's corrections"
```

---

### Task 5: Wiederholschleife bei gleichzeitigen Pushes

**Files:**
- Modify: `spine/wiki/remote.py`, `spine/sink/wiki.py`, `spine/sink/__init__.py`
- Test: `tests/test_wiki_remote.py`, `tests/test_sink_wiki_remote.py`

**Interfaces:**
- Produces (in `spine/wiki/remote.py`): `behind(pushed: Pushed) -> bool`: ob git den Push
  abgelehnt hat, weil `origin` Commits hat, die `HEAD` fehlen: eine Zeile mit `! [rejected]` und
  `(fetch first)` oder `(non-fast-forward)`. `[remote rejected]` (ein Hook, ein geschützter Zweig)
  ist nie „behind“. git läuft schon mit `LC_ALL=C`.
- Produces (in `spine/sink/wiki.py`):
  - `WikiSink.__init__` bekommt `push_attempts: int = 3`; eine ganze Zahl unter 1 ist ein
    `ValueError`.
  - `publish` bei `direct_write`: Scheitert der Push und ist er `behind`, und bleiben Versuche
    übrig: `_fetch(root)`, `merge_remote(root, branch)`, dann wieder wie am Anfang (`HEAD` gleich
    `origin/<branch>` oder kein Unterschied im Baum → `{"push_retries": n}`, sonst Push). Ein
    Merge-Konflikt ist der `WikiRepoError` von `merge_remote` (der Lauf meldet `publish_error`,
    der nächste holt nach). Gelingt ein späterer Push: `{"pushed": branch, "push_retries": n}`;
    führt er nach einer Wiederholung in den Rückfall, trägt auch dessen Ergebnis
    `"push_retries": n`. Ohne Wiederholung fehlt der Schlüssel. Ist auch der letzte
    Versuch `behind`: `WikiRepoError(f"git push to {branch} failed: {stderr} (origin/{branch} kept
    moving: {push_attempts} attempts)")`. Jede andere Ablehnung geht wie heute weiter (Token,
    Rückfall bei geschütztem Zweig, sonst Fehler).
  - `pr_only` und der Rückfall bleiben, wie sie sind: Sie pushen mit `--force` auf `spine/<name>`.
  - Zwei Pushes im selben Augenblick bekommen von git `[remote rejected] … (cannot lock ref …)`,
    nicht „fetch first“. Das ist kein „behind“ und endet als `publish_error`; der nächste Lauf
    holt nach. Die Doku sagt das (Task 7).
  - `delete` veröffentlicht über `publish` und bekommt die Schleife damit auch.
- Produces (in `spine/sink/__init__.py`): `_WIKI_PREPARED` bekommt
  `"push_attempts": "wiki_push_attempts"`.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_wiki_remote.py
def test_behind_on_fetch_first_and_non_fast_forward(tmp_path): ...   # real git: two clones
def test_remote_rejected_is_not_behind(): ...                      # "[remote rejected] … (pre-receive hook declined)"
# tests/test_sink_wiki_remote.py
def test_a_push_behind_origin_merges_and_pushes_again(tmp_path): ...   # Review Focus 4: both commits on origin
def test_push_attempts_bounds_the_loop(tmp_path, monkeypatch): ...      # always behind -> WikiRepoError after n
def test_a_conflict_in_the_retry_merge_is_a_publish_error(tmp_path): ...  # nothing pushed, tree clean
def test_nothing_left_to_publish_after_the_merge(tmp_path): ...
def test_a_protected_branch_still_falls_back(tmp_path): ...           # existing behaviour unchanged
def test_behind_then_protected_merges_and_falls_back(tmp_path): ...  # Review Focus 4: loop meets fallback;
    # "fetch first" is refused client-side before the pre-receive hook; result has push_retries
def test_delete_retries_its_push_too(tmp_path): ...
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_wiki_remote.py tests/test_sink_wiki_remote.py -q`
Expected: FAIL

- [x] **Step 3: Implement**

- [x] **Step 4: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_wiki_remote.py tests/test_sink_wiki_remote.py tests/test_sink_wiki.py -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/wiki/remote.py spine/sink/ tests/
git commit -m "feat(wiki): retry a push that origin moved past, after a merge"
```

---

### Task 6: Die CLI mit mehreren Wikis

**Files:**
- Modify: `spine/cli.py`
- Test: `tests/test_cli.py`, `tests/test_cli_approvals.py`

**Interfaces:**
- Consumes: Tasks 1–5 (`home_wiki`, `HomeWikiCurrent`, `SinkRunner(delivery_preconditions=)`,
  `waiting_for`, `WikiSink(home=, author=, push_attempts=)`)
- Produces (in `spine/sink/runner.py`, Befund aus dem Review von Task 3): `waiting_for` folgt
  der Reihenfolge von `gate`. Sind `preconditions` nicht bereit, nennt es nur diese; schließt der
  Filter den Chat aus, `[]`; erst danach die nicht bereiten `delivery_preconditions`. Sonst nennte
  die Warnung einen noch nicht angereicherten Chat auch als „wartet auf die Hauptwiki“, und
  `_show_chat` schöbe ein Warten auf die Anreicherung auf die Hauptwiki. Ein Test zeigt das.
- Produces (in `spine/cli.py`):
  - `_resolve_one_sink`, für eine Wiki: `args.home_name` und `args.home_repo` sind Name und `repo`
    der eigenen Wiki, wenn diese Wiki nicht die eigene ist (`home_wiki(cfg)`), sonst `None`; auf dem
    Weg ohne Konfiguration `None`. `args.push_attempts = sink.push_attempts` oder 3. Füllt
    `--provider wiki` einen `[[sink]]` aus `spine.toml` ohne `provider`:
    `f"{cmd}: sink {name!r}: a wiki is declared in spine.toml; give it provider = \"wiki\"
    there instead of --provider wiki"`. (Der Weg ganz ohne Konfiguration bleibt.) Der Kommentar an
    `SinkConfig` (`spine/config.py`, die Vorgaben, die die CLI setzt) nennt `push_attempts` 3.
  - `_prepare_wiki_forge` (auch für `spine delete`) setzt **immer** `args.wiki_home`
    (`Path(home_repo)` ohne Prüfung, oder `None` für die eigene Wiki) und
    `args.wiki_push_attempts`. So erbt in einer Schleife über mehrere Sinks keiner die Werte des
    vorigen (`_build_wiki` lässt `None` weg; die eigene Wiki bekäme sonst das `home` einer anderen).
  - `_prepare_wiki` (sync, approvals, `spine wiki`, nicht `delete`): mit Heimat
    - eine eigene Wiki ohne `repo` → `_wiki_needs_repo(cmd, home_name)`;
    - `check_repo(home_repo)`; ein Fehler ist `f"sink {name!r}: the home wiki {home_name!r}: {exc}"`;
    - keine Chat-Vorlage wird gelesen (die Wiki kopiert), und `args.chat_template_text = None`.
  - `_runner_for`: Hat der gebaute Sink ein `home`, bekommt der Runner
    `delivery_preconditions=[HomeWikiCurrent(log, sink.home)]`.
  - `_cmd_sync` (auch für `run`): Die eigene Wiki kommt vor alle anderen ausgewählten Sinks; die
    übrige Reihenfolge bleibt. Die Warnung „targets the same …“ vergleicht
    `(provider, runner.sink.namespace)` statt `(provider, bank)`.
  - `_wiki_sink`: ohne `--sink` die eigene Wiki (`home_wiki`).
  - `_show_chat` und `_approve` nennen, worauf ein wartender Chat wartet. `_show_chat` fragt zuerst
    `runner.waiting_for`: Wartet der Chat auf „home wiki“, druckt es
    `(waiting for the home wiki: <grund>)`, den Grund aus dem `RuntimeError` von `render_chat`;
    sonst bleiben die heutigen Meldungen zur Anreicherung. `approve` druckt
    `(waits for the home wiki)` bzw. wie heute `(waits for its enrichment)`.
  - `spine delete` baut und bereitet jede Wiki vor wie heute; mit zwei Wikis löscht es in beiden.
  - `_print_finish` braucht nichts Neues: `chats_synced` und `push_retries` erscheinen als
    `key=value`.

- [x] **Step 1: Write the failing tests**

```python
# tests/test_cli.py
def test_sync_runs_the_home_wiki_first(tmp_path, ...): ...      # declared second, runs first
def test_sync_copies_into_the_team_wiki_with_author(tmp_path, ...): ...
def test_sync_team_alone_defers_chats_the_home_lacks(tmp_path, ...): ...   # Review Focus 5
def test_a_correction_reaches_the_team_wiki_on_the_next_sync(tmp_path, ...): ...   # Review Focus 1 end to end
def test_wiki_commands_default_to_the_home_wiki(tmp_path, ...): ...
def test_relabel_and_regen_of_another_wiki(tmp_path, ...): ...      # --sink team: labels from the enrichment, splits kept
def test_shared_cursor_warning_only_for_a_shared_target(tmp_path, ...): ...   # two wikis: none; two hindsight on one bank: still
def test_a_chat_outside_the_team_areas_is_excluded_not_deferred(tmp_path, ...): ...
def test_a_home_pull_conflict_defers_the_team_and_gives_rc_2(tmp_path, ...): ...   # Review Focus 5, full sync
def test_delete_removes_the_chat_file_from_every_wiki(tmp_path, ...): ...   # team declared BEFORE own in spine.toml
def test_delete_does_not_need_the_home_repo(tmp_path, ...): ...
def test_home_and_push_attempts_only_for_wiki(tmp_path, ...): ...      # "only provider 'wiki' takes home"
def test_provider_flag_cannot_add_a_second_wiki(tmp_path, ...): ...
def test_a_broken_or_missing_home_repo_names_the_home(tmp_path, ...): ...
# tests/test_cli_approvals.py
def test_show_for_a_team_wiki_prints_the_home_file_with_author(tmp_path, ...): ...
def test_show_and_approve_say_what_a_chat_waits_for(tmp_path, ...): ...
def test_a_correction_reaches_a_manual_team_wiki_without_approval(tmp_path, ...): ...   # Review Focus 1, approval = "manual"
def test_a_grown_chat_waits_for_a_new_approval_in_the_team_wiki(tmp_path, ...): ...   # Review Focus 2 end to end
def test_reject_removes_only_the_copy(tmp_path, ...): ...            # home file stays
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `python3 -m pytest tests/test_cli.py tests/test_cli_approvals.py -q`
Expected: FAIL

- [x] **Step 3: Implement**

- [x] **Step 4: Run the full suite**

Run: `python3 -m pytest -q`
Expected: PASS

- [x] **Step 5: Commit**

```bash
git add spine/cli.py spine/sink/runner.py tests/
git commit -m "feat(cli): sync, enrich and the wiki commands with several wikis"
```

---

### Task 7: Docs

**Files:**
- Modify: `docs/wiki.md`, `docs/enrichment.md`, `docs/sinks.md`, `docs/architecture.md`,
  `spine.toml.example`, `spine/wiki/templates/SCHEMA.md`, `README.md` (nur, wo es „eine Wiki“
  sagt)

Inhalt:
- `docs/wiki.md`: ein neuer Abschnitt **„Several wikis“** mit einem Beispiel (eigene Wiki
  `home = true`, Team-Wiki mit `forge`, `branch`, `tags`, `approval = "manual"`,
  `with_author = true`, `maintain_pages`), den Regeln (Abdeckung, kopierte Chat-Dateien,
  `author`, Labels je Wiki aus der Anreicherung, warten (auch auf eine eigene Wiki mit
  `approval = "manual"`), Abgleich „always like the home wiki“ mit den Grenzen gleicher
  Fingerprint und eigene `topics`-Zeile, Reihenfolge, `--sink` allein liest die eigene, wie ihr
  letzter Lauf sie ließ, ein Chat mit mehreren Bereichen bringt alle Labels mit) und was ein
  anderer Nutzer einstellt (`maintain_pages = false`, eigener Token, eigener `author`, ein eigener
  Sink-Name, weil er den Zweig `spine/<name>` für Pull Requests nennt). Dazu: „The vocabulary for
  the enrichment“ (alle Wikis),
  „Approval and maintain_pages“ (`--show` zeigt bei einer anderen Wiki die Kopie aus der eigenen),
  ein Absatz zur Wiederholschleife unter „Publishing“ (`push_attempts`, `push_retries`, nur
  `direct_write`; zwei Pushes im selben Augenblick lehnt git als `[remote rejected] … (incorrect
  old value provided)` ab, mit `remote: error: cannot lock ref …` davor; das ergibt einen
  `publish_error`, den der nächste Lauf nachholt), die Korrektur zum TLS-Stall (bis zu fünf
  Minuten) und „Not yet“ ohne „several wiki sinks“ und ohne die Schleife. Außerdem: Ein Konflikt in
  einer Chat-Datei (etwa: die pflegende Instanz teilt eine Seite und schreibt die Labels einer
  Kopie um, während diese Instanz die Kopie neu schreibt oder löscht) hält die Wiki an, bis ihn
  jemand von Hand löst, beim Holen wie in der Schleife; nur erzeugte Dateien löst spine selbst.
  `with_author` an der eigenen Wiki ergänzt `author` nicht in bestehenden, unveränderten Dateien.
  Der Satz „There is one wiki sink; a second one comes with team wikis (project 2) and is a config
  error until then.“ (`docs/wiki.md`, um Zeile 44) fällt weg. Die Liste der Front-Matter-Schlüssel einer Chat-Datei
  (`docs/wiki.md`, um Zeile 106) nennt `author`. Die Warnung zu Chats, die auf die Hauptwiki
  warten, erklärt die Fälle, in denen „run spine sync with the home wiki first“ nicht hilft
  (unlesbare Datei, Hauptwiki mit `approval = "manual"`). Weitere Stellen, die noch von einer
  einzigen Wiki sprechen: `docs/enrichment.md` (um Zeile 68 und 95), `docs/architecture.md`
  (um Zeile 246), die Zeile `spine/enrich` in `README.md`. Aus den Reviews von Task 4–6:
  Schaltet eine Nebenwiki `with_author` ein oder ändert den Namen, gelten ihre alten Kopien als die
  eines anderen und folgen keinen Korrekturen mehr, bis der Chat wächst. `spine reject --sink
  <nebenwiki>` braucht das Repo der Hauptwiki (anders als `spine delete`). Ein `--tags` beim
  Aufruf einer Nebenwiki wird nicht gegen die Bereiche der Hauptwiki geprüft; betroffene Chats
  warten einen Lauf mit der Warnung zur Hauptwiki und fallen beim nächsten normalen Lauf heraus.
  `docs/sinks.md` (um Zeile 124) sagt noch, der Cursor gehöre zu `(provider, bank)`; er gehört zu
  `(provider, namespace)` (die Bank, bei einer Wiki der aufgelöste Repo-Pfad).
- `spine/wiki/templates/SCHEMA.md`: `author` im Front Matter einer Chat-Datei; in einer Wiki, die
  aus einer eigenen Wiki kopiert, ist jede Datei eines Autors die Kopie aus dessen Wiki, und
  Änderungen daran überschreibt dessen nächster Lauf.
- `docs/enrichment.md`: das Vokabular kommt aus allen Wikis.
- `docs/sinks.md`: `with_author` geht für `hindsight` und `wiki`.
- `docs/architecture.md`: der Wiki-Abschnitt nennt mehrere Wikis, die Heimat und den Abgleich.
- `spine.toml.example`: `home`, `push_attempts` und eine auskommentierte Team-Wiki.

- [x] **Step 1: Write the docs**

- [x] **Step 2: Check the docs against the code** (Schlüssel, Meldungen, Vorgaben) und
  `python3 -m pytest -q` (ein Test vergleicht `SCHEMA.md` womöglich wörtlich).

- [x] **Step 3: Commit**

```bash
git add docs/ spine.toml.example spine/wiki/templates/SCHEMA.md README.md
git commit -m "docs: several wikis, the home wiki and the retry of a push"
```

---

### Task 8: Tor gegen echte Daten und Forgejo

Den Lauf führt der Controller durch:
- `$W = ~/m1-gate`, `$WT` = dieser Worktree. Die LLM-Läufe laufen aus einer festen Kopie des Codes
  (`git archive HEAD` nach `$W/code-<kurz>`), mit `PYTHONPATH` darauf; prüfen, dass
  `spine.__file__` dort liegt.
- `export SSL_CERT_FILE=/etc/ssl/cert.pem`. Lange Läufe gehen mit `nohup` in ein Log.
- Hilfsskripte liegen in `$W`, nicht im Repo. Weder `api_key` noch Forgejo-Token werden
  ausgegeben; am Ende werden alle Logs nach dem Token durchsucht.
- Team-Repo: `https://git.example.com/Karl/testing-pipeline`, Zweig `team` (frisch, `main` bleibt
  unberührt). Token in `$W/.forgejo-token`.

**Aufbau:**
- **Instanz A (du):** SSOT `mwa.db` (Kopie von `m3.db`), eigene Wiki `mw-home-a` (lokaler Klon
  von `wiki3`, ohne `origin`), `author = "tcgoellnitz"`. Team-Sink `team`: `repo = "mw-team-a"`,
  `forge`, `web_url`, `branch = "team"`, `token_file`, `tags = ["garden"]`,
  `approval = "manual"`, `with_author = true`, `maintain_pages = true`.
- **Instanz B (anderer Nutzer):** SSOT `mwb.db` (Kopie von `m3.db`), eigene Wiki `mw-home-b` (lokaler
  Klon von `wiki3`, `maintain_pages = false`), `author = "nutzer-b"`. Team-Sink `team-b`
  (ein eigener Name, wie die Doku es für mehrere Instanzen verlangt): `repo = "mw-team-b"`,
  derselbe Zweig, `tags = ["baking"]`, `approval = "auto"`, `with_author = true`,
  `maintain_pages = false`.
- Getrennte Bereiche halten die Chats beider Instanzen auseinander, obwohl beide aus `m3.db`
  stammen. Zwei der vier Back-Chats tragen auch `garden`: A gibt keinen Chat mit `baking` frei.
  Step 2 listet diese Chats, Step 10 prüft, dass keine `chat_id` zweimal vorkommt.

- [x] **Step 1: Full suite green**

Run: `python3 -m pytest -q`
Expected: PASS

- [x] **Step 2: Daten, Klone, Konfiguration**

SSOT-Kopien per `sqlite3 … ".backup …"`, die Heimat-Wikis per `git clone --no-hardlinks` aus
`wiki3` (dazu `_meta/topics.toml` kopieren, das nie committet wurde, und `origin` entfernen). Die
Team-Klone: `git clone` des Test-Repos, dann `git switch --orphan team`. `mw-a.toml` und
`mw-b.toml` per Heredoc (`chmod 600`, `api_key` aus `$W/.llm-token`). Eine Konfiguration, deren
Team-Bereiche nicht in der eigenen Wiki liegen (`tags = ["ai"]` an der eigenen,
`["garden"]` am Team), muss mit rc 2 und der Meldung aus Task 1 scheitern.

- [x] **Step 3: Nicht freigegeben kommt nie an.** A: `spine sync`. Expected: Die eigene Wiki
  läuft zuerst; `team` meldet `unapproved=N` (die Garten-Chats) und schreibt keine Chat-Datei;
  `spine approvals --sink team` listet sie; `--show` druckt die Datei aus `mw-home-a` mit
  `author: "tcgoellnitz"`. Zu erwarten und keine Abweichung: Rund 386 der 734 Chats in `m3.db`
  sind nicht angereichert; jede Wiki meldet sie als `deferred`, mit der Warnung zur Anreicherung.
  Der erste Lauf von `team` pusht einen Commit nur mit den erzeugten Dateien (`README.md`,
  `SCHEMA.md`, `_meta/review.md` …) und legt damit den Zweig `team` an.

- [x] **Step 4: Freigeben.** A gibt etwa acht Garten-Chats ohne `baking` frei und lehnt einen ab,
  dann `spine sync`. Expected: genau diese acht Dateien auf `origin/team`, jede mit
  `author: "tcgoellnitz"`; ohne die Zeilen `author` und `topics` ist jede byte-gleich zur Datei in
  `mw-home-a`, und `topics` sind `chat_labels` der gespeicherten Anreicherung (Prüfskript). Team-
  Seiten entstehen, sobald ein Thema befördert ist; der abgelehnte Chat fehlt.

- [x] **Step 5: Der andere Nutzer liefert.** B: `spine sync`. Expected: Die Back-Chats kommen mit
  `author: "nutzer-b"` auf `origin/team`; B schreibt keine Seite und ruft kein LLM. Danach A:
  `spine sync`. Expected: A holt Bs Chats per Merge und arbeitet sie in die Team-Seiten ein.

- [x] **Step 6: Korrektur zieht nach.** In `mw-home-a` wird in einem freigegebenen Chat ein Satz
  ergänzt und committet. A: `spine sync`. Expected: `team` meldet `chats_synced=1`,
  `page_calls=0`; die Kopie auf `origin/team` hat den Satz. Ein zweiter `spine sync`:
  `chats_synced=0`, kein Commit. Eine Änderung, die „B“ an derselben Kopie im Team-Repo macht,
  überschreibt As nächster Lauf.

- [x] **Step 7: Ein gewachsener Chat wartet.** `$W/grow.py` hängt an einen freigegebenen
  Garten-Chat in `mwa.db` ein weiteres Turn-Paar an (über `EventLog.append`, wie ein Normalizer).
  A: `spine enrich`, dann `spine sync`. Expected: Die eigene Wiki schreibt die Datei neu; `team`
  meldet den Chat als `unapproved` (`changed`), die Kopie bleibt die alte und der Abgleich lässt
  sie stehen. Nach `spine approve` und `spine sync` ist die neue Fassung auf `origin/team`.

- [x] **Step 8: Gemeinsames Vokabular.** B trägt ein Thema, das A nicht kennt (etwa
  `garden/team-beet` mit einem Alias), in `_meta/topics.toml` von `mw-team-b` ein und committet es
  von Hand (`topics.toml` gehört nicht zu den Pfaden, die spine committet); Bs nächster
  `spine sync` pusht es mit (publish pusht `HEAD`), niemand fasst den Token an. A: `spine sync`
  (holt), dann `$W/vocab.py` (ruft `_enrich_setup` der CLI und druckt den Block `$topics`).
  Expected: Das Thema steht darin. Die `spine enrich` aus Step 7 lief schon mit dem Vokabular
  beider Wikis.

- [x] **Step 9: Gleichzeitige Pushes.** A startet `spine wiki regen --sink team <ein Thema mit
  Seite>` (holt, ruft das LLM, veröffentlicht). Sobald As Log die erste Fortschrittszeile des
  Neuerzeugens zeigt, startet B `spine sync --sink team-b` mit etwas Schnellem zu
  veröffentlichen (eine Korrektur in `mw-home-b`, die der Abgleich überträgt). Expected: B pusht
  zuerst; A meldet `push_retries=1` und kein `publish_error`; beide Commits liegen auf
  `origin/team`. Gibt die Zeitfolge das nicht her, wird sie wiederholt, bis A wirklich hinter
  `origin` lag.

- [x] **Step 10: Bereiche.** Prüfskript: Jede Chat-Datei auf `origin/team` mit
  `author: "tcgoellnitz"` hat den Bereich `garden`, jede mit `author: "nutzer-b"` den Bereich
  `baking`; nichts ohne `author`; keine `chat_id` kommt zweimal vor.

- [x] **Step 11: Löschen.** A: `spine delete <einer der geteilten Chats> --yes`. Expected: Die
  Datei verschwindet aus `mw-home-a` und von `origin/team`; der nächste `spine sync` erzeugt die
  betroffene Team-Seite neu.

- [x] **Step 12: Prüfen.** `kp validate` auf einem frischen Klon des Zweigs `team`: 0 Fehler.
  `m3check.py` (oder ein Gegenstück) über die Team-Wiki: jede Quellenmarke zeigt auf eine
  vorhandene Chat-Datei. Kein Log enthält den Token oder den `api_key`.

- [x] **Step 13: Ergebnisse festhalten** unter diesem Task (Ablauf, Zahlen, Kosten, Befunde,
  Abweichungen) und in Spec §5.9 („Das Tor von ‚Mehrere Wikis‘ ist … bestanden“). Eine kurze
  Stichprobe für den Nutzer (Links auf `origin/team`, zwei Kopien mit Autor, eine Team-Seite, die
  Korrektur) liegt in `$W/mw-sample.md`.

- [x] **Step 14: Commit**

```bash
git add docs/superpowers/specs/2026-11-10-v2-wiki-team-app-design.md docs/superpowers/plans/2026-11-13-v2-mehrere-wikis.md
git commit -m "docs(spec): Tor von „Mehrere Wikis“ gegen echte Daten und Forgejo"
```

**Ergebnis (2026-11-13): Tor bestanden.** Automatische Prüfungen genügen (Entscheidung des Nutzers); die
Stichprobe liegt in `$W/mw-sample.md`.

**Ablauf.** `$W = ~/m1-gate`. Die Läufe kamen aus einer festen Kopie des Codes (`git archive` von 56e6da0,
nach der Fix-Welle des Gesamt-Reviews), mit `PYTHONPATH=$W/code-56e6da0`. Instanz A: `mwa.db` (Kopie von
`m3.db`), Hauptwiki `mw-home-a` (Klon von `wiki3`), Nebenwiki `team` mit `tags = ["garden"]`,
`approval = "manual"`, `with_author = true`, pflegt die Seiten. Instanz B: `mwb.db`, Hauptwiki `mw-home-b`
(`maintain_pages = false`), Nebenwiki `team-b` mit `tags = ["baking"]`, `approval = "auto"`,
`maintain_pages = false`. Beide auf dem frischen Zweig `team` in `Karl/testing-pipeline`.

| Schritt | Ergebnis | LLM-Aufrufe (Input / Output) |
|---|---|---|
| 2 Konfiguration | beide laden; Hauptwiki mit `tags = ["ai"]`, Nebenwiki `garden`: `config error: [[sink]] 'team': areas garden not in the home wiki 'own' (tags ai)`, rc 2 | – |
| 3 nicht freigegeben | Hauptwiki zuerst; `team`: `unapproved=19`, keine Chat-Datei; der erste Commit (nur erzeugte Dateien) legt `origin/team` an; `--show` = Datei der Hauptwiki mit `author` | – |
| 4 freigeben | 8 Garten-Chats frei, 1 abgelehnt: genau 8 Dateien, alle `author: "tcgoellnitz"`, ohne `author`/`topics` byte-gleich zur Hauptwiki, `topics` = Labels der Anreicherung; Seite `garden/blueberries` neu | 1 (3,3K / 2,0K) |
| 5 anderer Nutzer | B: 4 Back-Chats mit `author: "nutzer-b"`, keine Seite, kein LLM; A holt sie per Merge (12 Chats) | – |
| 6 Korrektur | Satz in As Hauptwiki → `chats_synced=1`, `page_calls=0`, auf `origin/team`; nächster Lauf `synced=0`, kein Commit. Bs Änderung an As Kopie: Bs Abgleich lässt sie stehen, As nächster Lauf überschreibt sie | – |
| 7 gewachsener Chat | zwei Turns angehängt, `spine enrich` des Chats; Hauptwiki schreibt neu, `team` meldet `changed`, die Kopie bleibt alt; nach `approve` die neue Fassung, Team-Seite neu | 4 (30,3K / 10,4K) |
| 8 Vokabular | `garden/team-beet` (mit Alias) aus Bs `topics.toml` der Team-Wiki steht in As Vokabular (85 Themen, 84 aus der Hauptwiki); kaputte `topics.toml` der Nebenwiki: `WARNING: enrich: sink 'team': … enriching without its topics`, rc 2, die Anreicherung läuft weiter | – |
| 9 gleichzeitige Pushes | B pusht während As `spine wiki regen`: A meldet `push_retries=1`, kein `publish_error`, Merge-Commit auf `origin/team` | 2 (6,9K / 4,7K) |
| 10 Bereiche | `teamcheck.py`: A nur `garden`, B nur `baking`, jede Datei mit `author`, keine `chat_id` doppelt, 0 Befunde | – |
| 11 Löschen | `spine delete --yes`: Datei aus Hauptwiki und `origin/team` entfernt; Seite der Hauptwiki neu („source removed“); die Team-Seite fiel unter die Beförderung (2 Chats) und wurde gelöscht; kein Verweis bleibt | 1 (3,7K / 2,0K) |
| 12 Prüfen | `kp validate`: Team-Wiki 0 Fehler, 0 Warnungen (auch im Stand mit Seite); Hauptwiki 0 Fehler, 4 Warnungen (Platzhalter, wie in M3a); `m3check.py`: 0 Befunde; kein Log enthält Token oder `api_key` | – |

Zusammen 8 LLM-Aufrufe, etwa 41K Input- und 17K Output-Tokens.

**Abweichungen vom Plan:**
- Schritt 9 brauchte zwei Versuche. Die Fortschrittszeile des Neuerzeugens erscheint erst nach dem
  LLM-Aufruf; im ersten Versuch hatte A schon gepusht, als B startete (lineare Historie). Im zweiten startete
  B nach fester Pause mitten im Aufruf.
- Schritt 11: Statt neu erzeugt wurde die Team-Seite gelöscht, weil ihr Thema mit zwei Chats nicht mehr
  befördert ist; das folgt den Regeln aus §5.5.1.
- Zusätzlich zum Plan lief Schritt 8 die Entscheidung aus dem Gesamt-Review live (Nebenwiki unlesbar → nur
  Warnung). Das Hilfsskript `vocab.py` folgt der neuen Rückgabe von `_enrich_setup`.
- Im ersten Lauf committete die Hauptwiki einmal, weil `SCHEMA.md` neu ist.
