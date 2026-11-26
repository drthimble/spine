# Claude Code: ein Gespräch, ein Chat

Stand 2026-11-26. Freigegeben vom Nutzer: Weg A („wie in den anderen Chats“).

## Warum

Was in der Datenbank steht, darf nicht davon abhängen, wann und wie oft eingelesen wird (abgesehen
davon, dass Claude Code Sessions nach 30 Tagen löscht; dafür gibt es das Archiv). Ein Gespräch, das
weitergeht, muss im selben Chat weitergehen, auch wenn Claude Code dafür eine neue Datei oder ein
anderes Projekt nimmt. Welcher Chat welchen fortsetzt, ist Wissen, das nicht verloren gehen darf.

Heute bricht das an drei Stellen:

1. **Kompaktierung.** Der `compact_boundary`-Eintrag hat `parentUuid = null` und
   `logicalParentUuid` = letzter Eintrag davor. Der Normalizer folgt nur `parentUuid`
   (`claude_code.py:219-234`), also beginnt der Teil danach eine neue Wurzel ohne den Kontext
   davor. Gemessen: 18 Dateien, 20 Kompaktierungen; `logicalParentUuid` steht jedes Mal in derselben
   Datei und ist der letzte Eintrag vor der Grenze (Ausnahme unten, Fall 4).
2. **Fortsetzen in einer neuen Datei.** Beim Abzweigen, Fortsetzen oder Verschieben in ein anderes
   Projekt legt Claude Code eine neue Session-Datei an und kopiert die bisherige Unterhaltung hinein,
   mit denselben `uuid`s, `parentUuid`s und Inhalten (geprüft an 4 Paaren, Eintrag für Eintrag). Die
   `sessionId` der Kopie ist meist die neue, manchmal die alte. Gemessen über die 216 Dateien aus
   `~/.claude/projects` und Archiv: 22 Gruppen von Dateien, deren Ketten dieselbe Wurzel-`uuid`
   haben (gruppiert über die `uuid`, nicht über Text). Heute ist
   jede Datei ein eigener Chat (`document_id` aus der `sessionId`), die Vorgeschichte steht doppelt
   in Spine und Hindsight.
3. **Zeilentrennung.** `json_lines` (`spine/normalizer/base.py:36`) trennt mit `str.splitlines()`,
   das auch an U+2028, U+2029, U+0085, U+001C-1E und weiteren trennt. JSON erlaubt diese Zeichen roh in
   Strings, JSONL trennt nur an `\n`. Gemessen: 4 Einträge in 3 Dateien gehen verloren, der Chat
   reißt dort (32807f35, 9b3f359f, 50721420, die „2 Wurzeln ohne Kompaktierung“).

Verlängern **in derselben Datei** funktioniert schon: Live-Dateien wachsen nur hinten (159 Dateien
in Archiv und live: 150 gleich, 5 mit der Archivfassung als Byte-Anfang der Live-Fassung, keine
umgeschrieben). Gleiche Einträge geben gleiche Event-IDs, Neueinlesen fügt nur das Neue an.
Archiv entpacken und ergänzen ist dafür nicht nötig.

## Ziele

- Ein Gespräch ist ein Chat, unabhängig von Datei, Session-ID und Projektordner.
- Der Teil nach einer Kompaktierung hängt am Teil davor.
- Das Ergebnis (welche Events es gibt) hängt nur von den gelesenen Dateien ab, nicht von
  Reihenfolge oder Häufigkeit der Importe.
- Keine Einträge gehen durch die Zeilentrennung verloren.

## Nicht-Ziele

- Keine Zeichennormalisierung: Die Dateien sind korrekt, nur der Leser trennt falsch. Inhalte
  bleiben unverändert (sie gehen in die Event-ID ein).
- Kein Abgleich mit der Datenbank beim Einlesen (Weg C, verworfen: reihenfolgeabhängig).
- Keine Migrations-Hilfen im Repo (Pre-v1): die Schritte für vorhandene Daten stehen unten und
  werden von Hand ausgeführt.
- Subagent-Dateien bleiben draußen wie bisher.

## Wege

- **A (gewählt): Chat-Identität = erste Nachricht des Gesprächs.** `document_id` aus der `uuid`
  der Wurzel der Kette statt aus der `sessionId`. Kopien in neuen Dateien fallen auf dieselben Events
  zusammen, das Neue verlängert den Chat oder wird ein Zweig. Dateilokal, also
  reihenfolgeunabhängig. Entspricht den anderen Quellen: ein Gespräch, ein Chat, Varianten als
  Zweige (claude.ai, ChatGPT, OpenWebUI über die Gesprächs-ID des Anbieters; Perplexity erkennt den
  Chat schon heute an seiner ersten Frage, `perplexity.py:110`). Preis: alle Claude-Code-Chats
  bekommen neue `document_id`s.
- **B: Session-ID bleibt, nur Kompaktierung und Zeilentrennung reparieren.** Kleiner, aber
  Fortsetzungen bleiben doppelte Chats.
- **C: Beim Einlesen in der Datenbank nach der Vorgeschichte suchen.** Verworfen: das Ergebnis
  hinge davon ab, welche Datei zuerst kommt.

## Entwurf

Alles in `spine/normalizer/claude_code.py`, außer der Zeilentrennung (`base.py`).

### 1. Zeilentrennung

`json_lines` trennt nur an `"\n"`; `strip()` je Zeile nimmt ein `\r` (CRLF) mit. Zeilennummern
bleiben für `\n`- und `\r\n`-Dateien gleich. Betrifft jeden Leser, der `json_lines` nutzt (Claude
Code, Hermes, Hermes-Legacy, Erkennung über `first_json_line`). Hermes verwirft heute eine Datei
mit einer solchen Zeile ganz (eine Zeile, die kein JSON-Objekt ist); solche Dateien werden jetzt
eingelesen, vorhandene Event-IDs verschieben sich dabei nicht.

### 2. Kompaktierung anhängen

Die Elternfunktion des Normalizers (`parent_of`) liefert für einen `compact_boundary`-Eintrag
(`type == "system"`, `subtype == "compact_boundary"`) mit `parentUuid` null dessen
`logicalParentUuid`, **außer** dieser Weg führt über `parentUuid`-Kanten zur Grenze selbst zurück.
Dann bleibt die Grenze eine Wurzel.

Der Ausnahmefall ist gemessen (Fall 4): Wird nach einer Kompaktierung abgezweigt, kopiert Claude
Code nur Grenze, Zusammenfassung und die erhaltenen Nachrichten und hängt diese **hinter** die
Zusammenfassung um. Die `logicalParentUuid` der Grenze zeigt dann auf einen späteren Eintrag, dessen
Kette zur Grenze zurückführt (2 Radar-Dateien, 54393efd und e154d4a4). Ohne Ausnahme wäre das ein
Kreis; `nearest_anchor` hinge zwar nicht, aber die Wurzel wäre zufällig. Diese beiden Dateien
bleiben ein eigener Chat (gemeinsam, weil sie dieselbe Grenze als Wurzel haben). Die erhaltenen
Nachrichten darin stehen doppelt (sie stehen im Original mit anderer Vorgängerkette), das ist eine
bekannte Grenze.

Die Zusammenfassung (`isCompactSummary`) bleibt draußen wie bisher: der Kontext davor ist jetzt da.

### 3. Neu angehängte Dateien nach der Kompaktierung weglassen

Nach einer Kompaktierung hängt Claude Code die zuletzt gelesenen Dateien als `attachment`
(`type: "file"`) neu an. Das sind Werkzeug-Ausgaben (Read-Ergebnisse, die als `tool_result` schon
weggelassen werden), keine Nachrichten des Nutzers. Erkennung: der nächste Vorfahr, der kein
`attachment` ist, ist eine Kompaktierungs-Zusammenfassung, eine `compact_boundary` oder ein
`user`-Eintrag, dessen Text mit `<local-command-stdout` beginnt (die Ausgabe eines lokalen
Befehls; gemessen kommt dort nur `/compact` mit „Compacted“ vor, und was unter einer Befehlsausgabe
hängt, ist ohnehin keine Nachricht des Nutzers).
Gemessen: 37 + 7 unter einer Zusammenfassung, 3 unter `/compact`; die 23 Dateien unter echten
Nutzer-Nachrichten (`@datei`) bleiben.

### 4. Chat-Identität

- Wurzel eines Eintrags: oberster Vorfahr über `parent_of` (also inklusive Regel 2), mit
  Kreisschutz.
- Wurzel des Chats: die Wurzel des **ersten** Eintrags der Datei, der ein Event ergibt. Da
  Dateien nur hinten wachsen, ändert sie sich mit dem Wachsen nicht.
- `document_id = compute_document_id("claude-code", <uuid dieser Wurzel>)`.
- Alle Events der Datei tragen diese `document_id`, auch die einer zweiten Wurzel, falls es eine
  gibt (nach Regel 2 gemessen: keine außer Fall 4, wo alle Einträge dieselbe Grenze als Wurzel
  haben). Eine weitere Wurzel wird ein weiterer Baum im selben Chat, so wie heute.
- `key` bleibt `"{sessionId}:{uuid}{sub}"` (dateilokal, nicht gespeichert). Die Event-IDs der
  Kopie sind gleich, weil `document_id`, Rolle, Inhalt und Vorgänger gleich sind.
- Meta bekommt kein neues Feld. `sessionId` und `source_file` bleiben die der Datei.
- Fehlt jede `sessionId`, bleibt der Fehler wie bisher.

Bekannte Grenzen (bestehendes Verhalten, nicht Teil dieser Änderung):
- Meta eines Events, das in zwei Dateien steht, ist die der zuerst eingelesenen Datei
  (`INSERT OR IGNORE`). Davon hängen der angezeigte Titel (erstes Event) und `sessionId`/
  `source_file` dieser Events ab.
- Welcher Zweig an einer Gabel der Hauptzweig ist, folgt der Einlesereihenfolge
  (`branches.py`, wie bei claude.ai).
- Theoretisch können zwei Grenzen über ihre `logicalParentUuid`s gegenseitig einen Kreis bilden
  (die Prüfung in Regel 2 folgt nur `parentUuid`). Das hängt nicht und bleibt dateilokal, die Wurzel
  wäre aber beliebig. Gemessen: kommt nicht vor.

Gewollte Folge: Wer einen Claude-Code-Chat löscht, löscht das Gespräch. Eine spätere Fortsetzung
in einer neuen Datei hat dieselbe `document_id` und wird wie jedes Event eines gelöschten Chats
nicht mehr eingelesen (heute käme sie als neuer Chat zurück). So ist es bei claude.ai auch.

Kopien, die die Messung nicht zusammenführt, bleiben eigene Chats wie heute; die Messung nennt
sie, sie blockieren nichts.

## Folgen für vorhandene Daten

Alle Claude-Code-`document_id`s ändern sich, und durch Regeln 1 bis 3 auch Event-IDs. Neueinlesen
allein ergäbe doppelte Chats. Gelöschte Chats stehen dauerhaft auf der Löschliste und werden nie
wieder eingelesen; das stört hier nicht, weil die neuen `document_id`s andere sind.

- **Migrierte DB** (`knowledge/v1-migration/work/spine.db`, nicht angereichert, noch nicht auf dem
  Mini): Migration neu laufen lassen (`migrate.py prepare` → ingest → gapfill → import → report →
  check, in einen neuen `work`-Ordner). `gapfill` und `check` in `migrate.py` (nicht im Repo)
  müssen die V1-Claude-Code-Chats als umbenannt kennen: V1-`document_id` aus der `sessionId` der
  Datei → neue `document_id`, wie die Perplexity-Umbenennungen. Mehrere V1-Chats können auf einen
  neuen fallen (die Fortsetzungs-Gruppen).
- **Lokale V2-Instanz:** alle Claude-Code-Chats löschen (`spine delete <ids> --yes`, entfernt sie
  auch aus den Sinks), dann `spine run`. Was Claude Code schon gelöscht hat, kommt aus dem Archiv
  (`[archive]`), das vorher ins Einlese-Verzeichnis entpackt werden muss. Anreicherung läuft danach
  neu (LLM-Kosten für die Claude-Code-Chats). Was unter den alten IDs entschieden wurde, geht nicht
  mit über: Freigaben und Ablehnungen bei Sinks mit manueller Freigabe stehen neu an, und ein früher
  gelöschter Claude-Code-Chat käme zurück, solange seine Datei noch gelesen wird. Darum vorher die
  Löschliste und die Freigaben der Claude-Code-Chats ansehen (`spine approvals --all`) und nach dem
  Neueinlesen von Hand wiederholen (unsere Entscheidung, keine Übertragung im Code; der Nutzer
  entscheidet beim Handschritt, ob ihm das reicht).
- **Mini:** läuft V1, nicht betroffen; bekommt die neu gebaute Migrations-DB.

Beides sind Änderungen an gespeicherten Daten und werden erst nach Freigabe durch den Nutzer
ausgeführt.

## Prüfung

- Tests aus nachgebauten Formen (keine echten Daten im Repo): Kompaktierung mit
  `logicalParentUuid`, Abzweigung nach Kompaktierung (Kreis), Fortsetzung in zweiter Datei
  (gleiche Event-IDs, gleiche `document_id`, Wachstum nur hinten), neu angehängte Datei unter
  Zusammenfassung und unter `/compact`, `@datei` bleibt, U+2028 in einem String.
- Ganze Suite: `uv run --python 3.14 --extra app --with pytest pytest`.
- Messung über die echten Sessions (Archiv + `~/.claude/projects`, nur gelesen, in einer
  Wegwerf-DB): Wurzeln je Chat, Zahl der Chats vorher/nachher, zusammengefallene Gruppen, Events
  vorher/nachher, weggelassene Anhänge.

## Dem Bauenden überlassen

Namen, Aufteilung der Hilfsfunktionen, Testnamen, Form der Messung.

## Messung (Ergebnis, 2026-11-26)

216 Session-Dateien (`~/.claude/projects`, dazu die nur noch archivierten aus
`knowledge/v1-migration/claude-code/`), im Speicher normalisiert, Events über `build_events` und nach
ID vereinigt wie beim Einlesen.

| | vorher | nachher |
|---|---|---|
| Chats | 205 | 192 |
| Chats mit mehr als einer Wurzel | 22 (19 × 2, 3 × 3) | 0 |
| Chats aus mehreren Dateien mit verschiedenem Namen | 4 | 15 |
| Events (nach ID vereinigt) | 15 156 | 14 338 |
| Anhang-Events | 70 | 23 |

- Inhalte (Rolle + Text), die es vorher gab und nachher nicht: nur 45 Anhänge, die neu
  angehängten Dateien nach Kompaktierungen. Keine Nachricht geht verloren.
- Die 818 Events weniger sind die doppelte Vorgeschichte der Fortsetzungen und die weggelassenen
  Anhänge.
- Die 2 Radar-Dateien aus Fall 4 bilden zusammen einen Chat, getrennt von ihrem Original
  (fdaa91f0), wie erwartet.
