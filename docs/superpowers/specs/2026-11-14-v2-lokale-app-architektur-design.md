# Lokale App: Architektur (Projekt 3 der V2-Spec)

**Datum:** 2026-11-14
**Status:** Freigegeben am 2026-11-14; ergänzt am selben Tag um `content = "summary"` für
Hindsight und die Sprache je Wiki (beide auf `v2/develop` seit 6d38356, §5.7)
**Bezug:** V2-Spec `2026-11-10-v2-wiki-team-app-design.md`, §7 (lokale App) und §8 (Einzelinstanzen);
Entwürfe in `2026-11-10-v2-mockups/`. Dieses Dokument verfeinert §7. Wo es davon abweicht, gilt
dieses Dokument (Container und PyInstaller als Verteilweg, Wahl des Frameworks).

## 1. Worum es geht und warum

Der Nutzer zieht Projekt 3 vor, damit andere die Pipeline ausprobieren können. Ohne aufgeräumte
Oberfläche probiert kaum jemand so ein Werkzeug aus (Spec §1, Punkt 3). Die **Ziellinie** ist, dass
neue Nutzer die App selbst installieren, ihre eigenen Chats einlesen und sie ohne den Nutzer
betreiben, auf macOS und Windows. Noch ist es eine Demo: Der Code liegt nur beim Nutzer, die ersten
Fassungen werden als Zip direkt weitergegeben. Eine Server-Version wäre Version 3 (Spec §8.2).

Die Oberfläche wird sich mehrfach ändern. Dieses Dokument legt deshalb vor allem fest, **was stabil
bleibt und was billig umzubauen sein muss**, nicht den Feinschliff der Ansichten.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Reibungsloser Einsatz auf dem Desktop: installieren mit einem Skript, starten über eine
  Verknüpfung, die Oberfläche öffnet sich im Browser.
- Einrichtung über die Oberfläche. Die Nutzer sind technisch, richten aber lieber über eine
  Oberfläche ein als in einer Datei; eine Viertelstunde Einrichtung ist in Ordnung (Nutzer).
- Ist nichts konfiguriert, öffnet die App die Einstellungen; sonst die Übersicht (Nutzer).
- Ansichten umbauen ist billig: eine Ansicht ist eine Route, eine Lesefunktion und ein Template.
- Später ohne Umbau nachrüstbar: Hintergrundbetrieb mit Zeitplänen in der App, ein eigenes Fenster
  (`pywebview`), ein MCP-Zugang zur Pipeline.

**Nicht-Ziele (erste Fassungen)**
- Mehrbenutzerbetrieb, Anmeldung, Zugriff über das Netz. Eine Instanz gehört einer Person (§8.2).
- Neue Normalizer. Die App nutzt die bestehenden; Quellen sind Dateien in Ordnern (Nutzer, siehe
  §5.8). Der Umbau der Normalizer (OpenWebUI-Pull, Export-Uploads) ist ein eigenes Vorhaben.
- Zeitpläne und Autostart. Die App läuft, bis man sie beendet, startet aber nicht von selbst
  (§5.6).
- Schutz gegen Doppelbetrieb (App und Terminal gleichzeitig). Später eine Frage des Frontends,
  etwa Funktionen sperren, sobald Zeitpläne gesetzt sind (Nutzer).
- Ein MCP-Server, ein eigenes Fenster, Autostart.
- Der GitLab-Adapter in den Stufen A und B. Er folgt nach dem Vorführen als eigenes, kleines
  Vorhaben, vor der Ziellinie (Nutzer, §7). Kern umgesetzt und gegen gitlab.com geprüft am 2026-11-16 (Spec `2026-11-16-v2-gitlab-forge-design.md`); die App zieht nach (dort §7).
- Eine rein lokale Wiki ohne Forge in der App. Ohne Forge fehlen Bearbeiten und Teilen, und lokales
  Bearbeiten nachzubauen wäre aufwendig (Nutzer). Der Kern kann sie weiter, auf der Kommandozeile.

**Anti-Ziele (aus Spec §2, hier besonders scharf)**
- Etwas ist nur über die Oberfläche bedienbar.
- Eine Frontend-Build-Kette oder ein Berg an Abhängigkeiten.
- Die App macht den Kern abhängig von Paketen oder von sich.
- Ein Geheimnis (Token, `api_key`) erscheint in der Oberfläche, im Log oder in einer Fehlermeldung.
- Eine fremde Webseite im Browser des Nutzers kann über die lokale App etwas auslösen, etwa eine
  Freigabe privater Chats für eine Team-Wiki.

## 3. Rahmenbedingungen

- Der Kern (`spine/`) bleibt nur Standardbibliothek und weiß nichts von der App (Spec §3, §7).
- Das SSOT-Schema `events` ist tabu. Die App liest nur, sie schreibt nie direkt in die SSOT-Datei.
- `spine.toml` bleibt maßgeblich und ohne Oberfläche verständlich. Die App schreibt sie mit
  `tomlkit` und liest sie unmittelbar vor dem Schreiben neu ein (Spec §7).
- Keine Frontend-Build-Kette: Jinja2-Templates, htmx als einzelne Datei im Repo, eigenes CSS nach
  den Entwürfen.
- git ist Voraussetzung, weil der Wiki-Sink `git` als Programm aufruft. Wer ein GitLab- oder
  Forgejo-Konto hat, hat meist git; der Installer prüft es (Nutzer).
- macOS und Windows. Der Kern lief bisher nur auf macOS und Linux.
- Pre-v1-Regeln: keine Migrations-Shims und keine Migrationshinweise im Repo.
- Specs auf Deutsch, Code und englische Docs auf Englisch.

## 4. Ansätze

### 4.1 Technik der Oberfläche

| Weg | Bewertung |
|---|---|
| **Server-gerendertes HTML in Python** (Flask, Jinja2, htmx) | **gewählt.** Passt zu den Entwürfen (reines HTML/CSS), zum Kern und zur Haltung des Nutzers; keine Build-Kette. |
| Electron | verworfen. Bündelt Chromium und Node (100–150 MB), der Python-Kern liefe als Nebenprozess (Python also trotzdem nötig oder ein zweites Bündel), npm und electron-builder als Build-Kette, unsignierte Downloads stoßen an Gatekeeper und SmartScreen. Bringt am Ende nur ein eigenes Fenster. |
| Tauri | verworfen. Wie Electron, aber mit der Web-Ansicht des Betriebssystems statt Chromium und einer Hülle in Rust: leicht, aber Rust-Toolchain, Builds pro Betriebssystem, Signatur; Python bliebe Nebenprozess. |
| Desktop-Toolkits (Qt, Tk, NiceGUI, Flet) | verworfen. Passen nicht zu den HTML-Entwürfen, fühlen sich alt an oder verstecken das HTML hinter eigener Laufzeit; mehr Pflege (Nutzer: „fühlen sich meist alt an, aufwendiger in der Wartung“). |
| Go- oder Rust-Programm | verworfen. Der Kern bleibt Python, zwei Sprachen ohne Gewinn (Nutzer: „Go eher nicht“). |

Ein eigenes Fenster bekommt man später mit `pywebview` billiger als mit Electron oder Tauri: Es
zeigt dieselben Seiten in der Web-Ansicht des Betriebssystems, ohne Build-Kette (§5.10).

### 4.2 Wie die App mit dem Kern redet (die eigentliche Architekturfrage)

1. **Alles über die CLI.** Die App importiert `spine` nicht; jede Ansicht ruft einen CLI-Befehl mit
   `--json` auf. Strengste Trennung, aber jede Ansicht braucht erst einen JSON-Befehl im Kern, und
   jede Seite startet mehrere Python-Prozesse (je ~0,3 s): zäh.
2. **Lesen direkt, Handeln über die CLI.** Ansichten lesen über die Klassen des Kerns; alles, was
   etwas ändert, startet die App als `spine …` im Kindprozess. **Gewählt (Nutzer).**
3. **Service-Schicht, alles im Prozess.** Die `_cmd_*`-Funktionen aus `spine/cli.py` werden zu
   einer API mit Rückgabewerten umgebaut. Großer Umbau des Kerns mitten in V2; lange Läufe liefen in
   Threads im Webserver (Fortschritt, Abbruch und Hänger selbst lösen); die Oberfläche finge an, die
   API des Kerns zu formen.

Warum 2: Jede Aktion der Oberfläche ist per Bauart ein CLI-Befehl, das Anti-Ziel „nur über die
Oberfläche“ kann nicht eintreten. Ein hängender Lauf legt die Oberfläche nicht lahm; Abbrechen heißt
Prozess beenden. Lesen bleibt schnell. Der Preis: Die App hängt am Tabellen-Schema des Kerns. Sie
liegt deshalb im selben Repo, mit derselben Version und denselben Tests (§5.1).

### 4.3 Verteilung

| Weg | Bewertung |
|---|---|
| **Zip mit Wheel und Installer-Skripten, Installation per uv** | **gewählt.** Siehe §5.9. |
| PyInstaller-Bündel | verworfen. Ein unsigniertes Programm aus einer Mail oder einem Download blockieren Gatekeeper und SmartScreen; Virenscanner melden PyInstaller-Bündel oft als verdächtig; für Windows bräuchte es einen eigenen Build-Rechner. |
| Container | verworfen als Weg für den Desktop. Die Claude-Code-Chats liegen in `~/.claude/projects` (Mounts), Rechteprobleme, Docker nötig: anfällig für Fehlkonfiguration außerhalb des Werkzeugs (Nutzer). Für einen Server bleibt er möglich. |
| Installation mit vorhandenem Python (pip/venv) | verworfen. Das mitgelieferte `/usr/bin/python3` auf macOS ist 3.9.6, der Kern braucht 3.11+; unter Windows reicht die Spanne von „keins“ bis „Store-Fassung“. uv holt ein passendes Python selbst (Nutzer: „uv klingt so oder so sauberer“). |

### 4.4 Framework

**Flask** mit **waitress** als Server (Claudes Wahl, vom Nutzer nicht beanstandet). Flask ist
synchron wie der Kern und SQLite; waitress ist reines Python und läuft unter Windows sauber. Den
Fortschritt eines Laufs holt htmx per kurzer Abfrage (Polling). Starlette brächte asynchronen Code
und Server-Push, die hier nichts gewinnen.

## 5. Architektur

### 5.1 Pakete und Schichten

```
spine/            Kern, unverändert stdlib-only, weiß nichts von der App
spine_app/        die App (Paket im selben Repo und in derselben Distribution)
  queries/        LESEN: Funktionen, die schlichte Daten (Dataclasses, dicts) liefern, kein HTML
  actions.py      HANDELN: startet `spine …` als Kindprozess, hält dessen Ausgabe, kennt den Lauf
  settings.py     KONFIGURATION: liest/schreibt spine.toml mit tomlkit, prüft über den Kern
  instance.py     Instanz-Ordner finden/anlegen (§5.5)
  web/            Flask: Routen, Jinja2-Templates, static/ (htmx.min.js, app.css)
  launcher.py     Start: Port, laufende Instanz erkennen, Browser öffnen, Beenden (§5.6)
```

- **Regel der Schichten:** `queries`, `actions` und `settings` wissen nichts von Flask oder HTML.
  `web` ist nur Routen und Templates obendrauf. Ein späterer MCP-Server oder JSON-Endpunkt ist ein
  zweiter Aufsatz auf dieselben Schichten (§5.10).
- **Eine Ansicht** = eine Route in `web`, eine Funktion in `queries`, ein Template. Kein Zustand im
  Browser. htmx tauscht nur Teilstücke aus (Lauf-Fortschritt, Formularabschnitte).
- **Packaging:** optionales Extra `spine[app]` mit `flask`, `waitress`, `tomlkit` und einem
  Markdown-Renderer für die Themenseiten (etwa `markdown-it-py`, rein Python). Der Kern installiert
  sich weiter ohne Pakete. Einstiegspunkt `spine-app` (unter Windows als `gui-scripts`, damit kein
  Konsolenfenster aufgeht). Ohne das Extra bricht `spine-app` mit einer klaren Meldung ab.
- **Wächter-Test (neu):** Ein Test stellt sicher, dass `spine/` nur Module der Standardbibliothek
  und aus `spine` importiert. Bisher sichert das nur die Gewohnheit; mit Paketen im selben Repo wird
  ein versehentlicher Import zu leicht.

Warum `spine_app/` neben `spine/` statt `spine/app/`: Der Kern „weiß nichts von der App“ ist so am
Dateibaum ablesbar, und der Wächter-Test kann ganz `spine/` prüfen (Claudes Setzung).

### 5.2 Lesen (`queries`)

- Liest über die vorhandenen Klassen des Kerns: `EventLog` (`document_overview`, `stats`, Titel),
  `RunLog` (letzte Läufe, Zählwerte je Stufe), `EnrichStore` (Bereiche, Themen-Labels),
  `ApprovalStore`/`ApprovalGate`, die Konfiguration über `spine.config.load_config` und die
  Arbeitskopien der Wikis (Chat-Dateien, `_meta/pages/`, gerenderte Seiten).
- Wo eine Ansicht Logik braucht, die heute nur in `spine/cli.py` steckt (etwa die offene
  Freigabeliste in `_list_approvals`, die den Gate des Sink-Runners fragt), wird genau diese Funktion
  in das passende Kernmodul verschoben und von CLI und App gemeinsam genutzt. Keine Kopie in der App.
  Das geschieht je Bedarf, nicht als Vorab-Umbau.
- Jede Abfrage öffnet ihre Verbindungen und schließt sie wieder (der Kern öffnet SQLite pro Klasse);
  kein Verbindungspool. Ein Lauf im Kindprozess kann gleichzeitig schreiben; SQLite verkraftet einen
  Schreiber neben Lesern. Ist die Datenbank gesperrt, zeigt die Ansicht das, statt abzustürzen.
- Ohne `[enrich]` gibt es keine Themen; die Ansicht entfällt. **Freigaben hängen nicht an
  `[enrich]`:** Jeder Sink mit `approval = "manual"` bekommt einen Freigabe-Gate
  (`spine/wiring.py`), auch ein Team-Hindsight mit ganzen Chats (Meilenstein T lief vor der
  Anreicherung). Die Freigabe-Ansicht erscheint also, sobald ein solcher Sink konfiguriert ist. Das
  korrigiert Spec §7 („ohne LLM entfallen Themen und Freigaben“).

### 5.3 Handeln (`actions`)

- Alles, was etwas ändert, startet den Kern als Kindprozess:
  `<python> -m spine <befehl> … --config <instanz>/spine.toml`, mit dem Python der App-Umgebung
  (`sys.executable`). Arbeitsverzeichnis ist der Ordner der `spine.toml`; dann gelten relative
  `[[knowledge]]`-Pfade dort, wie heute vom Repo-Wurzelordner aus. Umgebung: `PYTHONUTF8=1` (Windows,
  siehe §8).
- Die Ausgabe (stdout und stderr) landet zeilenweise in einem Puffer im Speicher und in einer
  Logdatei unter `<instanz>/logs/`. Die Oberfläche fragt den Puffer per htmx ab, solange der Lauf
  läuft. Das Ergebnis danach liest sie aus dem Laufprotokoll (`runs`: rc, Zählwerte, Fehler,
  Warnungen) für die Befehle, die eines schreiben; für die anderen zählen rc und Ausgabe.
- **Ein Lauf zur Zeit** je App: Läuft einer, sind die Knöpfe für weitere gesperrt. Läufe, die
  jemand gleichzeitig im Terminal startet, verhindert die App nicht (Nicht-Ziel, §2).
- Abbrechen beendet den Kindprozess (unter Windows ohne Signale: `terminate`). Was der Kern bis
  dahin geschrieben hat, bleibt; sein Laufprotokoll zeigt den Lauf als unvollendet.
- Was die App anstößt, sind die vorhandenen Befehle: `run` („Jetzt aktualisieren“), `ingest`,
  `enrich`, `sync`, `wiki regen|relabel`, `delete --yes`, `approve`, `reject`, dazu `check` und
  `wiki init` (neu, §6).
- „Jetzt aktualisieren“ ist `run --enrich`, sobald `[enrich]` konfiguriert ist; sonst `run`. Ohne
  `--enrich` hielte der Wiki-Sink jeden neuen Chat zurück, bis seine Anreicherung aktuell ist.
- **In Portionen, bis alles drin ist** (Nutzer: „Batches wären wohl gut, wobei schon alles rein
  soll“). Die App ruft `run --enrich --limit <N>` so oft hintereinander auf, bis das Laufprotokoll
  `enrich.n_left = 0` meldet. Sie hört früher auf, wenn eine Portion nichts angereichert hat
  (`n_enriched = 0`, etwa weil nur noch dauerhaft scheiternde Chats übrig sind), oder wenn der
  Nutzer „Anhalten“ drückt; dann endet die laufende Portion regulär, und keine weitere startet. Die
  Anreicherung nimmt die neuesten Chats zuerst; ein neuer Nutzer sieht also früh seine aktuellen Themen,
  und jede Portion liefert aus (ein Wiki-Commit je Lauf). Die Oberfläche zeigt „x von y
  angereichert“. `N` steht in `[app] enrich_batch` (Vorgabe wählt der Bauende). Der große Rest
  beim ersten Lauf sind vor allem claude.ai-Exporte; Claude Code hält ohnehin nur rund 30 Tage vor
  (Nutzer). Dafür braucht `run` im Kern `--limit` (§6).
- Ein langer Lauf (etwa der erste mit vielen LLM-Aufrufen) läuft weiter, wenn man den Tab schließt,
  und die Übersicht zeigt ihn beim nächsten Öffnen. „Beenden“ während eines Laufs fragt, ob er
  abgebrochen oder abgewartet werden soll.

### 5.4 Konfiguration schreiben (`settings`)

- Formulare ändern einzelne Abschnitte (`[[knowledge]]`, `[enrich]`, ein `[[sink]]`, `[app]`).
- Ablauf beim Speichern:
  1. `spine.toml` mit `tomlkit` frisch einlesen (Handänderungen in anderen Abschnitten bleiben,
     samt Kommentaren und Reihenfolge).
  2. Die Änderung anwenden.
  3. Als `spine.toml.new` in **denselben Ordner** schreiben (dann lösen sich relative Pfade wie
     `token_file` gleich auf) und mit `spine.config.load_config` prüfen.
  4. Lehnt der Kern ab: Datei verwerfen, seine Meldung am Formular zeigen. Sonst `os.replace` auf
     `spine.toml` (atomar).
- Gültig ist damit, was der Kern für gültig hält; die App hat keine zweite Prüfung der Pipeline-
  Konfiguration. Unbekannte Schlüssel sind dort schon ein Fehler (Spec §6).
- Änderten Formular und Hand gleichzeitig denselben Schlüssel, gewinnt das Speichern zuletzt
  (derselbe Nutzer; bewusst einfach).
- **Geheimnisse** stehen nie in `spine.toml` (Nutzer: „alle so oder alle so“; Claude: alle als
  Datei). Die App schreibt jeden Token und `api_key` in eine eigene Datei unter `<instanz>/secrets/`
  (macOS: Modus 0600; Windows: im Benutzerprofil, ohne eigene ACL) und trägt `…_file` ein. Die
  Oberfläche zeigt nur „gesetzt“ und „ersetzen“, nie den Wert. Warum Dateien: Andere Nutzer werden
  dem Entwickler ihre `spine.toml` schicken, wenn etwas hakt; ohne Geheimnisse darin geht das gefahrlos.
  Dafür braucht der Kern `…_file`/`…_env` überall (§6).
- `[app]` in `spine.toml` hält die Einstellungen der App (zunächst `port` und `enrich_batch`;
  später Hintergrund, Fenster). Der Kern nimmt diese Tabelle an, ohne sie zu prüfen; die App prüft sie selbst (§6).

### 5.5 Instanz-Ordner

- Eine Instanz liegt in einem Ordner: `spine.toml`, `spine.db`, `secrets/`, `knowledge/<quelle>/`
  für hochgeladene Dateien, die Arbeitskopien der Wikis, `logs/`, `app.json` (§5.6).
- Vorgabe: macOS `~/Library/Application Support/<App>/`, Windows `%LOCALAPPDATA%\<App>\`. `<App>`
  ist der Name, der noch fehlt (Entwurf: „Knowledge“, Arbeitstitel). Unter Windows bewusst nicht
  `%APPDATA%` (Roaming): Auf verwalteten Rechnern mit servergespeicherten Profilen oder umgeleiteten
  Ordnern liegt es auf einer Netzfreigabe, und SQLite im WAL-Modus (den der Kern nutzt) funktioniert
  dort nicht.
- Die Arbeitskopien der Wikis legt `spine wiki init` an (§6): ein Klon von `web_url` mit dem Token
  aus der Datei. Das Repo legt der Nutzer vorher leer in der Forge an und trägt die Adresse ein. Die
  App ruft dafür den Befehl auf und fasst git nicht selbst an.
- `spine-app --config PFAD` nimmt stattdessen eine vorhandene `spine.toml`; ihr Ordner ist dann die
  Instanz. So zeigt der Nutzer die App mit seinen echten Daten aus dem Repo-Ordner, und wer die CLI
  nutzt, zeigt sie auf denselben Ordner.
- Beim ersten Start legt die App den Ordner und eine minimale `spine.toml` an
  (`db = "spine.db"`). Erst eine Quelle macht die Instanz „konfiguriert“ (§5.7).

### 5.6 Prozess, Start und Ende

- `spine-app` startet den Server auf `127.0.0.1`, nie auf einer anderen Adresse. Port aus
  `[app] port` (Vorgabe: ein fester Wert, vom Bauenden gewählt); ist er von einem fremden Programm
  belegt, nimmt die App einen freien und sagt es.
- **Eine App je Instanz:** `app.json` im Instanz-Ordner hält PID und Port. Startet man die App
  erneut und läuft schon eine, öffnet der zweite Start nur den Browser auf die laufende und endet.
  Ob dort wirklich die eigene App antwortet, prüft der Start mit einer Challenge: Er schickt
  `/health` eine Zufallszahl, und nur wer das Geheimnis der Instanz kennt, kann den HMAC darüber
  zurückgeben. Sonst bekäme ein fremder Server, der nach einem Absturz den alten Port belegt, die
  Start-URL samt Geheimnis (Abschluss-Review von Stufe A, 2026-11-14).
- Nach dem Start öffnet die App den Standardbrowser (`webbrowser`), außer mit `--no-browser`.
- **Die App läuft, bis man sie beendet** (Nutzer: „doch dauerlaufen lassen“): über den Menüpunkt
  „Beenden“ oder mit der Abmeldung vom Rechner. Den Tab zu schließen beendet nichts; die
  Verknüpfung öffnet ihn wieder. Im Leerlauf kostet der Prozess nur einige zig MB. Ein Symbol in
  der Menüleiste bzw. im Infobereich gibt es vorerst nicht (zusätzliches Paket, auf macOS eine
  eigene Ereignisschleife); es wäre ein späterer Ausbau.
- Ein Log der App selbst liegt unter `<instanz>/logs/` (es gibt keine Konsole). Es enthält nie
  Geheimnisse.

### 5.7 Ansichten und Startlogik

- **Startlogik:** Ist die Instanz nicht konfiguriert (keine `spine.toml`, oder der Kern lehnt sie ab,
  oder kein `[[knowledge]]`), öffnet die App die Einstellungen; eine abgelehnte `spine.toml` zeigt
  dort die Meldung des Kerns. Sonst die Übersicht (Nutzer).
- **Einstellungen** (Entwurf `wiki-einstellungen.html`): Quellen, Sprachmodell (`[enrich]`),
  Bereiche, Wikis (`[[sink]]` mit `provider = "wiki"`), Hindsight (optional). Später: Zeitplan. Je
  Abschnitt ein Knopf „Prüfen“ (über `spine check`, §6).
- **Wikis nur mit Forge:** In den Stufen A und B Forgejo (Adapter vorhanden); zum Zeigen reicht das
  (Nutzer). GitLab kommt nach dem Vorführen als eigenes, kleines Vorhaben (neuer
  Forge-Adapter, Spec §6); zuerst will der Nutzer „was zum Anfassen“. Kern umgesetzt und gegen gitlab.com geprüft am 2026-11-16 (Spec `2026-11-16-v2-gitlab-forge-design.md`); die App zieht nach (dort §7). Eine Wiki ist optional,
  solange jeder Hindsight-Sink ganze Chats bekommt (`content = "chat"`); ein Sink mit
  `content = "summary"` braucht die eigene Wiki (siehe unten).
- **Sprache:** Im Abschnitt Sprachmodell steht `[enrich] language`, die Sprache der
  Zusammenfassungen und damit der Chat-Dateien. Jede Wiki hat zusätzlich ein Feld `language` für
  ihre Seiten (leer heißt: wie `[enrich] language`). Weicht sie vom Deutschen ab, weist das Formular
  darauf hin, dass die mitgelieferte Seitenvorlage deutsche Überschriften hat und eine eigene
  `page_template` nötig ist.
- **Hindsight:** Je Bank die Wahl `content = "chat"` (ganze Chats, Vorgabe) oder `"summary"` (je Chat
  die Zusammenfassung aus der eigenen Wiki), dazu `approval` und `with_author` für eine Team-Bank.
  Die Hilfe im Formular gibt die Empfehlung aus `docs/sinks.md` wieder: die eigene Bank `chat`, eine
  Team-Bank eher `summary`, weil man genau den Text freigibt, den sie bekommt. `summary` ist erst
  wählbar, wenn eine Wiki konfiguriert ist. Die übrigen Regeln (eigene Bank, Bereiche innerhalb
  derer der eigenen Wiki, kein `async_sources`) prüft wie immer der Kern beim Speichern (§5.4); die
  App zeigt seine Meldung am Formular.
- **Bereiche:** ein Textfeld, das die Bereichsdatei der Instanz (`<instanz>/areas.txt`, in
  `[enrich] areas` eingetragen) im Format von `areas.txt.example` schreibt, mit Format und Beispiel
  als Hilfe, aber ohne vorgefüllte Liste. Eine Standardliste kommt nicht mit der App: Der Nutzer
  pflegt die Liste selbst, nach einer Vorgabe seines Teams (Nutzer). Ohne mindestens einen Bereich
  lehnt der Kern `[enrich]` ab; die Einrichtung führt deshalb über dieses Feld. Wie Team-Vorgaben
  zur Liste kommen und was jemand in mehreren Teams tut, steht in §5.12.
- **Übersicht** (Entwurf, Ansicht 1): Zählwerte, letzter Lauf und sein Ergebnis aus `runs`, zuletzt
  geänderte Themen, Stand der Quellen und Wikis, „Jetzt aktualisieren“ mit Live-Ausgabe.
- **Später** (Stufen, §7): Themen (Themenseite aus der Arbeitskopie, Entwurf Ansicht 2), Chats
  (Liste, Zusammenfassung, „Bearbeiten“ öffnet die Datei in Forgejo oder GitLab, Löschen mit
  Vorschau), Freigaben (je Chat und Ziel, Spec §6), Team-Wikis.
- **Freigaben und Zusammenfassungen** (Stufe E): Bei einem Sink mit `content = "summary"` zeigt die
  Freigabe genau das Dokument, das die Bank bekäme (die Lesefunktion hinter
  `spine approvals --show`). Die Ansicht sagt dazu, was der Kern seit 6d38356 tut: Eine Korrektur
  der Zusammenfassung in der Wiki (über „Bearbeiten“) erreicht jede Bank, die den Chat schon hat, am
  Ende des nächsten Laufs ohne neue Freigabe. Wächst der Chat, wird er dagegen erneut gefragt.
- **Wartende Chats:** Ein Chat für eine Wiki-Kopie oder einen Summary-Sink wartet, bis die eigene
  Wiki seine Datei hat (`deferred`). Die Übersicht zeigt solche Zählwerte aus dem Laufprotokoll als
  „wartet“, nicht als Fehler.
- „Nächster Lauf“ aus dem Entwurf entfällt bis zur Zeitplan-Stufe.

### 5.8 Quellen

- Die erste Fassung nutzt die bestehenden Normalizer (Nutzer). Eine Quelle ist ein
  `[[knowledge]]`-Eintrag: ein Ordner (oder eine Datei) und ein Format. Der Nutzer arbeitet selbst
  weiter so; Dateien, die jemand von Hand in den Ordner legt, liest der nächste Lauf genauso ein.
- **Claude Code:** Vorschlag `~/.claude/projects` (unter Windows `%USERPROFILE%\.claude\projects`),
  direkt gelesen, nicht kopiert. Claude Code löscht alte Verläufe nach `cleanupPeriodDays`
  (Vorgabe 30 Tage). Solange es keine Zeitpläne gibt, liest die App nur, wenn sie offen ist; wer sie
  seltener als monatlich öffnet, verliert Chats. Das Formular sagt das und nennt die Einstellung in
  `~/.claude/settings.json`. Die App ändert diese Datei nicht selbst (Claudes Setzung).
- **claude.ai:** Ordner `<instanz>/knowledge/claude-chat/`. „Datei hinzufügen“ lädt eine Export-
  Datei (heute aus dem Konsolen-Snippet) hoch und legt sie in diesen Ordner; der nächste Lauf liest
  sie ein. Ein gleichnamiger Upload bekommt einen Zusatz im Namen. Doppeltes Einlesen schadet nicht
  (Hash-Identität).
- Die Formularliste bietet alle Formate an, die `NORMALIZERS` kennt; ChatGPT, Perplexity und Hermes
  sind derzeit kein Schwerpunkt (Nutzer), kosten in einer generischen Liste aber nichts.
- **Nahtstelle für den Umbau der Normalizer:** Später kommen Quellen, die selbst holen (OpenWebUI
  per API mit Token), und Uploads von Exporten (OpenWebUI, claude.ai). Die App kennt dafür zwei
  Arten: *Ordner* (heute) und *Abholen* (später, eigener Abschnitt im Formular, Token als Datei wie
  in §5.4). Die Formulare sind von Hand geschriebene Templates; ein generischer Formulargenerator
  lohnt sich für vier, fünf Quellenarten nicht.

### 5.9 Installation, Verteilung, Update

- **Lieferung:** ein Zip je Version, direkt weitergegeben (Nutzer). Inhalt:
  das Wheel (`spine-<version>-py3-none-any.whl`, mit `uv build` gebaut), `install.sh` (macOS),
  `install.ps1` plus `install.cmd` (Windows), eine kurze Anleitung. Ein Skript unter `tools/` baut
  das Zip.
- **Was der Installer tut:**
  1. git prüfen. Fehlt es: abbrechen mit dem Einzeiler (`xcode-select --install` bzw.
     `winget install Git.Git`). Selbst installieren tut er es nicht (braucht Admin-Rechte bzw. einen
     Dialog).
  2. uv prüfen, sonst mit dem offiziellen Installer von uv installieren.
  3. `uv tool install --force "<wheel>[app]"`: eigene Umgebung, passendes Python holt uv selbst.
  4. Verknüpfung anlegen: macOS ein kleines `.app`-Bündel in `~/Applications/` (Shell-Skript als
     Programm; lokal erzeugt, daher ohne Quarantäne-Flag), Windows ein Startmenü-Eintrag auf
     `spine-app.exe`.
  5. Die App einmal starten.
- **Start der Skripte:** Ein heruntergeladenes Skript bremsen die Betriebssysteme. macOS: im
  Terminal `sh install.sh` (ein Doppelklick auf ein `.command` aus dem Netz scheitert an
  Gatekeeper). Windows: Doppelklick auf `install.cmd`, das PowerShell mit
  `-ExecutionPolicy Bypass` auf `install.ps1` startet.
- **Update:** neues Zip, dasselbe Skript noch einmal. Der Instanz-Ordner bleibt unberührt.
- **Deinstallieren:** `install.sh --uninstall` bzw. `install.ps1 -Uninstall` entfernt Umgebung und
  Verknüpfung; der Instanz-Ordner bleibt, bis der Nutzer ihn löscht.
- **Netz beim Installieren:** uv lädt Python (von GitHub) und die Pakete (von PyPI). Blockiert ein
  restriktiver Proxy das, ist der Ausweg, uv und die Pakete ins Zip zu legen (§8).

### 5.10 Spätere Ausbauten und ihre Nahtstellen

- **Autostart und Zeitpläne:** Schalter „beim Anmelden starten“ in `[app]`; ein Autostart-Eintrag
  (macOS LaunchAgent mit `RunAtLoad`, Windows Autostart-Ordner) startet `spine-app --no-browser`. Den Zeitplan führt die App aus; er steht in
  `spine.toml`, das Format legt die Zeitplan-Stufe fest. Ohne App plant weiter cron (etwa auf dem
  Mini). Die Prozessform aus §5.6 (ein langlebiger Server mit einem Lauf zur Zeit) trägt das schon.
  Dann auch: Doppelbetrieb im Frontend behandeln (Nutzer).
- **Eigenes Fenster:** `[app] window = true` öffnet `pywebview` statt des Browsers, auf denselben
  Server. Nichts sonst ändert sich.
- **MCP:** ein zweiter Aufsatz auf `queries` und `actions` (Status, Läufe anstoßen, Suche in den
  eigenen Chats). **Freigaben werden nie über MCP angeboten:** Ein Agent, der private Chats für eine
  Team-Wiki freigibt, wäre das Anti-Ziel aus Spec §2 (Claudes Setzung).

### 5.11 Sicherheit auf localhost

Eine lokale Web-App ist für fremde Webseiten im selben Browser erreichbar. Dagegen:

- Nur `127.0.0.1`.
- **Host-Prüfung:** Jede Anfrage muss `Host: 127.0.0.1:<port>` oder `localhost:<port>` tragen; sonst
  403. Das verhindert DNS-Rebinding.
- **Origin-Prüfung:** Jede ändernde Anfrage (nur POST; GET ändert nie etwas) muss einen `Origin`
  (ersatzweise `Referer`) der App selbst tragen; sonst 403. Das verhindert, dass eine fremde Seite
  ein Formular an die App schickt.
- **Geheimnis der Instanz als Cookie:** Host- und Origin-Prüfung stoppen nur Browser. Auf einem
  Rechner mit mehreren Benutzern (Terminalserver, geteilter Mac) erreicht jeder `127.0.0.1`, und ein
  `curl` mit gefälschtem `Origin` käme durch. Deshalb hält die Instanz ein zufälliges Geheimnis in
  `<instanz>/secrets/app.secret` (nur für den Benutzer lesbar). Der Launcher öffnet einmal eine
  Start-URL damit; die App setzt daraus ein Cookie (`HttpOnly`, `SameSite=Strict`, lange gültig) und
  leitet ohne Geheimnis in der Adresszeile weiter. Jede Anfrage ohne gültiges Cookie bekommt eine
  Seite „Bitte über die Verknüpfung öffnen“. Lesezeichen funktionieren, solange das Cookie lebt,
  auch nach einem Neustart der App (Claudes Setzung).
- **Grenze des Cookies:** Browser schicken Cookies für `127.0.0.1` an jeden Port. Jeder andere
  lokale Server, den der Nutzer im Browser öffnet, bekommt das Cookie also mit. In Stufe A ist sein
  Wert das Geheimnis selbst; es zu löschen (bei beendeter App) erneuert es. **Entschieden für
  Stufe B** (Claudes Setzung): Das Cookie bekommt einen Wert je Start der App. Ein abgeflossener
  Wert gilt dann nur bis zum nächsten Beenden, und das Geheimnis steht in keinem Cookie-Header
  mehr. Lesezeichen funktionieren trotzdem weiter, weil jeder Start über die Verknüpfung die
  Start-URL ohnehin öffnet; nur ein Lesezeichen nach einem Autostart mit `--no-browser` landet auf
  der gesperrten Seite.
- **Kein Einbetten:** Jede Antwort trägt `X-Frame-Options: DENY` und
  `Content-Security-Policy: frame-ancestors 'none'`. Eine Seite auf einem anderen lokalen Port gilt
  dem Browser als dieselbe Site und könnte die App sonst in einem Rahmen zeigen und Klicks darauf
  umlenken (Abschluss-Review von Stufe A).
- Templates escapen automatisch (Jinja2-Autoescape); Chat-Inhalte und Markdown aus den Wikis werden
  ohne rohes HTML gerendert.

### 5.12 Bereiche über mehrere Teams (Ausblick, Projekt 2)

Was der Kern heute schon trägt: Die Bereichsliste einer Instanz ist eine Datei, und jede Team-Wiki
und jedes Team-Hindsight wählt mit `tags = [...]` die eigenen Bereiche daraus. Die Abdeckungsregel
(Spec §5.5.5) verlangt nur, dass diese Bereiche in denen der eigenen Wiki liegen. Wer in mehreren
Teams ist, führt deshalb eine **längere Liste, die die Bereiche aller seiner Teams enthält**, plus
eigene; jeder Team-Sink filtert seine heraus. Das entspricht dem, was der Nutzer in Erinnerung hat,
und braucht keine Änderung am Kern.

Offen ist nur, **woher die Vorgabe eines Teams kommt**. Vorschlag für Projekt 2, nicht für diese
Stufen: Die Team-Wiki trägt ihre Bereiche als Datei im eigenen Repo (etwa `_meta/areas.txt`). Die App
vergleicht sie mit der Liste des Nutzers und bietet an, fehlende Bereiche zu übernehmen. Der Nutzer
bleibt Herr seiner Liste, Abweichungen fallen aber auf. Eine Standardliste mit der App wäre der
Rückfall, falls das nicht trägt; sie würde sich mit jedem neuen Team ändern. Zu klären bleibt dann
auch, was gilt, wenn zwei Teams denselben Bereichsnamen für Verschiedenes nutzen.

## 6. Änderungen am Kern

Klein und je für sich begründet; keine davon macht den Kern von der App abhängig.

1. **Geheimnisse einheitlich:** Jeder geheime Wert (`api_key` von LLM, Hindsight und radar, Tokens der
   Forges) wird als `…_file` oder `…_env` angegeben, nach dem Muster von `read_token`. Das direkte
   `api_key` in `spine.toml` entfällt (Pre-v1: Der Nutzer passt seine eigenen Konfigurationen einmal
   von Hand an). Die Override-Flags der CLI (`--api-key`) bleiben, sie sind keine Konfiguration.
2. **`[app]` in `spine.toml`:** Der Kern nimmt die Tabelle an und prüft ihren Inhalt nicht
   (`_TOP_LEVEL_KEYS` um `app` erweitern, mit Kommentar, dass sie der App gehört). Warum nicht eine
   eigene `app.toml`: eine Datei, die der Nutzer kennt (Claudes Setzung).
3. **`spine check` (neu, nur lesend):** prüft die Konfiguration und die Erreichbarkeit dessen, was
   sie nennt: Quellordner vorhanden, Wiki-Repos (`check_repo`) und Token, LLM-Endpunkt antwortet,
   Hindsight erreichbar. Optional auf einen Abschnitt eingeschränkt. Nutzt der Knopf „Prüfen“, nützt
   aber genauso auf der Kommandozeile (Claudes Setzung).
4. **`spine wiki init` (neu):** legt die Arbeitskopie einer Wiki an, die ein `[[sink]]` mit Forge
   nennt: ein Klon von `web_url` mit dem Token aus `token_file`/`token_env`, ohne den Token in der
   Remote-URL oder einer Ausgabe zu hinterlassen. Setzt `core.autocrlf = false`. Ein vorhandenes,
   passendes Repo lässt es unberührt; eine Wiki ohne Forge legt der CLI-Nutzer wie heute selbst an. Heute verlangt
   `check_repo` ein vorhandenes Repo („git init or clone it first“), und ohne diesen Befehl müsste
   die App git und Token selbst anfassen, was §4.2 bräche (Claudes Setzung).
5. **`run --limit N`:** reicht `--limit` an die Anreicherung von `run --enrich` durch, wie es
   `enrich --limit` schon kann. Die übrigen Chats warten auf den nächsten Lauf (`n_left`). Nötig für
   die Portionen (§5.3).
6. **Lesefunktionen aus `cli.py` herauslösen,** wo eine Ansicht sie braucht (§5.2), je Bedarf.
7. **Windows:** einmal die Testsuite unter Windows laufen lassen; Dateizugriffe ohne
   `encoding="utf-8"` nachziehen, wo sie Text lesen oder schreiben. Die Arbeitskopien der Wikis
   bekommen `core.autocrlf = false` gesetzt (durch `wiki init`, bei vorhandenen Repos durch den
   Nutzer), damit git die Zeilenenden der Markdown-Dateien nicht ändert (Fingerprints, Diffs).
8. **Wächter-Test** für stdlib-only (§5.1).
9. **Schreibgeschützter Zugriff** (in Stufe A dazugekommen): `connect(..., readonly=True)` und
   `EventLog`/`RunLog(readonly=True)` öffnen die SSOT als `file:…?mode=ro`, ohne PRAGMA, DDL oder
   mkdir. Die App liest nur so. Sonst hätte schon ihr Lesen eine leere Datei zur Datenbank
   gemacht, einer alten Kopie die Tabelle `runs` angelegt oder den Journal-Modus umgestellt, und
   während eines Laufs hätte sie um die Schreibsperre konkurriert.
10. **Build-Backend** (in Stufe A dazugekommen): `pyproject.toml` nennt `setuptools.build_meta`.
    Ohne `[build-system]` behandelt uv das Projekt als virtuell und installiert keinen
    Einstiegspunkt.

## 7. Stufen (Vorschlag)

| Stufe | Inhalt | Vorzeigbar als |
|---|---|---|
| A: Gerüst | Kern-Änderungen 1, 2, 8; `spine_app` mit Instanz-Ordner, Launcher (Port, `app.json`, Browser, Beenden), Sicherheit (§5.11), Übersicht nur lesend mit echten Daten über `--config` | Demo auf dem Rechner des Nutzers. **Fertig am 2026-11-14** (bis 1f081d2). Gegen eine Kopie einer echten V2-Instanz geprüft: 734 Chats wie `spine docs`, 75 Themen wie `_meta/pages`, letzter Lauf richtig; Doppelstart übergibt, „Beenden“ nur mit eigenem Ursprung, kein Geheimnis im Log |
| B: Einrichtung und Laufen | Einstellungen (Quellen mit Upload, Sprachmodell, Bereiche, eigene Wiki mit Forgejo, Hindsight), `spine check`, `spine wiki init`, `run --limit`, Speichern über tomlkit mit Prüfung durch den Kern, „Jetzt aktualisieren“ in Portionen mit Live-Ausgabe, Startlogik | Ein neuer Nutzer richtet in 15 Minuten ein; **„was zum Anfassen“** |
| GitLab | Forge-Adapter für GitLab (eigener Plan, nach dem Vorführen; Nutzer: „sollte nicht so lange dauern“). Voraussetzung der Ziellinie: Andere erreichen das private Forgejo des Nutzers nicht | Wiki eines anderen Nutzers auf GitLab. **Kern umgesetzt und gegen gitlab.com geprüft am 2026-11-16 (Spec `2026-11-16-v2-gitlab-forge-design.md`); die App zieht nach (dort §7)** |
| C: Installieren | Zip-Bau, `install.sh`, `install.ps1`/`install.cmd`, Verknüpfungen, Update, Deinstallieren; Windows-Test des Kerns (Änderung 7) | **Ziellinie:** Ein neuer Nutzer installiert selbst. **Auf macOS fertig am 2026-11-15** (bis db82338). Dazu gekommen: Sperre `app.lock` (zwei Doppelklicke, ein Server), `spine-app --quit` (Update und Deinstallation beenden die laufende App), uv nimmt immer ein eigenes Python (`--python '>=3.11'`, nur verwaltete; ein frischer Mac hat nur 3.9), das Bündel startet die App im Hintergrund und endet. In Wegwerf-HOMEs geprüft: Installation mit und ohne vorhandenes uv, Start über `Spine.app` per LaunchServices, Doppelstart, Update bei laufender App, Deinstallation (Instanz-Ordner bleibt). **Offen:** alles unter Windows (Kern-Testsuite, Installer nur statisch geprüft: ExecutionPolicy, SmartScreen, `core.autocrlf`, Trampolin von uv, Update bei gesperrten Dateien); auf einem frischen Mac ohne Rosetta der Doppelklick; restriktiver Proxy |
| D: Inhalte | Themen, Chats (Bearbeiten-Link, Löschen) | |
| E: Teilen | Freigaben, Team-Wikis | |
| später | Zeitplan und Hintergrund, Fenster, MCP | |

Die Reihenfolge D/E und das, was davon vor der Ziellinie nötig ist, entscheidet der Nutzer nach
Stufe B. Jede Stufe bekommt einen eigenen Umsetzungsplan.

## 8. Risiken und offene Fragen

| Risiko | Einschätzung | Wie geprüft oder begrenzt |
|---|---|---|
| Der Kern läuft unter Windows nicht sauber (Kodierung, Pfade, git, Zeilenenden) | mittel, ungeprüft | Testsuite einmal unter Windows (Stufe C); `PYTHONUTF8=1`; `core.autocrlf = false` |
| Ein restriktiver Proxy blockiert astral.sh, GitHub oder PyPI | unbekannt | Ausweg: uv-Programme und Wheels der Pakete ins Zip, `uv tool install --offline --find-links` |
| Ein Update ändert Tabellen des Kerns (Pre-v1, keine Migrationen) | gering, aber möglich | Hinweis im Zip; `spine export`/`import` und Neueinlesen aus den Quellordnern |
| Die App hängt am Tabellen-Schema des Kerns (Weg 2) | gewollt | selbes Repo, selbe Version, Tests der `queries` gegen eine echte SSOT-Datei |
| Lokal erzeugtes `.app`-Bündel wird trotzdem blockiert | gering | in Stufe C auf einem frischen Mac prüfen; Ausweg: Start über das Terminal |
| Gleichzeitiger Lauf aus App und Terminal | gering, derselbe Nutzer | Nicht-Ziel; dokumentiert; später im Frontend (§5.10) |

## 9. Dem Bauenden überlassen

- Der feste Vorgabe-Port, der Name des Einstiegspunkts, der Ordnername der Instanz bis der App-Name
  feststeht.
- Aufbau der Templates, CSS-Struktur nach den Entwürfen, Zuschnitt der htmx-Teilstücke.
- Takt der Abfrage beim Lauf-Fortschritt, Länge des Ausgabepuffers.
- Genaue Form von `spine check` (Ausgabe, Abschnitte, rc).
- Wie das `.app`-Bündel und der Windows-Startmenü-Eintrag erzeugt werden.
- Wahl des Markdown-Renderers (rein Python, ohne rohes HTML).

## 10. Setzungen von Claude, beim Lesen zu prüfen

- Flask mit waitress statt Starlette (§4.4).
- `spine_app/` neben `spine/`, als Extra `spine[app]` derselben Distribution (§5.1).
- Wächter-Test für stdlib-only (§5.1).
- Geheimnisse alle als Datei unter `<instanz>/secrets/`, `api_key` direkt in der TOML entfällt (§5.4,
  §6); der Nutzer wollte nur Einheitlichkeit.
- `[app]` als Tabelle in `spine.toml`, vom Kern ungeprüft (§6).
- Instanz-Ordner im Profil des Betriebssystems (Windows: `%LOCALAPPDATA%`), `--config` für eine
  vorhandene Instanz (§5.5).
- Die App läuft bis „Beenden“ oder Abmeldung (Nutzer); kein Symbol in Menüleiste/Infobereich
  vorerst; „Beenden“ während eines Laufs fragt nach (§5.3, §5.6).
- Wikis in der App nur mit Forge (Nutzer); das leere Repo legt der Nutzer in der Forge an,
  `wiki init` klont es (§5.5, §6).
- Host- und Origin-Prüfung plus ein Geheimnis der Instanz als Cookie über eine Start-URL (§5.11);
  ab Stufe B ein Cookie-Wert je Start; kein Einbetten; Challenge bei `/health` (§5.6).
- Schreibgeschützter Zugriff auf die SSOT im Kern, Build-Backend in `pyproject.toml` (§6, 9 und
  10).
- „Jetzt aktualisieren“ ist `run --enrich`, sobald `[enrich]` konfiguriert ist (§5.3).
- `spine check`, `spine wiki init` und `run --limit` als Änderungen am Kern (§6).
- Portionen laufen automatisch hintereinander, bis `n_left = 0`; Abbruch bei einer Portion ohne
  Fortschritt oder auf Knopfdruck; Größe in `[app] enrich_batch` (§5.3).
- Hindsight-Formular: `summary` erst wählbar mit konfigurierter Wiki, Empfehlung aus
  `docs/sinks.md` als Hilfetext; Hinweis auf die deutsche Seitenvorlage bei anderer Wiki-Sprache
  (§5.7).
- Bereiche: Textfeld ohne vorgefüllte Liste; der Weg für Team-Vorgaben (Datei in der Team-Wiki,
  App bietet Übernahme an) nur als Vorschlag für Projekt 2 (§5.12).
- Hinweis auf `cleanupPeriodDays` von Claude Code im Formular, ohne die Datei zu ändern (§5.8).
- Der Installer installiert git nicht selbst, er bricht mit dem Einzeiler ab (§5.9).
- Freigaben nie über MCP (§5.10).
- Stufen A–E (§7).

## 11. Nachtrag 2026-11-15/16: Erster Start und vorgezogene Teile von Stufe E

**Status:** vom Nutzer zu bestätigen. Umgesetzt auf dem Zweig `claude/v2-app-erster-start-ce3cc8`
(bis dba462b) nach den Plänen
`docs/superpowers/plans/2026-11-15-v2-app-erster-start-nachbesserungen.md` und
`docs/superpowers/plans/2026-11-15-v2-app-ziele-und-freigaben.md` (dieser ein Entwurf, vom Nutzer
beauftragt, im Einzelnen nicht bestätigt). Das Verhalten beschreibt `docs/app.md`. Wo dieser
Nachtrag von §5.7 oder §7 abweicht, gilt er, sobald der Nutzer ihn bestätigt.

### 11.1 Was der erste Start als neuer Nutzer zeigte

Am 2026-11-15 hat der Nutzer die App so installiert und eingerichtet, wie es ein neuer Nutzer täte: Zip
aus `tools/build_app_zip.py`, `sh install.sh`, Einrichtung nur über die Oberfläche, die Instanz mit
einer Kopie einer echten SSOT (734 Chats). Die Befunde stehen in
`docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md`; das Wichtigste:

- Installation, Start, Doppelstart, `spine-app --quit`, „Beenden“, „Abbrechen“ und „Anhalten“
  liefen wie dokumentiert. Geheimnisse landen als 0600-Dateien unter `secrets/`, die Seite zeigt
  nur „gesetzt“.
- Die Wiki einzurichten war der größte Stolperstein (Befunde 1–7): Meldungen ohne Ausweg (ein
  neuer Zweig in einem Repo mit Inhalt, ein Token ohne Zugriff auf das Repo), „Prüfen“ fragte die
  Forge erst mit Arbeitskopie, Forgejos 404 galt als „darf pushen“, das Feld „Name“ war
  mehrdeutig. Der erste Plan hat das behoben: Die Meldungen nennen Zweige und Auswege, „Prüfen“
  fragt die Forge schon vor dem Klonen, „Arbeitskopie anlegen“ ist ohne Arbeitskopie der
  Hauptknopf.
- Das Sprachmodell schnitt Antworten ab (Denkmodus, `max_output_tokens`; Befund 8): Die Meldung
  nennt jetzt den Wert und den Denkmodus, die App sagt auf Deutsch, wo man beides von Hand setzt.
- Laufausgabe und Formulare (Befunde 10–15): „Kopieren“, Markieren ohne Neuladen, Knöpfe an
  fester Stelle, „läuft“ für den eigenen Lauf, „Gespeichert.“ am Abschnitt.
- Befund 21: Chats freigeben ging nur im Terminal, und die Ziele zeigten nicht, was sie tun
  (direkt in den Zweig oder als Pull-Request, alle Chats oder nur freigegebene, welche Bereiche).
  Befund 22: Ein einziger gescheiterter Themenpfad machte den Lauf zu „mit Meldungen“, ohne zu
  sagen, was. Daraus der zweite Plan; er zieht Teile von Stufe E vor.

### 11.2 Aus Stufe E vorgezogen

§7 sah für Stufe E „Freigaben, Team-Wikis“ vor, §5.7 nannte beides unter „Später“. Auf Wunsch des
Nutzers (Aufträge vom 2026-11-15, im Plan zitiert) ist vorgezogen:

- **Seite „Freigaben“:** je Sink mit `approval = "manual"` (Wiki, Hindsight, Radar von Hand) eine
  Karte mit den offenen Chats, Filter und „auch entschiedene zeigen“; „Ansehen“ zeigt genau, was
  das Ziel bekäme (§5.7, „Freigaben und Zusammenfassungen“); „Freigeben“ und „Ablehnen“ laufen als
  Job über `spine approve|reject … --sink` (§4.2, §5.3), nie über MCP (§5.10). Die Navigation
  zeigt die Zahl der offenen. Liste, Zählung und Vorschau liegen im Kern
  (`spine/approval_view.py`, read-only); CLI und App nutzen dieselbe Funktion (§5.2, §6 Punkt 6).
- **Ziele zeigen, was sie tun, und stellen es ein:** Chips in der Übersicht und an jeder Wiki und
  Bank der Einstellungen (direkt nach `<Zweig>` oder Pull-Request, ganze Chats oder
  Zusammenfassungen, nur freigegebene mit der Zahl der offenen, Bereiche, alle Chats, mit Autor).
  Die Formulare setzen `mode`, `approval`, `tags` mit `include_untagged`, `with_author` und bei
  der Wiki `maintain_pages` („Seitenpflege“). Der letzte Lauf zeigt je Wiki, wohin sie
  veröffentlicht hat (gepusht, Pull-Request als Link, gescheiterte Seiten, Fehler beim
  Veröffentlichen).
- **Autor als eigene Karte** (R6): `author` gilt für jedes Ziel mit „mit Autor“, Wiki wie Bank.
  Die Karte steht vor den Zielen; ihr „Entfernen“ lehnt der Kern ab, solange ein Ziel „mit Autor“
  hat.
- **Mehrere Wikis** (Team-Wikis als Formulare, R5): „Wiki hinzufügen“, je Wiki „Ändern“,
  „Entfernen“, „Arbeitskopie anlegen“ und „Prüfen“. Mit der zweiten Wiki schreibt die App
  `home = true` an die vorhandene; welche Wiki die eigene ist, ändert man nur von Hand, und die
  eigene lässt sich erst als letzte entfernen. Die Regeln mehrerer Wikis prüft wie immer der Kern
  (§5.4). Eine Wiki ohne Forge zeigt die App nur (mit „Prüfen“ und „Entfernen“); das Nicht-Ziel
  aus §2 bleibt.
- **Einklappbare Einstellungen** (R7): eine Seite, jede Karte ein `<details>` ohne JavaScript,
  eingeklappt mit einer Zeile Stand; offen, wo die Einrichtung noch etwas braucht, wo ein Formular
  abgelehnt oder gespeichert wurde oder wo die Adresse sie nennt (`?open=`).
- **Entfernen je Einstellung:** Quellen, Sprachmodell, Autor, jede Wiki und jede Bank.
  Geheimnis-Dateien, Arbeitskopien und `areas.txt` bleiben liegen; die Bereichsliste selbst hat
  kein „Entfernen“ (ohne `[enrich]` ungenutzt, mit `[enrich]` Pflicht). Die Freigaben eines
  entfernten Ziels bleiben in der SSOT unter seinem Namen: Ein Ziel, das unter demselben Namen mit
  Freigabe durch dich wiederkommt, hat sie wieder, auch wenn es auf ein anderes Repo oder eine
  andere Bank zeigt. Aus demselben Grund lässt sich ein solches Ziel im Formular nicht umbenennen.

Radar bleibt aus den Einstellungen (von Hand in der `spine.toml`); seine Freigaben stehen trotzdem
auf der Seite „Freigaben“. Damit fallen Freigaben und Team-Wikis aus der Liste „Später“ in §5.7;
was von den Stufen D und E bleibt, steht in 11.4.

### 11.3 Setzungen (Kosten, falls falsch)

Aus dem Plan `2026-11-15-v2-app-ziele-und-freigaben.md`:

- **R1:** Die Freigabe-Liste kommt aus einer Kernfunktion (read-only), nicht aus der geparsten
  Ausgabe eines Jobs `spine approvals`, der „Jetzt aktualisieren“ sperren würde. Kosten: ein
  Kernmodul mehr.
- **R2:** Die Übersicht zeigt die echte Zahl offener Freigaben je Ziel, nicht das „ohne Freigabe“
  des letzten Laufs (nach dem nächsten Lauf 0, obwohl die Chats offen sind). Kosten: eine Zählung
  je Laden einer Seite; gemessen bei 835 Chats etwa 40–65 ms je Bank oder eigener Wiki, etwa
  150 ms je Ziel, das aus der eigenen Wiki kopiert. Unter der Schwelle von 1 s, daher kein
  Zwischenspeicher.
- **R3:** „direkt in den Zweig“ entfernt `mode` (Vorgabe `direct_write`), „als Pull-Request“
  schreibt `mode = "pr_only"`. Kosten: ein von Hand gesetztes `mode = "direct_write"` verschwindet
  beim Speichern (gleiches Verhalten).
- **R4:** Bereichsfilter als Häkchen aus `areas.txt`; keins heißt alle Bereiche (kein `tags`),
  „auch Chats ohne Bereich“ (`include_untagged`) nur mit Filter. Kosten: ein von Hand gesetzter
  Bereich, der nicht in der Liste steht, bleibt nur, solange er angehakt bleibt.
- **R5** (nach Nutzerwunsch geändert): Weitere Wikis bekommen Formulare, nicht nur eine Anzeige;
  Radar bleibt aus den Einstellungen. Kosten (hier ergänzt, der Plan nennt keine): die Formulare
  weiterer Wikis wieder zurücknehmen (Anzeige und Freigaben blieben), oder später ein
  Radar-Formular.
- **R6** (Nutzerfrage 2026-11-15): `author` ist oberster Schlüssel und gilt für alle Ziele,
  `with_author` ein Schalter je Ziel; die App setzt `author` in einer eigenen Karte, nicht im
  Hindsight-Formular. Kosten (hier ergänzt): Ein Autor je Ziel bräuchte einen Schlüssel je
  `[[sink]]` im Kern und ein Feld je Formular; die Karte fiele weg.
- **R7:** eine Seite mit einklappbaren Karten statt Unterseiten (vom Nutzer bestätigt). Kosten:
  Die Karten wandern auf eigene Routen, fast nur Vorlagen.

Dazu Setzungen der Umsetzung, ebenfalls zu bestätigen:

- „alle Chats“ nur an einem Ziel mit Freigabe automatisch und ohne Bereichsfilter; mit Filter sagt
  der Chip „Bereiche: …“, was hineinkommt. Kosten: ein Chip mehr oder weniger.
- Ein fehlender Schlüssel oder ein fehlendes Token allein öffnet keine Karte (der Kern nimmt beide
  als optional); die Zeile Stand sagt „nicht gesetzt“. Kosten: Wer einen Schlüssel braucht, sieht
  das Fehlen nur in der eingeklappten Zeile (und an der Meldung von „Prüfen“ oder des Laufs).
- Die eigene Wiki lässt sich nicht entfernen, solange weitere Wikis aus ihr kopieren; die Heimat
  wechselt nur von Hand. Kosten: eine Änderung von Hand an der `spine.toml`.

### 11.4 Was für die Stufen D und E bleibt

- **Stufe D (Inhalte):** Themen (Themenseite aus der Arbeitskopie, Entwurf Ansicht 2) und Chats
  (Liste, Zusammenfassung, „Bearbeiten“ in der Forge, Löschen mit Vorschau). Dazu Bereiche und
  Themen je Chat sichtbar machen, damit man sieht, warum ein Chat einem Ziel mit Bereichsfilter
  fehlt (die ausgeschlossenen Chats, `n_excluded`, zeigt die Übersicht nicht).
- **Stufe E (Teilen), der Rest:** Radar-Sinks in den Einstellungen; die Heimat mehrerer Wikis in
  der App wechseln (heute nur `home` von Hand).
- **Aus den Befunden offen:** das Export-Skript für claude.ai mit ausliefern (Befund 16: Die Hilfe
  verweist auf `tools/claude_chat_export.js` und `docs/claude-chat-import.md`, das Zip enthält
  beides nicht; etwa als Seite mit Kopier-Knopf und deutscher Anleitung); Reste beim Umbenennen
  (Befund 5: alte Geheimnis-Dateien, `repo` behält den alten Namen); der Fortschritt `[1/835]`
  der Anreicherung zählt auch aktuelle Chats (Befund 9); Leerzeilen zwischen `[[knowledge]]`
  (Befund 18). Fragen an den Nutzer: eine Wiki auf einem neuen Zweig in einem Repo mit Inhalt
  (Befund 1), `max_output_tokens` und „Denkmodus aus“ im Formular (Befund 8), der Name für
  die Nutzer, „Knowledge“ oder „Spine“ (Befund 19), die Sprache von `README.txt` im Zip
  (Befund 20).
- **Noch nicht ausprobiert:** Upload über „Datei hinzufügen“, ein Hindsight-Ziel (nur gegen eine
  Wegwerf-Bank), Update über `install.sh` bei laufender App; alles unter Windows (Stufe C).

Die Reihenfolge von D und E und was davon vor der Ziellinie nötig ist, entscheidet weiter der
Nutzer (§7).
