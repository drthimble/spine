# App: Chats-Seite (Löschen, Zusammenfassungen) und eine Sicherung der SSOT

Status: vom Nutzer freigegeben (2026-11-17). Grundlage: Brainstorming vom 2026-11-17.

## Anlass und Ziel

In der App kann man keinen Chat löschen. Das geht nur mit `spine delete` in der CLI. Die App
zeigt Chats überhaupt nur auf der Freigabeseite, und dort nur für Ziele mit
`approval = "manual"`. Eine Instanz ohne solches Ziel zeigt keinen einzigen Chat.

Löschen braucht man in zwei Lagen:

1. **Unsinn-Chats** („test test“, abgebrochene Versuche), die beim Durchsehen auffallen.
2. **Chats, die sich später als sensibel herausstellen**, etwa mit Personalinformationen, die
   nicht gespeichert sein dürfen. Solche Chats muss man finden können, auch über den Text der
   Zusammenfassung, und löschen, bevor sie weitergehen.

Dazu kommt: Löschen ist endgültig. Ohne Sicherung holt nichts einen versehentlich gelöschten Chat
zurück. Die App hat bisher aber keine Sicherung, und `spine export` ist keine vollständige: Der
Export enthält nur Events und Löschliste, nicht die Freigaben, die Anreicherungen, den Stand der
Ziele und das Laufprotokoll. Nach einer Wiederherstellung daraus müsste man jeden Chat erneut
freigeben, jedes Ziel bekäme alles noch einmal, und alle Chats gingen erneut ans LLM.

Ziel: eine neue Seite **Chats** neben **Freigaben**, die alle Chats mit ihren Zusammenfassungen
zeigt und dort Löschen und Korrigieren erlaubt. Dazu **eine** Sicherung, die die ganze SSOT
sichert und wiederherstellt.

## Ziele

- Seite **Chats**: alle Chats der SSOT, Filter auch über den Text der Zusammenfassung,
  Zusammenfassung korrigieren, einzelne und mehrere Chats löschen, mit Vorschau vor dem Löschen.
- Kern: `spine backup <datei>` und `spine restore <datei>` sichern und ersetzen die ganze
  `spine.db`. Die App bietet genau diese eine Sicherung an.
- Eine Wiederherstellung bringt keinen Chat zurück, der seit der Sicherung gelöscht wurde.

## Nicht-Ziele

- Die Git-Historie umschreiben. Ein gelöschter Chat bleibt in der Historie der eigenen Wiki und
  jeder Forge-Wiki (auch auf GitLab). Die Seite sagt das, sie ändert es nicht.
- Einzelne Turns löschen. Gelöscht wird immer ein ganzer Chat (wie `spine delete`).
- Automatische oder zeitgesteuerte Sicherungen.
- `spine.toml`, die Schlüssel unter `secrets/` und die Wiki-Repos mitsichern. Gesichert wird nur
  die SSOT (`spine.db`); die Wikis sind Git-Repos, die Konfiguration schreibt man von Hand.
- Löschen in einem Radar-Ziel (es kann nicht löschen).

## Anti-Ziele (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Zwei Sicherungen in der App, zwischen denen man wählen muss.
- Die App schreibt die SSOT selbst. Sie startet nur Befehle des Kerns, wie bisher.
- Eine Wiederherstellung holt still einen gelöschten (womöglich sensiblen) Chat zurück.
- Löschen ohne Vorschau, oder eine Vorschau, die verschweigt, was nicht gelöscht wird.

## Ansätze

Für die Sicherung standen drei Wege zur Wahl:

- **A) Neue Kernbefehle `spine backup` / `spine restore` für die ganze Datei; `export`/`import`
  bleiben als Reparatur- und Umzugswerkzeug in der CLI.** Gewählt. Die App hat nur eine
  Sicherung, und der JSONL-Weg bleibt für das, wofür er gebraucht wird: einen falsch
  eingelesenen Chat reparieren (exportieren, Zeilen streichen, in eine frische Datenbank
  importieren, neu einlesen; siehe `docs/architecture.md`) und den Umzug einer V1-SSOT. `spine
  delete` kann das nicht ersetzen, denn ein gelöschter Chat steht auf der Löschliste und wird nie
  wieder eingelesen.
- **B) `export`/`import` werden zum Datei-Backup, JSONL fällt weg.** Kleinster Werkzeugkasten,
  aber Reparatur und V1-Umzug gingen verloren.
- **C) Die App kopiert die Datei selbst.** Schnell gebaut, bricht aber die Regel, dass nur der
  Kern die SSOT anfasst, und ohne App gäbe es keine Sicherung.

Die Kern-Sicherung („nur Events und Löschliste“) wurde verworfen: Die Anreicherungen lassen sich
neu berechnen (gegen LLM-Kosten), und die Zusammenfassungen liegen ohnehin in der eigenen Wiki.
Eine Korrektur von Hand bleibt dort sogar erhalten, denn eine Chat-Datei wird nur neu geschrieben,
wenn sich ihr `content_fingerprint` ändert (`spine/sink/wiki.py`, `upsert`). Die Freigaben sind
aber Entscheidungen des Nutzers und lassen sich nicht neu berechnen. Ohne die Cursor der Ziele
bekäme jedes Ziel alles noch einmal, bei Hindsight vermutlich mit neuer Extraktion (Stunden und
Tokens, nicht geprüft).

Für die Chats-Seite gab es einen naheliegenden Weg: die Liste aus der SSOT, die Zusammenfassung aus
der eigenen Wiki, Löschen und Korrigieren als Befehle des Kerns, wie es die Freigabeseite schon tut.

## Reihenfolge

Zuerst die Sicherung (Teil 1 und 2), dann die Chats-Seite (Teil 3 und 4). So gibt es die
Sicherung schon, bevor die App einen Löschknopf bekommt.

## Teil 1: Kern, `spine backup` und `spine restore`

### `spine backup <datei>`

- Kopiert die ganze `spine.db` (alle Tabellen) über die Backup-Funktion von SQLite
  (`sqlite3.Connection.backup`). Das ist auch dann eine stimmige Kopie, wenn gerade ein anderer
  Prozess liest oder schreibt.
- Schreibt zuerst in eine Temp-Datei neben dem Ziel und ersetzt das Ziel erst, wenn die Kopie
  fertig ist, wie `export_jsonl`. Dateirechte wie beim Export (eine frühere Sicherung behält ihre,
  eine erste bekommt die der umask).
- Verweigert (rc 2, nichts geschrieben): keine Datenbank vorhanden; das Ziel ist die Datenbank
  selbst (auch über einen Symlink, `os.path.samefile` wie bei `export`).
- Ausgabe: eine Zeile mit Pfad, Größe und den Zahlen (Chats, Events, Freigaben).
- Schreibt nach der Kopie einen eigenen Eintrag ins Laufprotokoll (nicht über
  `_RECORDED_COMMANDS`), damit die Kopie keinen unfertigen Lauf enthält.

### `spine restore <datei> [--yes]`

- **Ohne `--yes`: nur Vorschau** (rc 2 wie bei `spine delete`). Sie zeigt, was die Datei enthält
  (Chats, Events, jüngster Turn, Freigaben) und was die aktuelle Datenbank enthält, und nennt die
  Chats, die seit der Sicherung gelöscht wurden und deshalb wieder gelöscht werden.
  Außerdem warnt sie:
  - vor **Chats, die nur in der aktuellen Datenbank stehen** (seit der Sicherung eingelesen). Sie
    fehlen danach in der SSOT und kommen nur zurück, wenn ihre Quelldateien noch da sind. Ein Chat,
    der dann nicht zurückkommt, steckt aber womöglich noch in den Zielen und lässt sich aus der App
    nicht mehr löschen. Wer einen davon für sensibel hält, löscht ihn vor dem Wiederherstellen.
  - vor **Zielen, die die Sicherung kennt (Freigaben, Cursor), die aktuelle `spine.toml` aber
    nicht**. Das deutet auf die Sicherung einer anderen Instanz. Die Datei bekommt keinen Stempel
    (meine Wahl, KISS); die Warnung reicht.
- **Ohne aktuelle Datenbank** (fehlt oder ist nicht lesbar: der Fall, für den man eine Sicherung
  braucht) läuft die Wiederherstellung trotzdem. Die Vorschau sagt dann deutlich: Welche Chats
  seit der Sicherung gelöscht wurden, ist nicht mehr bekannt; sie sind danach wieder in der SSOT
  und müssen von Hand erneut gelöscht werden. Eine nicht lesbare Datenbank wird wie sonst zu
  `spine.db.vor-wiederherstellung`.
- **Prüfungen, bevor etwas ersetzt wird** (rc 2, nichts verändert): Die Datei ist eine lesbare
  SQLite-Datenbank (`PRAGMA integrity_check` ist `ok`), sie hat die Tabelle `events`, sie ist keine
  V1-SSOT (`refuse_v1_database`), und sie ist nicht die Datenbank selbst.
- **Ablauf mit `--yes`:**
  1. Die Datei wird per Backup-Funktion in eine Temp-Datei neben `spine.db` kopiert. Die
     hochgeladene oder angegebene Datei bleibt unverändert.
  2. **Löschliste nachziehen:** Für jeden Eintrag der *aktuellen* Löschliste, der in der Kopie
     fehlt, wird der Chat in der Kopie gelöscht, wie `delete_document` es tut, aber ohne Ziele:
     auf die Löschliste mit denselben `branch_ids` und demselben `deleted_at`, Events entfernen,
     Anreicherung und Freigaben verwerfen. Die Ziele haben ihn ja schon gelöscht.
  3. Die aktuelle `spine.db` wird zu `spine.db.vor-wiederherstellung` (eine frühere solche Datei
     wird überschrieben), die Kopie wird zu `spine.db`. Die WAL- und SHM-Dateien der alten
     Datenbank dürfen dabei nicht zur neuen geraten.
  4. Die Wiederherstellung wird im Laufprotokoll der *neuen* Datenbank vermerkt.
- **Was danach gilt** (steht in der Vorschau und in den Docs):
  - Was seit der Sicherung eingelesen wurde, fehlt in der SSOT. Der nächste Lauf liest es wieder
    ein, soweit die Quelldateien noch da sind (Claude Code liest an Ort und Stelle; Upload-Ordner
    sind nach dem Lesen leer, außer mit `[archive]`).
  - Freigaben seit der Sicherung fehlen; diese Chats werden wieder gefragt.
  - Die Ziele sind weiter als die Cursor der Kopie; der nächste Lauf liefert die Differenz noch
    einmal (ersetzt per `document_id`).
- Gleichzeitig laufende Befehle in einem Terminal werden nicht verhindert. Das ist ein Fall für
  einen einzelnen Nutzer und wird nur dokumentiert (KISS).

### Docs

- README: `export`/`import` nicht mehr „restore“ nennen, sondern Reparatur und Umzug; `backup` /
  `restore` daneben als die Sicherung.
- `docs/architecture.md`: kurzer Absatz zu `backup`/`restore` beim Abschnitt über `export`.

## Teil 2: App, Karte „Sicherung“ in den Einstellungen

- Neue Karte **Sicherung** auf der Einstellungsseite (meine Wahl; eine eigene Seite lohnt nicht).
- **Sicherung herunterladen:** Die App lässt `spine backup` in eine Temp-Datei der Instanz
  schreiben und gibt sie als Download `spine-<JJJJ-MM-TT>.db` aus; die Temp-Datei wird danach
  entfernt. Ob das abgewartet läuft oder als Job (eine große Datenbank), entscheidet der Bau;
  gesperrt, solange ein Job läuft.
- **Wiederherstellen:** Datei hochladen (vorhandene Upload-Grenze `MAX_CONTENT_LENGTH`, 512 MB;
  eine größere Datenbank sagt die Seite klar an), die App zeigt die Vorschau von `spine restore`
  und darunter **Endgültig wiederherstellen**, das `spine restore <datei> --yes` als Job startet.
  Die hochgeladene Datei wird danach entfernt. Gesperrt, solange ein Job läuft.
- Die Karte sagt in einem Satz, was gesichert wird (die ganze SSOT mit Freigaben, Anreicherungen
  und Stand der Ziele) und was nicht (Konfiguration, Schlüssel, Wikis).

## Teil 3: Kern, `spine delete` für mehrere Chats und teilweises Löschen

- `spine delete <id…> [--yes]` nimmt mehrere Chat-IDs. Die Ziele werden einmal geprüft und einmal
  gepullt, dann wird jeder Chat mit `delete_document` gelöscht. Ein Chat, der scheitert, hält die
  anderen nicht auf; rc 2, wenn einer scheiterte, und ein erneuter Lauf setzt fort (wie heute).
- **Teilweises Löschen** (vom Nutzer so entschieden): Heute entfernt `delete_document` die Events
  auch dann, wenn ein Ziel scheitert. Der Chat fällt aus jeder Liste, steckt aber noch im Ziel.
  Neu gilt: Die Events, die Anreicherung und die Freigaben werden erst entfernt, wenn **jedes Ziel
  der `spine.toml`, das löschen kann, in diesem Lauf gelöscht hat**. Sonst bleibt der Chat auf der
  Löschliste stehen, mit seinen Events. Die Löschliste hält ihn schon jetzt überall fern: `ingest`,
  `sync` (`spine/sink/runner.py`), die Anreicherung (`spine/enrich/runner.py`) und die Freigaben
  (`approval_view`) überspringen gelistete Chats. Er verteilt sich also nirgends mehr hin, bleibt
  aber mit Titel sichtbar, bis er überall weg ist. Ein erneutes `spine delete` löscht wieder aus
  allen Zielen (gelöschtes zählt als erledigt: eine fehlende Datei, ein 404) und räumt am Ende
  die SSOT.
- Kann ein Ziel nicht gebaut werden (Token fehlt, keine Arbeitskopie), löscht `spine delete --sink
  …` aus den übrigen; das gibt es schon. Der Chat bleibt dann wie oben unvollständig gelöscht.
- Eine Instanz **ganz ohne Ziele**: Der Kern verweigert heute das Löschen ohne `[[sink]]`, damit
  niemand ein vergessenes `--config` übersieht. Das bleibt, aber ein ausdrücklicher Schalter
  `--ssot-only` löscht dann nur in der SSOT. Die App setzt ihn nur, wenn die Instanz keine Ziele
  hat.
- Eine Wiki bekommt einen Commit pro Chat. Mit `pr_only` landen alle im selben Pull Request
  (Branch `spine/<name>`), mit `direct_write` wird mehrmals gepusht. Das bleibt so (KISS).
- Die Vorschau ohne `--yes` nennt für jeden Chat Titel und Zahl der Events und für jedes Ziel, ob
  es löscht oder nicht löschen kann.

## Teil 4: App, Seite „Chats“

```
Übersicht · Freigaben · Chats · Einstellungen
─────────────────────────────────────────────
[Filter: Titel, ID oder Text der Zusammenfassung ____]
☐  Titel                          Quelle       Datum        Zusammenfassung
☐  Hindsight-Bank aufsetzen       claude-code  2026-11-12   ja
☐  test test                      chatgpt      2026-11-10   noch keine
                                              [Ausgewählte löschen …]
```

- **Navigation:** Eintrag **Chats** zwischen **Freigaben** und **Einstellungen**.
- **Liste:** alle Chats der SSOT (wie `EventLog.document_overview`, schreibgeschützt gelesen wie
  die Übersicht), neueste Aktivität zuerst. Spalten: Auswahl, Titel (der eigene, darunter kleiner
  der Titel der Anreicherung, wenn er abweicht, wie auf der Freigabeseite), Quelle, Datum des
  neuesten Turns, und ob es eine Zusammenfassung in der eigenen Wiki gibt. Die Liste kommt aus der
  SSOT und nicht aus der Wiki, damit auch ein Chat ohne Zusammenfassung (wartet auf die
  Anreicherung, oder die Instanz hat kein `[enrich]`) gelöscht werden kann. Gerade ein sensibler
  Chat soll weg, bevor er irgendwo hingeht.
- **Unvollständig gelöscht:** Ein Chat auf der Löschliste, dessen Events noch da sind (Teil 3),
  steht weiter in der Liste, markiert mit „Löschen unvollständig: noch in <Ziele>“ (welche Ziele,
  aus dem Laufprotokoll; dort steht jedes Löschen mit dem Ergebnis pro Ziel). Ein erneuter Klick
  auf **Löschen** führt durch dieselbe Vorschau und löscht den Rest.
- **Filter:** Text in Titel, Titel der Anreicherung, Chat-ID oder dem Text der Zusammenfassung
  (der Body der Chat-Datei in der eigenen Wiki). Höchstens 200 Chats, die neuesten; für mehr nennt
  die Seite die Zahl und verweist auf den Filter (wie die Freigaben).
- **Ansehen** (ein Chat): Titel, Quelle, Daten, die Zusammenfassung im Bearbeitungsfeld mit
  **Speichern**. Das ist derselbe Ablauf wie auf der Freigabeseite (`spine wiki edit
  --fingerprint … --file -`, abgewartet) und sollte denselben Code nutzen. Ohne Chat-Datei in der
  eigenen Wiki gibt es kein Feld. Darunter, eingeklappt, der Verlauf des Chats als Text, damit man
  sensible Stellen erkennt, die die Zusammenfassung nicht zeigt (meine Wahl).
- **Löschen** (auf **Ansehen** für einen Chat, auf der Liste für die ausgewählten): Die App lässt
  `spine delete <ids…>` ohne `--yes` laufen (abgewartet, höchstens 60 s) und zeigt diese Vorschau
  auf einer Bestätigungsseite. Ist ein Ziel nicht erreichbar, nennt sie es und bietet an, aus den
  übrigen sofort zu löschen (`--sink` für jedes erreichbare). Darunter stehen die Grenzen:
  - Im Git bleibt der Text in der Historie der eigenen Wiki und jeder Forge-Wiki.
  - Ein Radar-Ziel kann nicht löschen; eine übertragene Kopie bleibt.
  - Ältere Sicherungen, Exporte und `spine.db.vor-wiederherstellung` enthalten den Chat weiter.
  - Die Quelldateien und das Rohdaten-Archiv (`[archive]`) bleiben, wo sie sind (der Chat wird
    aber nie wieder eingelesen).

  **Endgültig löschen** startet `spine delete <ids…> --yes` als Job, wie **Prüfen** oder
  **Freigeben**: Ausgabe live, die Seite lädt danach neu. Höchstens 200 Chats pro Job, gesperrt,
  solange ein Job läuft; eine Liste, die sich inzwischen geändert hat, startet nichts.
- `docs/app.md`: neuer Abschnitt zur Seite; „Everything else: the CLI“ ohne `spine delete`,
  `export` und `import` bleiben dort.

## Was dem Bau überlassen bleibt

- Prüfen, dass wirklich jeder Leser der SSOT einen gelisteten Chat mit noch vorhandenen Events
  überspringt (bisher gab es diesen Zustand nur für Sekunden, mitten in `spine delete`), und dass
  `purge_document` nach einem teilweisen Lauf später sauber nachzieht.
- Wie das Laufprotokoll mehrere Chats eines `spine delete` festhält (heute ein Chat pro Lauf).

- Ob „Sicherung herunterladen“ abgewartet läuft oder als Job.
- Wie die alte Datenbank samt WAL/SHM sicher beiseitegelegt wird, und ob die App vor dem Ersetzen
  eigene offene Verbindungen schließen muss.
- Wie der eingeklappte Verlauf auf **Ansehen** dargestellt wird (es gibt schon Darstellungen in
  `approval_view`).
- Wie die Zusammenfassungen für den Filter gelesen werden (bei rund 850 Chats ist Lesen pro
  Seitenaufruf vermutlich schnell genug; messen).
- Die Aufteilung in Commits und Tests.
