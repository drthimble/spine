# Komplett-Review von spine (2026-11-13)

**Stand:** Zweig `claude/v2-mehrere-wikis-6a09c0`, Commit 8fd3abb (V2 nach M0, T, M1, M2, M3a, M3b und
„Mehrere Wikis“), 1123 Tests grün. **Anlass:** Wunsch des Nutzers nach vielen Meilenstein-Runden: „Passen alle
Ecken zusammen, gibt es unnötigen oder doppelten Code, sind die Tests angemessen? Refactoring könnte angesagt
sein.“ **Vorgehen:** sechs Prüfer (Opus) parallel, je ein Bereich: Kern und Normalizer, Anreicherung, Sinks,
Wiki, CLI und Konfiguration, dazu einer quer durch alles (Importgraph, Testsuite, Doku, Repo). Nichts im Repo
wurde geändert; Experimente liefen in Kopien. Die Fundstellen (Datei:Zeile) beziehen sich auf 8fd3abb.

## Gesamtbild

- **Das Zusammenspiel trägt.** Einlesen, Anreichern und Ausliefern sprechen nur über die SSOT. git-Aufrufe,
  atomares Schreiben, `content_fingerprint` und `is_current` gibt es je einmal. Vom V1-Tagger ist im Code nichts
  mehr übrig. Kein Prüfer fand einen Korrektheitsfehler in Sinks, Wiki oder Anreicherung.
- **Die Tests sind gründlich:** 1123 Tests, etwa 2,1 Testzeilen je Codezeile, keine `sleep`, fast jeder Test
  prüft echtes Verhalten. Die Laufzeit (rund 170 s) kommt fast ganz von echten git-Aufrufen.
- **Gewachsen ist vor allem die CLI:** `spine/cli.py` von 541 Zeilen (Beginn von V2, 2026-11-11) auf 1478.
  `spine/sink/wiki.py` (703 Zeilen) ist kein „dünner Adapter“ mehr.
- **Zwei strukturelle Schulden fanden mehrere Prüfer unabhängig voneinander:**
  1. ein Importkreis Anreicherung ↔ Sinks ↔ Wiki, um den an vier Stellen herumgebaut wird, und der deshalb
     den LLM-Aufruf mit Reparatur-Runde doppelt hat;
  2. der argparse-Namespace als Datenbus für die Einstellungen der Sinks, aus dem schon ein Fehler kam
     (Werte eines Sinks gingen an den nächsten über).

## 1. Echte Fehler (zuerst beheben)

| # | Befund | Fundstellen | Vorschlag | Aufwand |
|---|---|---|---|---|
| F1 | **Traceback bei kaputter Eingabe.** Eine Datei, die kein UTF-8 ist, bricht `ingest` ganz ab (nur `OSError` gefangen). Formatabweichungen in einem erkannten Export (z. B. ein Listenelement ohne dict) werfen Fehler, die keiner fängt. `import` und `export` geben bei fehlender Datei, falschem Encoding oder falschen Feldtypen einen Traceback. | `ingest.py:73-76, 91`; `chatgpt.py:38,61`; `claude_chat.py:129`; `claude_code.py:270`; `export.py:73`; `cli.py:181,194` | Jede Ausnahme beim Lesen/Parsen einer Datei wird deren Ablehnung („`<Typ>: <Meldung>`“); `import_jsonl` prüft auf ein Objekt und fängt Typfehler; `import`/`export` melden Dateifehler mit rc 2. | S |
| F2 | **Ein nicht numerischer `usage`-Wert des Endpunkts** wirft in der Anreicherung (und gleich in der Wiki) einen `TypeError` außerhalb der Fehlerbehandlung je Chat → Traceback, der Lauf bricht ab. | `enrich/llm.py:96-100`; `enricher.py:206,242`; `wiki/synth.py:105-107` | `OpenAIChatClient.complete` nimmt nur ganze Zahlen an, sonst `None`. | S |
| F3 | **Die Doku beschreibt einen Korrekturweg, den es nicht gibt:** „Dump bearbeiten, importieren, die IDs werden neu berechnet“. `import` lehnt jede ID-Abweichung ab. Der echte Weg ist `spine delete` und neu einlesen. | `spine/README.md:17-22`; `docs/architecture.md:435`; `README.md:66`; `export.py:88-89` | Die drei Stellen umschreiben. | S |
| F4 | **Die Doku beschreibt die Normalizer-Schnittstelle von früher** („linear, ohne IDs, die Engine fädelt `prev_id`“). Seit `key`/`parent_key` scheitert ein Normalizer nach dieser Anleitung beim zweiten Event („duplicate node key: ''“, nachgeprüft). | `docs/extending.md:22-30`; `docs/architecture.md:64-81`; `README.md:65`; `schema.py:18-34`; `ingest.py:36-61` | Um `key`/`parent_key` herum neu schreiben (Eltern vor Kindern, mehrere Chats je Datei). | S |
| F5 | **Der Hindsight-Upsert ist praktisch ungetestet.** Mutation: falsche URL (`/memory`) und fehlender `api_key` → 252 Tests bleiben grün. Für den radar gibt es die passenden Tests. | `tests/test_sink_hindsight.py`; `test_sink_runner.py:704-762` | Die radar-Tests für Hindsight nachbauen (URL mit Bank, Bearer, `async`, Builder reicht alles durch). | S |
| F6 | **Test-Fixtures hängen am Arbeitsverzeichnis** (`Path("tests/fixtures/…")` in 16 Dateien): aus einem anderen Ordner gestartet scheitern 18 Tests, und der Rundreise-Test der Abstammung besteht dann auf einer leeren Datenbank. | 16 Testdateien; `tests/test_import.py:34` | Pfade über `Path(__file__).parent`; im Rundreise-Test `n > 0` prüfen. | S |
| F7 | **Ein `[[sink]]` ohne `provider` bekommt die Forge-Regeln der Wiki**, obwohl `--provider` seit „Mehrere Wikis“ keinen Sink aus `spine.toml` mehr zur Wiki machen darf: `branch` an einem solchen Sink mit `--provider hindsight` meldet „not used without forge and web_url“. | `config.py:210,252`; `cli.py:304-308` | `config.py:252`: Forge-Regeln nur bei `provider = "wiki"`. | S |

## 2. Strukturelle Refactorings, die sich lohnen

| # | Befund | Vorschlag | Aufwand · Nutzen |
|---|---|---|---|
| R1 | **Importkreis Anreicherung ↔ Sinks ↔ Wiki.** `enrich/enricher.py` importiert `sink.branches` und `sink.render.label_turn`; Sinks und Wiki importieren die Anreicherung. Herumgebaut wird mit einem verzögerten Import (`sink/__init__.py:23-34`), Importregeln in Docstrings (`sink/wiki.py:14-16`, `wiki/__init__.py:1-4`), einer falschen Begründung in `wiki/synth.py:36-37` und zwei Doku-Sätzen. `label_turn` steht unter `ENRICH_VERSION`, liegt aber im Sink. | `Branch`, `enumerate_branches` und `label_turn` in ein Kernmodul `spine/branches.py` neben `log`/`schema`. Der Importgraph wird ein DAG; Lazy-Import, Regeln und Doku-Sätze entfallen; `WikiSink` kann normal importiert werden. Von zwei Prüfern in einer Kopie erprobt. | S–M · eine versteckte Reihenfolge-Abhängigkeit weniger; Voraussetzung für R2 |
| R2 | **Der LLM-Aufruf mit Reparatur-Runde steht zweimal**, Zeile für Zeile gleich: `Enricher._ask` und `synth._ask`, dazu `_parse`, `_FENCE`, `MAX_ATTEMPTS`, `REPAIR`, `LENGTH_ERROR`; auch die Tests der Mechanik doppelt. | Ein `ask_json(client, messages, response_format, validate, tally)` und eine Zählung in `enrich/llm.py`; beide Aufrufer verpacken den Fehler in `EnrichError`/`PageError`. Den Unterschied der Zählungen (None vs. 0) behalten. | S–M · etwa 60 Zeilen und ein Testsatz weniger |
| R3 | **Die Sink-Einstellungen reisen über `args`.** cli.py schreibt rund 45 Attribute auf den Namespace; `_resolve_one_sink` je Sink etwa 30; sechs Werte stehen doppelt unter `wiki_*`-Namen, damit `_build_wiki` sie findet. Weil `None` „nicht angegeben“ heißt, erbt ein Sink, was der vorige liegen ließ; dagegen gibt es eine Rücksetz-Schleife, zwei Regressionstests und eine Docstring-Regel. Ein schlafender Fall ist nachgewiesen (`_untouched_deleting_sinks`, `cli.py:807-818`, baut `own` mit den Werten von `team`). Vorgaben stehen doppelt (Timeout 120 dreimal; `branch`, `mode`, `maintain_pages`, `push_attempts` in CLI und `WikiSink`). | `_resolve_one_sink` liefert ein festes Objekt je Sink (`ResolvedSink`), `_prepare_wiki` die Schlüsselwortargumente; die Builder nehmen beides; Vorgaben nur in den Konstruktoren; „kann löschen?“ ohne einen Sink zu bauen. `args` behält nur Flags, Konfiguration und Laufprotokoll. Minimalvariante: jeden Sink auf `copy.copy(args)` auflösen. | M · eine Fehlerklasse verschwindet, rund 60 Zeilen Kopieren/Zurücksetzen weniger |
| R4 | **cli.py vermischt Kommandos mit rund 400 Zeilen Sink-Verdrahtung**, die fünf Befehle auf vier leicht verschiedene Arten aufrufen. `sync` und `run` definieren 7 Flags doppelt. `test_cli.py` hat 3290 Zeilen. | Nach R3: die Verdrahtung in ein eigenes Modul mit einem Einstieg; `add_sink_flags`; den Wiki-Teil von `test_cli.py` nach `test_cli_wiki.py`. Keine Module je Befehl. | S nach R3 · cli.py etwa 1050 Zeilen |
| R5 | **Die Forge-Veröffentlichung steckt im Sink-Adapter:** rund 135 Zeilen von `sink/wiki.py`, 7 der 23 Konstruktor-Parameter nur dafür; `_AUTH_FAILURE` im Sink, sein Geschwister `_BEHIND` in `remote.py`. | `spine/wiki/publish.py` mit einem `Publisher` (pull, publish, Links); `WikiSink(publisher=…)`. Passt zu R3. | M · Sink etwa 560 Zeilen, 17 Parameter |
| R6 | **Vier Lader für Vorlagen/Prompts** mit denselben Schritten und vier Fehlerklassen; die CLI trägt dafür eine Tabelle mit Fehlerklasse je Zeile. | Ein `load_template(path, allowed, required, …)` und eine gemeinsame Fehlerklasse. | S · etwa 50 Zeilen, einfachere CLI |
| R7 | **`gate()` und `waiting_for()` prüfen dieselbe Reihenfolge zweimal**; die CLI ruft beide, Vorbedingungen laufen doppelt. Der Wartetext der Hauptwiki steht im generischen Runner. | `gate` liefert `Verdict(kind, tags, waiting)`; `waiting_for` entfällt; den Text trägt die Vorbedingung. | S–M |
| R8 | **`commit_all` startet je Wiki-Pfad ein `git ls-files`** (8 je Commit). In vier git-lastigen Testdateien sind es 2049 Aufrufe und 25,7 s von 69,7 s. | Ein `ls-files` über alle Pfade. Experiment: 69,0 s → 46,8 s, alle Tests grün. | S · etwa 30 % schneller bei den git-Tests, auch im Betrieb |

## 3. Kleine Aufräumarbeiten (je S)

- **Migrationsreste** (gegen die Regel „keine Migrationshinweise“): die Sondermeldung für `require_tags`
  (`config.py:281-283`), der Hinweis `[sink]` → `[[sink]]` (`config.py:490-499`), die Tests dazu und die
  Tagger-Tests (`test_config.py:178-190, 236-241, 335-340, 351-354`; `test_cli.py:360-379`;
  `test_cli_enrich.py:582-596`, den `allow_abbrev`-Teil behalten). `_NO_SINK_OVERRIDES` ist überflüssig
  (`cli.py:217-219`; ohne ihn bleiben 167 CLI-Tests grün).
- **Toter Code:** `chatfile.chat_path` (kein Aufrufer seit e420f27); die ID-Prüfung in
  `enrich/runner._candidates` (die CLI hat schon geprüft); `EnrichOutcome.calls`/`EnrichError.calls` (nie
  gelesen); `IngestSummary.skipped` (nie gedruckt); ein unbenutzter Parameter in `perplexity._parse_round`;
  `_ROOT_SENTINEL` nur für Tests; unerreichbare `status >= 300`-Prüfungen in `hindsight.py`/`radar.py`;
  unbenutzte Re-Exporte in `spine/sink/__init__.py`.
- **Zählt, meldet aber nicht:** `LLMTally.repairs` → als `page_repairs` melden (Signal fürs Nachschärfen des
  Seitenprompts) oder streichen.
- **Kleine Duplikate:** Wiki-Hilfsfunktionen (`_one_line` ×3, `_escape`, `_struck`, Ende des Front Matters ×3,
  Datumsprüfung, Code-Fence-Regex, `_READ_ERRORS`); „befördert“ in fünf Schreibweisen und „zu groß“ an zwei
  Stellen; `is_current` in `chatfile.py:253` nachgebaut; Suche der Datei in der Hauptwiki und Zieltext der
  Kopie je doppelt (`sink/wiki.py`); `export.py` liest `log._con` und kopiert dessen Spaltenliste; die
  Zählwerte des Einlesens an vier Stellen; `_first_json_line` doppelt; die Prüfung des LLM-Providers
  doppelt; `_reason` doppelt; Zusammenfassung → Laufprotokoll auf drei Arten.
- **Namen, die nicht mehr stimmen:** `SinkRunner(sink_name=…)` bekommt den Provider (eine Falle: wer den
  Sink-Namen einsetzt, schlüsselt alle Cursor neu); `CursorStore.failures_*` hält auch wartende Chats.
- **Vorgaben doppelt:** `Enricher`/`OpenAIChatClient` haben eigene Vorgaben neben `EnrichConfig`.
- **Fehlermeldungen je Sink in zwei Stilen** (`sync: sink 'x': …` und `sink 'x': …`).

## 4. Tests

- **Gemeinsame Helfer statt Kopien:** eine Event-Fabrik (zehnmal, drei davon byte-gleich), eine
  `urlopen`-Attrappe (viermal), `_hindsight_posts`, `_chat_files`, `_needs_git` (dreimal), die
  Wiki-Fixtures; Testmodule importieren heute private Namen anderer Testmodule. Vorschlag: `tests/helpers.py`,
  `tests/cli_helpers.py`, `tests/wiki_helpers.py` erweitern, `loopback` in eine `conftest.py`.
- **Doppelte Tests zusammenlegen:** CLI-ingest+stats fünfmal, „erneutes Einlesen ändert nichts“ sechsmal, die
  Reparatur-Mechanik in Anreicherung und Wiki (mit R2), einzelne Duplikate in `test_ingest.py`,
  `test_schema_hash.py`, `test_cli.py:40/48`.
- **Lücken:** `validate_event` (nur `prev_id` getestet), die ID-Abweichung beim Import, der CLI-Weg eines
  kaputten Imports, der Hindsight-Upsert (F5).
- **Runner-Tests:** fünf Ad-hoc-Builder und 73 nicht geschlossene Datenbankverbindungen
  (`ResourceWarning`); eine Fixture, die die Stores schließt.

## 5. Doku und Repo

- **Löschen oder verschieben:** `docs/STATE.md` (Stand Juni, deutsch, nennt Honcho und Write-MCP als nächste
  Schritte, aber weder Wiki noch Anreicherung); `spine/README.md` („Phase 1, LLM-frei“, kein Löschen);
  `docs/knowledge-pipeline-concept.md` (deutsches Brainstorming, von nirgends verlinkt).
- **README:** Statusblock und Doku-Karte auf die V2-Spec zeigen lassen, Honcho streichen; V1-`docs/specs`
  und `docs/plans` unter `docs/superpowers/` legen.
- **Kleinigkeiten:** `docs/architecture.md:132,171` (`cursor.get(sink_name)` → `(provider, namespace)`);
  `docs/extending.md:174-175` (Flags auch bei `run`).

## 6. Zu entscheiden

1. **rc 2, wenn beim Einlesen Dateien abgelehnt wurden?** Heute endet ein Lauf dann mit rc 0, und ein
   kaputter Export fiele im cron nicht auf. Empfehlung: ja.
2. **`provider` Pflicht in jedem `[[sink]]`?** Dann prüft schon die Konfiguration, welche Schlüssel ein
   Provider nimmt, und die Zweiteilung Konfiguration/CLI entfällt. Bricht das dokumentierte `--provider` für
   Sinks aus `spine.toml`. Empfehlung: erst die kleine Korrektur F7; Pflicht nur, wenn du die Zweiteilung
   loswerden willst.
3. **Claude-Code-Artefakte erzeugen Seitenzweige.** Jede geschriebene `.md`-Datei forkt den Chat, und der
   Stummel bis zum Artefakt wird zum Hauptzweig mit der sauberen ID (`claude_code.py:265`). Jedes Artefakt
   liefert einen weiteren Zweig an jeden Sink. Eine Änderung am Fädeln ändert Event-IDs. Empfehlung: erst auf
   der echten SSOT zählen; bei vielen Fällen auf Sink-Seite falten (keine ID-Änderung, Replay nötig), sonst
   dokumentieren.
4. **Umfang und Reihenfolge** (unten).

## 7. Bewusst nicht ändern

- Die fast gleichen Baum-Durchläufe der Normalizer: ihre Ausgabe ergibt die Inhalts-Hash-IDs; ein gemeinsamer
  Helfer, der abdriftet, erzeugte still parallele Ketten.
- V1-Schutz (`has_v1_delete_trigger`, `refuse_v1_database`): bis zum Umstieg nötig, danach entfernen.
- Zwei Stufen von Vorbedingungen (vor und nach dem Bereichsfilter); Cursor je `(provider, namespace)`.
- `FakeSink`/`FakeChatClient` im Paket (dokumentierte Referenzen); `_build_sink`/`_build_llm_client` als
  Test-Naht; das Laufprotokoll über `args._run_details`.
- `pagefile.py`, `pages.py`, `synth.py` aufteilen (je ein Zweck); zwei Prüfer für `PageContent` (LLM-Antwort
  streng, gespeicherte Datei nachsichtig); das Seitenschema ausgeschrieben statt abgeleitet.
- Feste Werte für Transport und Formatwissen (Timeouts, Denylisten, `_looks_binary`, `NEW_TOPIC_SEGMENTS`):
  Mechanik, keine Stellschrauben.
- Fünf Stores mit je vier Zeilen SQLite-Setup; die langsamen git-Tests selbst (echte Merges, keine `sleep`).
- Festgenagelte Meldungstexte in Tests (gewollt).

## 8. Vorgeschlagene Reihenfolge

Jede Stufe als eigener kleiner Plan, umgesetzt wie die Meilensteine (Subagents, Review je Task):

1. **Fehler und Doku** (alles S, zusammen etwa ein halber Tag): F1–F7, die Doku aus Abschnitt 5,
   die Migrationsreste. Entscheidung 1 vorher.
2. **Importkreis und Doppeltes um das LLM:** R1 → R2 → R6.
3. **Sink-Werte ohne `args`:** R3 → R4 → R5 (der größte Brocken; danach ist cli.py deutlich kleiner).
4. **Rest:** R7, R8, die kleinen Aufräumarbeiten aus Abschnitt 3, die Test-Helfer aus Abschnitt 4.
