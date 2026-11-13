# spine-Review, Stufe 3: Sink-Konfiguration ohne `args` – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jeder `[[sink]]` nennt seinen `provider`, und `spine.toml` prüft schon beim Laden, welche
Schlüssel ein Provider nimmt. Die Einstellungen eines Sinks reisen danach als ein festes Objekt statt
über den argparse-Namespace, die Vorgaben stehen nur noch in den Konstruktoren, die
Sink-Verdrahtung liegt in einem eigenen Modul, und die Forge-Veröffentlichung steckt nicht mehr im
Sink-Adapter.

**Architecture:** `config.py` bekommt eine Tabelle `SINK_PROVIDER_KEYS` (Provider → Schlüssel, die
er nimmt); `_parse_sink` verlangt `provider`, lehnt einen unbekannten ab und jeden Schlüssel, den
der Provider nicht nimmt, verlangt an einer Wiki `repo` und prüft `base_url`, `bank`, `api_key` als
Strings. `--provider` gilt nur noch ohne `[[sink]]` (der Lauf allein aus Flags). Die CLI löst je
Sink ein `ResolvedSink` auf (sein `SinkConfig` mit den Override-Flags, dazu `author` und die
Heimatwiki), die Wiki-Vorbereitung gibt die Schlüsselwortargumente des `WikiSink` zurück, und die
Builder in `SINK_BUILDERS` nehmen beides; `args` behält nur Flags, Konfiguration und
Laufprotokoll. Danach zieht die Verdrahtung nach `spine/wiring.py` (Einstieg `sink_for`, darauf
`runner_for`), und `spine/wiki/publish.py` übernimmt mit `Publisher` das Holen, Veröffentlichen und
die Forge-Links aus `spine/sink/wiki.py`.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek, git über die Kommandozeile, pytest (mit
lokalen nackten Repos als `origin`).

**Spec:** `docs/superpowers/reviews/2026-11-13-spine-komplett-review.md`: §2 R3, R4, R5; §1 F7 (durch
Entscheidung 2 ersetzt); §6 Punkt 2; §8 Schritt 3; aus §3 „Fehlermeldungen je Sink in zwei Stilen“
(Task 5). Rohbefunde: cli #1–#3 und #6, wiki #1, sinks #6. Zeilenangaben dort beziehen sich auf
8fd3abb; dieser Plan nennt Funktionen und Sätze, Zeilen nur als Stand f90ebe8.

**Arbeitszweig:** der Session-Zweig `claude/spine-refactoring-9ab656` (abgezweigt von `v2/develop` =
4b8152f), nach Stufe 1 und 2 (HEAD f90ebe8, 1190 passed). Zurück nach `v2/develop` und nach
forgejo erst mit OK des Nutzers.

**Vorab erprobt** (in Kopien auf 04f5cec; ein Prüfer hat die Experimente auf f90ebe8 wiederholt,
sie reproduzieren; Zählungen Stand f90ebe8):
- Nur `provider` Pflicht: 19 Tests scheitern (15 `test_config.py`, 4 `test_cli.py`) mit 25
  `[[sink]]`-Tabellen ohne `provider` (16 und 9). Kein anderes Testmodul lädt so eine Konfiguration.
- Alle Prüfungen von Task 1 in `config.py` (Pflicht, unbekannter Provider, Schlüssel je Provider,
  `repo` an einer Wiki): 31 Tests scheitern (18 `test_config.py`, 10 `test_cli.py`, 3
  `test_cli_enrich.py`), dazu `test_sink_wiki_home.py` über den Import von `AUTHOR_PROVIDERS`.
- `--provider` neben einem `[[sink]]` als Fehler: 5 Tests in `test_cli.py` scheitern.
- `config.py` kann `spine.sink` nicht importieren: Mit einem Import von `spine.sink.wiki` scheitert
  `import spine.config` an „cannot import name 'EnrichConfig' from partially initialized module“.
  Deshalb eine eigene Tabelle in `config.py` und ein Test, der sie gegen `SINK_BUILDERS` hält.
- Test-Attrappen: 48 Stellen nennen `cli._build_sink` (46 `test_cli.py`, je 1 `test_cli_enrich.py`
  und `test_cli_approvals.py`); nach den Löschungen von Task 1 bleiben 40 Attrappen (Lambdas und
  Funktionen, dazu Wrapper mit `real_build`), die `args.bank`/`sink_name`/`provider`/`base_url`/
  `api_key`/`author` lesen. Vier Tests rufen einen Builder mit einem `Namespace`
  (`test_sink_radar.py`, `test_sink_wiki_home.py`, `test_sink_wiki_remote.py`,
  `test_sink_hindsight.py`). `cli._build_llm_client` wird an 4 Stellen gepatcht,
  `cli._preconditions_for` und `cli._area_list` im Helfer `_pre`.
- Der schlafende Fehler aus R3 ist echt: `spine delete <doc> --yes --sink team` (zwei Wikis, `own`
  ist die Heimatwiki) baut danach `own` als `WikiSink` mit `_name == "team"` und `home ==` dem
  eigenen Repo von `own` (er kopierte aus sich selbst). Folgenlos nur, weil
  `_untouched_deleting_sinks` bloß `hasattr(sink, "delete")` liest.
- Die Sink-Verdrahtung in `spine/cli.py` umfasst 395 Zeilen (9037f0f). `WikiSink` hat 23
  Konstruktor-Parameter, 7 nur für das Veröffentlichen. Die Forge-Tests rufen 37-mal
  `wiki.sink.pull()` und 11-mal `wiki.sink.publish(…)`; `tests/test_sink_wiki_remote.py` nutzt
  `spine.sink.wiki` als `wiki_module` an fünf Stellen (`real_push = wiki_module.push` in `_race`,
  zweimal `setattr(…, "push", …)`, zweimal `setattr(…, "fetch", …)`); `test_cli.py` liest
  `_push_attempts` eines gebauten Sinks viermal auf zwei Zeilen.
- `test_cli.py` ab „# --- the wiki sink“: 50 Testfunktionen ziehen um, 79 bleiben; der Wiki-Teil
  nutzt 10 Namen aus dem ersten Teil (`BASE`, `FIX`, `LORA`, `_NoDeleteSink`, `_ONE_SINK`,
  `_delete_setup`, `_enrich_block`, `_log_state`, `_runs`, `_toml`), umgekehrt keinen.

## Entscheidungen des Nutzers (2026-11-13)

1. **`ingest` endet mit rc 2, wenn Dateien abgelehnt wurden** (Stufe 1).
2. **`provider` wird Pflicht in jedem `[[sink]]`.** Der Nutzer fragte: „Hat nicht bereits jeder Sink
   den provider als Parameter?“, erfuhr, dass er fehlen und von `--provider` kommen darf, und wählte
   „provider Pflicht“. Das bricht Konfigurationen ohne `provider`; die Konfiguration prüft alle
   Schlüssel je Provider; `--provider` gilt nur ohne Sinks aus der Konfiguration. Den Handgriff
   (fehlendes `provider` nachtragen) sagt der Controller dem Nutzer; er steht nicht im Repo.
3. **Claude-Code-Artefakte: dokumentieren und den linearen Fall per Test festnageln** (Stufe 1).
4. **Alle vier Stufen laufen ohne Halt durch;** Merge nach `v2/develop` und Push nur mit OK.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

**`provider` Pflicht (Task 1)**

- **Fehlt `provider` oder ist er unbekannt, scheitert das Laden** (rc 2 über `ConfigError`, eine
  Zeile mit dem Sink): `[[sink]] 'main' needs a provider; valid: hindsight, radar, wiki` und
  `[[sink]] 'main': unknown provider 'bogus'; valid: hindsight, radar, wiki` (auch für einen
  Nicht-String wie `5` oder `["wiki"]`, der sonst `TypeError: unhashable` wäre). Damit stoppt jeder
  Befehl, auch `stats` und `docs`, bis `provider` nachgetragen ist.
- **Welche Schlüssel ein Provider nimmt, steht in `config.SINK_PROVIDER_KEYS`**, neben den
  gemeinsamen (`name`, `provider`, `tags`, `include_untagged`, `approval`). `_SINK_KEYS` wird daraus
  vereinigt (dieselbe Menge wie heute). `config.py` darf `spine.sink` nicht importieren (Kreis, oben
  erprobt); ein Test hält `set(SINK_PROVIDER_KEYS) == set(SINK_BUILDERS)`.
- **`AUTHOR_PROVIDERS` entfällt:** `with_author` ist ein Schlüssel von `hindsight` und `wiki` in der
  Tabelle. `with_author = true` an einem radar ist damit ein Fehler beim Laden statt im Lauf.
- **Geprüft wird, ob ein Schlüssel dasteht, nicht sein Wert.** Ein Schlüssel, den der Provider nicht
  nimmt, scheitert über `_reject_unknown_keys`: `[[sink]] 'news': not taken by provider 'radar':
  with_author; valid: api_key, approval, …`. Neu scheitern damit auch `with_author = false` an einem
  radar und `async_sources = []` an einer Wiki, die heute durchgehen (ein Handgriff für den Nutzer).
- **`base_url`, `bank` und `api_key` müssen nicht leere Strings sein, wenn sie dastehen**
  (`[[sink]] 'main': base_url must be a non-empty string`). Heute wirft `base_url = 5` erst im
  Sync einen Traceback (rc 1), und `bank = ["k"]` brächte die Prüfung „manueller Sink teilt die
  Bank“ zum Absturz (`unhashable`). Danach genügt dort `sink.bank is None`.
- **`repo` ist an einer Wiki Pflicht, schon beim Laden** (`[[sink]] 'wiki': provider 'wiki' needs
  repo`): Kein Flag kann es liefern. `_wiki_needs_repo`, `_NEEDS_REPO` und die Zweige für eine
  Heimatwiki ohne `repo` entfallen. Folge: Eine Nebenwiki ohne `repo` ist kein Warnfall der
  Anreicherung mehr, sondern ein Fehler der eigenen `spine.toml` (die Warnung bleibt für
  unlesbare Dateien im geteilten Repo, den Fall „Tippfehler eines anderen Nutzers“).
- **`base_url` und `bank` bleiben aus Flags ergänzbar** (nicht Teil der Entscheidung). Ihre
  Vollständigkeit prüft deshalb weiter der Resolver der CLI, für Sinks aus `spine.toml` und für
  den Lauf aus Flags gleich.
- **`--provider` nur ohne `[[sink]]`.** Steht ein `[[sink]]` in `spine.toml`, ist `--provider` ein
  Fehler, bevor ein Sink läuft, auch wenn er den konfigurierten Provider wiederholt:
  `sync: --provider applies only without a [[sink]] in spine.toml (every [[sink]] names its
  provider)`. `run` prüft das vor dem Einlesen und vor `--enrich` (`run: --provider …`): kein
  Arbeitsschritt vor dem Fehler. Die Auswahl von `--provider` ist `hindsight` und `radar`: Eine Wiki
  braucht ihr `repo` aus einem `[[sink]]` (argparse: `invalid choice: 'wiki'`, rc 2). Der
  dokumentierte Lauf allein aus Flags (`spine sync --provider hindsight --bank … --base-url …`)
  bleibt.
- **Ein Override-Flag, das der Provider nicht nimmt, ist ein Fehler des Sinks** (`--bank` an einer
  Wiki): `sink 'wiki': provider 'wiki' does not take --base-url, --bank` – gleich in der Form, die
  Task 5 allen Fehlern eines Sinks gibt, damit Doku und Tests von Task 1 nicht veralten. Er prüft
  gegen dieselbe Tabelle; Flags erreichen `config.py` nicht, darum bleibt diese eine Prüfung in der
  CLI.
- **F7 erledigt sich:** Die Forge-Schlüssel kommen nur noch an einer Wiki an, ihre
  Kreuzprüfungen gelten ohne Ausnahme; der frühe Ausstieg in `_parse_forge` entfällt.

**R3, Werte ohne `args` (Tasks 2–4)**

- **R3 in drei Tasks:** Task 2 beantwortet „kann löschen?“ ohne Bau (der nachgewiesene Fehler),
  Task 3 nimmt die Wiki-Vorbereitung vom Namespace (`_WIKI_PREPARED`, die `wiki_*`-Doppel, die
  Rücksetz-Schleife), Task 4 den Rest (`ResolvedSink`, Vorgaben in den Konstruktoren). Task 4 baut
  auf Task 3 auf und lässt sich nicht ohne sie mergen; aber jeder Zwischenstand ist in sich stimmig
  und grün, und ein Prüfer kann Task 4s Entwurf ablehnen und Task 3 behalten. Die Attrappen werden
  dafür zweimal per `sed` angepasst.
- **„Kann löschen?“ ohne Bau:** `DELETING_PROVIDERS = frozenset({"hindsight", "wiki"})` neben
  `SINK_BUILDERS`, ein Test hält es gegen die Klassen (`hasattr(cls, "delete")`).
  `_untouched_deleting_sinks(cfg, touched)` liest nur noch `provider` aus der Konfiguration.
- **`ResolvedSink(config, author, home)`** in `spine/sink/__init__.py` (der Vertrag der Builder):
  `config` ist das `SinkConfig` mit den Override-Flags (`dataclasses.replace`), `author` der
  oberste `author` eines `with_author`-Sinks, `home` das `SinkConfig` der Heimatwiki für eine andere
  Wiki. Alles liest aus `resolved.config`; das ursprüngliche `SinkConfig` reist nicht mit.
- **Builder:** `SINK_BUILDERS[provider](resolved, prepared)`; `prepared` ist `{}` außer bei einer
  Wiki. `_given(**kw)` lässt `None` weg, damit der Konstruktor seine Vorgabe behält.
- **Vorgaben nur in den Konstruktoren:** Timeout 120 nur in `HindsightSink`/`RadarSink`, `mode`,
  `maintain_pages`, `push_attempts` nur in `WikiSink` (nach Task 7 `Publisher`), der Zweig in einer
  Konstante `DEFAULT_BRANCH = "main"` in `spine/wiki/forge.py` (`config.py` importiert `forge.py`
  schon; `forge.py` importiert nichts aus spine), die `WikiSink`/`Publisher`, `config._check_wikis`
  und `cli._print_finish` nennen. `maintain_pages` ist ein Schalter: Die CLI liest ihn als
  `is not False` (aus nur bei `false`).
- **`args` behält nur Flags, `_config` und `_run_details`.** Die Override-Flags werden ein festes
  `SinkFlags`; der Schnappschuss `_sink_flag_snapshot` entfällt (nichts überschreibt sie mehr).
- **`pull` wird ein optionaler Haken des Sinks** (wie `delete` und `finish`): Die CLI holt vor jedem
  schreibenden Schritt jeden Sink, der `pull` hat. Das ersetzt die drei Prüfungen
  `args.provider == "wiki"` in `sync`, `delete` und `reject`.
- **`WikiSink.enrichment_of` wird öffentlich:** `approvals --show` fragt den Sink statt
  `args.enrichment_of`.

**Fehlermeldungen je Sink in einem Stil (Review §3, Task 5)**

- Nach Task 1 tragen nur noch zwei Meldungen des Resolvers das Präfix des Befehls: fehlende Werte
  (`sync: missing required sink config: …`) und die Routing-Regel. Task 5 gibt beiden die Form
  `sink '<name>': …` (wie die Vorbereitung, die Vorbedingungen und `pull` sie schon haben) und
  streicht `cmd` aus Resolver, `_sink_for` und `_runner_for`. Der Hinweis „or pass --bank“ steht nur
  bei Befehlen, die diese Flags haben (`sync`, `run`); `delete`, `approvals`, `approve`, `reject`
  und `wiki` nennen nur `[[sink]]`.
- Ihr Präfix behalten Meldungen über die Auswahl (`sync: unknown --sink …`, `sync: --provider …`)
  und Meldungen eines Befehls über einen Sink: `_enrich_setup` (`enrich: sink 'wiki': …`, auch die
  Warnung einer Nebenwiki) und `_with_manual_sink` (`approvals: sink 'x' has approval = "auto"…`).

**R4, das Modul (Task 6)**

- **`spine/wiring.py`**, Einstieg `sink_for` (auflösen, eine Wiki vorbereiten, bauen), darauf
  `runner_for` (Vorbedingungen, `SinkRunner`). Kein Modul je Befehl.
- **Die Test-Nähte `build_sink` und `build_llm_client` ziehen mit um** (öffentlich, weil
  `cli._enrich_setup` sie über `wiring.build_llm_client` aufruft); `reason` und `area_list` ebenso,
  weil Verdrahtung und CLI sie brauchen.
- **`add_sink_flags(parser)`** legt die Flags von `sync` und `run` an (`--sink`, `--provider`,
  `--bank`, `--base-url`, `--api-key`, `--timeout`, `--replay`, `--tags`, `--include-untagged`).
- **`tests/test_cli_wiki.py`** importiert die gemeinsamen Namen aus `tests.test_cli`, wie
  `test_sink_wiki_remote.py` aus `test_sink_wiki.py`; die Test-Helfer bündelt Stufe 4.

**R5, `Publisher` (Task 7)**

- **Ein `Publisher` setzt eine Forge voraus;** `WikiSink(publisher=None)` ist die lokale Wiki. Die
  Prüfung „`mode "pr_only" needs a forge`“ wird gelöscht, weil der Zustand nicht mehr darstellbar ist
  (die Konfiguration lehnt ihn ohnehin ab).
- **`WikiSink.pull()` und `WikiSink.publish()` bleiben als Einzeiler** (`"local"` bzw. `{}` ohne
  Publisher): `pull` ist der Haken der CLI, `publish` nutzen `finish` und `delete`, und die
  Forge-Tests rufen weiter `wiki.sink.pull()`/`publish(…)`.
- **Den `Publisher` baut der Wiki-Builder** aus `prepared` (`forge`, `token`, `token_source`) und
  der Konfiguration (`name`, `branch`, `mode`, `push_attempts`); `_prepare_wiki_forge` bleibt.
  `prepared` trägt damit auch Schlüssel des `Publisher`, nicht mehr nur des `WikiSink`.
- **`_AUTH_FAILURE` zieht neben `_BEHIND` in `spine/wiki/remote.py`**, mit einer Funktion
  `auth_refused(message) -> bool` wie `behind(pushed)`.

## Nachgeprüft: Abweichungen vom Review

- **F7** (Forge-Regeln an einem `[[sink]]` ohne `provider`): stimmt, erledigt sich aber durch
  Entscheidung 2 statt durch `if provider != "wiki": return`.
- **R3, schlafender Fehler:** bestätigt (siehe „Vorab erprobt“). Der Rohbefund sinks #6 nennt
  zusätzlich „pr_only ohne Forge → ValueError-Traceback“; der ist nicht erreichbar: `wiki_mode` und
  `wiki_forge` setzt dieselbe `_prepare_wiki_forge`, und die Konfiguration lehnt `pr_only` ohne
  Forge ab.
- **R3, „Vorgaben doppelt“:** stimmt (Timeout in CLI, `HindsightSink`, `RadarSink`; `branch`,
  `mode`, `maintain_pages`, `push_attempts` in CLI und `WikiSink`; `"main"` in `_check_wikis`).
  Dazu kommt ein vierter Ort, den das Review nicht nennt: `_print_finish(details, branch="main")`.
- **R4, „rund 400 Zeilen“:** 395 gemessen. „cli.py etwa 1050 Zeilen“ wird es nicht genau: Task 1
  und 4 streichen vorher Code; Task 6 notiert die Zahl.
- **§6 Punkt 2, „bricht das dokumentierte `--provider` für Sinks aus `spine.toml`“:** stimmt; der
  dokumentierte Lauf allein aus Flags (README) bleibt.
- **Nicht im Review:** Mit `provider` Pflicht wird auch `repo` an einer Wiki eine Pflicht beim
  Laden; ein Override-Flag gegen den Provider braucht weiter eine Prüfung in der CLI; `base_url`,
  `bank` und `api_key` prüft die Konfiguration heute gar nicht (`base_url = 5` → Traceback).

## Nicht in dieser Stufe

- **Stufe 4:** R7 (`gate`/`waiting_for`), R8 (`ls-files`), der Rest von Review §3 (toter Code wie
  `status >= 300` und die unbenutzten Re-Exporte, kleine Duplikate wie die Prüfung des
  LLM-Providers zweimal, `_reason` neben `pages._reason`, `_MODES` in `config.py` neben dem in
  `publish.py`, Namen wie `SinkRunner(sink_name=…)` und `CursorStore.failures_*`, die eigenen
  Vorgaben von `Enricher`/`OpenAIChatClient`), Review §4 (gemeinsame Test-Helfer, auch für
  `test_cli_wiki.py`).
- `base_url`/`bank` als Pflicht beim Laden (nicht entschieden); `SinkConfig.provider` als `str`
  ohne `None` (der Lauf aus Flags baut ein `SinkConfig` ohne Provider, bis der Resolver ihn meldet).
- Ein unbekanntes `--sink` bei `run` vor dem Einlesen (bleibt nach dem Einlesen, wie heute).
- Ein Modul je Befehl; die Routing-Regel (`include_untagged` ohne `tags`) schon beim Laden (Flags
  können `tags` ergänzen).

## Global Constraints

- Kern ohne Zusatzpakete (Python ≥ 3.11); Tests mit pytest. Das SSOT-Schema `events` bleibt
  unverändert.
- Prompts, Limits und Schwellen gehören in Konfiguration oder Dateien. Feste Werte für Transport
  (Timeouts) sind Mechanik (Review §7), aber jede Vorgabe steht an genau einem Ort.
- Breaking Changes erlaubt (vor v1), aber keine Migrations-Shims, keine Alias-Namen und keine
  Migrationshinweise in Code, Kommentaren oder Doku; einen Handgriff sagt der Controller dem Nutzer.
- Laut scheitern: rc 2 mit einer einzeiligen Meldung, nie ein Traceback; eine angenommene Eingabe
  (ein Flag, ein Schlüssel) still zu ignorieren ist ein Defekt. Nie einen `api_key` oder Token
  ausgeben.
- KISS, YAGNI und DRY werden gewogen, nicht maximiert.
- Code, Kommentare und englische Docs auf Englisch; Pläne auf Deutsch (Bezeichner und Testcode
  Englisch).
- Toter Code: überflüssig (löschen) oder nicht verdrahtet (verdrahten); vorher alle Aufrufer
  greppen, auch Orchestratoren und Tests.
- Jede Task aktualisiert die Docs, die ihre Änderung betrifft (`docs/*.md`, `README.md`,
  `spine.toml.example`, Docstrings).
- Ein neuer Test, der eine Eigenschaft festnagelt, wird einmal scheitern gesehen: vor der Änderung
  oder per Mutation, die danach zurückgenommen wird.
- `_build_sink`/`_build_llm_client` bleiben Test-Nähte (ab Task 6 `wiring.build_sink`/
  `wiring.build_llm_client`), das Laufprotokoll läuft über `args._run_details` (Review §7).
- Nie `git add -A` oder `git add .`, auch nicht `git add tests/` oder `git add spine/`: In
  `docs/superpowers/plans/` liegen ungetrackte Pläne anderer Stufen. Jede Task staget ihre Dateien
  einzeln; was `git mv` getan hat, ist schon gestagt.
- Jede Task notiert zu Beginn `python3 -m pytest -q` (nach Stufe 2: 1190 passed) und endet mit der
  ganzen Suite grün und einem Commit:
  `git commit -m "<Zeile der Task>" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"`.

## Review Focus

1. **Ein Wert von Sink A erreicht Sink B** im selben Befehl (Fan-out, die nicht berührten Sinks von
   `delete --sink`). Erwartung: Jeder Sink wird nur aus seinem `[[sink]]`, den Flags und seiner
   Heimatwiki gebaut; nicht berührte Sinks werden gar nicht gebaut; `args` bleibt, wie argparse es
   lieferte. → `test_delete_with_sink_builds_only_the_sinks_it_targets` (Task 2),
   `test_each_sink_is_built_from_its_own_values_only` und `test_a_command_leaves_args_as_parsed`
   (Task 4).
2. **`--sink NAME` plus ein Override-Flag an einer Wiki** (`--bank`, `--timeout`). Erwartung: rc 2,
   `sink 'wiki': provider 'wiki' does not take --bank`, in die Wiki wird nichts geschrieben. →
   `test_cli_override_flag_the_provider_does_not_take_is_an_error` (Task 1).
3. **`--provider` neben einem `[[sink]]`**, auch mit dem konfigurierten Provider und bei `run`.
   Erwartung: rc 2 mit einer Zeile, kein Sink gebaut; `run` hat weder eingelesen noch angereichert.
   → `test_cli_provider_flag_only_without_a_sink_table` (Task 1).
4. **`spine delete` an einer Wiki ohne Forge neben einer mit Forge.** Erwartung: Die Wiki ohne
   Forge bekommt keinen `Publisher` (kein Token gelesen, kein Fetch), löscht und committet lokal;
   die mit Forge veröffentlicht. → `test_delete_publishes_only_from_the_wiki_with_a_forge` (Task 7).
5. **Ein Flag ergänzt, was der `[[sink]]` offen lässt** (`--bank` zu einem Hindsight-Sink ohne
   `bank`). Erwartung: läuft weiter; nur `--provider` füllt nichts mehr. →
   `test_cli_a_flag_still_fills_what_the_sink_leaves_open` (Task 1, Meldung in Task 5).

## Dateien

| Datei | Task |
|---|---|
| `spine/config.py` | 1 (Pflicht, Tabelle, Typprüfungen, `_parse_sink`, `_parse_forge`, `_check_wikis`), 4 (`DEFAULT_BRANCH`, Kommentare `SinkConfig`) |
| `spine/cli.py` | 1, 2, 3, 4, 5, 6 (Verdrahtung hinaus) |
| `spine/wiring.py` (neu) | 6 |
| `spine/sink/__init__.py` | 1 (`AUTHOR_PROVIDERS` weg), 2 (`DELETING_PROVIDERS`), 3 (Builder mit `prepared`), 4 (`ResolvedSink`, `_given`), 7 (`Publisher` im Wiki-Builder) |
| `spine/sink/base.py` | 4 (Docstring `Sink`: Haken `pull`) |
| `spine/sink/wiki.py` | 3 (`enrichment_of`), 4 (`DEFAULT_BRANCH`), 7 (Veröffentlichen hinaus) |
| `spine/wiki/forge.py` | 4 (`DEFAULT_BRANCH`) |
| `spine/wiki/publish.py` (neu), `spine/wiki/remote.py` | 7 |
| `tests/test_config.py` | 1 |
| `tests/test_cli.py` | 1, 2, 3, 4, 5, 6 (Wiki-Teil hinaus) |
| `tests/test_cli_wiki.py` (neu) | 6, 7 |
| `tests/test_cli_enrich.py` | 1, 3, 4, 6 |
| `tests/test_cli_approvals.py` | 3, 4, 6 |
| `tests/test_delete.py` | 2 |
| `tests/test_sink_radar.py`, `tests/test_sink_hindsight.py` | 3, 4 |
| `tests/test_sink_wiki_home.py` | 1, 3, 4 |
| `tests/test_sink_wiki_remote.py` | 3, 4, 7 |
| `tests/test_wiki_remote.py` | 7 |
| `README.md`, `docs/architecture.md`, `docs/extending.md` | 1, 2, 3, 4, 6, 7 (je die Sätze der Task) |
| `docs/sinks.md`, `spine.toml.example` | 1 |
| `docs/wiki.md` | 1, 7 |
| `docs/deleting.md` | 2 |

Fast jede Task fasst `spine/cli.py`, `spine/sink/__init__.py`, `tests/test_cli.py` und die drei
Doku-Dateien an. Die Tasks laufen streng nacheinander; jede liest die Dateien so, wie die vorige
sie hinterlassen hat.

**Wo neue CLI-Tests stehen:** Tests, die Namen des Wiki-Teils von `tests/test_cli.py` brauchen
(`_needs_git`, `_WIKI`, `_wiki_ssot`, `_two_wikis`, `_capture_builds`, `_ForgeWiki`), stehen in
diesem Teil (ab „# --- the wiki sink“); Task 6 zieht sie mit nach `tests/test_cli_wiki.py`. Die
übrigen stehen im ersten Teil.

---

### Task 1: `provider` in jedem `[[sink]]`, Schlüssel je Provider beim Laden (Entscheidung 2)

**Files:**
- Modify: `spine/config.py` (`SinkConfig`, neue Tabellen, `_parse_sink`, `_parse_forge`,
  `_check_wikis`, `home_wiki`, `load_config`), `spine/cli.py` (`_SINK_OVERRIDE_FLAGS`,
  `_sink_flag_snapshot`, neu `_provider_flag_error`, `_select_sinks`, `_cmd_run`,
  `_resolve_one_sink`, `_prepare_wiki`, `_wiki_vocabulary`, `main`, Importe; `_NEEDS_REPO` und
  `_wiki_needs_repo` löschen), `spine/sink/__init__.py` (`AUTHOR_PROVIDERS` und sein Eintrag in
  `__all__` löschen)
- Test: `tests/test_config.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`,
  `tests/test_sink_wiki_home.py`
- Docs: `README.md`, `docs/sinks.md`, `docs/wiki.md`, `docs/architecture.md`, `docs/extending.md`,
  `spine.toml.example`

**Interfaces:**
- Consumes: Stufe 1 (`_NO_SINK_OVERRIDES` ist weg; `_sink_flag_snapshot` liest
  `getattr(args, n, None)`), Stufe 2 (`spine.sink` importiert `WikiSink` oben; `__all__` von
  `spine.sink`; die Tabelle in `_prepare_wiki` mit `except TemplateFileError`).
- Produces (in `spine/config.py`, nach `PAGE_RULE_KEYS` definiert):

```python
# The keys every [[sink]] takes, whatever its provider.
_COMMON_SINK_KEYS = frozenset({"name", "provider", "tags", "include_untagged", "approval"})
# The keys each provider takes beside them. The providers are those of spine.sink.SINK_BUILDERS,
# which cannot be imported here (spine.sink loads the wiki, which loads spine.enrich.llm, which
# imports this module); tests/test_config.py holds both equal. with_author belongs to the
# providers whose builder hands the author on.
SINK_PROVIDER_KEYS = {
    "hindsight": frozenset({"base_url", "bank", "api_key", "async_sources", "timeout",
                            "with_author"}),
    "radar": frozenset({"base_url", "bank", "api_key", "async_sources", "timeout"}),
    "wiki": frozenset({*WIKI_PATH_KEYS, *_WIKI_RULES, *PAGE_RULE_KEYS, *WIKI_FORGE_KEYS,
                       "with_author"}),
}
_SINK_KEYS = _COMMON_SINK_KEYS.union(*SINK_PROVIDER_KEYS.values())
```

  - `_parse_sink` prüft in dieser Reihenfolge: `name`; unbekannte Schlüssel gegen `_SINK_KEYS`
    (wie heute); fehlt `provider` → `[[sink]] {name!r} needs a provider; valid: hindsight, radar,
    wiki`; kein String oder nicht in der Tabelle → `[[sink]] {name!r}: unknown provider
    {provider!r}; valid: hindsight, radar, wiki`; dann
    `_reject_unknown_keys(s, _COMMON_SINK_KEYS | SINK_PROVIDER_KEYS[provider], f"[[sink]] {name!r}:
    not taken by provider {provider!r}")`; eine Wiki ohne `repo` →
    `[[sink]] {name!r}: provider 'wiki' needs repo`; `base_url`, `bank`, `api_key`, wenn da, kein
    nicht leerer String → `[[sink]] {name!r}: {key} must be a non-empty string`; dann die Werte wie
    heute. Die gültigen Namen stehen sortiert aus `SINK_PROVIDER_KEYS`.
  - `_parse_forge`: Der Ausstieg `if s.get("provider") not in (None, "wiki"): return values` und
    die Docstring-Sätze über „none yet: it may come from a flag“ und „the CLI names the keys
    instead“ entfallen.
  - `_check_wikis`: das `continue` für `wiki.repo is None` entfällt; Docstring ohne „(a provider
    from a flag is the CLI's)“ und „a missing repo … is the CLI's to name“.
  - `load_config`: Die Prüfung „manual sink shares provider + bank“ überspringt nur noch
    `sink.bank is None` (Kommentar: a bank from --bank at run time). Docstring nennt die neuen
    Fehler.
  - `SinkConfig.provider: str | None = None` mit dem Kommentar: every [[sink]] names it; None only
    for the sink of the flags path.
- Produces (in `spine/cli.py`):
  - `_SINK_OVERRIDE_FLAGS` ohne `"provider"` (Reihenfolge `base_url`, `bank`, `api_key`, `timeout`,
    `tags`, `include_untagged`); `_sink_flag_snapshot` liest `provider` und die Override-Flags.
  - `_provider_flag_error(args, cmd: str) -> str | None`:
    `f"{cmd}: --provider applies only without a [[sink]] in spine.toml (every [[sink]] names its
    provider)"`, wenn die Konfiguration Sinks hat und `--provider` gegeben ist, sonst None.
    `_select_sinks` ruft es vor `--sink` und vor der Fan-out-Prüfung; `_cmd_run` ruft es mit
    `"run"` als Erstes, vor `_intake_enricher` und dem Einlesen.
  - `_resolve_one_sink` prüft nur noch: fehlende Werte wie heute (Lauf aus Flags: `provider`;
    kein Wiki: `base-url`, `bank`; Text unverändert bis Task 5); gegebene Override-Flags
    (`base_url`, `bank`, `api_key`, `timeout`), die `SINK_PROVIDER_KEYS[provider]` nicht hat →
    `f"sink {name!r}: provider {provider!r} does not take {', '.join(labels)}"` (Labels aus
    `_SINK_OVERRIDE_FLAGS`, in deren Reihenfolge; ohne Präfix des Befehls, siehe Festlegungen); die
    Routing-Regel wie heute. Es entfallen der Widerspruch zu `--provider`, „a wiki is declared“,
    „not used by provider 'wiki'“, „only provider 'wiki' takes“, der unbekannte Provider,
    `with_author` und `_wiki_needs_repo`. Docstring entsprechend.
  - `_prepare_wiki(args, enrich_store)` ohne `cmd` und ohne den Zweig für eine Heimatwiki ohne
    `repo`; `_wiki_vocabulary` ohne den Zweig `wiki.repo is None`.
  - `main`: `--provider` in `sync` und `run` mit `choices=sorted(set(SINK_BUILDERS) - {"wiki"})`
    und dem Kommentar „a wiki needs its repo from a [[sink]]“.

- [ ] **Step 1: Die Zahl der Tests notieren** – `python3 -m pytest -q` → `N passed` (1190).

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_config.py
@pytest.mark.parametrize("line, message", [
    ("", "[[sink]] 'main' needs a provider; valid: hindsight, radar, wiki"),
    ('provider = "bogus"\n', "[[sink]] 'main': unknown provider 'bogus'; valid: hindsight, radar, wiki"),
    ("provider = 5\n", "[[sink]] 'main': unknown provider 5; valid: hindsight, radar, wiki"),
    ('provider = ["wiki"]\n',
     "[[sink]] 'main': unknown provider ['wiki']; valid: hindsight, radar, wiki"),
])
def test_every_sink_names_a_known_provider(tmp_path, line, message):
    # '[[sink]]\nname = "main"\n' + line + 'base_url = "http://x"\nbank = "k"\n' -> ConfigError,
    # str(exc) == message

@pytest.mark.parametrize("provider, keys, refused", [
    ("hindsight", 'repo = "w"\n', "repo"),
    ("hindsight", 'forge = "forgejo"\nweb_url = "https://h/o/r"\nbranch = "trunk"\n',
     "branch, forge, web_url"),
    ("hindsight", "home = true\nmaintain_pages = true\npush_attempts = 2\n",
     "home, maintain_pages, push_attempts"),
    ("hindsight", 'page_template = "p.md"\npromote_chats = 2\n', "page_template, promote_chats"),
    ("radar", "with_author = false\n", "with_author"),
    ("wiki", 'base_url = "http://x"\nbank = "k"\ntimeout = 60\n', "bank, base_url, timeout"),
    ("wiki", 'api_key = "t"\nasync_sources = []\n', "api_key, async_sources"),
])
def test_a_key_the_provider_does_not_take_is_an_error(tmp_path, provider, keys, refused):
    # table "s": provider, `repo = "w"` for the wiki, else base_url and bank, then `keys`
    # str(exc).startswith(f"[[sink]] 's': not taken by provider {provider!r}: {refused}; valid: ")
    # radar case in full: "[[sink]] 's': not taken by provider 'radar': with_author; valid:
    # api_key, approval, async_sources, bank, base_url, include_untagged, name, provider, tags,
    # timeout"

@pytest.mark.parametrize("line, key", [
    ("base_url = 5\n", "base_url"), ('bank = ["k"]\n', "bank"), ('bank = " "\n', "bank"),
    ('api_key = ""\n', "api_key"),
])
def test_base_url_bank_and_api_key_are_non_empty_strings(tmp_path, line, key):
    # '[[sink]]\nname = "s"\nprovider = "hindsight"\n' + line ->
    # str(exc) == f"[[sink]] 's': {key} must be a non-empty string"

def test_a_wiki_needs_repo(tmp_path):
    # '[[sink]]\nname = "wiki"\nprovider = "wiki"\n' -> "[[sink]] 'wiki': provider 'wiki' needs repo"

def test_provider_keys_match_the_registered_sinks():
    from spine.sink import SINK_BUILDERS
    assert set(SINK_PROVIDER_KEYS) == set(SINK_BUILDERS)
    assert {p for p, keys in SINK_PROVIDER_KEYS.items() if "with_author" in keys} == {
        "hindsight", "wiki"}

# tests/test_cli.py, first part
def test_cli_provider_flag_only_without_a_sink_table(tmp_path, monkeypatch, capsys):  # Focus 3
    # _ONE_SINK (hindsight); cli._build_sink records every build
    # for flag in ("hindsight", "radar"): main(["sync", "--config", cfg, "--provider", flag]) == 2
    #   lines == [f"sync: {ONLY}"] with ONLY = "--provider applies only without a [[sink]] in
    #   spine.toml (every [[sink]] names its provider)"; _runs(db)[0].details == {"error": that}
    # with a [[knowledge]] (BASE) and [enrich]: main(["run", "--enrich", "--config", cfg,
    #   "--provider", "hindsight"]) == 2; lines == [f"run: {ONLY}"]; the run record's details ==
    #   {"error": f"run: {ONLY}"} (no "ingest", no "enrich"); no event in the SSOT; no LLM call
    # nothing built in any of these
    # no [[sink]]: main(["sync", "--db", db, "--provider", "hindsight", "--bank", "k",
    #   "--base-url", "http://x"]) == 0 with a FakeSink
    # pytest.raises(SystemExit) on main(["sync", "--db", db, "--provider", "wiki"]): code 2,
    #   "invalid choice: 'wiki'" in capsys.readouterr().err

def test_cli_a_flag_still_fills_what_the_sink_leaves_open(tmp_path, monkeypatch, capsys):  # Focus 5
    # [[sink]] main: provider hindsight, base_url, no bank; cli._build_sink -> FakeSink(args.bank)
    # without --bank: rc 2, lines == ["sync: missing required sink config: bank (set [[sink]] in
    #   spine.toml or pass --bank)"]
    # with --bank k: rc 0, the built sink's namespace == "k"

@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["sync"]])
def test_cli_a_sink_config_error_stops_every_command(tmp_path, capsys, argv):
    # '[[sink]]\nname = "main"\nbase_url = "http://x"\nbank = "k"\n': rc 2, lines ==
    #   ["config error: [[sink]] 'main' needs a provider; valid: hindsight, radar, wiki"]
    # radar with with_author = true (and author): lines == ["config error: [[sink]] 'news': not
    #   taken by provider 'radar': with_author; valid: api_key, approval, async_sources, bank,
    #   base_url, include_untagged, name, provider, tags, timeout"]

# tests/test_cli.py, wiki part (uses _needs_git and _WIKI)
@_needs_git
def test_cli_override_flag_the_provider_does_not_take_is_an_error(tmp_path, capsys):  # Focus 2
    # init_repo(tmp_path / "wiki"); _WIKI alone: main(["sync", "--config", cfg, "--bank", "k",
    #   "--base-url", "http://x"]) == 2, lines == ["sink 'wiki': provider 'wiki' does not take
    #   --base-url, --bank"]
    # _WIKI + _ONE_SINK: ["sync", "--config", cfg, "--sink", "wiki", "--timeout", "60"] == 2,
    #   lines == ["sink 'wiki': provider 'wiki' does not take --timeout"]
    # commits(tmp_path / "wiki") is the same before and after (nothing written)
```

- [ ] **Step 3: Run to verify they fail**

Run: `python3 -m pytest -q tests/test_config.py tests/test_cli.py -k "provider or not_take or non_empty or needs_repo or fills or config_error"`
Expected: FAIL (kein Fehler beim Laden ohne `provider` oder mit `base_url = 5`; `--provider` füllt;
`run` liest vor dem Fehler ein; `--bank` an der Wiki mit der alten Meldung
`… not used by provider 'wiki'`).

- [ ] **Step 4: Implement** `config.py`, dann `cli.py` und `spine/sink/__init__.py` wie unter
  **Interfaces**. Ungenutzte Importe in `cli.py` streichen (`PAGE_RULE_KEYS`, `WIKI_FORGE_KEYS`,
  `WIKI_PATH_KEYS`, `AUTHOR_PROVIDERS`).

- [ ] **Step 5: Bestehende Tests nachziehen.** Gemeinsame Regel: Jede Tabelle bekommt ihren
  `provider`; ein Test, der eine Prüfung der CLI auf Schlüssel festhielt, wird zum Fall von
  `test_a_key_the_provider_does_not_take_is_an_error` oder fällt weg.
  - `tests/test_config.py`: `provider = "hindsight"` nachtragen in
    `test_author_approval_and_with_author_parse`, `test_approval_defaults_to_auto_and_author_to_none`,
    `test_approval_rejects_unknown_value`, `test_approval_must_be_a_string_value`,
    `test_with_author_must_be_a_boolean`, `test_with_author_without_top_level_author_is_an_error`,
    `test_manual_sink_with_its_own_provider_or_bank_loads`,
    `test_sink_key_that_lands_in_enrich_is_an_error`. Wiki-Schlüssel nur noch an
    `provider = "wiki"` mit `repo` in `test_wiki_sink_parses_repo_template_and_rules`,
    `test_wiki_page_keys_parse_and_anchor`, `test_wiki_rule_errors`, `test_wiki_page_rule_errors`,
    `test_home_and_push_attempts_are_checked`; deren Fälle „auf jedem Sink geprüft“ (Werte an einem
    Hindsight-Sink) werden `not taken by provider 'hindsight'` oder fallen weg.
    `test_forge_cross_checks_only_on_a_wiki` wird `test_forge_keys_belong_to_a_wiki`
    (Forge-Schlüssel an Hindsight: `not taken`). In `test_several_wiki_sinks_with_one_home`,
    `test_two_wiki_sinks_on_one_repo_are_refused`, `test_two_wiki_sinks_on_one_forge_branch_are_refused`
    und `test_home_wiki_without_wikis_is_none` wird der Sink ohne `provider`, der für „keine Wiki“
    stand, ein Hindsight-Sink ohne Wiki-Schlüssel; Fälle mit einer Wiki ohne `repo` fallen weg.
    `test_home_and_push_attempts_are_checked` verliert die Zeile mit `WIKI_FORGE_KEYS` und dem Satz
    „the CLI says“.
  - `tests/test_cli.py`: streichen `test_cli_with_author_on_a_radar_sink_is_an_error`,
    `test_cli_wiki_with_bank_or_hindsight_with_repo_is_an_error`,
    `test_cli_provider_flag_never_contradicts_the_config`, `test_provider_flag_cannot_add_a_second_wiki`,
    `test_cli_page_keys_on_another_provider_are_an_error`,
    `test_non_wiki_sinks_are_not_flagged_by_the_new_defaults` (samt seinem Fall `'my bank'`),
    `test_home_and_push_attempts_only_for_wiki` (ihre Fälle stehen jetzt in den Tests aus Step 2);
    `_OPEN_SINK` streichen, sobald unbenutzt.
    `test_cli_fan_out_sync_records_an_unresolvable_sink_and_counts_the_other`: der Sink `broken`
    wird `provider = "hindsight"` ohne `base_url`, sein Fehler
    `sync: missing required sink config: base-url (set [[sink]] in spine.toml or pass --base-url)`.
    `test_delete_does_not_need_the_home_repo` verliert den Teil „home wiki has no repo at all“,
    `test_a_broken_or_missing_home_repo_names_the_home` den Teil ohne `repo` (beides ist jetzt ein
    Fehler beim Laden).
  - `tests/test_cli_enrich.py`: `test_an_unreadable_side_wiki_leaves_out_only_its_vocabulary`
    verliert den Parameter `no repo`, `test_an_unreadable_home_wiki_still_stops_before_anything`
    den Fall ohne `repo`; in `test_enrich_with_a_missing_wiki_repo_is_rc2` erwartet der Fall ohne
    `repo` `config error: [[sink]] 'wiki': provider 'wiki' needs repo`, rc 2, kein LLM-Aufruf.
  - `tests/test_sink_wiki_home.py`: Import und Zeile `assert "wiki" in AUTHOR_PROVIDERS` streichen
    (gedeckt durch `test_provider_keys_match_the_registered_sinks`).

- [ ] **Step 6: Run to verify they pass**

Run: `python3 -m pytest -q tests/test_config.py tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_sink_wiki_home.py`
Expected: PASS

- [ ] **Step 7: Mutationen,** je einzeln, danach zurücknehmen:
  1. `"with_author"` aus der Menge von `hindsight` nehmen → `test_provider_keys_match_the_registered_sinks` FAIL.
  2. Den Aufruf von `_provider_flag_error` in `_cmd_run` herausnehmen → `test_cli_provider_flag_only_without_a_sink_table` FAIL (die Sätze `run` ingest/enrich).
  3. Die Flag-Prüfung in `_resolve_one_sink` herausnehmen → `test_cli_override_flag_the_provider_does_not_take_is_an_error` FAIL.
  4. In `_resolve_one_sink` das `--bank`-Flag übergehen (der Wert aus dem Sink) → `test_cli_a_flag_still_fills_what_the_sink_leaves_open` FAIL.
  5. Die Typprüfung für `bank` herausnehmen → `test_base_url_bank_and_api_key_are_non_empty_strings` FAIL.

- [ ] **Step 8: Docs**
  - `README.md`, Absatz nach dem Codeblock: Jeder `[[sink]]` nennt seinen `provider`; die
    Override-Flags (`--bank`, `--base-url`, `--api-key`, `--timeout`, `--tags`,
    `--include-untagged`) gehen seinen Schlüsseln vor; `--provider` gilt nur für den Lauf allein aus
    Flags oben (kein `[[sink]]` in `spine.toml`; Hindsight oder radar). Der Satz über „only fills a
    provider the `[[sink]]` leaves open“ entfällt. Zeile `spine/sink/`: „+ `AUTHOR_PROVIDERS` (…)“
    entfällt.
  - `docs/sinks.md`: Der Absatz „`--provider` only fills a provider …“ wird: Every `[[sink]]` names
    its `provider`; at load, `spine.toml` checks which keys it takes (`[[sink]] 'main': not taken
    by provider 'hindsight': repo; valid: …`, rc 2), and that `base_url`, `bank`, `api_key` are
    non-empty strings. `--provider` is for a sync from flags alone; next to a `[[sink]]` it is an
    error (die Meldung; bei `run` vor dem Einlesen). The other override flags still patch the sink
    they target; one its provider does not take is an error (`sink 'wiki': provider 'wiki' does
    not take --bank`). `with_author`: „anywhere else it is a config error“.
  - `docs/wiki.md`, Liste unter dem ersten Beispiel: `repo` ist Pflicht (`[[sink]] 'wiki':
    provider 'wiki' needs repo` beim Laden); ein Schlüssel, den die Wiki nicht nimmt, und ein
    Wiki-Schlüssel an einem anderen Provider sind Fehler beim Laden (`not taken by provider …`);
    `--base-url`, `--bank`, `--api-key` und `--timeout` an einer Wiki: `sink 'wiki': provider
    'wiki' does not take --bank`, rc 2. Abschnitt „The vocabulary for the enrichment“: „A home wiki
    without `repo`, …“ verliert „without `repo`“, und „Another wiki that cannot be read for one of
    these reasons“ gilt nur noch für ein fehlendes oder falsches Repo und kaputte Dateien; ein
    `[[sink]]` ohne `repo` ist ein Fehler beim Laden.
  - `docs/architecture.md`: „The CLI resolves a wiki `[[sink]]` by its own keys (`repo` required;
    … refused; …)“ → `spine.toml` has checked a wiki's keys when it is loaded (`repo` required,
    only the wiki's keys); der Rest des Satzes (Vorgaben, `_prepare_wiki`) bleibt bis Task 4.
    „`with_author` on a provider outside `AUTHOR_PROVIDERS` (the radar) is an error (rc 2)“ → „is a
    config error: only Hindsight and the wiki take the key“.
  - `docs/extending.md`, „Adding a Sink“: `AUTHOR_PROVIDERS` aus dem Registry-Beispiel und dem Satz
    danach streichen; der Absatz „The CLI requires `provider`, `base_url` and `bank` …“ wird:
    Register the provider's keys in `SINK_PROVIDER_KEYS` (`spine/config.py`): the keys it takes
    beside the common ones (`name`, `provider`, `tags`, `include_untagged`, `approval`), and
    `with_author` only if its builder hands the author on; `_SINK_KEYS` follows from it, and a test
    holds the table equal to `SINK_BUILDERS`. A key of its own needs a `SinkConfig` field (None when
    absent) and its check in `_parse_sink`. A provider without banks still takes `bank` as its
    `namespace` (bleibt). „The CLI `--provider` choices come from this dict automatically“ → „…
    from this dict (all but the wiki, which needs a `[[sink]]`)“.
  - `spine.toml.example`: im Kommentar über `[[sink]]` `--provider` aus der Liste der
    Override-Flags nehmen und sagen: every `[[sink]]` names its provider; `--provider` only without
    a `[[sink]]`. Prüfen, dass jeder (auch auskommentierte) `[[sink]]` einen `provider` hat.

- [ ] **Step 9: Nachsuchen**

Run: `git grep -n -e AUTHOR_PROVIDERS -e _wiki_needs_repo -e _NEEDS_REPO -e "only provider 'wiki' takes" -e "not used by provider" -e "contradicts it" -e "a wiki is declared" -e "only fills a provider" -- spine tests README.md ':(glob)docs/*.md' spine.toml.example`
Expected: keine Ausgabe

- [ ] **Step 10: Ganze Suite grün, Commit**
  `refactor(config)!: every [[sink]] names its provider; keys checked per provider at load`
  (`git add spine/config.py spine/cli.py spine/sink/__init__.py tests/test_config.py tests/test_cli.py tests/test_cli_enrich.py tests/test_sink_wiki_home.py README.md docs/sinks.md docs/wiki.md docs/architecture.md docs/extending.md spine.toml.example`)

---

### Task 2: „Kann löschen?“ ohne einen Sink zu bauen (R3, schlafender Fehler)

**Files:**
- Modify: `spine/sink/__init__.py` (`DELETING_PROVIDERS`, `__all__`), `spine/cli.py`
  (`_untouched_deleting_sinks`, sein Aufruf in `_cmd_delete`)
- Test: `tests/test_cli.py` (Abschnitt „several wikis“), `tests/test_delete.py`
- Docs: `docs/deleting.md`, `README.md` (Zeile `spine/sink/`), `docs/extending.md` („Optional:
  delete documents“)

**Interfaces:**
- Consumes: Task 1 (jeder `[[sink]]` hat einen `provider`).
- Produces:
  - `spine.sink.DELETING_PROVIDERS = frozenset({"hindsight", "wiki"})` mit dem Kommentar: the
    providers whose sink can delete a chat (`delete`); `spine delete --sink` names those it did
    not touch without building them. In `__all__`.
  - `_untouched_deleting_sinks(cfg: Config, touched: set[str]) -> list[str]`: die Namen der Sinks
    aus `cfg.sinks` außerhalb `touched` mit `provider in DELETING_PROVIDERS`, in der Reihenfolge von
    `spine.toml`. Kein Resolver, kein Bau, keine Flags.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_cli.py, nach test_delete_does_not_need_the_home_repo
@_needs_git
def test_delete_with_sink_builds_only_the_sinks_it_targets(tmp_path, monkeypatch, capsys):
    """`spine delete --sink team` builds the team wiki alone. The sinks it names as not touched
    are known by their provider; a build would get the values of the sink built before it (the
    home wiki as `team`, copying from itself)."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    assert main(["sync", "--config", str(cfg)]) == 0
    built = _capture_builds(monkeypatch)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 0
    assert list(built) == ["team"]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "not touched: own — re-run without --sink to delete there too")

# tests/test_delete.py
def test_deleting_providers_are_the_sinks_that_can_delete():
    # classes = {"hindsight": HindsightSink, "radar": RadarSink, "wiki": WikiSink}
    # set(classes) == set(SINK_BUILDERS)
    # DELETING_PROVIDERS == {p for p, cls in classes.items() if hasattr(cls, "delete")}
```

- [ ] **Step 3: Run to verify they fail**

Run: `python3 -m pytest -q tests/test_cli.py tests/test_delete.py -k "builds_only or deleting_providers"`
Expected: FAIL (`['team', 'own'] == ['team']`; `ImportError: cannot import name 'DELETING_PROVIDERS'`)

- [ ] **Step 4: Implement** wie unter **Interfaces**; `_cmd_delete` ruft
  `_untouched_deleting_sinks(cfg, {name for name, _ in sinks})`.

- [ ] **Step 5: Run to verify they pass** – `python3 -m pytest -q tests/test_cli.py tests/test_delete.py` → PASS
  (auch `test_cli_delete_with_sink_names_the_deleting_sinks_it_did_not_touch`: der radar fehlt
  jetzt über `DELETING_PROVIDERS` statt über seine Attrappe).

- [ ] **Step 6: Mutation** – `"radar"` in `DELETING_PROVIDERS` aufnehmen →
  `test_deleting_providers_are_the_sinks_that_can_delete` und
  `test_cli_delete_with_sink_names_the_deleting_sinks_it_did_not_touch` FAIL; zurücknehmen.

- [ ] **Step 7: Docs.** `docs/deleting.md`: Die nicht berührten Sinks werden nach ihrem Provider
  genannt (die, die löschen können), keiner wird dafür gebaut. README, Zeile `spine/sink/`:
  `__init__.py` = `SINK_BUILDERS` + `DELETING_PROVIDERS`. `docs/extending.md`, „Optional: delete
  documents“: den Provider auch in `DELETING_PROVIDERS` eintragen (ein Test prüft es).

- [ ] **Step 8: Ganze Suite grün, Commit**
  `fix(cli): name the sinks a delete did not touch without building them`
  (`git add spine/sink/__init__.py spine/cli.py tests/test_cli.py tests/test_delete.py docs/deleting.md README.md docs/extending.md`)

---

### Task 3: Die Wiki-Vorbereitung gibt die Schlüsselwortargumente zurück (R3, Teil 1)

**Files:**
- Modify: `spine/cli.py` (`_prepare_wiki_forge`, `_prepare_wiki`, `_build_sink`, `_runner_for`,
  `_cmd_wiki`, `_cmd_delete`, `_show_chat`), `spine/sink/__init__.py` (`_WIKI_PREPARED` weg,
  `_no_enrichment`, `_build_wiki`, die Builder), `spine/sink/wiki.py` (`enrichment_of`)
- Test: `tests/test_cli.py`, `tests/test_cli_enrich.py`, `tests/test_cli_approvals.py`,
  `tests/test_sink_radar.py`, `tests/test_sink_hindsight.py`, `tests/test_sink_wiki_home.py`,
  `tests/test_sink_wiki_remote.py`
- Docs: `docs/extending.md` (Registry-Beispiel), `docs/architecture.md` (Satz zu `_prepare_wiki`)

**Interfaces:**
- Consumes: Task 1 (`_prepare_wiki(args, enrich_store)` ohne `cmd`), Task 2.
- Produces:
  - `_prepare_wiki_forge(args) -> tuple[dict | None, str | None]`: `({}, None)` ohne Forge, sonst
    `({"forge": Forge, "token": str | None, "token_source": str}, None)`; Fehler wie heute.
    Schreibt nichts auf `args`.
  - `_prepare_wiki(args, enrich_store) -> tuple[dict | None, str | None]`: das Ergebnis von
    `_prepare_wiki_forge` plus `"enrichment_of": enrich_store.get`, `"progress": print`; für die
    Heimatwiki `"chat_template"`; mit `maintain_pages` `"page_template"`, `"page_prompt"`,
    `"split_prompt"` (die letzte Spalte der Tabelle aus Stufe 2 nennt jetzt das Schlüsselwort von
    `WikiSink` statt eines Attributs von `args`); mit `maintain_pages` und `[enrich]` `"client"`,
    `"language"`, `"chars_per_token"`. Jeder Schlüssel ist ein Schlüsselwort von `WikiSink` (bis
    Task 7). Schreibt nichts auf `args`; die Rücksetz-Schleife entfällt.
  - `_build_sink(args, prepared: dict)` → `SINK_BUILDERS[args.provider](args, prepared)`.
  - In `spine/sink/__init__.py`: Builder `(args, prepared)`; Hindsight und radar übergehen
    `prepared` (immer `{}`); `_WIKI_PREPARED` entfällt; `_no_enrichment(document_id: str) -> None`
    (the lookup of a wiki built to delete only); `_build_wiki(args, prepared: dict) -> WikiSink`
    nimmt `repo`, `wiki_rules`, `page_rules`, `sink_name` (als `name`), `branch`, `mode`,
    `maintain_pages`, `push_attempts`, `home_repo` (als `home`) und `author` von `args` (der
    Resolver setzt sie für jeden Sink) und den Rest aus
    `{"enrichment_of": _no_enrichment} | prepared`. Task 4 schreibt den Rumpf neu.
  - `WikiSink.enrichment_of` ist ein öffentliches Attribut (statt `_enrichment_of`, drei Stellen in
    `spine/sink/wiki.py`); `_show_chat` fragt `runner.sink.enrichment_of(args.show)`.
  - `_runner_for`, `_cmd_wiki`, `_cmd_delete`: `prepared = {}`, für eine Wiki aus
    `_prepare_wiki`/`_prepare_wiki_forge`, dann `_build_sink(args, prepared)`.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Einen bestehenden Test schärfen** – `test_push_attempts_reaches_each_wiki` bekommt:

```python
    assert built["wiki"]._forge is not None and built["team"]._forge is None
```

Run: `python3 -m pytest -q tests/test_cli.py -k push_attempts_reaches_each_wiki` → PASS (heute
richtig: `_prepare_wiki_forge` setzt `wiki_forge` für jede Wiki).

- [ ] **Step 3: Umbauen** wie unter **Interfaces**.

- [ ] **Step 4: Die Attrappen nachziehen** (BSD-sed, macOS):

```bash
sed -i '' -e 's/lambda args: /lambda args, prepared: /g' \
    -e 's/def fake_build(args):/def fake_build(args, prepared):/' \
    -e 's/def build(args):/def build(args, prepared):/' \
    -e 's/def _boom(args):/def _boom(args, prepared):/' \
    -e 's/real_build(args)/real_build(args, prepared)/g' \
    tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py
```

  (BSD-sed kennt in einfachen Ausdrücken kein `\|`, daher je Name ein `-e`.) Die Aufrufe
  `SINK_BUILDERS[args.provider](args)` in `tests/test_cli.py` von Hand auf `(args, prepared)`.
  Danach prüfen, dass jedes `lambda args, prepared:` eine Attrappe von `_build_sink` ist (keine
  andere Naht nimmt `args`). Die vier Builder-Tests mit `Namespace` bekommen `{}` als zweites
  Argument; in `test_sink_wiki_home.py` (`test_the_builder_hands_home_and_author_to_the_wiki`)
  wandert `enrichment_of` in `prepared`, `wiki_home` wird `home_repo`, und der `Namespace` trägt
  `sink_name`, `branch`, `mode`, `maintain_pages`, `push_attempts`, `home_repo`, `author`; ebenso
  in `test_push_attempts_bounds_the_loop` (`push_attempts=0` statt `wiki_push_attempts=0`).
  `_capture_builds` reicht `prepared` durch.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python3 -m pytest -q tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_sink_radar.py tests/test_sink_hindsight.py tests/test_sink_wiki_home.py tests/test_sink_wiki_remote.py`
Expected: PASS

- [ ] **Step 6: Mutation** – in `_runner_for` `prepared` über die Sinks teilen (ein Modul-dict
  `_LAST`, `_LAST.update(prepared)` und `prepared = _LAST`) → `test_push_attempts_reaches_each_wiki`
  FAIL (die Team-Wiki bekommt die Forge der Heimatwiki); zurücknehmen.

- [ ] **Step 7: Nachsuchen**

Run: `git grep -n -E -e _WIKI_PREPARED -e 'args\.wiki_(forge|token|branch|mode|name|maintain_pages|push_attempts|home|client|language|chars_per_token|progress)' -e '"wiki_(forge|token|branch|mode|name|maintain_pages|push_attempts|home|client|language|chars_per_token|progress)"' -e '(wiki_home|wiki_push_attempts)=' -e '(chat_template|page_template|page_prompt|split_prompt)_text' -e 'args\.enrichment_of' -e '\._enrichment_of' -- spine tests docs/architecture.md docs/extending.md`
Expected: keine Ausgabe (vorher rund 30 Treffer; `_prepare_wiki_forge`, `args.wiki_rules` und
`test_wiki_forge_keys_*` fallen nicht unter die Muster).

- [ ] **Step 8: Docs.** `docs/extending.md`, Registry-Beispiel: Builder nehmen `(args, prepared)`;
  `prepared` ist leer außer bei der Wiki, deren Vorbereitung die Texte, den LLM-Client, die Forge
  mit Token und den Fortschritt liefert. `docs/architecture.md`: Wo `cli._prepare_wiki` steht,
  sagen, dass es die Schlüsselwortargumente des Sinks zurückgibt.

- [ ] **Step 9: Ganze Suite grün, Commit**
  `refactor(cli): the wiki preparation returns the builder's keywords instead of args`
  (`git add spine/cli.py spine/sink/__init__.py spine/sink/wiki.py tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_sink_radar.py tests/test_sink_hindsight.py tests/test_sink_wiki_home.py tests/test_sink_wiki_remote.py docs/extending.md docs/architecture.md`)

---

### Task 4: `ResolvedSink` statt `args`; Vorgaben nur in den Konstruktoren (R3, Teil 2)

**Files:**
- Modify: `spine/sink/__init__.py` (`ResolvedSink`, `_given`, Builder), `spine/sink/base.py`
  (Docstring `Sink`), `spine/sink/wiki.py` (`branch=DEFAULT_BRANCH`), `spine/wiki/forge.py`
  (`DEFAULT_BRANCH`), `spine/config.py` (`_check_wikis`, Kommentare an `SinkConfig`),
  `spine/cli.py` (`SinkFlags`, `_sink_flags`, `_provider_flag_error`, `_select_sinks`,
  `_resolve_one_sink`, `_prepare_wiki_forge`, `_prepare_wiki`, neu `_sink_for`, `_runner_for`,
  `_pull` statt `_pull_wiki`, `_preconditions_for`, `_area_list`, `_wiki_sink`, `_print_finish`,
  `_cmd_sync`, `_cmd_run`, `_cmd_wiki`, `_cmd_delete`, `_with_manual_sink`, `_reject`,
  `_enrich_setup`; `_sink_flag_snapshot` löschen)
- Test: `tests/test_cli.py`, `tests/test_cli_enrich.py`, `tests/test_cli_approvals.py`,
  `tests/test_sink_radar.py`, `tests/test_sink_hindsight.py`, `tests/test_sink_wiki_home.py`,
  `tests/test_sink_wiki_remote.py`
- Docs: `docs/extending.md`, `docs/architecture.md`, `README.md` (Zeile `spine/sink/`)

**Interfaces:**
- Consumes: Task 3 (`prepared`), Task 1 (`SINK_PROVIDER_KEYS`, `_provider_flag_error`).
- Produces (`spine/wiki/forge.py`): `DEFAULT_BRANCH = "main"` – the forge branch a wiki pulls and
  publishes when its `[[sink]]` names none. `WikiSink(branch: str = DEFAULT_BRANCH)`;
  `_check_wikis` vergleicht `wiki.branch or DEFAULT_BRANCH`.
- Produces (`spine/sink/__init__.py`):

```python
@dataclass(frozen=True)
class ResolvedSink:
    """One sink as a command builds it. `config` is its [[sink]] with the override flags applied
    (flag > file; for the sink of the flags path, SinkConfig(name="(flags)") with them), and every
    value of the sink is read from there: None where neither gives one, so the constructor's
    default holds. `author` is the top-level author for a with_author sink, else None; `home` is
    the home wiki's [[sink]] for another wiki (§5.5.5), else None."""
    config: SinkConfig
    author: str | None = None
    home: SinkConfig | None = None


def _given(**values) -> dict:
    """The keyword arguments that have a value; None leaves the constructor's default."""
    return {key: value for key, value in values.items() if value is not None}
```

  - Builder `(resolved: ResolvedSink, prepared: dict)`: Hindsight
    `HindsightSink(c.base_url, c.bank, **_given(api_key=c.api_key, timeout=c.timeout,
    author=resolved.author))`, radar ebenso ohne `author`; `_build_wiki` nimmt `repo`,
    `wiki_rules`, `page_rules`, `name` aus `c = resolved.config`, `home=resolved.home.repo` (oder
    None), `author=resolved.author`, `**_given(branch=c.branch, mode=c.mode,
    maintain_pages=c.maintain_pages, push_attempts=c.push_attempts)` und
    `**({"enrichment_of": _no_enrichment} | prepared)`. `ResolvedSink` in `__all__`.
- Produces (`spine/cli.py`):
  - `@dataclass(frozen=True) class SinkFlags`: `provider: str | None = None`,
    `base_url: str | None = None`, `bank: str | None = None`, `api_key: str | None = None`,
    `timeout: float | None = None`, `tags: tuple[str, ...] | None = None`,
    `include_untagged: bool = False` – die Sink-Flags von `sync`/`run`, wie geparst.
    `_sink_flags(args) -> SinkFlags` liest jedes Feld mit `getattr(args, name, default)` (`tags` als
    Tupel); ein Befehl ohne diese Flags bekommt ein leeres `SinkFlags` (Task 5 ändert das).
  - `_SINK_OVERRIDE_FLAGS` (Feld → Label, ohne `provider`) und `_flag_given` bleiben;
    `_provider_flag_error(cfg: Config | None, flags: SinkFlags, cmd: str) -> str | None`.
  - `_select_sinks(cfg: Config | None, flags: SinkFlags, name: str | None, cmd: str) ->
    tuple[list[SinkConfig], str | None]`: Meldungen wie bisher, aber zurückgegeben, nicht
    gedruckt; die Aufrufer rufen `_error`.
  - `_resolve_one_sink(cfg: Config | None, sink: SinkConfig, flags: SinkFlags, cmd: str) ->
    tuple[ResolvedSink | None, str | None]`: `config = dataclasses.replace(sink, …)` mit den
    gegebenen Flags (`provider` nur auf dem Lauf aus Flags; `tags` aus dem Flag, sonst aus dem
    Sink; `include_untagged` aus Flag oder Sink); `author = cfg.author if config.with_author else
    None`; `home = home_wiki(cfg)` für eine Wiki, die nicht selbst die Heimatwiki ist. Keine
    Vorgaben. Meldungen wörtlich wie nach Task 1 (Task 5 vereinheitlicht sie).
  - `_prepare_wiki_forge(resolved: ResolvedSink) -> tuple[dict | None, str | None]` und
    `_prepare_wiki(resolved: ResolvedSink, enrich: EnrichConfig | None, enrich_store: EnrichStore)
    -> tuple[dict | None, str | None]`: wie in Task 3, aus `resolved.config` und `resolved.home`;
    `maintain_pages` als `resolved.config.maintain_pages is not False`.
  - `_sink_for(cfg, sink: SinkConfig, flags: SinkFlags, *, enrich_store: EnrichStore | None = None,
    cmd: str = "sync") -> tuple[ResolvedSink | None, object | None, str | None]`: auflösen, eine
    Wiki vorbereiten (mit `enrich_store` ganz: `sync`, die Freigabe-Befehle, `spine wiki`; ohne nur
    die Forge: `delete`), `_build_sink(resolved, prepared)`.
  - `_build_sink(resolved: ResolvedSink, prepared: dict)` → `SINK_BUILDERS[provider](resolved,
    prepared)`.
  - `_runner_for(cfg, sink, flags, *, log, cursor, enrich_store, approval_store, area_list,
    area_error, progress=None, cmd="sync") -> tuple[ResolvedSink | None, SinkRunner | None,
    str | None]`: auf `_sink_for`, Werte des Runners aus `resolved.config`.
  - `_pull(name: str, sink) -> str | None`: `getattr(sink, "pull", None)`; ohne `pull` nichts.
    `_cmd_sync`, `_cmd_wiki`, `_cmd_delete` (jeder Sink statt der Liste `wikis`) und `_reject`
    rufen es für jeden Sink.
  - `_preconditions_for(resolved, sink, log, enrich_store, enrich, *, area_list, area_error)`,
    `_area_list(enrich: EnrichConfig | None)`, `_wiki_sink(cfg, name: str | None)`.
  - `_cmd_wiki` prüft `sink_cfg.maintain_pages is False` vor `_sink_for` (Meldung wie heute).
  - `_print_finish(details: dict, branch: str | None = None) -> bool`; die NOTE nennt
    `branch or DEFAULT_BRANCH`; die Aufrufer geben `resolved.config.branch`.
  - Docstring `Sink` (`spine/sink/base.py`): ein optionaler Haken `pull() -> str`, den die CLI vor
    jedem schreibenden Schritt aufruft (WikiSink: den Zweig seiner Forge holen; ein
    `WikiRepoError` ist der Fehler des Sinks).

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the tests** – gegen die Naht von Task 3 (`_build_sink(args, prepared)`);
  Step 5 stellt sie mit den übrigen Attrappen per `sed` um.

```python
# tests/test_cli.py, wiki part (uses _wiki_ssot and _WIKI)
@_needs_git
def test_a_command_leaves_args_as_parsed(tmp_path, monkeypatch):           # Review Focus 1
    """The sink settings never travel on the argparse namespace: a sync over a Hindsight sink
    and a wiki, and a delete, end with args exactly as the parser left it (same keys, same
    values), plus _config and _run_details."""
    # wrap cli._run_recorded: before = {k: v for k, v in vars(args).items() if k != "_run_details"}
    #   (a copy); after args.func, the same dict again; keep (before, after)
    # setup: _wiki_ssot, init_repo("wiki"), _WIKI + _ONE_SINK + [enrich] (_enrich_block);
    #   cli._build_sink: lambda args, prepared: FakeSink() if args.provider == "hindsight"
    #   else real_build(args, prepared)
    # main(["sync", ...]) == 0; main(["delete", doc, "--config", ...]) == 2 (the preview)
    # for before, after in seen: after == before   (sync parses provider/bank/... as None; a
    #   resolver that writes them back changes values, not keys)

# tests/test_cli.py, first part ("multi-sink fan-out")
def test_each_sink_is_built_from_its_own_values_only(tmp_path, monkeypatch):   # Review Focus 1
    # author = "Ada Example"; [[sink]] a: hindsight, base_url http://a, bank a, api_key "ka",
    #   timeout = 5, with_author = true; [[sink]] b: radar, base_url http://b, bank b
    # cli._build_sink: def build(args, prepared): built[args.sink_name] =
    #   SINK_BUILDERS[args.provider](args, prepared); return FakeSink(args.bank)
    # main(["sync", "--config", ...]) == 0
    # (a._timeout, a._api_key, a._author) == (5.0, "ka", "Ada Example")
    # (b._timeout, b._api_key) == (120.0, None)
```

Run: `python3 -m pytest -q tests/test_cli.py -k "leaves_args or own_values"`
Expected: `test_a_command_leaves_args_as_parsed` FAIL (der Resolver schreibt `provider`, `bank`, …
um und legt rund 20 neue Attribute an), `test_each_sink_is_built_from_its_own_values_only` PASS
(heute richtig; Mutation in Step 8).

- [ ] **Step 3: `ResolvedSink`, `_given`, die Builder, `DEFAULT_BRANCH`** wie unter **Interfaces**.

- [ ] **Step 4: Die CLI umbauen** wie unter **Interfaces**: zuerst `SinkFlags`,
  `_provider_flag_error`, `_select_sinks`, `_resolve_one_sink`; dann die Vorbereitung,
  `_sink_for`, `_runner_for`, `_pull`; zuletzt die Befehle. Keine Zuweisung an `args` außer
  `_cmd_run` (`path`, `source`) und `main` (`_config`, `_run_details`).

- [ ] **Step 5: Tests nachziehen**
  - Attrappen (BSD-sed), danach von Hand prüfen:

```bash
sed -i '' -e 's/lambda args, prepared: /lambda resolved, prepared: /g' \
    -e 's/def fake_build(args, prepared):/def fake_build(resolved, prepared):/' \
    -e 's/def build(args, prepared):/def build(resolved, prepared):/' \
    -e 's/def _boom(args, prepared):/def _boom(resolved, prepared):/' \
    -e 's/(args, prepared)/(resolved, prepared)/g' \
    -e 's/args\.sink_name/resolved.config.name/g' -e 's/args\.bank/resolved.config.bank/g' \
    -e 's/args\.provider/resolved.config.provider/g' -e 's/args\.base_url/resolved.config.base_url/g' \
    -e 's/args\.api_key/resolved.config.api_key/g' -e 's/args\.author/resolved.author/g' \
    tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py
```

  (Damit wird auch `SINK_BUILDERS[args.provider](args, prepared)` zu
  `SINK_BUILDERS[resolved.config.provider](resolved, prepared)`.) Danach jeden Treffer von `args.`
  in diesen drei Dateien ansehen: Außerhalb der Attrappen darf keiner geändert worden sein (der
  Wrapper in `test_a_command_leaves_args_as_parsed` liest `vars(args)` und bleibt).
  - Die vier Builder-Tests bauen `ResolvedSink(SinkConfig(name=…, provider=…, …), author=…)` statt
    eines `Namespace`; in `test_sink_wiki_home.py` steht die Heimatwiki als
    `home=SinkConfig(name="own", provider="wiki", repo=str(wikis.team_repo))`.
  - Der Helfer `_pre` baut `ResolvedSink(SinkConfig(name="s", provider="hindsight",
    tags=tuple(tags)))` und ruft `cli._preconditions_for(resolved, sink, log, store,
    cfg.enrich if cfg else None, …)` mit `cli._area_list(cfg.enrich if cfg else None)`.
  - `test_print_finish_shows_what_publish_returned`: ein Fall mit `branch=None` →
    `NOTE: push to main refused …`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python3 -m pytest -q tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_config.py tests/test_sink_radar.py tests/test_sink_hindsight.py tests/test_sink_wiki_home.py tests/test_sink_wiki_remote.py tests/test_sink_wiki.py`
Expected: PASS

- [ ] **Step 7: Nachsuchen**

Run: `git grep -n -E 'args\.[a-z_]+ *= ' -- spine/cli.py`
Expected: genau vier Zeilen: `args.path = None` und `args.source = None` in `_cmd_run`,
`args._config = …` und `args._run_details = {}` in `main`.

Run: `git grep -n -e _sink_flag_snapshot -e '120\.0' -e '"direct_write"' -e 'else 3' -- spine/cli.py spine/sink/__init__.py`
Expected: keine Ausgabe. `git grep -n '"main"' -- spine/cli.py spine/config.py spine/sink/` zeigt
keine Vorgabe mehr (der Wert steht nur in `DEFAULT_BRANCH`, `spine/wiki/forge.py`).

- [ ] **Step 8: Mutationen,** je einzeln, danach zurücknehmen:
  1. In `_cmd_sync` nach `_runner_for` `args.provider = resolved.config.provider` einfügen →
     `test_a_command_leaves_args_as_parsed` FAIL (der Wert von `provider` ändert sich).
  2. In `_sink_for` das erste `ResolvedSink` eines Befehls in einer Modul-Variable merken und für
     jeden späteren Sink nehmen → `test_each_sink_is_built_from_its_own_values_only` FAIL (`b` wird
     als `a` gebaut).
  3. `DEFAULT_BRANCH = "trunk"` → `test_two_wiki_sinks_on_one_forge_branch_are_refused` (ein
     `branch = "main"` neben einem ohne) FAIL.

- [ ] **Step 9: Docs**
  - `docs/extending.md`, Registry: Builder nehmen `(resolved: ResolvedSink, prepared: dict)`;
    `resolved.config` ist der `[[sink]]` mit den Override-Flags, `None` für nicht Angegebenes, und
    der Konstruktor hält die Vorgabe (`_given`); `resolved.author` ersetzt `args.author`. Der Satz
    über Flags eines Providers: in `SinkFlags`, `_SINK_OVERRIDE_FLAGS` und die Subparser von `sync`
    und `run`. In der Liste der optionalen Haken (neben „Optional: delete documents“) einen Absatz
    „Optional: pull before writing“: `pull() -> str`, vor jedem schreibenden Befehl aufgerufen
    (die Wiki holt den Zweig ihrer Forge), ein `WikiRepoError` ist der Fehler des Sinks.
  - `docs/architecture.md`: die Vorgaben einer Wiki stehen in `WikiSink` (`DEFAULT_BRANCH`,
    `direct_write`, `maintain_pages`, `push_attempts = 3`), nicht in der CLI; „calls `pull()`
    first (`cli._pull_wiki`)“ → „calls the sink's `pull()` hook first (`cli._pull`, every sink that
    has one: the wiki)“.
  - `README.md`, Zeile `spine/sink/`: `__init__.py` = `SINK_BUILDERS` (each builder takes a
    `ResolvedSink` and the wiki's prepared keywords) + `DELETING_PROVIDERS`.

- [ ] **Step 10: Ganze Suite grün, Commit**
  `refactor(cli): sinks resolve to ResolvedSink, args keeps the flags; defaults in the constructors`
  (`git add spine/cli.py spine/config.py spine/sink/__init__.py spine/sink/base.py spine/sink/wiki.py spine/wiki/forge.py tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_sink_radar.py tests/test_sink_hindsight.py tests/test_sink_wiki_home.py tests/test_sink_wiki_remote.py docs/extending.md docs/architecture.md README.md`)

---

### Task 5: Fehlermeldungen je Sink in einem Stil (Review §3)

**Files:**
- Modify: `spine/cli.py` (`_sink_flags`, `_resolve_one_sink`, `_sink_for`, `_runner_for` und ihre
  Aufrufer)
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 4 (`SinkFlags`, `_resolve_one_sink(cfg, sink, flags, cmd)`).
- Produces:
  - `_sink_flags(args) -> SinkFlags | None`: None für einen Befehl ohne die Sink-Flags
    (`not hasattr(args, "bank")`: `delete`, `approvals`, `approve`, `reject`, `wiki`).
    `_resolve_one_sink`, `_sink_for`, `_runner_for` nehmen `flags: SinkFlags | None` (None wie ein
    leeres `SinkFlags`) und kein `cmd` mehr.
  - Die zwei Meldungen des Resolvers mit Präfix des Befehls werden:
    - fehlende Werte: `f"sink {name!r}: missing {', '.join(keys)} (set in [[sink]]{hint})"`,
      `keys` aus `provider`, `base_url`, `bank` (die letzten beiden nicht bei einer Wiki); `hint` =
      `f" or pass {', '.join(labels)}"` (`--provider`, `--base-url`, `--bank`) nur mit Flags, sonst
      leer. Beispiele: `sink 'main': missing bank (set in [[sink]] or pass --bank)`,
      `sink 'main': missing bank (set in [[sink]])` (bei `delete`),
      `sink '(flags)': missing provider, base_url, bank (set in [[sink]] or pass --provider,
      --base-url, --bank)`;
    - die Routing-Regel: `f"sink {name!r}: {exc}"`.
  - Unverändert: die Meldungen der Auswahl (`sync: …`, `run: --provider …`), `_enrich_setup`
    (`enrich: sink '…': …`) und `_with_manual_sink` (`approvals: sink '…' has approval = "auto"…`).

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the failing test**

```python
# tests/test_cli.py, first part
def test_a_missing_value_names_the_flags_only_where_the_command_has_them(tmp_path, monkeypatch,
                                                                         capsys):
    # [[sink]] main: provider hindsight, base_url, no bank
    # main(["sync", "--config", cfg]) == 2;
    #   lines == ["sink 'main': missing bank (set in [[sink]] or pass --bank)"]
    # main(["delete", doc, "--config", cfg]) == 2 (doc ingested first);
    #   lines == ["sink 'main': missing bank (set in [[sink]])"]
    # no [[sink]]: main(["sync", "--db", db, "--provider", "hindsight", "--bank", "k",
    #   "--base-url", "http://x", "--include-untagged"]) == 2; lines == ["sink '(flags)': [[sink]]
    #   include_untagged = true needs a non-empty `tags` filter"]
```

Run: `python3 -m pytest -q tests/test_cli.py -k names_the_flags_only`
Expected: FAIL (`sync: missing required sink config: …`, `delete: … pass --bank`)

- [ ] **Step 3: Implement** wie unter **Interfaces**.

- [ ] **Step 4: Tests nachziehen:** `test_cli_failed_command_is_recorded_with_rc_2` (der Eintrag
  `sinks["(flags)"]["error"]` wird `sink '(flags)': missing provider, base_url, bank (set in
  [[sink]] or pass --provider, --base-url, --bank)`),
  `test_cli_fan_out_sync_records_an_unresolvable_sink_and_counts_the_other`,
  `test_cli_a_flag_still_fills_what_the_sink_leaves_open`; danach
  `git grep -n -e "missing required sink config" -e 'sync: .*include_untagged = true needs' -- spine tests`
  → keine Ausgabe.

- [ ] **Step 5: Run to verify they pass** – `python3 -m pytest -q tests/test_cli.py tests/test_cli_approvals.py tests/test_cli_enrich.py` → PASS

- [ ] **Step 6: Mutation** – den Hinweis immer anhängen (auch ohne Flags) → der Fall `delete` FAIL;
  zurücknehmen.

- [ ] **Step 7: Docs** – keine Doku nennt die beiden Meldungen (geprüft:
  `git grep -n "missing required" -- README.md ':(glob)docs/*.md'` → keine Ausgabe).

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor(cli): one style for a sink's errors; the flag hint only where the command has flags`
  (`git add spine/cli.py tests/test_cli.py`)

---

### Task 6: Die Sink-Verdrahtung in `spine/wiring.py`; `add_sink_flags`; `test_cli_wiki.py` (R4)

**Files:**
- Create: `spine/wiring.py`, `tests/test_cli_wiki.py`
- Modify: `spine/cli.py`, `tests/test_cli.py`, `tests/test_cli_enrich.py`,
  `tests/test_cli_approvals.py`
- Docs: `README.md` (neue Zeile `spine/wiring.py`), `docs/architecture.md`, `docs/extending.md`

**Interfaces:**
- Consumes: Task 4 und 5 (alle Funktionen nehmen `cfg`, `SinkFlags | None`, `ResolvedSink`, nicht
  `args`).
- Produces: `spine/wiring.py` mit dem Kopf `# spine/wiring.py` und einem Docstring (how the
  commands get their sinks from spine.toml and the flags: select, resolve, prepare a wiki, build,
  gate; the test seams `build_sink` and `build_llm_client`). Es importiert nichts aus
  `spine.cli`. Umzug, Rümpfe unverändert:

| `spine/cli.py` (nach Task 5) | `spine/wiring.py` |
|---|---|
| `SinkFlags`, `_sink_flags` | `SinkFlags`, `sink_flags` |
| `_SINK_OVERRIDE_FLAGS`, `_SINK_BOOL_FLAGS`, `_flag_given` | gleich (privat) |
| `_provider_flag_error`, `_select_sinks`, `_wiki_sink` | `provider_flag_error`, `select_sinks`, `wiki_sink` |
| `_resolve_one_sink`, `_prepare_wiki_forge`, `_prepare_wiki` | `_resolve`, `_prepare_wiki_forge`, `_prepare_wiki` |
| `_sink_for`, `_runner_for`, `_pull` | `sink_for` (der Einstieg), `runner_for`, `pull` |
| `_untouched_deleting_sinks` | `untouched_deleting_sinks` |
| `_area_list`, `_preconditions_for`, `_reason` | `area_list`, `preconditions_for`, `reason` |
| `_build_sink`, `_build_llm_client` | `build_sink`, `build_llm_client` (die Test-Nähte) |
| – | `add_sink_flags(parser) -> None` |

  - `add_sink_flags` legt an, was `sync` und `run` beide definieren, mit denselben Hilfetexten und
    in derselben Reihenfolge: `--sink`, `--provider` (Auswahl aus Task 1), `--bank`, `--base-url`,
    `--api-key`, `--timeout`, `--replay`, `--tags`, `--include-untagged` (ersetzt
    `add_routing_opts`).
  - `cli.py` importiert `from spine import wiring` und ruft `wiring.build_llm_client(…)` (in
    `_enrich_setup`) über das Modul, damit ein Patch von `wiring.build_llm_client` greift; in
    `wiring.py` rufen `sink_for`/`_prepare_wiki` `build_sink`/`build_llm_client` beim globalen Namen.
  - `_print_finish`, `_wiki_vocabulary`, `_enrich_setup`, `_error`, `_warn` und die Befehle bleiben
    in `cli.py`.

- [ ] **Step 1: Die Zahl der Tests notieren** (auch `python3 -m pytest -q --co | tail -1`).

- [ ] **Step 2: Umziehen** wie in der Tabelle; Docstrings, die `cli._…` nennen, auf die neuen
  Namen; `main` ruft `add_sink_flags(py)` und `add_sink_flags(pr)`.

- [ ] **Step 3: Testnähte umstellen** (BSD-sed), danach `from spine import wiring` in jedem
  betroffenen Test (statt `from spine import cli`, wo `cli` sonst unbenutzt wird):

```bash
sed -i '' -e 's/monkeypatch\.setattr(cli, "_build_sink"/monkeypatch.setattr(wiring, "build_sink"/g' \
    -e 's/monkeypatch\.setattr(cli, "_build_llm_client"/monkeypatch.setattr(wiring, "build_llm_client"/g' \
    -e 's/cli\._build_sink/wiring.build_sink/g' -e 's/cli\._build_llm_client/wiring.build_llm_client/g' \
    -e 's/cli\._preconditions_for/wiring.preconditions_for/g' -e 's/cli\._area_list/wiring.area_list/g' \
    tests/test_cli.py tests/test_cli_enrich.py tests/test_cli_approvals.py
```

- [ ] **Step 4: Den Wiki-Teil der CLI-Tests abtrennen.** Alles ab der Zeile
  `# --- the wiki sink ---…` aus `tests/test_cli.py` nach `tests/test_cli_wiki.py` (Kopf
  `# tests/test_cli_wiki.py`, ein Docstring: the CLI with wiki sinks: one wiki, a forge, several
  wikis). Welche Namen der Wiki-Teil aus dem ersten Teil braucht (er importiert sie aus
  `tests.test_cli`) und welche der erste Teil aus dem Wiki-Teil (muss leer sein, sonst den Namen in
  den ersten Teil holen), zeigt:

```bash
python3 - <<'EOF'
import ast, re
lines = open("tests/test_cli.py").read().splitlines(keepends=True)
cut = next(i for i, l in enumerate(lines) if l.startswith("# --- the wiki sink"))
first, rest = "".join(lines[:cut]), "".join(lines[cut:])

def names(src):
    tree = ast.parse(src)
    return ({t.id for n in tree.body if isinstance(n, ast.Assign) for t in n.targets
             if isinstance(t, ast.Name)}
            | {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))})

used = lambda defined, src: sorted(n for n in defined if not n.startswith("test_")
                                   and re.search(rf"\b{n}\b", src))
print("wiki part imports:", used(names(first), rest))
print("first part needs from the wiki part:", used(names(rest), first))
EOF
```

  (Stand f90ebe8: `BASE`, `FIX`, `LORA`, `_NoDeleteSink`, `_ONE_SINK`, `_delete_setup`,
  `_enrich_block`, `_log_state`, `_runs`, `_toml`; umgekehrt nichts. Task 1–5 können die Listen
  ändern.) Keine Testfunktion wird importiert (pytest sammelte sie sonst doppelt).

- [ ] **Step 5: Run to verify nothing changed**

Run: `python3 -m pytest -q --co | tail -1` → dieselbe Zahl wie in Step 1; dann
`python3 -m pytest -q tests/test_cli.py tests/test_cli_wiki.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_imports.py`
→ PASS (`test_imports.py` aus Stufe 2: `spine.wiring` importiert sich als erstes, ohne Kreis).

- [ ] **Step 6: Nachsuchen**

Run: `git grep -n -e "cli\._build_sink" -e "cli\._build_llm_client" -e "cli\._preconditions_for" -e "cli\._area_list" -e "_resolve_one_sink" -e "_pull_wiki" -e "add_routing_opts" -- spine tests README.md ':(glob)docs/*.md'`
Expected: keine Ausgabe. `wc -l spine/cli.py spine/wiring.py tests/test_cli.py tests/test_cli_wiki.py`
notieren (für den Bericht).

- [ ] **Step 7: Docs.** README, Komponententabelle: eine Zeile `spine/wiring.py` nach
  `spine/cli.py` (how the commands get their sinks: `select_sinks`, `sink_for` = resolve
  (`ResolvedSink`), prepare a wiki, build; `runner_for` adds the preconditions and the
  `SinkRunner`; `add_sink_flags` for `sync`/`run`; the test seams `build_sink`/`build_llm_client`).
  `docs/architecture.md`: `cli._prepare_wiki`, `cli._prepare_wiki_forge`, `cli._pull`,
  `cli._preconditions_for`, `cli._area_list`, `_build_llm_client` → die Namen in `wiring`.
  `docs/extending.md`: Flags eines Providers in `add_sink_flags`, `SinkFlags` und
  `_SINK_OVERRIDE_FLAGS` (`spine/wiring.py`); der Forge-Abschnitt nennt
  `wiring._prepare_wiki_forge`; „the forge tests in `tests/test_cli.py`“ → `tests/test_cli_wiki.py`.

- [ ] **Step 8: Ganze Suite grün, Commit**
  `refactor(cli): sink wiring in spine/wiring.py, one add_sink_flags, the wiki CLI tests apart`
  (`git add spine/cli.py spine/wiring.py tests/test_cli.py tests/test_cli_wiki.py tests/test_cli_enrich.py tests/test_cli_approvals.py README.md docs/architecture.md docs/extending.md`)

---

### Task 7: Die Forge-Veröffentlichung in `spine/wiki/publish.py` (R5)

**Files:**
- Create: `spine/wiki/publish.py`
- Modify: `spine/sink/wiki.py`, `spine/wiki/remote.py` (`_AUTH_FAILURE`, `auth_refused`),
  `spine/sink/__init__.py` (`_build_wiki`)
- Test: `tests/test_sink_wiki_remote.py`, `tests/test_wiki_remote.py`, `tests/test_cli_wiki.py`
- Docs: `README.md` (Zeilen `spine/sink/` und `spine/wiki/`), `docs/architecture.md`,
  `docs/extending.md` (Forge-Abschnitt), `docs/wiki.md` (nur wenn ein Satz `WikiSink.publish`
  nennt)

**Interfaces:**
- Consumes: Task 4 (`_given`, `DEFAULT_BRANCH`, `ResolvedSink`), Task 6
  (`wiring._prepare_wiki_forge` liefert `forge`, `token`, `token_source`).
- Produces (`spine/wiki/remote.py`): `_AUTH_FAILURE` (mit seinem Kommentar, wörtlich aus
  `sink/wiki.py`) unter `_BEHIND`, und

```python
def auth_refused(message: str) -> bool:
    """Whether `message` (git's report, or the forge API's error) says the forge refused the
    token (_AUTH_FAILURE)."""
```

- Produces (`spine/wiki/publish.py`, Kopf und Docstring: a wiki's forge, spec §5.5.4):

```python
class Publisher:
    def __init__(self, repo: str | Path, forge: Forge, *, token: str | None = None,
                 token_source: str = "", branch: str = DEFAULT_BRANCH,
                 mode: str = "direct_write", name: str = "wiki",
                 push_attempts: int = 3) -> None: ...
    links: tuple[Callable[[str], str], Callable[[str], str]]   # (edit_url, history_url) on branch
    def pull(self) -> str: ...                    # "no remote branch" | "up to date" | "merged"
    def publish(self, title: str, body: str) -> dict: ...
```

  Aus `WikiSink` ziehen wörtlich um: `pull` (ohne den Zweig `"local"`), `publish` (ohne den Zweig
  `{}` ohne Forge), `_pull_request`, `_fetch`, `_hinted` (über `auth_refused`), `_fetched`,
  `_MODES`, `_UNFINISHED`, die Prüfungen von `mode` und `push_attempts` mit ihren Texten, der
  Forge-Absatz des Docstrings. Die Prüfung `mode "pr_only" needs a forge` wird gelöscht (ein
  `Publisher` hat immer eine Forge). Meldungen und git-Befehle bleiben gleich.
- Produces (`spine/sink/wiki.py`): `WikiSink(…, publisher: Publisher | None = None, …)` statt
  `forge`, `token`, `token_source`, `branch`, `mode`, `name`, `push_attempts` (17 Parameter);
  `self.publisher`; `self._links = None if publisher is None else publisher.links`;
  `pull()` → `"local"` ohne Publisher, sonst `publisher.pull()`; `publish(title, body)` → `{}`
  ohne, sonst `publisher.publish(…)`; `_published` und `delete` rufen `self.publish`.
  `_UPDATE_TITLE`, `_DELETE_TITLE`, `PublishError`, `last_publish` bleiben.
- Produces (`spine/sink/__init__.py`): `_build_wiki` nimmt `forge`, `token`, `token_source` aus
  `prepared` (die Schlüssel des `Publisher`, nicht des `WikiSink`; der Satz „jeder Schlüssel ist
  ein Schlüsselwort von `WikiSink`“ aus Task 3 gilt ab hier nicht mehr, Docstring von
  `_prepare_wiki` entsprechend) und baut mit ihnen `Publisher(c.repo, forge, token=…,
  token_source=…, name=c.name, **_given(branch=c.branch, mode=c.mode,
  push_attempts=c.push_attempts))`, ohne Forge `None`; `WikiSink` bekommt `publisher=` und nicht
  mehr `name`, `branch`, `mode`, `push_attempts`.

- [ ] **Step 1: Die Zahl der Tests notieren.**

- [ ] **Step 2: Write the tests**

```python
# tests/test_wiki_remote.py
@pytest.mark.parametrize("message, refused", [
    ("fatal: unable to access 'https://h/o/r.git/': The requested URL returned error: 403", True),
    ("remote: HTTP 401\nfatal: Authentication failed for 'https://h/o/r.git/'", True),
    ("fatal: could not read Username for 'https://h': terminal prompts disabled", True),
    ("error: failed to push some refs to '/tmp/pytest-403/o/wiki.git'", False),
    ("fatal: '/tmp/pytest-403' does not appear to be a git repository", False),
    ("! [remote rejected] main -> main (pre-receive hook declined) 4031abc", False),
])
def test_auth_refused_reads_a_status_of_its_own(message, refused):
    assert auth_refused(message) is refused

# tests/test_cli_wiki.py
@_needs_git
def test_delete_publishes_only_from_the_wiki_with_a_forge(tmp_path, monkeypatch, capsys):  # Focus 4
    # _ForgeWiki (the home wiki "wiki", with a forge) plus a team wiki without forge, as in
    #   test_push_attempts_reaches_each_wiki; sync (rc 0), then _capture_builds
    # main(["delete", doc, "--yes", "--config", cfg]) == 0
    # built["wiki"].publisher is not None and built["team"].publisher is None
    # both repos: commits(...)[0] == "spine: delete 1 chat file(s)"; origin has the wiki's commit
    # the status lines "  wiki: deleted" and "  team: deleted"
```

Run: `python3 -m pytest -q tests/test_wiki_remote.py tests/test_cli_wiki.py -k "auth_refused or publishes_only"`
Expected: FAIL (`ImportError: cannot import name 'auth_refused'`; `AttributeError: … 'publisher'`).

- [ ] **Step 3: Implement** `remote.auth_refused`, `spine/wiki/publish.py`, `WikiSink` und den
  Builder wie unter **Interfaces**.

- [ ] **Step 4: Die Forge-Tests nachziehen, nur am Bau und an den Patches**
  - `_Forged.use(self, client=None, **kw)` teilt `kw`: `forge` (Vorgabe `self.forge`), `token`
    (`TOKEN`), `token_source` (`SOURCE`), `branch`, `mode`, `name`, `push_attempts` gehen an
    `Publisher(self.repo, forge, …)` (ohne Forge kein Publisher), der Rest an `_Wiki.use(client,
    publisher=…, **rest)`.
  - `test_unknown_mode_is_an_error`: Der zweite Fall (`forge=None, mode="pr_only"`) entfällt (ein
    Publisher hat immer eine Forge); der erste bleibt mit demselben Text.
  - `test_pull_needs_origin_and_the_configured_branch`: `WikiSink(tmp_path / "missing", …,
    publisher=Publisher(tmp_path / "missing", FakeForge()))`.
  - `test_push_attempts_bounds_the_loop`: Die Prüfung über den Builder entfällt (`push_attempts`
    erreicht den Publisher über `_build_wiki`; das hält `test_push_attempts_reaches_each_wiki`
    fest, die Konfiguration verlangt ≥ 1); `wiki.use(push_attempts=0)` bleibt.
  - `import spine.sink.wiki as wiki_module` → `import spine.wiki.publish as publish_module`, und
    alle fünf Stellen nehmen `publish_module`: `real_push = publish_module.push` in `_race`,
    `monkeypatch.setattr(publish_module, "push", …)` zweimal, `monkeypatch.setattr(publish_module,
    "fetch", …)` zweimal.
  - `tests/test_cli_wiki.py`: `built[…]._push_attempts` → `built[…].publisher._push_attempts`;
    eine Wiki ohne Forge: `built[…].publisher is None` (in
    `test_sync_copies_into_the_team_wiki_with_author` statt `== 3` für beide); Task 3s
    `._forge`-Prüfung in `test_push_attempts_reaches_each_wiki` → `.publisher`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python3 -m pytest -q tests/test_sink_wiki_remote.py tests/test_sink_wiki.py tests/test_sink_wiki_home.py tests/test_wiki_remote.py tests/test_cli_wiki.py tests/test_imports.py`
Expected: PASS. Danach `git diff tests/test_sink_wiki_remote.py`: nur `_Forged.use`, die drei
genannten Tests, der Import und die fünf Stellen mit `publish_module`.

- [ ] **Step 6: Mutationen,** je einzeln, danach zurücknehmen:
  1. In `_AUTH_FAILURE` das `(?<![\w./-])` weglassen → der Fall `'/tmp/pytest-403' does not
     appear …` FAIL.
  2. In `_build_wiki` den Publisher der ersten gebauten Wiki für jede weitere nehmen (eine
     Modul-Variable) → `test_delete_publishes_only_from_the_wiki_with_a_forge` FAIL.

- [ ] **Step 7: Nachsuchen**

Run: `git grep -n -e "_AUTH_FAILURE" -e "_UNFINISHED" -e "def _pull_request" -e "def _hinted" -e "_push_attempts" -e "needs a forge" -- spine/sink`
Expected: keine Ausgabe. `wc -l spine/sink/wiki.py spine/wiki/publish.py` notieren (Review:
Sink etwa 560 Zeilen).

- [ ] **Step 8: Docs**
  - README, Zeile `spine/wiki/`: `publish.py` = `Publisher` (pull before a run, publish after
    every commit: the push and its retry, the pull request and the fallback to it, the forge
    links); `remote.py` nennt `behind` und `auth_refused`. Zeile `spine/sink/`: „with a forge
    `pull` before a run and `publish` after every commit“ → „with a forge through its `Publisher`
    (`spine/wiki/publish.py`)“.
  - `docs/architecture.md`, Absatz zur Forge: `pull()`/`publish()` sind die des `Publisher`
    (`wiki/publish.py`), den der Wiki-Builder nur mit einer Forge baut; `WikiSink.pull` und
    `publish` reichen durch (`"local"`/`{}` ohne).
  - `docs/extending.md`, Forge-Abschnitt: `wiring._prepare_wiki_forge` baut die Forge, der
    Wiki-Builder den `Publisher` darum.

- [ ] **Step 9: Ganze Suite grün, Commit**
  `refactor(wiki): forge publishing in spine/wiki/publish.py, out of the sink adapter`
  (`git add spine/wiki/publish.py spine/wiki/remote.py spine/sink/wiki.py spine/sink/__init__.py tests/test_sink_wiki_remote.py tests/test_wiki_remote.py tests/test_cli_wiki.py README.md docs/architecture.md docs/extending.md`, dazu `docs/wiki.md`, falls geändert)

---

### Abschluss der Stufe

- [ ] Run: `python3 -m pytest -q` und `W=$(pwd); (cd "$(mktemp -d)" && python3 -m pytest -q "$W/tests")`
  → beide ohne Fehlschlag.
- [ ] Dem Controller berichten, was sich für den Nutzer ändert (er gibt die Handgriffe weiter):
  jeder `[[sink]]` braucht `provider`; `--provider` nur noch ohne `[[sink]]`; Schlüssel, die ein
  Provider nicht nimmt, und `base_url`/`bank`/`api_key` falschen Typs sind Fehler beim Laden; eine
  Nebenwiki ohne `repo` ist ein Konfigurationsfehler statt einer Warnung; die Fehler eines Sinks
  heißen `sink '<name>': …`. Dazu die Zeilenzahlen aus Task 6 und 7. Dann folgt Stufe 4
  (Entscheidung 4).
