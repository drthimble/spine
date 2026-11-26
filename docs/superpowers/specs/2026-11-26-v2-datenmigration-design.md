# Daten von V1 nach V2: Entwurf

Status: **Entwurf, wartet auf Freigabe** (nach Prüfung der echten Daten, 2026-11-26).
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
- Die Daten stimmen. Perplexity hat keine Zeitstempel und bekommt wie in V1 den **2025-01-01**
  (Nutzer, 2026-11-26), nicht das Importdatum, damit die Chats nicht aktuell wirken.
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
- Einleser als Teil der Migration ändern. Mängel in Einlesern sind eigene Produktaufgaben, die vor
  der Migration erledigt werden (siehe „Vorher: Einleser-Fixes“). Findet der Bericht später noch
  einen, wird er ebenso behoben und die Migrations-Datenbank neu gebaut.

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

## Bestand (Messung 2026-11-26 an den gelieferten Daten)

V1 ist die frische Kopie vom Mini (Stand 2026-11-15). Die V2-Einleser liefen im Speicher über die
Rohdaten, ohne in eine Datenbank zu schreiben; verglichen wurde Chat für Chat und Event für Event.

| Quelle | V1 | Rohdaten | V2-Einleser gegen V1 |
|---|---|---|---|
| Perplexity | 346 Chats, 2423 Events, alle `ts` = 2025-01-01 | 351 `.md` (6 Kopien eines Chats) → 346 Chats | 2423 von 2423 IDs gleich |
| ChatGPT | 40 Chats, 297 Events, 2023-10 bis 2026-02 | `conversations.json` → 40 Chats | 297 von 297 gleich, gleiche Zweige, keine Waisen oder Zyklen |
| Claude Chat | 274 Chats, 5895 Events, gebaut aus 19 alten Konsolen-Exporten | Konsole 11-17 und 11-26 → 287 Chats, davon 273 aus V1 | 8,8 % gleich, gewollt: V2 ohne Denk-Text und „not supported“-Platzhalter, Anhänge als Blätter. **1 Chat nur in V1** (auf claude.ai gelöscht, ein Ping vom 06-23) |
| Claude Code | 156 Chats, 11595 Events, mit Harness-Filter bereinigt | rsync-Ordner: 209 Haupt-Sessions → 199 Chats | 11595 von 11595 gleich; 0 nur in V1; 43 neuer als V1 |
| Hermes | 108 Sessions, 3841 Events, bis 10-27 | 12 Legacy-Dateien → 108 Sessions; 2 offizielle Teilexporte (11-09 bis 11-23) → 3 Sessions | 107 von 108 Sessions identisch, eine weicht durch einen gewollten Filter ab; Legacy und offiziell überschneiden sich nicht |

- Die **alten Claude-Chat-Exporte** (`claude-chat_old_format`) sind keine Quelle: V2 lehnt das alte
  Format ab, und sie enthalten keinen Chat und keine Nachricht, die nicht in den neuen Exporten
  oder in V1 steht. Sie bleiben im Migrationsordner liegen, als Originale hinter V1.
- **`session_export_full.jsonl`** ist kein Gesamt-Export, sondern das früheste Zeitfenster (05-28
  bis 07-13). Alle 12 Legacy-Dateien werden gebraucht.
- **Cron-Sessions:** keine in den Daten.
- **Lücken ohne Daten in jeder Quelle**, beide vom Nutzer bestätigt:
  - Hermes 10-27 bis 11-09: **bewusst.** In der Zeit liefen destruktive Experimente, die nicht ins
    Gedächtnis sollen. Diese Lücke wird nie gefüllt.
  - Claude Code 07-16 bis 09-07 (auch in V1): Urlaub und andere Aufgaben. Die zusätzliche
    Sicherung `Archive before 260917` (60 Haupt-Sessions) bringt nichts Neues: Jede Session steht
    auch im rsync-Ordner, 57 gleich groß, 2 dort länger. Mehr Claude-Code-Daten gibt es nicht.

Event-Schema und ID-Berechnung sind in V1 und V2 gleich. Die ID hängt am Text, nicht an `ts`,
`ingested_at` oder `meta`. Die `document_id` hängt an der ID des Anbieters und ist darum in V1 und V2
gleich. V2 liest einen V1-Dump (`spine export` von V1) mit `spine import` ein, prüft dabei jede ID
und behält `ts` und `ingested_at`.

## Wege (abgewogen)

1. **Rohdaten zuerst, der V1-Export füllt nur Lücken.** Gewählt (Nutzer, 2026-11-26).
   - Pro: überall V2-Qualität, laufende Chats wachsen ohne Gabel weiter, das Archiv ist voll.
   - Contra: Es braucht alle Rohdaten (sind da) und einen Abgleich mit V1.
2. **Erst der V1-Export komplett, danach nur Neues aus Rohdaten.** Verworfen.
   - Jeder Claude-Chat, der weiterläuft, gabelt sich beim nächsten Export.
     Die alten Nachrichten blieben im V1-Format mit Denk-Text und Platzhaltern.
3. **Nur Rohdaten, V1 bleibt außen vor.** Verworfen. Der eine gelöschte Claude-Chat wäre verloren.

## Entwurf

### Ablauf

Der erste Entwurf sah Schichten vor: jede Quelle in eine eigene Wegwerf-Datenbank, dann ein Skript,
das pro Chat nach Rangfolge eine Schicht wählt. Die Messung zeigt, dass das nicht nötig ist: Jeder
Chat steht in genau einer Rohdaten-Quelle, und der V1-Dump füllt genau einen Chat. Darum der
einfachere Ablauf *(Entscheidung des Entwurfs)*:

1. **Frische Migrations-Instanz:** eigener Ordner unter `knowledge/v1-migration/`, eigene
   `spine.toml` mit `[[sources]]` auf **Kopien** der Rohdaten, `[archive]` an, **kein `[[sink]]`**
   und keine Anreicherung.
2. **Einlesen** mit `spine ingest`, Quelle für Quelle, direkt in die Migrations-Datenbank:
   - Perplexity über den expliziten Pfad: `spine ingest <ordner> --source perplexity
     --ingested-at 2025-01-01` (`--ingested-at` geht nur mit Pfad). Damit sind `ts` und
     `ingested_at` wie in V1.
   - ChatGPT, Claude Chat (Konsole 11-17 und 11-26; die Überschneidung ist harmlos, Einlesen ist
     idempotent), Hermes-Legacy (alle 12 Dateien), Hermes offiziell (2 Teilexporte), Claude Code
     (frischer rsync-Ordner, siehe unten).
3. **Abgleich mit V1:** Ein Skript sucht die `document_id`s aus V1, die in der Migrations-Datenbank
   fehlen. Erwartet ist genau einer (der gelöschte Claude-Chat). Deren Events kommen aus dem V1-Dump
   in eine eigene Datei und per `spine import` herein. Ein Chat kommt immer **ganz** aus einer
   Quelle; das Skript bricht ab, wenn ein Chat aus dem Dump schon in der Datenbank steht.
4. **Bericht und Prüfung**, siehe unten. Danach entscheidet der Nutzer über den Umzug.

**Überschneidungen zwischen Rohdaten-Quellen** dürfen nicht entstehen, sonst gabelt sich ein Chat.
Gemessen gibt es keine. Das Skript prüft es trotzdem vor dem Einlesen (Hermes-Legacy gegen Hermes
offiziell, Session-IDs) und hält bei einem Treffer an, statt beide einzulesen.

**Was V2 absichtlich weglässt, bleibt weg.** V2-Einleser filtern manches mit Absicht: Cron-Sessions
bei Hermes (Regel des Nutzers), Harness-Rauschen bei Claude Code, Subagenten-Dateien bei Claude
Code. Der V1-Dump holt so etwas nicht wieder herein, denn er füllt nur Chats, die in keiner
Rohdaten-Quelle stehen. Gemessen betrifft das keinen Chat.

**Löschungen.** Die Testinstanz zählt nicht: Was dort gelöscht wurde, kommt aus den Rohdaten
wieder. Wer einen Chat nicht will, löscht ihn nach der Migration in der neuen Instanz.
*(Entscheidung des Entwurfs.)*

### Vorher: Einleser-Fixes

Die Prüfung fand Mängel in den Einlesern. Alle stecken genauso schon in V1, sind also keine
Rückschritte. Weil die Ausgabe der Einleser jetzt das ist, was dauerhaft bleibt, und ein späterer
Fix ein Löschen und Neu-Einlesen der betroffenen Chats bräuchte, empfiehlt der Entwurf, sie **vor**
der Migration zu beheben. **Entschieden: vorher fixen** (Nutzer, 2026-11-26). Jeder Fix ist eine
eigene kleine Produktaufgabe mit Tests aus nachgebauten, echten Formen (keine echten Chats im Repo),
und jeder wird danach noch einmal über die echten Rohdaten gemessen.

Bestätigt vom Nutzer (2026-11-26): ChatGPT-Fix ja, als normaler Commit im Projekt, falls ChatGPT
wieder genutzt wird. Hermes-Müll bereinigen, ja, und **Subagenten-Sessions fallen raus wie Cron**
(2 Sessions, 7 Events).

- **Perplexity**
  - D1: Antworten zerfallen an ihren eigenen `---`-Trennern, wenn danach eine `##`/`###`-Überschrift
    folgt (`perplexity.py:59-72`); die Überschrift landet nur in `meta.topic`. 10 Dateien, etwa 24
    bis 50 Events. Bei 5 Dateien, die mit H2 beginnen, ändert sich dadurch auch die `document_id`.
  - D2: Zitat-Definitionen mit Leerzeichen in der URL werden nicht erkannt (`perplexity.py:13`):
    25 Zitate in 13 Dateien fehlen in `meta.citations`, 27 lose `: https://…`-Zeilen bleiben im Text.
- **ChatGPT:** rohe Zitat-Marker der Websuche (`cite…`, `entity[…]`, Hervorhebungsmarker) bleiben im
  Text, die Quell-Links aus `content_references` gehen verloren (`chatgpt.py:15-18`). 7 Antworten
  in 5 Chats.
- **Hermes** (beide Leser teilen sich die Liste in `hermes.py:18-26`):
  - Steer-Hüllen mit Telegram-Metadaten im Text, weil der Legacy-Leser `_unwrap_steer` nicht
    aufruft (20 Events).
  - Nackte „Gateway message origin“-Kopfzeilen (6 Events).
  - Lücken in der Liste der Systemmeldungen: `[System: You edited code…`, `[IMPORTANT: MCP servers
    have been reloaded…`, `[ASYNC DELEGATION BATCH COMPLETE` (12 Events).
  - Eine Kompaktierungs-Zusammenfassung als Assistent-Nachricht (1 Event, 6500 Zeichen).
  - Optional: Wiederholungen nach einer Kompaktierung im Legacy-Format (44 Events in einer
    Session), erkennbar an gleicher Rolle, gleichem Text und gleichem Zeitstempel.
- **Claude Code**, nicht Teil der Migration: Nach einer Kompaktierung beginnt eine Session eine neue
  Wurzel, ohne Verbindung zum Teil davor (18 Dateien, `claude_code.py:234`). Das betrifft auch den
  laufenden Betrieb und ist ein eigenes Thema.

Bekannte Grenzen der Exporte, die kein Einleser beheben kann: Bei Perplexity steht von mehrzeiligen
Fragen nur die erste Zeile als Frage da, der Rest landet in der Antwort; manchen Runden fehlt die
Frage ganz. Bei ChatGPT fällt ein Bild still weg (Bilder sind ein späteres Thema).

### Archiv

**Alle Rohdaten bleiben am Ende erhalten** (Nutzer, 2026-11-26). Dafür gibt es zwei Orte:

- **Das V2-Archiv** (`[archive]`) hält jede Datei, die `spine ingest` liest. `spine import`
  archiviert nichts (`export.py:111-117`).
- **Die Rohdaten-Ablage** hält alles andere, unverändert, wie es geliefert wurde: die V1-Datenbank,
  die alten Claude-Chat-Exporte, den Beifang des ChatGPT-Exports (`chat.html`, das Bild),
  `Archive before 260917` und die übrigen Originale. Am einfachsten ist der ganze
  Migrationsordner ohne die Arbeitskopien, gepackt als eine Datei. Sie zieht mit auf den Mini,
  neben das V2-Archiv. *(Form: Entscheidung des Entwurfs.)*

Eingelesen wird immer aus Kopien, die Originale im Migrationsordner bleiben unberührt. Der eine
Chat, der nur aus V1 kommt, hat keine eigene Rohdatei; er steckt in der V1-Datenbank in der Ablage.

- Für Claude Code berechnet das Archiv seine Pfade relativ zum gelesenen Ordner
  (`archive.py:250-258`). Der rsync-Ordner ist wie `~/.claude/projects` aufgebaut (geprüft).
- Die Kopien der Uploads behalten ihre Dateinamen unverändert (macOS speichert Umlaute als NFD;
  ein Kopieren, das sie nach NFC wandelt, ändert `meta.source_file` bei 74 Perplexity-Chats —
  harmlos, aber unnötig). Kopieren mit `ditto` oder `rsync`.

### Claude Code

`Archive before 260917` liegt im rsync-Ordner und muss vor dem Einlesen heraus, sonst liest der
Einleser jede alte Session doppelt. Sie zieht in die Rohdaten-Ablage (siehe Archiv).

Der rsync-Ordner deckt jede V1-Session Event für Event ab und reicht bis heute Mittag. Unmittelbar
vor dem Einlesen wird er einmal frisch gezogen (ohne `--delete`), damit die Sessions von heute und
zwei gewachsene dazukommen. Fortsetzungs-Dateien und Worktree-Kopien einer Session fallen in
einen Chat, wie in V1.

### Migrationsbericht

Pro Quelle eine Tabelle und eine Liste je Chat:

- Chats in V1, in der Migrations-Datenbank, nur in V1, nur neu, in beiden.
- Für Chats in beiden: Zahl der Events, Anteil gleicher IDs, `ts`-Bereich, Zahl der Zweige.
  Die erwarteten Abweichungen stehen dabei (Claude Chat wegen des neuen Formats, die Chats der
  Einleser-Fixes); unerwartete sind **Warnungen**.
- Die Chats aus dem V1-Dump.
- Zeitbereich je Quelle mit Lücken über 30 Tage als Hinweis.

Der Bericht enthält Titel und Zahlen, keine Chat-Texte. Er liegt neben den Daten (von Git
ausgeschlossen). Der Nutzer liest ihn, bevor etwas auf den Mini zieht.

### Prüfen vor dem Umzug

- Die fertige Datenbank enthält jede `document_id` aus V1. Ausnahme: Chats, deren `document_id`
  ein Einleser-Fix gewollt ändert (Perplexity D1); sie werden über `meta.source_file` zugeordnet.
- Kein Chat hat mehr Zweige als in V1, außer der Bericht erklärt es (neue Nachrichten, gewollte
  Fixes). Echte Zweige bleiben: bearbeitete Nachrichten bei ChatGPT und Claude Chat, Fortsetzungen
  bei Claude Code.
- Stichproben in der App: die Migrations-Datenbank in der App öffnen und je Quelle ein paar alte
  Chats ansehen. Die App öffnet heute nur ihre eine Instanz (`spine_app/instance.py`
  `default_home`). Wie man dort hineinschaut, ohne die Testinstanz zu verlieren, legt der Bauende
  fest; zum Beispiel per Backup der Testinstanz und Restore danach.
- Die Zahlen und IDs werden in der fertigen Datenbank erneut gemessen, nicht aus dem Bericht übernommen
  (vgl. „Verify against real data“).

### Umzug auf den Mini (Anleitung, kein Code)

1. V2 ist auf dem Mini installiert (Installer). Die Instanz bekommt eigene Eingangsordner, getrennt
   von V1. V2 räumt Uploads nach dem Einlesen weg und würde V1 sonst Dateien wegnehmen.
2. Die Datenbank kommt per `spine backup --only db` und `spine restore` hinüber. Das Archiv-Verzeichnis
   gehört nicht zum Backup und wird getrennt kopiert, ebenso die gepackte Rohdaten-Ablage.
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

## Geliefert (2026-11-26)

Ort: `knowledge/v1-migration/` im Hauptcheckout (nicht in einem Worktree, von Git ausgeschlossen):

- `v1/spine.db`: V1 vom Mini, Stand 2026-11-15
- `claude-code/`: rsync-Ordner, aufgebaut wie `~/.claude/projects`; darin `Archive before 260917`
  (ältere Sicherung, nichts Neues)
- `chatgpt/`: `conversations.json` samt Beifang
- `perplexity/`: 351 `.md`-Dateien
- `hermes_old_format/`: 12 Legacy-Dateien
- `claude-chat/`: Konsole 11-17 und 11-26
- `claude-chat_old_format/`: 19 alte Konsolen-Exporte (keine Quelle, siehe Bestand)
- Die offiziellen Hermes-Teilexporte liegen unter `knowledge/hermes/` und werden als Kopie dazugenommen.

Noch zu holen: unmittelbar vor dem Einlesen ein frischer rsync des Claude-Code-Ordners.

## Dem Bauenden überlassen

- Die Form der Skripte (eines oder mehrere, Python mit der `spine`-Bibliothek oder nur über die CLI).
- Die Form des Berichts (Markdown oder HTML).
- Wie die Migrations-Instanz für die Stichproben in der App geöffnet wird.
- Wie die Events der Lücken-Chats aus V1 kommen: `spine export` mit dem V1-Code (`main`) über eine
  Kopie der V1-Datenbank und dann filtern, oder die wenigen Zeilen direkt aus der Datenbank im
  Dump-Format schreiben.
