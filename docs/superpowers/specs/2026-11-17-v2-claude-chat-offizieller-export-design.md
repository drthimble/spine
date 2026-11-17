# Claude-Chat: offizieller Export und Konsole, frei wechselbar

Status: vom Nutzer freigegeben (2026-11-17). Grundlage: Brainstorming vom 2026-11-17, ein Datenexport von
claude.ai (274 Chats, 5.843 Nachrichten) und zwei Versuche (API-Probe, Vergleich und
Falt-Versuch). Die Wegwerf-Skripte der Versuche liegen unter `spike/` und werden nicht committet.

Dies ist das erste von vier Vorhaben, die im Brainstorming auseinandergezogen wurden. Die
anderen drei folgen getrennt: ein allgemeiner Format-Check für alle Normalizer, der Umzug der
v1-SSOT nach v2 und OpenWebUI per API.

## Anlass und Ziel

claude.ai bietet inzwischen einen offiziellen Datenexport für Mitglieder an. Man fordert ihn an
und bekommt eine Manifest-Datei (`member-manifest-*.json`) mit Download-Links. Hinter den Links
liegen Zips: `conversations-000.zip` (darin `conversations.json`), außerdem `projects`,
`memories`, `frames` und `light_metadata`. Bisher holt man die Chats mit einem
Browser-Konsolen-Skript (`tools/claude_chat_export.js`) über die interne API von claude.ai.

Drei Befunde haben das Bild bestimmt:

1. **Der bisherige Weg liefert verschmutzten Text.** Das Konsolen-Skript fragt
   `rendering_mode=raw` ab. Dabei steht im Feld `text` einer Antwort auch Claudes Thinking und
   für jeden Tool-Aufruf der Platzhalter „This block is not supported on your current device
   yet.“. In einer SSOT-Kopie vom September stecken diese Platzhalter in 659 von 2.156
   Antworten. Das Feld `text` im offiziellen Export hat denselben Mangel. Sauber ist nur der
   Text aus den `content`-Blöcken vom Typ `text`.
2. **Dem offiziellen Export fehlen die Anhänge.** Keine Nachricht hat `attachments` oder
   `files`. Von 82 Anhängen der SSOT-Kopie finden sich nur 7 irgendwo im Export wieder, und 13
   Prompts bestanden nur aus einer Datei. Ohne diesen Input versteht man die Konversation danach
   oft nicht.
3. **Die Konsole kann sauber liefern, und zwar mehr als der Export.** Mit
   `rendering_mode=messages&render_all_tools=true` liefert die interne API dieselben Blöcke wie
   der offizielle Export (`text`, `thinking`, `tool_use`, `tool_result`). Dazu kommen
   `attachments` mit `extracted_content` und `files`. Für 8 ausgewählte Chats mit 49 Nachrichten
   (Anhänge, Forks, zwei Wurzeln, viele Tools, Projekt, eingeschobener Memory-Block) ergibt sich
   aus beiden Wegen genau derselbe Text. Baum, Absender, Zeitstempel, Name, Zusammenfassung und
   Projekt stimmen ebenfalls überein. Nur `injected_prompt_block` gibt es allein im Export.

**Ziel:** Es gibt zwei Wege zu den Claude-Chats, und man kann frei zwischen ihnen wechseln, ohne
dass doppelte Daten entstehen.
- **Der offizielle Export** ist für neue Nutzer gedacht. Er läuft als zusammenhängender Ablauf in
  der App.
- **Die Konsole** ist für alle, die die Anhänge wollen. Sie liefert dieselben Chats plus Anhänge.

Beide Wege liefern sauberen Text. Der Chat-Name kommt in beiden Wegen mit, wie bisher.

## Ziele

- Ein neues Format `claude-chat-export` liest die Zips des offiziellen Exports.
- Das bestehende Format `claude-chat` liest die Dateien des umgestellten Konsolen-Skripts.
- Beide Formate gehören zur selben Quelle `claude-chat`, haben dieselbe `document_id`
  (Konversations-`uuid`) und erzeugen denselben Text nach denselben Regeln.
- Anhänge stehen in der SSOT als Seitenblätter. Beim Lesen der Zweige werden sie direkt hinter
  ihren Prompt gefaltet. So bleibt die Hauptkette in beiden Wegen identisch, und Hindsight sowie
  die Anreicherung sehen trotzdem Prompt → Anhang → Antwort.
- Ein Chat, der zuerst per Export und später per Konsole kommt (oder umgekehrt), bekommt keine
  Dubletten. Die Dokument-IDs seiner Zweige (`fork_doc_id`) bleiben gleich, nur die Anhänge kommen
  dazu.
- Die App führt durch den Export: Manifest hochladen, Links einzeln anklicken, Zips hochladen.
- Beide Claude-Chat-Formate löschen eine Datei, sobald ihre Events sicher in der SSOT stehen.
  Eine abgelehnte Datei bleibt liegen. Die Rohdaten liegen ja weiter bei claude.ai. Beide Dateiarten
  kommen über die App hinein („Datei hinzufügen“) oder von Hand in den Ordner.
- Ein Format, das der Normalizer nicht mehr versteht, bricht das Einlesen der Datei laut ab, mit
  einer Meldung, die sagt, was nicht passt.

## Nicht-Ziele

- **Keine Zusammenfassung (`summary`) aus dem Export.** Sie ändert sich mit dem Chat, die
  Metadaten eines Events sind aber eingefroren. Wohin sie gehört, ist eine eigene Frage, auch mit
  Blick auf `HindsightSummarySink`.
- **Keine Projektnamen.** `project_uuid` bleibt wie heute in den Metadaten. Projektnamen müssten
  aus einem zweiten Zip zusammengeführt werden.
- **Kein `memories`, `frames` oder `light_metadata`.** Die App bietet nur die `conversations`-Teile
  zum Herunterladen an. Die Login-Historie braucht die Pipeline nicht.
- **Keine Bilder und Dateien ohne Text.** Die `files` (Typ `image`, `blob`, `document`) bleiben
  für später, wie bisher.
- **Kein Download durch die Pipeline oder die App.** Die Links verlangen eine Anmeldung bei
  claude.ai, und claude.ai steht hinter Cloudflare.
- **Kein Suchen im Download-Ordner.** Nicht jeder nutzt ihn, und die App greift nicht außerhalb
  ihres Instanz-Ordners zu.
- **Kein Erkennen von Platzhaltern im Text.** Der Nutzer hält ein paar durchgerutschte Platzhalter
  für verkraftbar. Mit den Textblöcken fallen die bekannten ohnehin weg.
- **Kein Umzug der v1-Daten.** Das ist ein eigenes Vorhaben. Hier steht nur, was mit den alten
  Konsolen-Dateien passiert, wenn sie im Ordner liegen (siehe „Format-Prüfung“).
- **Kein allgemeiner Format-Check für alle Normalizer.** Das ist das nächste Vorhaben. Hier
  bekommt nur Claude-Chat seine Prüfungen.

## Anti-Ziele

Diese Ergebnisse wären ein Fehlschlag, auch wenn sonst alles läuft:

- Ein Wechsel zwischen Export und Konsole erzeugt Dubletten oder neue Hindsight-Dokumente für
  denselben Chat.
- Ein Anhang landet getrennt vom Gespräch, sodass Hindsight oder die Zusammenfassung den Prompt
  ohne seinen Input sehen.
- Eine alte Konsolen-Datei (`rendering_mode=raw`) wird stillschweigend mit verschmutztem Text
  eingelesen.
- Die App öffnet Links, die nicht von claude.ai stammen, weil eine hochgeladene Manifest-Datei sie
  enthält.

## Rahmen

Diese Regeln gelten unverändert:

- Der Kern nutzt nur die Standardbibliothek. `zipfile` ist Standardbibliothek.
- Das Schema von `events` ist tabu.
- Laut scheitern: Eine Datei, die nicht passt, wird mit Grund abgelehnt, die übrigen werden
  eingelesen, und der Lauf endet mit rc 2.
- Vor v1 sind Breaking Changes erlaubt, aber ohne Migrations-Code oder -Hinweise im Repo. Der
  Nutzer akzeptiert, dass Hindsight einmal neu befüllt wird.
- `ENRICH_VERSION` zu erhöhen ist im Prototyp kein Kostenargument.
- Code und englische Doku sind auf Englisch, Specs auf Deutsch.

## Ansätze

### Anhänge: Wo stehen sie in der SSOT?

Die ID eines Events wird aus Quelle, Dokument, Rolle, Inhalt und der ID des Vorgängers berechnet.
Ein Anhang mitten in der Kette verschiebt deshalb die IDs aller späteren Events. Der Export kennt
keine Anhänge, also liefen die Ketten der beiden Wege ab dem ersten Anhang auseinander.

- **A: Seitenblatt in der SSOT, beim Lesen in die Kette gefaltet.** *Gewählt.* Die Hauptkette ist
  in beiden Wegen identisch. Die Anhänge stehen beim Lesen trotzdem dort, wo sie den Kontext
  liefern. Der Preis ist eine Regel in `enumerate_branches`, also an der zentralen Stelle, aus der
  Sinks, Anreicherung und `spine delete` ihre Zweige beziehen.
- **B: Seitenblatt ohne Falten**, wie heute die Artefakte von Claude-Code. Freies Wechseln geht
  und es ist einfacher. Aber Hindsight bekäme die Anhänge als eigenes Dokument getrennt vom
  Gespräch, und die Zusammenfassung kennte sie nicht. Verworfen, weil genau dieser
  Kontextverlust vermieden werden soll.
- **C: In der Kette, ein Weg pro Instanz.** Am einfachsten, aber kein freies Wechseln. Verworfen
  auf Wunsch des Nutzers („Besser fände ich, wenn man frei wechseln könnte“).

Der Falt-Versuch hat A auf dem echten v2-Code (`build_events`, `enumerate_branches`) mit den 8
Chats durchgespielt, erst Export, dann Konsole:
- Alle Events des Exports kamen in der Konsole identisch wieder, zusätzlich nur die Anhänge.
- Die `fork_doc_id`s blieben gleich, und kein Anhang ging verloren.
- Als Gegenprobe wurden die Anhänge wieder in die Kette gesetzt. Dann schlug der Test an:
  Dubletten, neue Dokument-IDs.

### Download der Export-Dateien

- **Die Pipeline lädt die Links selbst.** Verworfen: Die Links verlangen eine Anmeldung bei
  claude.ai, und Cloudflare blockt Python-Clients.
- **Die App sucht die Zips im Download-Ordner.** Verworfen: Das wäre Zugriff außerhalb der Instanz,
  nicht jeder nutzt diesen Ordner, und der Browser benennt doppelte Dateien um.
- **Die App zeigt die Links, der Nutzer lädt die Zips hoch.** *Gewählt* vom Nutzer. Das baut auf dem
  vorhandenen Upload-Feld der Quellen auf.

### Zwei Formate oder eines

Ein einziges Format müsste zwei Dateimuster kennen. `files_glob` ist aber genau ein Muster, und
die App prüft beim Hochladen genau dieses Muster. Zwei Formate mit derselben Quelle passen dagegen
zur Registry (`NORMALIZERS` ist nach Format geschlüsselt, die Quelle kommt aus `normalizer.source`)
und zum Kernmerkmal, mehrere Normalizer nebeneinander zu haben. *Meine Entscheidung.*

## Entwurf

### 1. Zwei Formate, eine Quelle

| Format | `files_glob` | Liest | Quelle |
|---|---|---|---|
| `claude-chat` | `claude-export*.json` (wie bisher) | Datei des Konsolen-Skripts: JSON-Array von Konversationen | `claude-chat` |
| `claude-chat-export` | `conversations-*.zip` | Zip des offiziellen Exports mit genau einer `conversations.json` (JSON-Array von Konversationen) | `claude-chat` |

Beide nutzen denselben Parser. Der Export unterscheidet sich nur darin, dass `attachments`,
`files` und `index` fehlen und dass es `injected_prompt_block` gibt.

**Mehrere Exporte und Zeiträume:**
- **Zeiträume:** Den offiziellen Export gibt es für „alles“, die letzten 30, 60 oder 90 Tage oder
  einen eigenen Zeitraum. Ein Export ist also oft eine Teilmenge. Überschneiden sich zwei Exporte,
  ist das harmlos, weil das Einlesen idempotent ist.
- **Weitere Teile:** Ein Export mit weiteren Teilen (`conversations-001.zip` …) ist einfach eine
  weitere Datei. Ob die Nummer über mehrere Exporte hinweg hochzählt, ist unbekannt und egal: Das
  Muster nimmt jede Nummer.
- **Gleicher Name:** Kommt derselbe Name zweimal, benennt die App schon heute den zweiten als
  `conversations-000-1.zip`. Das passt zum Muster.

### 2a. Löschen nach dem Einlesen

Ein Normalizer kann sagen, dass seine Dateien nach dem Einlesen gelöscht werden, über ein
Attribut, das `ingest` liest. Beide Claude-Chat-Formate setzen es, `claude-chat-export` und
`claude-chat`. Die Rohdaten liegen bei claude.ai:
- **Export:** Ein neuer Export lässt sich jederzeit anfordern.
- **Konsole:** Ein voller Neuabruf (`window.CLAUDE_EXPORT_FULL = true`) holt alles wieder, samt
  Anhängen.

Für alle anderen Formate ändert sich nichts. Vor allem **Claude-Code** liest direkt im Ordner von
Claude und löscht nie. Entscheidung des Nutzers.

Die Regeln:
- **Wann:** Gelöscht wird erst, nachdem `ingest` die Events der Datei in die SSOT geschrieben hat.
  Das gilt auch, wenn alle Events schon bekannt waren, etwa bei einem überlappenden Export.
- **Was nicht:** Eine abgelehnte Datei bleibt liegen, damit man das Problem sieht und es nach einem
  Update erneut versuchen kann. Kann eine Datei nicht gelöscht werden, ist das eine Warnung im
  Bericht, keine Ablehnung, denn ihre Events stehen ja schon in der SSOT.
- **Wo:** Das passiert im Kern, also gleich, ob die Zips über die App kommen oder von Hand in den
  Ordner gelegt werden.
- **Aufräumen:** Bei überlappenden Exporten liegt so auch nichts doppelt herum. Die Ordner-Logik
  der App muss nicht aufräumen.
- **Wenn die SSOT verloren geht:** Ein Chat, der in claude.ai gelöscht wurde, steckt danach nur
  noch in der SSOT. Fällt die SSOT ohne Backup aus, ist er weg. Das ist dasselbe Backup-Thema wie
  bei OpenWebUI und wird dort behandelt.

### 2. Zips einlesen

Heute liest `ingest_path` jede Datei mit `read_text(encoding="utf-8")` und gibt den Text an
`detect` und `parse` weiter. Das Format `claude-chat-export` braucht stattdessen den Inhalt von
`conversations.json` aus dem Zip.

*Meine Entscheidung:* Das Normalizer-Protokoll bekommt einen optionalen Lese-Schritt (Pfad →
Text). `ingest` nutzt ihn, wenn der Normalizer ihn hat, sonst `read_text` wie bisher.
`claude-chat-export` öffnet damit das Zip, verlangt genau einen Eintrag `conversations.json` und
dekodiert ihn als UTF-8. Ein Zip ohne diesen Eintrag, mit mehreren solchen Einträgen oder ein
kaputtes Zip wird abgelehnt, mit Grund. Fehler beim Lesen laufen wie heute als
`cannot read <file>: …` in die Ablehnung. `spine check` öffnet eine Quelle weiterhin nur und
braucht keine Änderung.

### 3. Projektion: Was wird ein Event?

Pro Konversation:

- **`document_id`** = `compute_document_id("claude-chat", uuid)`, wie heute.
- **Baum:** `parent_message_uuid`, mit dem Sentinel `00000000-0000-4000-8000-000000000000`
  als Wurzel. Mehrere Wurzeln sind erlaubt. Eine Eltern-ID, die weder der Sentinel noch eine
  Nachricht des Chats ist, lehnt die Datei ab (siehe „Format-Prüfung“). Bisher wurde sie still zur
  Wurzel. Die Durchquerung
  ist eine iterative Pre-Order-DFS, die Geschwister sind nach `(created_at, index)` sortiert,
  ohne `index` in der Reihenfolge der Datei. Das ist der bestehende Code.
- **Inhalt einer Nachricht:** die `text`-Felder aller `content`-Blöcke vom Typ `text`, in ihrer
  Reihenfolge, verbunden mit `"\n\n"`, dann `strip()`. Das Feld `text` der Nachricht wird nicht
  mehr benutzt.
- **Verworfene Blöcke:** `thinking`, `tool_use`, `tool_result`, `injected_prompt_block`.
- **Rolle:** `human` → `user`, `assistant` → `assistant`.
- **Zeit:** `created_at` → `ts`, `ts_source="original"`. Fehlt sie, gilt `ts_source="ingest"`.
- **Metadaten** wie heute: `conversation_uuid`, `message_uuid`, `parent_message_uuid`, `sender`,
  `title` (der Chat-Name aus `name`), `project_uuid`, `source_file`.
- **Leere Nachrichten:** Eine Nachricht ohne Text erzeugt kein Haupt-Event. Ihre Kinder hängen am
  nächsten behaltenen Vorfahren (nearest-kept, wie heute).

### 4. Anhänge als Seitenblätter

Für jedes Element von `attachments`, dessen `extracted_content` ein nicht-leerer String ohne
NUL-Byte ist (das Tor von heute), entsteht ein Event:

- **Rolle und Inhalt:** Rolle `user`, Inhalt ist `extracted_content`.
- **Metadaten:** die Basis plus `attachment: true`, `file_name`, `file_type` und `attachment_id`.
- **Schlüssel:** `key = "<conv>:<msg>:att:<n>"`.
- **Eltern:** `parent_key` ist das Haupt-Event der Nachricht. Hat sie keines (Prompt nur aus einer
  Datei), ist es der nächste behaltene Vorfahre, in beiden Wegen dieselbe Stelle.
- **Kinder hängen nie an einem Anhang.** Die Kinder der Nachricht hängen am Haupt-Event der
  Nachricht oder, ohne Haupt-Event, am nächsten behaltenen Vorfahren. Das ist der Unterschied zu
  heute (dort: am letzten Anhang).

Ein Konsolen-Chat hat also dieselbe Hauptkette wie derselbe Chat aus dem Export, plus Blätter.
Kommen eines Tages Anhänge im offiziellen Export mit, greift derselbe Code ohne Änderung.

### 5. Falten in `enumerate_branches`

`spine/branches.py` bekommt eine Regel, die für alle Quellen gilt:

- **Was gefaltet wird:** Ein **Anhang-Blatt** ist ein Event mit `meta.attachment` und ohne Kinder.
- **Wie gefaltet wird:**
  1. Die Zweige werden über die Events **ohne** Anhang-Blätter bestimmt, einschließlich
     `fork_doc_id`.
  2. In jedem Zweig folgen auf jeden Turn die Anhang-Blätter, deren `prev_id` dieser Turn ist, in
     Offset-Reihenfolge.
- **Anhang-Blatt ohne Vorgänger** (`prev_id` None, möglich, wenn die erste Nachricht nur aus einer
  Datei besteht): Es wird jedem Zweig des Dokuments vorangestellt. Im Export kommt das 0-mal vor.
  *Meine Entscheidung*, damit kein Anhang verloren geht.
- **Ein Anhang mit Kindern** bleibt ein gewöhnlicher Turn.
- **Grenzfall Prompt nur aus einer Datei an einem Fork:** Der Anhang hängt an der vorigen Antwort
  A. Wurde der Prompt bearbeitet, sodass A mehrere Prompt-Kinder hat, erscheint der Anhang in
  jedem Zweig durch A, also auch in dem bearbeiteten ohne Datei. Im Export kommt das 0-mal vor:
  22 leere Prompts, keiner davon an einem Fork. *Meine Entscheidung:* Das wird hingenommen und
  dokumentiert. Eine genaue Zuordnung bräuchte quellenspezifische Metadaten in der zentralen
  Funktion.
- **Folgen für andere Teile:**
  - Sinks, Anreicherung und `spine delete` nutzen dieselbe Funktion und bleiben konsistent.
  - `ENRICH_VERSION` steigt, weil sich der Text der betroffenen Chats ändert.
  - Der Radar-Sink lässt Anhänge schon heute weg und ist nicht betroffen.
- **Claude-Code:** Dort sind Anhänge Datensätze in der Kette. Steht einer am Ende einer Session als
  Blatt, wird er jetzt in seinen Elternteil gefaltet: gleicher Text, ein Zweig weniger. Wo er
  bisher als zuerst gesehenes Kind den Hauptzweig stellte, kann sich eine `fork_doc_id` ändern.
  Im Prototyp ist das hinnehmbar, der Builder misst es am Claude-Code-Bestand (siehe „Prüfen“).

### 6. Format-Prüfung für Claude-Chat

Der Parser lehnt eine Datei mit `NormalizationError` ab. Die Meldung nennt jeweils, was nicht
passt, wie oft es vorkommt und was zu tun ist:

- **Eine Nachricht hat kein `content`-Array.** Das ist eine alte Konsolen-Datei
  (`rendering_mode=raw`). Meldung sinngemäß: „altes Konsolen-Format ohne Textblöcke – mit dem
  aktuellen `tools/claude_chat_export.js` neu abrufen“. Damit wird verschmutzter Text nie still
  eingelesen.
- **Ein Block hat einen unbekannten Typ.** Bekannt sind `text`, `thinking`, `tool_use`,
  `tool_result` und `injected_prompt_block`. Das ist die vollständige Liste aus dem ganzen Export
  (274 Chats). Die 8 Chats aus der Konsole brachten keinen weiteren Typ. Ein unbekannter Typ lehnt
  die ganze Datei ab, auch wenn er nur in einem Chat steht. Das ist gewollt: Der Nutzer will
  abbrechen, wenn sich das Format ändert. Der volle Konsolen-Abruf vor dem Merge (siehe „Prüfen“)
  zeigt, ob die Liste reicht.
- **Ein `sender` ist weder `human` noch `assistant`.**
- **Einer Nachricht fehlt ihr Vorgänger im Chat** (die Eltern-ID ist weder der Sentinel noch eine
  Nachricht des Chats). Im vollen Export hängen alle 278 Wurzeln am Sentinel, in der
  Konsolen-Stichprobe 9 von 9. Ein fehlender Vorgänger heißt also: Dem Chat fehlen Nachrichten.
  Das kann bei einem Export mit Zeitraum passieren, wenn er Nachrichten statt ganzer Chats
  abschneidet, oder bei einem Chat, der über zwei Zips verteilt ist. Still eingelesen gäbe das
  einen zweiten, doppelten Zweig. Die Meldung sagt das und schlägt einen Export über „alles“ vor.
- **Format `claude-chat`:** Eine Datei, in der keine Nachricht ein Feld `attachments` trägt. Dann
  hat sich der Abruf geändert, und die Anhänge würden still fehlen.
- **Nicht-Zip im Export-Format:** In `claude-chat-export` lehnt der Lese-Schritt jede Datei ab, die
  kein Zip mit `conversations.json` ist.

`detect` bleibt großzügig: Es erkennt die Form als Liste von Konversationen mit `chat_messages`.
Die genauen Prüfungen stehen im Parser, damit eine passende, aber veränderte Datei abgelehnt wird
und nicht übersprungen.

### 7. Konsolen-Skript

`tools/claude_chat_export.js`:
- **Abfrage:** `?tree=True&rendering_mode=messages&render_all_tools=true`.
- **Schlüssel im `localStorage`:** Der Name des Merkzettels ändert sich (zum Beispiel mit einer
  Versionsangabe). Der erste Lauf mit dem neuen Skript ist dann ein voller Abruf aller Chats im
  sauberen Format, ohne dass der Nutzer `CLAUDE_EXPORT_FULL` setzen muss.
- **Unverändert:** Takt, Backoff, Dateiname `claude-export-<Datum>.json`, Inkrementalität und das
  Anhängen von `project_uuid`.

### 8. App: der Export-Ablauf

Eine Quelle im Format `claude-chat-export` legt man an wie jede andere. Das Format steht
automatisch in der Auswahl, weil die App sie aus `NORMALIZERS` baut. In den Einstellungen bekommt
eine solche Quelle zusätzlich **„Manifest hochladen“**:

1. **Manifest prüfen:** Die App liest die hochgeladene Manifest-Datei, mit eigener kleiner
   Größengrenze. Die echte Datei (`version` `"1.0"`) ist ein Objekt mit `instructions`,
   `created_at`, `total_files`, `version` und `data_files`. `data_files` ist eine flache Liste
   von Objekten mit `batch_index`, `export_url`, `category`, `part` und `filename`, zum Beispiel
   `category` `"conversations"`, `part` `0`, `filename` `"conversations-000.zip"`. Der
   heruntergeladene Zip heißt tatsächlich so wie `filename`. Die App verlangt `data_files` als
   Liste und behält nur Einträge mit `category == "conversations"`. Angezeigt wird `filename`.
   Ein unbekanntes `version` ist kein Fehler, solange diese Felder da sind. Jeder `export_url` muss mit `https://claude.ai/export/`
   beginnen. Andere Einträge zeigt sie nicht an und sagt, dass sie verworfen wurden. Das Manifest
   wird nicht gespeichert.
2. **Links zeigen:** Die Seite listet je Teil den Dateinamen und einen Link (`target="_blank"`,
   `rel="noopener noreferrer"`). Kein automatisches Öffnen: Ein Klick pro Datei geht an keinem
   Popup-Blocker vorbei, und beim ersten meldet man sich bei claude.ai an. Der Hinweis dazu: „Bei
   claude.ai angemeldet sein. Die Links gelten 24 Stunden und oft nur einmal: Download vollständig
   durchlaufen lassen; bricht er ab, einen neuen Export anfordern.“
3. **Zips hochladen:** Darunter steht das Upload-Feld für `conversations-*.zip`. Es nimmt mehrere
   Dateien auf einmal (für Exporte mit mehreren Teilen) und nutzt die vorhandene Speicherlogik
   (`_save_upload`, Musterprüfung, Grenze 512 MB).
4. **Einlesen:** „Jetzt aktualisieren“ liest die Daten ein, wie bei jeder Quelle.

Texte in der App sind deutsch, wie die übrige Oberfläche. Die Hilfe zu den Formaten im Formular
„Quelle hinzufügen“ bekommt einen Absatz zu `claude-chat-export`: den vorgeschlagenen Ordner,
den Ablauf mit dem Manifest und den Hinweis, dass die Zips nach dem Einlesen gelöscht werden. Der
bestehende Absatz zu `claude-chat` sagt dasselbe für die Konsolen-Dateien.

### 9. Doku

- `docs/sources.md`: Die Zeile „Claude (web)“ beschreibt beide Wege und wann welcher passt
  (Export: einfach, ohne Anhänge; Konsole: mit Anhängen).
- `docs/claude-chat-import.md`: Neuer Abruf. Alte `claude-export*.json` aus dem `raw`-Abruf werden
  abgelehnt und gehören aus dem Ordner. Wechseln zwischen den Wegen ist erlaubt.
- `docs/app.md`: der Export-Ablauf.
- `docs/architecture.md`: das Falten der Anhang-Blätter bei den Zweigen.

## Folgen für bestehende Daten

- Alte Konsolen-Dateien im Ordner einer `claude-chat`-Quelle werden abgelehnt (rc 2), bis sie
  entfernt sind. Der Nutzer macht einen neuen vollen Konsolen-Abruf, der neue Merkzettel-Name sorgt
  dafür von selbst. Das gehört zum Umzugs-Vorhaben, wird hier aber durch die Ablehnung erzwungen.
- Eine SSOT, die schon Claude-Chat-Events nach dem alten Verfahren hat (verschmutzter Text,
  Anhänge in der Kette), mischt sich nicht sauber mit dem neuen. Für sie gilt: neu aufbauen und
  Hindsight neu befüllen. Kein Migrations-Code.

## Prüfen

- **Tests mit synthetischen Fixtures,** strukturtreu aus dem echten Export und der Konsole
  abgeleitet: Thinking- und Tool-Blöcke, mehrere Textblöcke je Antwort, `injected_prompt_block`,
  Fork, zwei Wurzeln, Prompt nur aus einer Datei, mehrere Anhänge an einem Prompt, ein Zip mit
  `conversations.json`. Echte Daten kommen nie ins Repo.
- **Kerntest:** Derselbe Chat erst aus dem Export, dann aus der Konsole in einer SSOT
  1. ergibt keine doppelten Haupt-Events,
  2. lässt die `fork_doc_id`s unverändert,
  3. zeigt beim Lesen die Anhänge zwischen Prompt und Antwort.

  Dazu die umgekehrte Reihenfolge. Und eine Gegenprobe: Mit Anhängen in der Kette muss der Test
  scheitern.
- **Format-Prüfung:** Für jede Ablehnung gibt es einen Test mit der erwarteten Meldung.
- **Gegen echte Daten, lokal.** Der Builder darf `knowledge/claude-chat/` lesen. Dort liegen
  echte Daten, also nur Kopien verändern und nichts davon committen. Für Übersichten nur Zahlen
  und Typen ausgeben, keinen Text.
  - `knowledge/claude-chat/` (Export-Zip und `claude-compare-2026-11-17.json`) in eine Scratch-DB
    einlesen und die Zahlen prüfen.
  - **Vor dem Merge** macht der Nutzer einen vollen Abruf mit dem neuen Konsolen-Skript und legt
    die Datei in `knowledge/claude-chat/`. Dann wird der Vergleich Export gegen Konsole über alle
    Chats wiederholt: gleicher Text je Nachricht, keine unbekannten Blocktypen, und keine
    Dubletten, wenn beide in eine Scratch-DB eingelesen werden.
  - Den ganzen Export ohne Ablehnung einlesen.
  - Den Claude-Code-Bestand vor und nach dem Falten vergleichen: welche `fork_doc_id`s sich
    ändern und wie viele.

## Dem Builder überlassen

- Name und Form des Lese-Schritts im Normalizer-Protokoll.
- Wortlaut der Meldungen, solange sie sagen, was nicht passt und was zu tun ist.
- Wo genau „Manifest hochladen“ in der Einstellungsseite sitzt, und wie das Upload-Feld mehrere
  Dateien annimmt.
- Wie der Merkzettel des Konsolen-Skripts benannt wird.
- Aufteilung der Tests und Fixtures.

## Offene Risiken

- **Exporte mit Zeitraum oder mehreren Teilen sind ungeprüft.** Schneiden sie Nachrichten statt
  ganzer Chats ab, scheitert die Datei laut am fehlenden Vorgänger, statt doppelte Zweige zu
  erzeugen. Dann kommt ein Export über „alles“ durch, ein Export mit Zeitraum aber nicht, und es
  braucht ein neues Vorhaben.
- **Die Gleichheit beider Wege ist an 8 Chats geprüft, nicht an allen.** Die eigentliche Probe ist
  der volle Konsolen-Abruf vor dem Merge (siehe „Prüfen“).
- **`render_all_tools=true` ist ein interner Parameter von claude.ai** und kann sich ändern. Die
  Format-Prüfung fängt das ab, sofern sich die Form ändert.
