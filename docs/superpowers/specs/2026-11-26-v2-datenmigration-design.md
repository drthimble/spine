# Daten von V1 nach V2: Entwurf

Status: **Entwurf, wartet auf Freigabe.**
Stand: Spine `v2/develop` `dfc49e4`. Mini läuft V1 (`main`).
Offener Punkt: `docs/superpowers/reviews/2026-11-23-offene-punkte.md` §4.

## Warum

V2 soll produktiv laufen, zuerst neben V1, am Ende auf dem Mac Mini. Dafür braucht V2 einmal die
ganze Chat-Historie, über ein Jahr aus fünf Quellen. Das Ergebnis soll sauber sein: jeder Chat genau
einmal, ohne Gabelungen, mit richtigen Daten und in V2-Qualität. Wenn Chats nach der Migration
weiterlaufen, sollen sie ohne Bruch weiterwachsen. Das ist ein einmaliger Vorgang, aber ein echtes
Teilprojekt, keine Nebenaufgabe.

## Ziele

- Eine V2-SSOT mit der ganzen Historie. Jeder Chat steht darin genau einmal.
- Wo Rohdaten da sind, kommt ein Chat aus den Rohdaten und durch die V2-Einleser. Der V1-Export füllt
  nur Chats, für die es keine Rohdaten gibt.
- Die Daten stimmen. Perplexity hat keine Zeitstempel und bekommt den **2026-01-01** (Nutzer,
  2026-11-26), nicht das Importdatum, damit die Chats nicht aktuell wirken. V1 hatte 2025-01-01.
- Ein **Migrationsbericht** pro Quelle zeigt, welche Chats nur in V1 stehen, welche nur in den
  Rohdaten und welche in beiden. Bei denen in beiden zeigt er, ob die Zahl der Nachrichten und die
  Zeiträume übereinstimmen. Er beantwortet die Frage „habe ich wirklich alles?“, besonders für
  Claude Code.
- Das Rohdaten-Archiv (`[archive]`) ist voll: Jede eingelesene Rohdatei liegt dort, so dass später
  ein Neu-Einlesen möglich ist.
- Eine Anleitung bringt die fertige Datenbank samt Archiv auf den Mini und startet dort Anreicherung
  und Sync.

## Nicht-Ziele

- V1-Tags, V1-Sink-Cursor und V1-Sink-Fehlerlisten übernehmen. V2 reichert neu an.
- V2 auf dem Mini installieren. Das macht der vorhandene Installer (Dr.Thimble). Die Anleitung setzt
  eine installierte Instanz voraus.
- Laufende Zufuhr nach der Migration einrichten (Exporte, Claude-Code-Abgleich auf den Mini). Es gilt
  nur eine Regel, siehe Umzug.
- Einleser ändern. Findet der Bericht einen Fehler in einem Einleser, wird der als eigene Aufgabe im
  Produktcode behoben und die betroffene Schicht neu gebaut.

## Anti-Ziele (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Ein Chat kommt doppelt rein oder gabelt sich, weil er aus zwei Wegen mit verschiedenem Text kam.
- V1, seine Datenbank oder seine Hindsight-Bank werden angefasst.
- Originaldaten des Nutzers gehen verloren. Uploads werden nach dem Einlesen gelöscht, darum wird nur
  mit Kopien gearbeitet.
- Chat-Inhalte landen in Git.
- Ein Chat fehlt in V2 still, obwohl er in V1 stand.

## Rahmen (vom Nutzer entschieden)

- Die Migrations-Datenbank entsteht **hier auf dem Entwicklungsrechner**, in einer eigenen frischen
  Instanz. Die installierte App-Instanz (`~/Library/Application Support/spine/`) bleibt Testinstanz
  und wird nicht angefasst.
- Danach zieht sie auf den **Mini**, wo der Dienst am Ende läuft. Eine SQLite lässt sich kopieren.
- **Neue Hindsight-Bank** ist Pflicht. V1 und V2 laufen eine Weile parallel, jede mit ihrer Bank.
- Die LLM-Kosten der Anreicherung sind bekannt. Die Läufe werden auf Nächte und Wochenenden gelegt.
- **Das Archiv ist an** (`[archive]`). Die Rohdaten bleiben erhalten.
- Der Nutzer liefert alle Daten vom Mini und legt sie hier in einen Ordner unter `knowledge/`
  (von Git ausgeschlossen).

## Bestand (Messung 2026-11-26, lokale V1-Kopie vom September)

| Quelle | V1 | Rohdaten | Befund |
|---|---|---|---|
| Perplexity | 346 Chats, alle `ts` = 2025-01-01, `ts_source=ingest` | `.md`-Dateien kommen vom Mini | `document_id` = Hash der ersten Frage |
| ChatGPT | 40 Chats, 2023-10 bis 2026-02 | `conversations.json` kommt vom Mini | V2 folgt dem Baum (`nearest_anchor`), V1 vermutlich einer Kette. Gleiche IDs sind nicht sicher |
| Claude Chat | 210 Chats, 2026-04 bis 09 | Konsolen-Export 2026-11-17 (276 Chats, deckt 209), offizieller Export 11-16 (Teilmenge), Export von heute | Nur 380 von 4380 V1-Events haben die V2-ID (V2: Text-Blöcke, Zitate entfernt, Anhänge als Blätter) |
| Claude Code | 56 Chats, 2026-04-28 bis 09-10 | rsync-Ordner vom Mini (soll alles enthalten) | `spine-new.db` (mit Harness-Filter) passt Event für Event zu V2, die alte `spine.db` nicht |
| Hermes | 84 Sessions, 2026-05-28 bis 09-08, altes Format | alte Exporte (Format `hermes-legacy`), neue offizielle 11-09 bis 11-23 | Legacy- und offizieller Leser lesen manche Nachrichten verschieden, dann entsteht eine Gabel |

Event-Schema und ID-Berechnung sind in V1 und V2 gleich. Die ID hängt am Text, nicht an `ts`,
`ingested_at` oder `meta`. Die `document_id` hängt an der ID des Anbieters und ist darum in V1 und V2
gleich. V2 liest einen V1-Dump (`spine export` von V1) mit `spine import` ein, prüft dabei jede ID
und behält `ts` und `ingested_at`.

## Wege (abgewogen)

1. **Rohdaten zuerst, der V1-Export füllt nur Lücken.** Gewählt (Nutzer, 2026-11-26).
   - Pro: überall V2-Qualität, laufende Chats wachsen ohne Gabel weiter, das Archiv ist voll.
   - Contra: Es braucht alle Rohdaten und ein Skript, das zusammenführt.
2. **Erst der V1-Export komplett, danach nur Neues aus Rohdaten.** Verworfen.
   - Jeder Claude-Chat und jede Hermes-Session, die weiterläuft, gabelt sich beim nächsten Export.
     Die alten Nachrichten blieben im V1-Format.
   - Für Quellen, die nicht mehr wachsen, ist Weg 1 gleichwertig.
3. **Nur Rohdaten, V1 bleibt außen vor.** Verworfen. Was nur in V1 steckt, wäre verloren.

## Entwurf

### Schichten

Jede Datenquelle wird zuerst **für sich** in eine eigene, wegwerfbare V2-Datenbank eingelesen. Das
ist eine Schicht. Danach wird jede Schicht mit `spine export` als JSONL ausgegeben. Ein
Zusammenführ-Skript wählt **pro `document_id`** genau eine Schicht, nach dieser Rangfolge:

1. **Rohdaten, aktuelles Format:** Claude-Chat-Konsole und -Export, offizieller Hermes-Export,
   ChatGPT, Perplexity, Claude Code (rsync-Ordner).
2. **Rohdaten, altes Format:** `hermes-legacy`.
3. **V1-Dump** vom Mini. Für Claude Code nach der Bereinigung mit dem Harness-Filter (Stand von
   `spine-new.db`, auf dem Mini zu prüfen).

Ein Chat kommt immer **ganz** aus einer Schicht. Teile werden nie gemischt, sonst entstehen Gabeln.
Das Ergebnis ist ein JSONL, das per `spine import` in die frische Migrations-Datenbank geht. `ts` und
`ingested_at` jeder Schicht bleiben dabei erhalten.

**Was V2 absichtlich weglässt, bleibt weg.** V2-Einleser filtern manches mit Absicht: der
offizielle Hermes-Leser Cron-Sessions (Regel des Nutzers), der Claude-Code-Leser Harness-Rauschen.
Eine niedrigere Schicht darf so etwas nicht wieder hereinholen. Das Zusammenführ-Skript lässt darum
Hermes-Sessions mit `source == "cron"` aus jeder Schicht weg, soweit die Schicht das erkennen lässt.
Der Bericht führt sie als „absichtlich ausgelassen“. Der Abgleich „jede V1-`document_id` ist da“
zieht diese Liste ab. *(Entscheidung des Entwurfs: der alte Hermes-Export filterte Cron schon, in V1
sind also kaum welche zu erwarten.)*

**Claude Code nur aus V1.** Stehen Sessions nur in V1 und fehlen im rsync-Ordner, kommen sie so aus
dem V1-Dump, wie sie sind. Ist die V1-Datenbank auf dem Mini nicht mit dem Harness-Filter
bereinigt, tragen diese wenigen Sessions das Rauschen weiter. Ein Neu-Verketten (die IDs hängen an
`prev_id`, `export.py:126-129`) lohnt dafür nicht. Ob der Mini bereinigt ist, misst das Skript selbst,
durch Vergleich der IDs mit `spine-new.db`. *(Entscheidung des Entwurfs.)*

**Löschungen.** Die Testinstanz zählt nicht: Was dort gelöscht wurde, kommt aus den Rohdaten
wieder. Wer einen Chat nicht will, löscht ihn nach der Migration in der neuen Instanz.
*(Entscheidung des Entwurfs.)*

Warum Schichten statt alles direkt in eine Datenbank: Die Rangfolge gilt dann für alle Quellen
gleich. Jede Schicht lässt sich einzeln neu bauen, etwa nach einer Korrektur am Einleser. Und der
Bericht kann jede Schicht gegen jede andere vergleichen.

### Archiv

`spine import` archiviert nichts (`export.py:111-117`), nur `spine ingest` tut es. Darum laufen die
Einlese-Läufe der Rohdaten-Schichten mit `[archive]`, und ihr `path` zeigt auf das Archiv der
**fertigen** Instanz, nicht auf die Wegwerf-Datenbanken. Das Archiv hält alle eingelesenen
Rohdateien, auch die der Verlierer-Schichten, denn eine Hermes-Datei enthält viele Sessions und lässt
sich nicht nach Gewinnern aufteilen. Es ist ein **Rohdaten-Speicher, kein Rezept für ein komplettes
Neu-Einlesen**: Alles auf einmal neu einzulesen würde bei Hermes Legacy und offiziellen Export
mischen und Gabeln erzeugen. Neu eingelesen wird gezielt, Datei für Datei. Chats, die nur in V1
standen, haben keine Rohdatei. Für sie bleibt der V1-Dump im Migrationsordner liegen.

Für Claude Code berechnet das Archiv seine Pfade relativ zum gelesenen Ordner
(`archive.py:250-258`). Der rsync-Ordner muss darum wie `~/.claude/projects` aufgebaut sein,
mit einem Unterordner je Projekt. Das wird beim Eintreffen der Daten geprüft.

### Perplexity

Einlesen mit `spine ingest <ordner> --source perplexity --ingested-at 2026-01-01`. Damit sind `ts`
und `ingested_at` der 2026-01-01. Perplexity-Chats, die nur aus dem V1-Dump kommen, tragen dort
2025-01-01; das Zusammenführ-Skript setzt bei ihnen `ts` und `ingested_at` ebenfalls auf 2026-01-01.
Das ist erlaubt, denn beides gehört nicht zur ID, und `spine import` prüft nur die ID. Der Bericht
vergleicht die `document_id`s mit V1. Weichen sie ab (die erste Frage wurde anders gelesen),
entscheidet der Nutzer anhand des Berichts.

### Claude Chat

Konsolen-Export 11-17 und der Export von heute. Die Überschneidung ist harmlos: Einlesen
ist idempotent, neue Nachrichten hängen sich an. Ein offizieller Export mit Zeitfenster wird
abgelehnt („messages miss their parent“), das ist gewollt. `claude-compare-2026-11-17.json` passt
nicht zum Dateimuster und bleibt außen vor.

### Hermes

Einen vollständigen offiziellen Export gibt es nicht: Die alten Sessions lassen sich aus Hermes
nicht mehr ziehen (Nutzer, 2026-11-26). Schicht 1 sind darum nur die Teil-Exporte mit
`--newer-than` (11-09 bis 11-23), Schicht 2 die alten Legacy-Exporte, Schicht 3 der V1-Dump. Dort
kann eine Session unvollständig sein und trotzdem eine vollständige Legacy-Session schlagen. Für
diesen Fall gilt: Hat eine Session aus Schicht 1 weniger Nachrichten oder einen späteren Anfang als
dieselbe Session aus Schicht 2, warnt der Bericht. Der Nutzer entscheidet dann über die
Ausnahmeliste.

### Migrationsbericht

Pro Quelle eine Tabelle und eine Liste je Chat:

- Chats je Schicht. Die gewählte Schicht je Chat. Chats nur in V1, nur in den Rohdaten, in beiden.
- Für Chats in mehreren Schichten: Zahl der Nachrichten je Schicht, Anteil gleicher IDs,
  `ts`-Bereich. **Warnung**, wenn die gewählte Schicht weniger Nachrichten hat als eine niedrigere
  oder später endet als diese anfängt.
- Claude Code: Session-IDs aus dem rsync-Ordner gegen V1. Sessions, die nur in V1 stehen, sind ein
  Hinweis auf eine Lücke im rsync-Ordner.
- Zeitbereich je Quelle in der fertigen Datenbank, mit Lücken über 30 Tage als Hinweis.

Der Bericht enthält Titel und Zahlen, keine Chat-Texte. Er liegt neben den Daten (von Git
ausgeschlossen). Der Nutzer liest ihn, bevor etwas auf den Mini zieht. Warnungen entscheidet er
einzeln. Das Zusammenführ-Skript nimmt dafür eine Liste von Ausnahmen an (`document_id` → Schicht).

### Prüfen vor dem Umzug

- Die fertige Datenbank enthält jede `document_id` aus V1 (Abgleich mit dem frischen V1-Dump).
- Kein Chat hat mehr als einen Zweig, außer er hatte schon in seiner gewählten Schicht mehrere
  (echte Zweige, z. B. bearbeitete Nachrichten bei Claude Chat oder ChatGPT).
- Stichproben in der App: die Migrations-Datenbank in der App öffnen und je Quelle ein paar alte
  Chats ansehen. Die App öffnet heute nur ihre eine Instanz (`spine_app/instance.py`
  `default_home`). Wie man dort hineinschaut, ohne die Testinstanz zu verlieren, legt der Bauende
  fest; zum Beispiel per Backup der Testinstanz und Restore danach.
- Die Zahlen und IDs der Schichten werden erneut gemessen, nicht aus dem Bericht übernommen
  (vgl. „Verify against real data“).

### Umzug auf den Mini (Anleitung, kein Code)

1. V2 ist auf dem Mini installiert (Installer). Die Instanz bekommt eigene Eingangsordner, getrennt
   von V1. V2 räumt Uploads nach dem Einlesen weg und würde V1 sonst Dateien wegnehmen.
2. Die Datenbank kommt per `spine backup --only db` und `spine restore` hinüber. Das Archiv-Verzeichnis
   gehört nicht zum Backup und wird getrennt kopiert.
3. `spine.toml` auf dem Mini: neue Hindsight-Bank, Wiki-Sinks, `[archive]` an.
4. Anreicherung und Sync in Portionen, nachts und am Wochenende. Wie die Portionen ausgelöst werden
   (App-Knopf, Cron, launchd), entscheidet der Nutzer beim Umzug. Die Anleitung nennt die
   Größenordnung: rund 1000 Chats.
5. Neue Daten, die zwischen dem V1-Dump und dem Umzug ankommen, kommen einfach über die normalen
   Quellen. Einlesen ist idempotent.

### Wo die Skripte liegen

Zusammenführen, Bericht und Prüfen sind einmalige Skripte. Sie gehören **nicht** in den Produktcode
und nicht ins Repo, denn vor v1 gibt es keine Migrationshilfen im Repo. Sie liegen neben den Daten im
von Git ausgeschlossenen Migrationsordner unter `knowledge/`. Sie lesen Datenbanken nur, schreiben
nie in V1 und nutzen für das eigentliche Schreiben nur `spine ingest`, `spine export` und
`spine import`.

## Vom Nutzer zu liefern

Ort: `knowledge/v1-migration/` im Hauptcheckout (nicht in einem Worktree), je Quelle ein
Unterordner (`v1`, `claude-code`, `chatgpt`, `perplexity`, `hermes`, `claude-chat`). Was schon unter
`knowledge/claude-chat/` und `knowledge/hermes/` liegt (Konsole 11-17, offizieller Export 11-16,
Hermes 11-09 bis 11-23), nimmt der Bauende selbst dazu, als Kopie.

- einen frischen V1-Stand vom Mini: `spine export` (V1) oder eine Kopie der `spine.db`
- den Claude-Code-rsync-Ordner
- ChatGPT `conversations.json`
- Perplexity `.md`-Dateien
- Hermes: alle alten Exporte (Legacy-Format)
- Claude Chat: den Export von heute

## Dem Bauenden überlassen

- Die Form der Skripte (eines oder mehrere, Python mit der `spine`-Bibliothek oder nur über die CLI).
- Die Form des Berichts (Markdown oder HTML).
- Wie die Migrations-Instanz für die Stichproben in der App geöffnet wird.
