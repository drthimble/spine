# Rohdaten-Archiv (Design)

Stand 2026-11-17. Im Brainstorming mit dem Nutzer entstanden; Ansatz A vom Nutzer gewählt.

## Warum

Spine liest heute Uploads ein und löscht sie danach (`consume`); Claude Code liest es am Ort, und
Claude Code selbst löscht Sitzungen nach etwa 30 Tagen. Was ein Normalizer verwirft oder falsch
liest, ist danach weg. Der Nutzer will später an solche Informationen kommen können, etwa wenn
sich zeigt, dass ein Titel falsch übernommen wurde oder ein Normalizer nicht zu einem Format passte
(Beispiel aus diesem Gespräch: Claude-Code-Sitzungen haben einen `custom-title`, den Spine nicht
übernimmt). Darum geht es um **Treue**: jede Rohdatei 1:1, nicht eine nach Chats zerlegte Fassung.

Das soll jeder Nutzer der App bekommen, nicht nur der Entwickler mit seinem eigenen rsync: ein
Haken in den Einstellungen, „Alle Rohdaten behalten“, und Spine legt die Ordner an und pflegt das
Archiv selbst, gepackt und möglichst ohne doppelte Daten.

## Ziele

- Ein Schalter. Aus (Standard): alles wie heute. An: jede Rohdatei, die Spine einliest oder am Ort
  liest, liegt danach gepackt im Archiv.
- Uploads (alle Formate mit `consume`): jede Datei 1:1, gleicher Inhalt nur einmal.
- Claude Code: der **ganze** Ordner eines Eintrags, nicht nur was der Normalizer liest — auch
  Subagent-Dateien, Tool-Ergebnisse, Bilder. Eine wachsende Sitzung liegt einmal, in ihrer
  neuesten Fassung; was Claude Code löscht, bleibt im Archiv.
- Das Archiv ist ohne Spine lesbar: Ordner und `.xz`-Dateien, jeder Entpacker öffnet sie.

## Nicht-Ziele

- Neu-Einlesen aus dem Archiv (Replay, Re-Normalisieren). Das Archiv liefert nur den Rohstoff; wie
  ein reparierter Normalizer seine Chats ins SSOT bringt, bleibt das dokumentierte Rezept (Export,
  Chat entfernen, Import, neu einlesen; `docs/architecture.md`).
- Aufräumen, Ablaufdaten, Größengrenzen: Spine löscht nie etwas aus dem Archiv, auch
  `spine delete` nicht (Entscheidung des Nutzers: „Archiv bleibt immer“). Ein gelöschter Chat
  steht weiter in den Rohdateien; einen Chat aus einem Export-Zip zu entfernen, zerstörte die
  1:1-Kopie. Das Archiv ist eine Sicherung für den noch nicht bedachten Fall; für den täglichen
  Fall gibt es `spine export`/`import`.
- Andere Teile von `~/.claude` als den Ordner des Eintrags (Einstellungen, `history.jsonl`,
  Todos …).
- OpenWebUI selbst. Nur die Naht (siehe unten) wird so geschnitten, dass ein späterer API-Abruf
  seine Rohantwort ins Archiv schreiben kann.

## Anti-Ziele

- Eine Datei geht verloren, weil Spine sie gelöscht hat, ohne dass sie im Archiv angekommen ist.
- Ein eigenes Speicherformat, für das man Spine braucht, um wieder an eine Datei zu kommen.
- Jede Fassung einer wachsenden Sitzung neu: das Archiv würde schneller wachsen als die Daten.

## Messungen (2026-11-17, Rechner des Nutzers; nur Größen und Anzahlen)

- `~/.claude/projects`: 4154 Dateien, 1,6 GB; davon Subagent-Dateien 1,2 GB, Hauptsitzungen
  (124) 480 MB, Rest 22 MB. Jede Datei einzeln mit `xz -6`: 308 MB; alles in einem Stück: 217 MB.
  Auf dem Mac Mini liegen weitere 1,75 GB Claude-Code-Daten, die der Nutzer einmal als zweiten
  Claude-Code-Eintrag einlesen will.
- claude.ai: ein Konsolen-Export (45 MB JSON) wird mit `xz -9e` zu 6 MB, mit `gzip -9` zu 10 MB;
  der offizielle Export ist ein Zip von 16 MB (70 MB JSON darin).
- Die Konsole lädt nur Geändertes nach, Hermes-Dateien sind klein, offizielle Exporte selten:
  Platz frisst praktisch nur Claude Code.

## Ansätze

- **A (gewählt): Spiegel-Ordner, jede Datei einzeln mit xz gepackt.** Kein zusätzlicher Zustand;
  Änderungen erkennt Spine wie rsync am Änderungsdatum; gleicher Upload-Inhalt fällt über eine
  Prüfsumme im Dateinamen weg. Etwa 40 % größer als dichtes Packen (308 statt 217 MB), dafür
  einfach und ohne Spine lesbar.
- B: Speicher nach Inhalt (wie git oder restic): jeder Inhalt einmal unter seiner Prüfsumme, dazu
  ein Verzeichnis, welche Datei wann welchen Inhalt hatte. Stärkste Deduplizierung und alle
  Fassungen, aber eigenes Format, zusätzlicher Zustand und ein Werkzeug zum Wiederfinden.
  Verworfen: widerspricht dem Anti-Ziel „ohne Spine lesbar“.
- C: Tagesarchive (`tar.xz` je Lauf mit allem Neuen und Geänderten). Packt am dichtesten, aber
  eine wachsende Sitzung landet in jedem Lauf wieder ganz im Archiv, und eine Datei zu finden heißt
  Archive durchsuchen. Verworfen.
- Ausgeschlossen vorab: nur die neueste Fassung je Chat (verliert die Originaldatei, also genau die
  Informationen, um die es geht); Deduplizierung dem Backup des Nutzers überlassen (andere Nutzer haben
  keins).

## Design

### Einstellung

- `spine.toml` bekommt eine Tabelle `[archive]` mit `path` (Pflicht, relativ zum Ordner der
  `spine.toml` aufgelöst wie `db`) und `level` (xz-Stufe 0–9, Standard 6; Stellschraube in der
  Konfiguration, nicht im Code). Gibt es die Tabelle, ist das Archiv an; ohne sie ist es aus.
  Unbekannte Schlüssel und ein `level` außerhalb 0–9 sind ein `ConfigError` wie überall.
- Die App zeigt in den Einstellungen eine Karte „Rohdaten“ mit dem Haken „Alle Rohdaten
  behalten“. Anhaken schreibt `[archive]` mit `path = "knowledge/archive"` und legt den Ordner an;
  Abhaken entfernt die Tabelle. Das Archiv selbst bleibt beim Abhaken liegen. Die Karte sagt in ein
  bis zwei Sätzen, was passiert, nennt den Ordner und die aktuelle Größe des Archivs, und weist
  darauf hin, dass Uploads, die eingelesen werden, solange der Haken aus ist, nicht ins Archiv
  kommen (sie sind danach gelöscht). Ein abweichender `path` aus der Datei bleibt beim Speichern
  erhalten.
- Die CLI liest dieselbe Tabelle; `spine ingest` und `spine run` archivieren also auch ohne App.
  Ein einmaliges `spine ingest <pfad> --source …` archiviert ebenso, wenn `[archive]` gesetzt ist.

### Ordner

```
<archive>/
  claude-chat-export/<sha12>-conversations-000.zip.xz
  claude-chat/<sha12>-claude-export-2026-11-17.json.xz
  hermes/…   chatgpt/…   perplexity/…
  claude-code/<Pfad relativ zum Ordner des Eintrags>.xz
```

`<sha12>` sind die ersten 12 Hex-Zeichen des SHA-256 des Dateiinhalts. Jede Archivdatei endet auf
`.xz`, auch bereits gepackte (Zip, Bilder): ein einheitliches Format ist wichtiger als die
wenigen Prozent und die Sekunde Rechenzeit.

### Uploads (Formate mit `consume`)

- Ingest archiviert eine Datei **unmittelbar vor dem Löschen**, also an derselben Stelle in
  `ingest_path`, an der heute `unlink` steht: nach `log.append`, auch wenn alle Events schon
  bekannt waren. Eine abgelehnte oder übersprungene Datei bleibt wie heute liegen und kommt nicht
  ins Archiv.
- Gibt es im Ordner des Formats schon eine Datei mit derselben Prüfsumme (`<sha12>-*`), wird nichts
  geschrieben; die Datei gilt als archiviert.
- Schreiben ist atomar: in eine temporäre Datei im Zielordner, `fsync`, dann umbenennen. Erst
  danach wird die Quelle gelöscht.
- **Scheitert das Archivieren, wird die Quelle nicht gelöscht.** Die Datei steht mit Grund in
  einer neuen Liste der `IngestSummary` (nicht archiviert), der Lauf meldet sie und endet mit rc 2
  (eine Zeile, kein Traceback). Beim nächsten Lauf ist die Datei ein Duplikat und wird erneut
  archiviert. Die Events selbst sind zu dem Zeitpunkt schon im SSOT; das ist gewollt.

### Claude Code (Formate ohne `consume`)

- Bei jedem Einlesen eines Eintrags spiegelt Spine den **ganzen** Ordner des Eintrags, rekursiv,
  alle regulären Dateien, ohne Symlinks zu folgen, nach `<archive>/claude-code/<Ankerpfad>.xz`.
  Unabhängig von `files_glob` und davon, ob der Normalizer eine Datei erkennt.
- **Ankerpfad** (Entscheidung beim Schreiben, damit dieselbe Sitzung unter jedem Eintrag denselben
  Pfad hat): der Pfad ab dem Projektordner, also `<kodierter Projektordner>/<…>`. Ist der Eintrag
  ein Wurzelordner wie `~/.claude/projects` (er hat keine `*.jsonl` direkt in sich), ist das der
  Pfad relativ zum Eintrag; ist er ein einzelner Projektordner (er hat `*.jsonl` direkt in sich),
  kommt der Name des Ordners davor. Ein einmaliges `spine ingest <ordner> --source claude-code`
  spiegelt wie ein Eintrag; eine einzelne Claude-Code-Datei (`spine ingest <datei>.jsonl`) wird
  nicht gespiegelt — das braucht es laut Nutzer nicht, und Claude Code löscht die Datei dabei
  nicht. (Ein einmaliger Upload einer einzelnen Datei eines `consume`-Formats wird dagegen wie
  jeder Upload archiviert, weil Spine sie danach löscht.)
- **Fassungen.** Zu einem Ankerpfad kann es mehrere Archivdateien geben: die Hauptdatei
  `<name>.xz` und ältere, abweichende Fassungen `<name>.<YYYYMMDDTHHMMSS>.xz` (Änderungsdatum der
  jeweiligen Fassung). Die Archivdatei trägt das Änderungsdatum ihrer Quelle (`os.utime`,
  Nanosekunden). Für jede Quelldatei, in dieser Reihenfolge:
  1. Die Hauptdatei hat dasselbe Änderungsdatum: nichts zu tun (der übliche Fall, ohne Entpacken).
  2. Es gibt keine Fassung: packen.
  3. Die Quelle ist gleich einer Fassung oder deren Anfang (eine ältere Kopie, etwa aus dem zweiten
     Eintrag): nichts zu tun.
  4. Eine Fassung ist der Anfang der Quelle (die Sitzung ist gewachsen): diese Fassung wird an
     ihrem Platz durch die Quelle ersetzt.
  5. Sonst (umgeschrieben oder auseinandergelaufen): die Hauptdatei wird in eine datierte Fassung
     umbenannt, die Quelle wird die neue Hauptdatei.
  Vergleichen heißt die Fassung im Strom entpacken und mit der Quelle vergleichen. So liegt eine
  wachsende Sitzung einmal, eine umgeschriebene Datei verliert nichts, und zwei Einträge mit
  derselben Sitzung tauschen nicht bei jedem Lauf die Plätze.
- Eine Datei, die es in der Quelle nicht mehr gibt, bleibt im Archiv.
- **Zwei Claude-Code-Einträge** (der Ordner auf diesem Rechner und der eingelesene Ordner vom Mac
  Mini) spiegeln in denselben Baum `claude-code/`; dieselbe Sitzung liegt dank Ankerpfad und
  Regeln 3 und 4 nur einmal. Gedacht ist der Mini-Ordner als einmaliger Import (danach wird der
  Eintrag entfernt). Bleiben zwei überlappende Einträge dauerhaft, ist das korrekt, aber teurer:
  Bei jedem Lauf trägt nur eine Quelle das Änderungsdatum der Hauptdatei, die andere wird jedes Mal
  entpackt und verglichen (in der Doku gesagt).
- Ein Fehler beim Spiegeln einer Datei (nicht lesbar, Platte voll) wird gemeldet wie oben (Liste in
  der Summary, rc 2); die anderen Dateien laufen weiter. Das Einlesen der Events hängt nicht davon
  ab.
- Aufwand: Der erste Lauf mit Haken packt alles (hier 1,6 GB, mit `xz -6` auf einem Kern einige
  Minuten); danach nur Geändertes, in der Regel die gerade laufenden Sitzungen. Der Lauf zeigt
  dafür einen eigenen Abschnitt in seiner Ausgabe (`--- archive ---` mit Zählerzeilen, damit der
  Fortschrittsbalken der App ihn ohne Änderung erfasst).

### Naht für spätere Quellen ohne Datei

Das Archiv bekommt eine kleine Schnittstelle im Kern (`spine/archive.py`), etwa
`keep(format, name, data)` für Uploads und `mirror(format, root)` für Ordner am Ort. Ein späterer
OpenWebUI-Abruf über die API schreibt seine Rohantwort mit `keep` als Textdatei ins Archiv; dafür
wird jetzt nichts weiter gebaut.

### Ausgabe und Zahlen

`IngestSummary` bekommt eine Zahl für archivierte Dateien (`n_archived`, wie `n_removed` nur
gedruckt, wenn größer als null) und die Liste der nicht archivierten (`(datei, grund)`). `spine
sources` (bzw. die Übersicht der App) muss nichts Neues zeigen; die Größe steht auf der Karte.

### Doku

`docs/sources.md` und `docs/app.md`: was der Haken tut, wo das Archiv liegt, wie man eine Datei
wieder herausholt (`xz -dk <datei>.xz`) und wie man sie erneut einliest (entpackt in den Ordner
des Formats legen). `docs/deleting.md` und die Karte „Rohdaten“: ein gelöschter Chat bleibt im
Archiv. `docs/architecture.md`: das Rezept zum Korrigieren eines Chats nennt das
Archiv als Quelle der Rohdateien.

## Dem Plan überlassen

- Genaue Signaturen in `spine/archive.py`, wie `ingest_path` das Archiv bekommt (Parameter, aus der
  Konfiguration in `cli.py`), und ob Packen parallel läuft (`lzma` gibt den GIL frei).
- Die genauen deutschen Texte der Karte im Stil der übrigen Einstellungen; wie die Größe ermittelt
  wird.
- Tests (Spiegeln mit Wachsen, Umschreiben, Löschen in der Quelle; Upload doppelt; Archivfehler
  lässt die Quelle stehen; Konfiguration; App-Haken).
