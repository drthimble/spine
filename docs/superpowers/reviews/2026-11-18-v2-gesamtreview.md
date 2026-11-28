# Gesamtreview der V2 (2026-11-17/18)

**Stand:** `v2/develop` 7c1ee64 plus Zweig `claude/v2-chats-und-sicherung` bis 2e7110f (Chats-Seite und Sicherung,
Löschen auf der Chats-Seite noch nicht dabei). 2931 Tests grün, 2 übersprungen, 97 % Zeilenabdeckung über
`spine` und `spine_app`, Laufzeit 285–337 s. Rund 22 600 Zeilen Code (ohne Tests), rund 40 000 Zeilen Tests.

**Anlass:** Wunsch des Nutzers nach den vielen Umschreibrunden: „Gibt es toten Code, unnötige Komplexität oder
Funktionen? Was sagt die Codequalität, wie gut sind die Tests? Plane ein Refactoring.“ Die Kern-Datenbank soll nur
gut begründet angefasst werden; im Frontend ist viel Spielraum; Einstellungen und Daten neu einzuladen ist in
Ordnung.

**Vorgehen:** `vulture`, `ruff` (Komplexität) und Abdeckung vorab; danach sieben Prüfer (Opus) parallel, je ein
Bereich: Kern (`spine/*.py`), Wiki, Sinks/Anreicherung/Normalizer, App-Python, Frontend (Templates, CSS, JS,
Seitenaufbau, im Browser angesehen), Testsuite (mit 23 Mutationen), Doku und Repo-Hygiene. Nichts im Repo wurde
dabei geändert. Kennungen wie `A1` verweisen auf die Bereiche: **A** Kern, **W** Wiki, **S** Sinks/Anreicherung/
Normalizer, **P** App-Python, **F** Frontend, **T** Tests, **D** Doku.

## Gesamtbild

- **Der Code ist in gutem Zustand, nicht verrottet.** Kein Prüfer fand eine Sicherheitslücke. Die SSOT (Schema,
  Hash-Kette, Trigger, Lesen nur über read-only-Verbindungen) braucht **keine** Änderung. Die App schreibt nie
  selbst in die SSOT, sondern ruft für jede Aktion die CLI auf; die Logik ist also nicht doppelt.
- **Toter Code ist wenig:** eine Handvoll Funktionen, die nur Tests aufrufen (`ssot_counts`, `run_checks`,
  `EnrichStore.all`, `DeleteReport.ok`, `Overview.chats_by_source`), ein unbenutzter Parameter (`areas` in
  `preconditions_for`/`runner_for`), unerreichbare Rückfallpfade in der Wiki und zwei Test-Doubles im Paket.
  Vom V1-Tagger ist nichts übrig; die alte Forge-Edit-Verknüpfung ist sauber entfernt.
- **Die Kosten stecken in der Verdrahtung:** Konstruktoren mit 12–17 Parametern (`WikiSink`, `SinkRunner`,
  `update_pages`), eine Settings-Blueprint-Funktion mit ruff-Komplexität 152 (alle Routen als Closures in einer
  Funktion), dieselben kleinen Muster 4–7-mal kopiert (Job starten und Fehler abbilden, „läuft ein Job?“,
  SSOT öffnen und Fehler abbilden), Vorgabewerte (`branch`, `mode`, `maintain_pages`) an rund acht Stellen neu
  ausgerechnet, drei Varianten für atomares Schreiben und für den Text einer Ausnahme.
- **Die Tests sind stark:** 21 von 23 Mutationen an Kern-Invarianten fielen auf, meist durch gezielte Tests;
  keine wackeligen Tests in drei Volläufen. Zwei echte Lücken (siehe T5, T6). Langsam ist die Suite fast nur
  wegen git (8916 git-Aufrufe je Lauf). Größtes Hindernis für den Frontend-Umbau: rund 320 Testzeilen, die genaues
  HTML festnageln.
- **Die Doku stimmt im Detail** (jedes CLI-Flag, jeder Konfigurationsschlüssel in beide Richtungen, alle Links),
  hängt aber bei den neuesten Funktionen hinterher (Chats-Seite und Sicherung fehlen in `docs/app.md`) und erzählt
  viel Implementierung nach, weshalb jede Änderung eine Doku-Änderung nach sich zieht.

## 1. Echte Fehler

| # | Befund | Fundstelle | Vorschlag |
|---|---|---|---|
| S1 | **Datenverlust beim Hermes-Import.** Kaputte JSON-Zeilen, Sitzungen ohne `id` und `messages`, die keine Liste sind, werden still übersprungen; die Datei gilt als eingelesen und wird entfernt (Hermes ist ein verbrauchendes Format). Nachgestellt: 1 gute Sitzung, 1 kaputte Zeile, 1 Sitzung mit leerer `id` → 1 Event, keine Ablehnung, Datei weg. | `normalizer/hermes.py:76-92` | Laut ablehnen (`NormalizationError` mit Zählern), wie `claude_chat._check`. |
| S2 | **Datenverlust beim ChatGPT-Import.** Ein Knoten, dessen `parent` weder `None` noch in `mapping` ist, wird von der Tiefensuche nie erreicht; sein ganzer Teilbaum fehlt still, die Datei wird verbraucht. | `normalizer/chatgpt.py:74-118` | Dieselbe laute Waisen-Prüfung wie bei claude-chat. |
| S3 | Hermes-Nachricht ohne `id` → Schlüssel `"<sid>:None"`; zwei davon lehnen die Datei mit „duplicate node key“ ab, was nichts erklärt. | `hermes.py:102` | Eigene Meldung „message without id“. |
| D10 | **`async_sources` greift für `claude-chat-export` nie.** Die Konfiguration nimmt Formatnamen an, der Runner vergleicht mit der Quelle des Events (`claude-chat`). Still wirkungslos. | `config.py:381`, `sink/runner.py:192-193` | Gegen die Quellennamen prüfen bzw. Format → Quelle abbilden; Kommentar in `spine.toml.example:66` richtigstellen. |
| A1 | Eine `spine.toml`, die kein UTF-8 ist (oder nicht lesbar), gibt einen Traceback statt `config error:`. Die App fängt das an vier Stellen selbst ab („load_config lets it by“). | `config.py:594-600`, `cli.py:1389-1393` | `ConfigError` in `load_config`; die vier App-Umgehungen entfallen. |
| A2 | `[[knowledge]] path = 5` lädt und stürzt erst beim Einlesen ab; `format = ["chatgpt"]` wirft `TypeError` in `load_config`; `path = ""` und `db = ""` gehen durch. | `config.py:603-630` | Nicht-leere Zeichenketten verlangen. |
| A3 | `[[knowledge]] path` und die Standard-DB werden gegen das **aktuelle Verzeichnis** aufgelöst, ohne `~`; jeder andere Pfad gegen den Ordner der `spine.toml`, mit `~`. Das Beispiel rät zu `~/.claude/projects` – `spine check --sources` meldet dann „missing“. Die App gleicht das dreifach aus (cwd, `~` beim Speichern, eigene `ssot_path`/`anchored`). | `config.py:609`, `cli.py:43,81-87` | Alle Pfade gleich verankern; die App-Ausgleiche entfallen. Bricht CLI-Läufe aus einem fremden Ordner mit relativen Pfaden (vor v1 in Ordnung). |
| A6 | `stats`, `docs`, `export` öffnen die SSOT schreibend: ein vertippter `--db`-Pfad legt still eine leere Datenbank an. | `cli.py:957-962, 1126-1140, 260, 370` | Vorher `isfile` und read-only öffnen, wie `check --ssot`. |
| A7 | `replace_atomically` ruft `os.fchmod` ohne Prüfung auf; das gibt es unter Windows erst ab Python 3.13 → `spine export`/`backup` (auch die Sicherungskarte der App) brechen auf Windows mit 3.11/3.12. `archive.py` prüft schon mit `hasattr`. | `export.py:82` | Ein gemeinsamer Helfer mit Rückfall (siehe A8). |
| A14 | `include_untagged = true` ohne `tags` lädt, scheitert aber erst beim Sync – die App kann so etwas also speichern. | `config.py:109-118`, `wiring.py:245-250` | Regel in `_parse_sink` prüfen. |
| S14 | Die Validierung der Themenpfade schreibt „three“ fest statt `NEW_TOPIC_SEGMENTS` zu benutzen (Fehler, sobald die Zahl sich ändert). | `enrich/schema.py:165-166` | Aus der Konstante bauen. |
| P12 | Eine Lösch-Laufzeile mit unerwarteter Form lässt die Chats-Seite mit 500 abstürzen (keine Typprüfung, die Übersicht prüft dieselben Daten sorgfältig). | `queries/chats.py:204-206` | Wie in der Übersicht absichern (nach dem Löschen-Merge erneut prüfen). |
| F1 | **Abgelehntes Einstellungsformular:** die Seite lädt oben, die Fehlermeldung steht weit unten in der Karte, außer Sicht (im Browser nachgestellt). | `settings.html` (alle `action`s), `settings_routes.render` | Anker an jedes Formular, Meldung direkt am Formular. |

## 2. Toter Code

| # | Was | Art | Vorschlag |
|---|---|---|---|
| A4 | Parameter `areas` von `preconditions_for` und `runner_for` – nie benutzt, drei Aufrufer rechnen ihn umsonst aus | Überbleibsel | löschen |
| A5 | `backup.ssot_counts`, `check.run_checks`, `DeleteReport.ok` (inline zweimal nachgebaut), Rückgabewert von `archive.keep` | nur Tests | löschen bzw. `.ok` an den zwei Stellen benutzen |
| S4 | `EnrichStore.all()` | nur Tests | löschen |
| S5 | Parameter `artifact_exts` des Claude-Code-Normalizers („überschreibbar“, aber nirgends verdrahtet) | halb verdrahtet | löschen (YAGNI) |
| S6/T17 | `FakeSink`, `FakeChatClient` im Paket (`FakeChatClient` sogar exportiert) | Test-Doubles | nach `tests/fakes.py`, `docs/extending.md` anpassen |
| S10 | Zweig „Teil, den die Anreicherung nicht liefert“ – die Anreicherung liefert immer alle Teile oder keinen | unerreichbar | löschen |
| S17 | `spine.enrich.__all__` exportiert 27 Namen, 12 werden benutzt; „spec §5.2“-Verweise ohne Dateinamen | Überbleibsel | kürzen, Spec-Dateien nennen |
| W2 | „`None` heißt mitgelieferte Datei“-Rückfälle und die Pfade „kein LLM-Client“ in der Wiki – nur Tests erreichen sie; `spine delete` liest dadurch Templates umsonst | unerreichbar | mit W1 entfernen |
| W8 | Rückgabewerte, die nur Tests lesen: Ergebnis von `pull`, von `merge_remote`, von `PageWriter.fold` (dazu das optionale `checkpoint`) | nur Tests | `None` zurückgeben, `checkpoint` Pflicht |
| P1 | `Overview.chats_by_source` – kein Template liest es | Überbleibsel | löschen |
| P16 | `actions.start_command` – Hülle, einmal benutzt; Settings ruft `runner.start` direkt | Doppelweg | einen Weg wählen |
| F34 | `max_rows` an Chats/Freigaben – nur in Template-Kommentaren | Überbleibsel | löschen |

Die `vulture`-Treffer zu Flask-Routen und Dataclass-Feldern sind bis auf `chats_by_source` Fehlalarme: jede Route
ist aus einem Template verlinkt, jedes andere Feld wird gelesen. CSS und `app.js` haben keinen toten Teil.

## 3. Unnötige Komplexität und Doppeltes

**Kern**
- **A8/W3 Atomares Schreiben dreifach** (`export.py`, `wiki/repo.py`, `archive.py`), `umask` auf zwei Arten
  gelesen (eine davon als Seiteneffekt beim Import), `export.py` importiert das private `wiki.repo._umask`.
  → `spine/fsio.py`.
- **A9 Text einer Ausnahme in drei Formaten** (`wiring.reason`, rund 25 Inline-Kopien, `pages._reason`,
  `ingest._rejection_reason`, `archive._reason` als ausdrückliche Kopie). → ein Helfer-Modul.
- **A10 Konfigurationsparser:** die Typprüfung je Schlüssel macht den Großteil von `_parse_sink` (C901 22),
  `_parse_forge` (21), `load_config` (23) aus; die Regel „Geheimnis aus Datei oder Umgebung, nicht beides“ steht
  dreimal da. → `_str/_int/_bool`-Helfer, `_secret_source`; rund 60 Zeilen weniger, flache Parser.
- **W4/P22 Vorgabewerte überall:** `sink.branch or DEFAULT_BRANCH` an acht Stellen (Kern und App), `mode`,
  `maintain_pages` (auch fest im Template). → `load_config` setzt die wirksamen Werte, `SinkConfig` trägt sie.
- **A12 `cli.py`:** `_ingest_entries` (C901 18), `_cmd_sync` (19), `main` 212 Zeilen; das Archivieren ist auf
  `ingest.py` und `cli._mirror_entries` verteilt. → Ablauf in `ingest`, `_sync_one`, `_build_parser`; gedruckte
  Zeilen byte-gleich halten (die App liest sie).
- **A11/A17/A19** kleine Doppelungen in `cli.py`/`backup.py` (Vorprüfung von export/backup, `select_sinks` mit
  verworfenem Ergebnis, `args`-Mutation in `_cmd_run`, `.vor-wiederherstellung` dreimal fest).
- **A15** `sink_for` nimmt `enrich_store=None` als versteckten Modusschalter; `wiring.py` beherbergt dazu die
  Bereichsliste, das Laden der Prompts und `reason`.

**Sinks und Anreicherung**
- **S7 `SinkRunner`** hat 12 Parameter, sieben davon nur für `gate()`; `approval_view` baut einen Runner mit
  `cursor=None`, nur um `gate()` aufzurufen. → `Gate`-Objekt.
- **S8 `sync()`** (C901 19): Ausliefern und Korrekturlauf liefern auf dieselbe Art aus. → `_deliver`.
- **S12** Request-Aufbau mit Bearer viermal (Hindsight, radar, LLM, probe); zwei gleiche Seiten-Parser.
- **S13 Normalizer** wiederholen die Baumwanderung (ChatGPT, claude-chat, Claude Code mit Zyklusschutz,
  ChatGPT ohne), die Zeitstempel-Logik dreimal, `source_file` fünfmal. → Helfer in `normalizer/base.py`;
  behebt S2 nebenbei. Gegen die echten Rohdaten Event-IDs vorher/nachher vergleichen.
- **S15** Die App erkennt abgeschnittene LLM-Antworten an einer **abgeschriebenen** Teilzeichenkette von
  `LENGTH_ERROR`. → Konstante exportieren.
- **S18** `sync` lädt bei `--replay` das ganze Log in eine Liste; `CursorStore` committet je Eintrag.

**Wiki**
- **W1 `WikiSink`** hat 17 Parameter, acht davon reicht er nur an `update_pages` (12) und `_Step` (10) weiter.
  → gefrorenes `PageSetup`; `pages=None` ersetzt `maintain_pages=False`.
- **W3** drei git-Helfer mit verschiedenen Meldungsformaten, Module importieren gegenseitig private Namen;
  `commit_all` läuft ohne das gehärtete git-Umfeld. → `spine/wiki/git.py`.
- **W5/W6/W7/W10/W11** Forge-Fakten auf drei Wegen, Chat-Text auf vier Arten aus der Datei geholt, `scan_chats`
  liest an `read_wiki_file` vorbei, `publish` mischt drei Pfade, doppelte Prüfung interner Eingaben.

**App**
- **P2 `settings_routes.py`** (1296 Zeilen): jede Route ist eine Closure in einer einzigen `blueprint()`
  (ruff C901 152, 413 Anweisungen). → Zustand in `app.extensions`, Routen auf Modulebene, Paket `web/settings/`.
- **P3–P9** `_edit()` gibt es, fünf Routen machen es trotzdem von Hand; „Job starten“ fünfmal, „läuft ein Job?“
  sechsmal, „SSOT öffnen und Fehler abbilden“ siebenmal, zwei `ConfigUnusable`-Klassen.
- **P11** Die App rechnet Kernregeln selbst nach: Standard-DB, Verankerung, Heim-Wiki-Regel, Text der
  Wiederherstellungsfrage. → kleine öffentliche Helfer im Kern (keine Schemaänderung).
- **P17** `routes.py` ist zugleich Übersichts-Blueprint und Bibliothek der anderen Routen-Module.
- **P6/F3** **Ein Chat hat zwei Seiten** (`approval.html`, `chat.html`) mit zwei Bearbeiten-Routen, die denselben
  `spine wiki edit` aufrufen.

**Frontend**
- Dopplung auf Blockebene: Hinweise zum DB-Zustand dreimal mit abweichendem Wortlaut, Seitenkopf, Filterformular,
  Titelzelle, „Entfernen“-Formular fünfmal, Wiki- und Bankzeilen gleich gebaut mit rund 20-mal
  `given.x if given else …` (F4–F10).
- Einstellungsseite: 8 Karten (598 Zeilen) in gemischter Reihenfolge (Eingang, Verarbeitung, Ziele, Wartung
  durcheinander), Ein-Feld-Karten (Autor, Rohdaten), eine Karte mit zwei Formularen (Sprachmodell) (F11–F14).
- Laufanzeige fehlt auf den Chats-Seiten (F2); Format- und Anbieternamen uneinheitlich (`claude-code` vs.
  „Claude Code“, F16); `--faint` hat nur 3,3:1 Kontrast (F21); Tabellen bei 375 px unlesbar (F20).
- **F25** rund 100 der 146 Zeilen `app.js` gleichen nur aus, dass das ganze Laufpanel jede Sekunde ersetzt wird.

## 4. Tests

| # | Befund | Vorschlag |
|---|---|---|
| T5 | **Mutation überlebt:** `include_untagged` ließe auch markierte, nicht passende Chats durch – kein Test merkt es. | Fall ergänzen. |
| T6 | **Mutation überlebt:** die Wiederherstellung ohne `PRAGMA integrity_check`-Ablehnung bleibt grün; eine kaputte Sicherung würde eingespielt. | Test mit beschädigter Kopie. |
| T7 | Die Hash-Formel der Event-IDs (die „nicht anfassen“-Invariante) hängt an genau einem indirekten Test. | Goldwerte für `content_hash_id`, `compute_document_id`, `content_fingerprint`. |
| T8/T9 | „replaces“-Test prüft nicht, dass ersetzt wurde; rund 15 Stellen mit `>= 1`/`> 0` bei bekannten Zahlen. | genaue Werte. |
| T1–T4 | 8916 git-Aufrufe je Lauf; `/usr/bin/git` auf macOS ist ein langsamer Shim (15 ms statt 6 ms); ein Test wartet zweimal 5 s Busy-Timeout; keine Parallelisierung, kein Hänger-Schutz. | Sitzungsweite gitconfig, Repos einmal bauen und kopieren, Shim umgehen, Timeout als Konstante, `faulthandler_timeout`; xdist ausprobieren. |
| T10/T11 | rund 320 Testzeilen nageln genaues HTML fest, einige sogar CSS-Quelltext. | Semantische Haken (`data-*`), kleiner `html.parser`-Helfer, Logik in `queries` testen; CSS-Tests löschen. Vor bzw. mit dem Frontend-Umbau. |
| T13 | Der Schutz „offene DB-Verbindung lässt die Suite scheitern“ wirkt erst ab Python 3.13; die Umgebung hat 3.12.9. | Verbindungen per Fixture verfolgen oder 3.13 festlegen. |
| T14/T15 | App-Fixtures in 5–7 Dateien kopiert; die drei Riesendateien sind nach Projektgeschichte gegliedert („final review's fixes“, „plan E4“). | gemeinsame Fixtures, nach Verhalten aufteilen. |
| T20 | Kein Test prüft routenweit, dass der Sicherheitsschutz an jeder Route hängt. | `app.url_map` durchlaufen. |

21 der 23 Mutationen fielen auf (Dedup, Retry-Liste, Freigabe-Gate, Löschliste, Wiederherstellung, Push-Versuche,
`ENRICH_VERSION`, Referer-Prüfung u. a.).

## 5. Doku und Repo

- **Veraltet:** `docs/app.md` ohne Chats-Seite (D6) und ohne Sicherungskarte (D7); der Absatz „alles andere über
  die CLI“ (D8); README-Status „V2 wird gebaut … später eine App“ (D1), „drei Erweiterungspunkte“ statt vier (D2),
  „der Sync ist LLM-frei“ stimmt für die Wiki nicht (D22); Run-Log-Aktionen der Wiki unvollständig (D9).
- **Doppelt:** die README-Komponententabelle (15 KB) wiederholt `architecture.md` und lässt `spine_app` aus (D3);
  das Heim-Wiki wird an fünf Stellen eingerichtet erklärt (D20). Die Docs erzählen Abfrageparameter,
  `<details>`, Cookies und private Funktionsnamen nach (D21) – deshalb fielen D6/D7 hinten runter.
- **Hygiene:** `.coverage` nicht ignoriert (D13); `spine.toml.example` enthält die LAN-IP und einen persönlichen
  Pfad (D11); `spike/` verweist auf fehlende Skripte (D14); Pläne und Specs nennen interne Hostnamen (D15,
  unkritisch solange das Repo privat ist). Keine echten Geheimnisse im Repo.
- **`docs/superpowers`** ist 2,4 MB groß; alle 47 Pläne sind umgesetzt, mehrere V1-Specs überholt (Liste im
  Abschnitt „Zum Besprechen“).

## 6. Zum Besprechen (nichts davon wird ohne deine Entscheidung entfernt)

Meine Empfehlung steht jeweils dabei.

1. **Override-Flags von `sync`/`run`** (`--provider --bank --base-url --api-key --timeout --tags
   --include-untagged`) und „sync ohne `[[sink]]`“ (A13). Die App benutzt keins davon; sie kosten `SinkFlags`,
   eine Erkennung über `hasattr(args, "bank")`, einen künstlichen `SinkConfig("(flags)")`, ein optionales
   `provider` und 34 Testverweise. *Empfehlung:* streichen, `--sink` und `--replay` behalten.
2. **Cursor nach Sink-Namen statt nach (Anbieter, Bank)** (S16). Würde die künstliche `bank` des radar, die
   ConfigErrors zum Teilen einer Bank, eine Laufzeitwarnung und `seen_targets` überflüssig machen. Kosten:
   Umbenennen eines Sinks braucht dann ein `--replay`. Betrifft `sink_cursors` (Nebentabelle, nicht das Log).
   *Empfehlung:* machen, aber als eigener Schritt nach diesem Refactoring.
3. **V1-Schutz** (`has_v1_delete_trigger`, `refuse_v1_database`, A16) und Import von V1-Dumps. *Empfehlung:*
   löschen, falls keine V1-SSOT mehr existiert.
4. **„Ältere Formate“ ChatGPT, Perplexity, Hermes** – die App sagt selbst „fallen wahrscheinlich weg“. Hermes hat
   den Datenverlust S1. *Empfehlung:* entscheiden; bis dahin S1/S2 beheben.
5. **Zwei Mechanismen „wie die Heim-Wiki“** (W9): Wiki-Kopien holen sich den Stand in `finish`, die
   Zusammenfassungs-Bank über den Korrekturlauf des Runners; verschiedene Fehlerbehandlung. *Empfehlung:*
   auf den Runner-Weg vereinheitlichen, eigener Schritt.
6. **Sprache der erzeugten Wiki** (W12): Templates haben deutsche Überschriften, `SCHEMA.md`/Index/Review sind
   fest englisch, `language` steuert nur den Fließtext. *Empfehlung:* Templates je Sprache oder dokumentieren.
7. **Run-Log für `import`, `approve`, `reject`** (A18): `reject` löscht aus Sinks, schreibt aber keinen
   Laufeintrag.
8. **Hindsight: jedes 404 gilt als „Bank fehlt“** (S11) – dieselbe Korrektur würde das von dir aufgeschobene
   „Ablehnen vor der ersten Bank“ beheben.
9. **Kleinere Funktionen, deren Nutzen zu prüfen ist:** Manifest → Download-Links (rund 100 Zeilen,
   P), Schnellknöpfe „Aufnehmen/Entfernen“ an Bereichshinweisen (doppelt zum Ändern-Formular, F29), htmx für eine
   einzige Abfrage (F26), `_names_commit` als Inhaltsregel im Validator (S14), „Kopieren“ kopiert nur das
   Textfeld (F28), RUN_HINTS lesen englische Kernausgaben per Teilzeichenkette (stabile Codes wären robuster).
10. **Leerer Wiki-Name wird still zu „wiki“**, ein leerer Bankname wird abgelehnt – widerspricht „laut scheitern“.
11. **Doku-Umbau** auf rund 130 statt 362 KB (README schlank, Glossar in `architecture.md`, `spine.toml.example`
    als einzige Schlüssel-Referenz, `wiki.md` und `app.md` je zweigeteilt) und **Aufräumen von
    `docs/superpowers`**: überholt sind u. a. 2026-06-05-phase1-spine-design, 06-06-basics-normalizer-sink,
    06-07-mcp-write-ingest, 06-15-write-mcp, 06-05-read-only-memory-gateway, 06-08-config-import-sync-ergonomics,
    06-18-tagging-design, 06-11-claude-chat-normalizer-design, 06-03-knowledge-pipeline-concept; behalten müssen
    2026-11-10-v2-wiki-team-app-design (der Code zitiert §5.5.x), die Mockups (`app.css` verweist darauf) und die
    zwei von der Doku verlinkten Specs. Die 47 Pläne referenziert kein Code.
12. **`spike/`** (Phase-0-Notizen, `hindsight.env` mit Platzhaltern) archivieren oder löschen; die eine Tatsache,
    die die README daraus zitiert (Hindsight ersetzt nach `document_id`), nach `architecture.md`.

**Entscheidungen (Besprechung 2026-11-18):**
1. Override-Flags streichen; `--sink` und `--replay` bleiben.
2. Bleibt wie es ist (Cursor nach Anbieter und Bank).
3. V1-Schutz bleibt: es gibt noch eine V1-SSOT. Offen für später: wie ihre Daten einmalig in die V2 kommen,
   ggf. aus den Rohdaten neu eingelesen statt übertragen.
4. Ältere Formate bleiben vorerst.
5. Vereinheitlichen (eigener Schritt): Wikis sind Wikis mit verschiedenen Einstellungen; der Sonderweg stammt
   vermutlich aus der Zeit der Online-Heim-Wiki.
   **Geprüft, bleibt** (2026-11-18, `specs/2026-11-18-v2-offene-punkte-design.md`): Kopieren aus der Heim-Wiki und
   das Warten auf ihre Datei sind gewollt; vereinheitlichen ließe sich nur der Abgleich am Laufende, mit wenig Gewinn.
6. Nach dem Refactoring: ein Template-System mit mehreren Templates, eins je Wiki.
7. Fehlender Laufeintrag – nachtragen. **Erledigt** (8f3bbf5, 04def93): `import`, `approve`, `reject` schreiben
   einen Laufeintrag; die Übersicht überspringt nur erfolgreiche Entscheidungen.
8. Beheben. **Erledigt** (96ccf77): nur Hindsights „Bank '…' not found“ heißt „Bank fehlt noch“, jedes andere 404 ist
   ein Fehler; Ablehnen und Löschen vor der ersten Lieferung gehen.
9. a) Manifest → Download-Links bleibt vorerst. b) „Aufnehmen“/„Entfernen“ bleiben. c) htmx im Hinterkopf
   behalten; das Frontend ist funktional noch nicht fertig. d) Commit-Filter **entfernt** (05fbb2b): Der Schaden
   eines Commit-Hashes unter den Fakten (Rauschen) steht in keinem Verhältnis zu einer harten Regel, die auch
   `pre-commit`, Commit-Konventionen und „commitment“ traf; die Prompt-Regel bleibt, `ENRICH_VERSION` unverändert. e) „Kopieren“: war schon vor der Basis
   behoben (b2bc6d9), entfällt. f) Stabile Codes kommen mit der vollen Mehrsprachigkeit
   (Englisch als Basis, Deutsch): Design `specs/2026-11-18-v2-mehrsprachigkeit-design.md`, Plan
   `plans/2026-11-18-v2-mehrsprachigkeit.md`.
10. Ein leerer Wiki-Name scheitert laut, wie ein leerer Bankname.
11. `docs/superpowers` ist Historie und bleibt. Die regulären Docs (README, Architektur-Überblick,
    Beispielconfigs) werden einmal überblickt.
12. `spike/` löschen.

Zu den neuen Punkten aus Abschnitt 8:
- **ChatGPT:** Es gibt keinen aktuellen Export, nur einen alten; ChatGPT ist selbst ein „älteres Format“.
- **Templates (W12):** nächster Schritt nach diesem Refactoring. Im Frontend Templates anpassen, neue anlegen und
  je Wiki eins auswählen.
- **P13:** gesperrt statt dokumentiert (e36f8e3): Sicherung, Wiederherstellungs- und Löschvorschau und das Speichern
  einer Zusammenfassung halten den Job-Runner (`Runner.hold`); solange startet kein Lauf.
- **Englische Kernmeldungen:** nicht um jeden Preis eindeutschen; es gibt auch Nutzer mit wenig Deutsch. Gelöst über
  die Mehrsprachigkeit (siehe 9f): die App in Englisch und Deutsch, die CLI bleibt englisch, verschachtelte Gründe
  bleiben englisch.

## 7. Was gut ist und bleiben soll

- SSOT-Entwurf: Hash-Kette mit `prev_id` im Hash, Trigger für append-only, jede Datei erst ganz bauen und prüfen,
  dann anhängen; read-only-Verbindungen für alle Leser.
- Laute Konfiguration (unbekannte Schlüssel abgelehnt, `allow_abbrev=False`, Meldungen ohne URL oder Geheimnis).
- Sicherung/Wiederherstellung, Archiv, Löschliste; die App ruft für alles die CLI.
- Wiki: Symlink-Schutz, gehärtetes git-Umfeld (Token nur per `http.extraHeader`), `check_origin`, Forge-HTTP ohne
  Umleitungen, Konfliktbehandlung nur für eigene Dateien, saubere Trennung plan/pagefile/synth/pages.
- `SinkRunner.gate` mit `Verdict` als eine geordnete Entscheidung; Retry-Liste; `CursorStore`/`EnrichStore` als
  kleine Nebentabellen; `OpenAIChatClient` und `ask_json`.
- App: Sicherheitsschutz (Host-Liste, Origin/Referer, Cookie-Token, SameSite=Strict, kein Framing), `edit_config`
  prüft mit dem Kern und ersetzt atomar, Uploads sauber, `Runner` robust; jede Funktion ohne JavaScript nutzbar,
  keine Inline-Styles, Geheimnisse werden nie zurückgegeben.
- Tests: echte Grenzen (urlopen, FakeBank wie Hindsight, echtes git und SQLite, echter Flask-Client samt Schutz),
  Architekturwächter (`test_imports.py`, Import ohne Flask).

## 8. Umsetzungsstand (Nacht 2026-11-18)

Umgesetzt im Zweig `claude/v2-code-review-refactor-7796ec` (Basis `v2/develop` 9d9ded8, **nicht** gemergt) nach
[`plans/2026-11-18-v2-refactor.md`](../plans/2026-11-18-v2-refactor.md). Zwei Stränge parallel (Kern K0–K7, App
B0–B3), danach zusammengeführt (Z1–Z3). Nach jeder Phase hat ein eigener Prüfer (Opus) den Diff gelesen; seine
Befunde sind behoben.

**Zahlen:** Tests 2956 → 3090 (alle grün, 2 übersprungen: kein pwsh), Laufzeit 261 s → 161 s (git in den Tests: sitzungsweite gitconfig, echtes
git statt macOS-Shim). Funktionen über ruff-Komplexität 12: rund 20 → 6 (`load_config`, `_check_wikis`,
`_cmd_delete`, `ingest_path`, `validate_page`, `_prepare_wiki`). Die größte Funktion (Settings-Blueprint, 152) ist
weg. **Zeilen sind nicht weniger geworden:** Kern 14 437 → 14 748, App 5 489 → 6 202 Python-Zeilen; der Zuwachs
steckt in neuen kleinen Modulen (`fsio`, `errtext`, `request`, `wiki/git`), in Prüfungen, die vorher fehlten, und vor
allem im Einstellungspaket (Formularwerte und Ablehnungen in Python statt in Jinja, vier Unterseiten).

**Gegen echte Daten geprüft** (nur lesend, auf Kopien): Event-IDs vor und nach dem Umbau gleich für alle 1893
Dateien unter `knowledge/claude-code` und `knowledge/claude-chat` (22 729 Events); `stats`, `docs`, `check`,
`export` alt gegen neu auf einer Kopie der SSOT identisch, Export byte-gleich; Einlesen echter Dateien in eine
frische DB alt gegen neu byte-gleich; App-Rundgang durch alle Seiten auf einer Kopie, keine 500.

**Verhalten, das sich geändert hat** (alles beabsichtigt):
- `[[knowledge]] path` und die Standard-DB gelten relativ zum Ordner der `spine.toml`, `~` wird aufgelöst.
- Hermes- und ChatGPT-Dateien mit unlesbaren Zeilen, fehlenden Eltern, Zyklen werden abgelehnt (bleiben liegen)
  statt still teilweise eingelesen; claude-chat lehnt Zyklen, fehlende und doppelte uuids ab.
- `async_sources` nimmt Quellennamen; ein Formatname wie `claude-chat-export` ist ein Konfigurationsfehler mit Hinweis.
- `include_untagged` ohne `tags`, unlesbare oder Nicht-UTF-8-`spine.toml`, `~unbekannt/…` sind Konfigurationsfehler
  beim Laden.
- `stats`/`docs`/`export` legen keine DB mehr an (rc 2 „no database at …“).
- Archiv und Wiki ersetzen einen Symlink an ihrem Dateipfad, statt hindurchzuschreiben.
- git der Wiki läuft überall im gehärteten Umfeld; geerbte `GIT_CONFIG_*` bleiben für lokale Befehle wirksam.
- App: eine Seite je Chat (`/chats/chat?id=…&sink=…`), Einstellungen in vier Unterseiten
  (`/settings/eingang|verarbeitung|ziele|daten`), Laufpanel auf jeder Seite, abgelehnte Formulare öffnen an ihrer
  Meldung, „Quelle hinzufügen“ speichert `~` wie getippt. Alte URLs gibt es nicht mehr.

**Nicht umgesetzt** (bewusst): alles aus Abschnitt 6; S10 (der Zweig ist doch erreichbar); W8 teilweise
(Pull-Ergebnisse bleiben, Tests lesen sie); S18-Commit-Bündelung (würde die DB-Sperre über Netzaufrufe halten);
F25 (Laufpanel nur teilweise austauschen); T13/T15 (Verbindungs-Tracker, Aufteilen der Riesen-Testdateien).

**Neue Punkte zum Besprechen:**
- **V1-Schutz bleibt:** die lokale Kopie `knowledge/spine.db` (Stand September) hat noch die V1-Trigger; eine Sicherung
  davon lässt sich nicht wiederherstellen, die Löschvorschau verweigert. Abschnitt 6, Punkt 3 ist damit erst
  entscheidbar, wenn die SSOT auf dem Mini geprüft ist.
- **ChatGPT-Waisen- und Zyklusprüfung** ist nicht an einem echten ChatGPT-Export geprüft (keiner lokal); ein
  Fehlalarm würde die ganze `conversations.json` ablehnen. Vor dem Mergen über einen echten Export laufen lassen.
- **Index/Review der Wiki** nennen Kandidaten ab `vocabulary_chats` Chats statt fest „2“ (W14) – bitte bestätigen.
- **Gleichzeitige Aktionen in zwei Tabs** (Sicherung, Wiederherstellungs- und Löschvorschau, Zusammenfassung
  speichern während ein Lauf startet) sind dokumentiert statt gesperrt (P13).
- **Englische Kernmeldungen** erscheinen weiterhin in deutschen Hinweisen (Lösch- und Wiederherstellungsvorschau,
  Konfigurationsfehler).
- **Arbeitsweise:** Die Agenten für B0/B1 konnten im App-Worktree die Edit-Werkzeuge nicht benutzen (Ordner außerhalb
  der Session) und haben per Bash geschrieben; ab B2 liefen die App-Phasen in eigenen isolierten Worktrees.
