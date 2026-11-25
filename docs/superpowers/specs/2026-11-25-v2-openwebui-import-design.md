# OpenWebUI-Import: Datei oder API, und ein Name für jede Quelle

**Datum:** 2026-11-25
**Status:** Freigegeben am 2026-11-25 (Nutzer: „Freigegeben, weiter")
**Branch:** von `v2/develop` (`claude/openwebui-chat-import-0b2b1f`)

## 1. Worum es geht und warum

OpenWebUI nutzen viele Bekannte des Nutzers gemeinsam. V2 soll dessen Chats einlesen, und zwar
auf zwei Wegen, die denselben Inhalt liefern:

- **Datei:** der Export aus dem Browser (Einstellungen › Chats › Export), eine Datei
  `chat-export-<epoch ms>.json`, hochgeladen wie bei den anderen Upload-Formaten;
- **API:** die Instanz holt die Chats bei jedem Import selbst ab, mit dem persönlichen API-Key
  des Nutzers (Pull, kein Push).

Beides liest **ein** Normalizer. Weil ein Nutzer Chats aus **zwei** OpenWebUI-Instanzen holen
kann (bei uns: eine private und eine zweite Instanz), bekommt jede Quelle einen **Namen**, so
wie die Sinks einen haben. Das gilt für alle Formate, nicht nur für OpenWebUI.

## 2. Das Format (gemessen am echten Export und an der API)

Grundlage: der Browser-Export `chat-export-1795507957387.json` (8 Chats) und ein Abruf von
`GET /api/v1/chats/all` auf `https://openwebui.example.com` (OpenWebUI **0.13.4**) am 2026-11-25. Beide
liegen nur lokal und werden nicht eingecheckt.

- **Browser-Export:** ein JSON-Array von Chat-Objekten.
  **API `/api/v1/chats/all`:** dieselben Objekte als **NDJSON** (`application/x-ndjson`, ein Chat
  pro Zeile). Alle 8 Chats sind Feld für Feld gleich. Ältere OpenWebUI-Versionen gaben hier ein
  JSON-Array zurück. Der Endpunkt liefert nur die eigenen Chats des Key-Inhabers, auch
  archivierte, aber keine Notizen.
- **Chat-Objekt (oberste Ebene):** `id` (UUID), `user_id`, `title`, `created_at` und `updated_at`
  (Epoch-Sekunden), `archived`, `pinned`, `folder_id`, `share_id`, `meta.tags` (Liste von
  Strings oder fehlt), `chat`.
- **`chat`:** `id`, `title`, `models`, `history`, `messages`, `files`, `tags`, `timestamp`
  (Epoch-**Milli**sekunden).
  - `history.messages` ist der **vollständige Nachrichtenbaum**: ein Dict von Nachrichten-ID zu
    Nachricht, verknüpft über `parentId` (None für die Wurzel) und `childrenIds`. Wird eine
    Antwort neu erzeugt oder werden mehrere Modelle gleichzeitig gefragt (`modelIdx`), entstehen
    Geschwister.
  - `history.currentId` ist das aktuell gezeigte Blatt.
  - `chat.messages` ist veraltet (im Export nur 1 Eintrag) und wird **nicht** gelesen.

  Im Export und in der API kann der Inhalt abweichen: Der Export kann älter sein oder aus einer
  anderen Instanz stammen. Verlass ist nur auf das Format.
- **Nachricht:** `id`, `parentId`, `childrenIds`, `role` (`user`/`assistant`), `content`
  (String), `timestamp` (Epoch-Sekunden). Bei Antworten zusätzlich `model`, `modelIdx`, `done`,
  `usage`, `meta`, `followUps`, `error` und `output`.
  - **`content` ist in 0.13 sauber**, also nur der sichtbare Antworttext. Denken
    (`output[type=reasoning]`) und Tool-Aufrufe (`function_call`, `function_call_output`) stehen
    getrennt in `output`.
  - Ältere OpenWebUI-Versionen schrieben beides als `<details type="reasoning">` bzw.
    `<details type="tool_calls">` in `content`.
- **Abgebrochene Antworten:** 3 Antworten haben `error: {"content": "generation thread died"}`
  und einen leeren `content`.

**Zweiter Export: eine zweite Instanz** (`chat-export-1795596848500.json`, 17 Chats, 116
Nachrichten, Chats von 2024-08 bis 2026-11, nur lokal). Dasselbe Format, aber mit drei
Erkenntnissen:
- **Antworten nur in `output`:** 24 Antworten aus einer mittleren Zeitspanne (Chats von etwa
  2026-06/07) haben einen **leeren `content`**. Ihr Text steht nur in
  `output[type=message].content[type=output_text].text`, `done` ist `true`. Ältere Antworten
  haben nur `content` und kein `output`. Die neuen haben beides, und dann gilt
  `content` == Verkettung der Textteile.
  - Bei mehreren Textteilen glättet `content` die Leerräume zwischen ihnen, eine exakte
    Verkettungsregel gibt es also nicht.
- **Kein `<details>`-Block** im ganzen Export, auch nicht in den ältesten Chats von 2024. Die
  Entfernen-Regel aus §5.3 bleibt also ungeprüft.
- **Anhänge:**
  - `files` an Nutzernachrichten ist entweder ein Bild (`type: image`, `url` als
    `data:`-URL mit Base64, bis 320 KB) oder eine Datei (`type: file`, nur Verweis und
    Metadaten, **kein Text**).
  - `sources` an Antworten trägt die RAG-Treffer (Dokumenttext-Auszüge, Webseiten).
  - Eine Nutzernachricht besteht nur aus einem Bild und hat einen leeren `content`.
  - Fehlertexte stehen in `error`, auch als Dict in `error.content.message`.
  - Dazu kommen weitere Felder, die nicht gelesen werden: `modelName`, `lastSentence`,
    `userContext`, `statusHistory`, `chat.params`.

**OpenWebUI-Einstellungen** für den API-Zugriff, so wie sie in die Doku gehören:

```
ENABLE_API_KEYS=true
ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS=true
API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files
```

Nicht-Admins brauchen zusätzlich die Berechtigung „API Keys“ in ihrer Gruppe
(`USER_PERMISSIONS_FEATURES_API_KEYS`).

## 3. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Ein neues Format `openwebui` liest den Browser-Export und den API-Abruf mit **demselben**
  Normalizer. Für beide Wege erzeugt derselbe Chat dieselben Ereignisse.
- Eine `openwebui`-Quelle mit `url` und Key holt bei **jedem Import** (`spine ingest`, damit
  auch `spine run` und der Lauf-Knopf der App) alle Chats ab, genau wie Claude Code bei jedem
  Import neu gelesen wird.
- Jede Quelle (`[[sources]]`) kann einen **Namen** haben, wie `[sinks.<name>]`. Zwei
  OpenWebUI-Instanzen lassen sich in Ordner, Key-Datei, Archiv und Ausgabe auseinanderhalten.
- Ist `[archive]` an, bleiben die Rohdaten erhalten, ohne dass jeder Abruf eine volle Kopie
  ablegt (§7).

**Nicht-Ziele**
- **Kein eigener Befehl `spine fetch`.** Der Abruf gehört zum Import und hat keinen eigenen
  Knopf. Für Claude Code gibt es ebenfalls keinen Abruf.
- **Kein inkrementeller Abruf.** Es wird immer alles geholt (`/chats/all`). Doppeltes fällt beim
  Import heraus, weil die Ereignis-ID ein Inhalts-Hash ist.
- **Keine Bilder**, und keine Dateitexte aus dem Browser-Export, denn dort fehlen sie (§5.5).
  Textanhänge kommen über den API-Abruf.
- Denken, Tool-Aufrufe und Tool-Ergebnisse bleiben draußen, wie bei claude-chat.
- Kein Admin-Export (`/api/v1/chats/all/db`), keine Chats anderer Nutzer.
- Am SSOT-Schema ändert sich nichts.
- Kein Migrations-Shim (Pre-v1). Was ein Nutzer von Hand anpassen muss, steht in §10.

**Anti-Ziele** (das wäre ein Fehlschlag, auch wenn es technisch läuft)
- Upload und API laufen auseinander, sodass derselbe Chat zweimal im SSOT landet.
- Ein geänderter oder unbekannter Export wird still übersprungen oder halb gelesen. Er muss
  laut abgelehnt werden, mit einem Grund.
- Der API-Key steht in `spine.toml`, in einer Ausgabe, einem Log oder einer Fehlermeldung.
- Ein Datenverlust in OpenWebUI, etwa durch eine Neuinstallation, löscht ihn auch im Archiv.

## 4. Ansätze

**Gewählt: A) Der Abruf schreibt eine Datei, danach liest der normale Datei-Import.** Der Abruf
legt `chat-export-<epoch ms>.json` in den Ordner der Quelle, und zwar als JSON-Array, genau wie
der Browser speichert. Ab da ist es derselbe Weg wie beim Upload: Prüfen, Einlesen, nach dem
Import löschen, Archiv.

**Verworfen: B) Der Normalizer liest direkt aus der API, ohne Datei.**
- Ingest arbeitet heute durchgängig mit Dateien, B bräuchte zwei Lesepfade.
- Das Archiv bekäme nichts.
- Ein abgelehnter Abruf ließe sich nicht nachsehen.

**Verworfen: ein eigener Befehl `spine fetch`.** Gewünscht ist der Abruf automatisch bei jedem
Import.

**Archiv:** Erwogen und verworfen wurden (1) jeden Download behalten und (2) das Archiv pro
Chat zerlegen. Gewählt ist „neuester Download plus Sicherung bei Verlust“ (§7). Diese Variante
ist bytegenau, braucht nichts neu zu serialisieren und deckt Datenverlust in OpenWebUI
vollständig ab.

## 5. Der Normalizer `openwebui`

### 5.1 Lesen

- `files_glob = "chat-export-*.json"`. So heißt der Browser-Export, und so schreibt auch der
  Abruf.
- `consume = True`: Ingest löscht die Datei, sobald ihre Ereignisse im Log sind.
- `detect`: jeder JSON-Text, wie bei claude-chat. Ob die Form passt, entscheidet `parse` und
  lehnt mit Grund ab, damit eine Datei mit verändertem Format laut fehlschlägt.
- `parse` nimmt ein JSON-Array von Chats oder einen einzelnen Chat (Dict = Liste aus einem).
  NDJSON liest der Normalizer **nicht**, denn der Abruf schreibt immer ein Array (§6).

### 5.2 Prüfen (vor dem ersten Ereignis, über die ganze Datei)

Wie `claude_chat._check`. Was nicht passt, wird mit Anzahl und Hinweis abgelehnt:
- Ein Chat ist kein Objekt, hat keine nicht-leere String-`id` oder kein `chat.history.messages`
  als Dict.
- Eine Nachricht ist kein Objekt, hat keine nicht-leere String-`id`, ihre `id` weicht vom
  Schlüssel im Dict ab, oder ihr `content` ist kein String.
- Eine `role` ist weder `user` noch `assistant`.
- Ein `parentId` ist weder None noch eine Nachricht desselben Chats.
- **Altes Format, unbekannter Block:** Eine Antwort enthält einen `<details type="…">`-Block,
  dessen `type` nicht in der bekannten Liste steht (§5.3). Das wird abgelehnt mit dem Hinweis,
  dass der Normalizer diesen Typ noch nicht kennt. Bekannte Blöcke werden entfernt, nicht
  abgelehnt.
- Wiederholte IDs und Zyklen fängt `walk_tree` ab.

### 5.3 Ereignisse

- `source = "openwebui"`, `document_id = compute_document_id("openwebui", <chat id>)`.
- Reihenfolge: `walk_tree` über `history.messages`, Wurzel bei `parentId` None.
  - Geschwister ordnen sich nach `timestamp`, dann nach ihrer Stelle in `childrenIds` des
    Elternteils, dann nach ihrer Stelle im Dict.
- `key = "<chat id>:<message id>"`, `parent_key` = Schlüssel des nächsten behaltenen Vorfahren
  (`nearest_anchor`).
- `role`: `user` oder `assistant`, wie geliefert.
- **Text einer Nachricht:**
  1. `content`, gestrippt, wenn er nicht leer ist.
  2. Sonst, bei Antworten, der Text aus `output`: die `text` aller Teile `type: output_text` in
     den Einträgen `type: message`, in Reihenfolge, jeder Teil gestrippt, leere weggelassen, mit
     Leerzeile verbunden. Das ist der Fall der zweiten Instanz aus §2.
  3. Ist auch das leer (abgebrochene Antwort, reine Tool-Runde, Nutzernachricht nur mit Bild),
     gibt es kein Ereignis, und die Kinder hängen am nächsten behaltenen Vorfahren.

  `content` hat Vorrang, weil er in den Versionen mit beidem der gezeigte Text ist. Andere
  `output`-Typen (`reasoning`, `function_call`, `function_call_output`) sowie `error`, `usage`,
  `followUps` und `sources` werden nicht gelesen. Ein unbekannter `output`-Typ wird ignoriert,
  nicht abgelehnt, denn der Text kommt in Version 1 aus `content`.
- **Altes Format (vor `output`):** Ältere OpenWebUI-Versionen schrieben Denken und Tool-Aufrufe
  als `<details type="reasoning" …>…</details>`, `<details type="tool_calls" …>…</details>` bzw.
  `<details type="code_interpreter" …>…</details>` in den `content` einer Antwort. Ein Update
  schreibt alte Chats nicht um, daher kommen diese Blöcke in langlebigen Instanzen vor.
  - Der Normalizer **entfernt** diese drei Typen samt Inhalt aus dem `content` von Antworten,
    bevor er strippt.
  - Ein anderer `type` wird abgelehnt (§5.2).
  - Die Blockform ist nach der bekannten OpenWebUI-Form gebaut, ohne echte alte Datei. Sobald
    ein Export der zweiten Instanz vorliegt, wird sie daran geprüft.
  - Nutzertext bleibt, wie er ist.
  *(Entscheidung des Nutzers 2026-11-25: „Bekannte entfernen“)*
- **Antworten, die noch laufen** (`role` assistant und `done` ist ausdrücklich `false`), geben
  kein Ereignis. Ihre Kinder hängen am nächsten behaltenen Vorfahren. Der Abruf läuft bei jedem
  Import und kann eine Antwort mitten im Schreiben erwischen. Weil die Ereignis-ID am Inhalt
  hängt, würde der halbe Text sonst für immer als falsche Verzweigung im SSOT stehen. Der
  nächste Abruf bringt die fertige Antwort. *(Entscheidung des Entwurfs)*
- **Titel:** Der Platzhalter `New Chat`, den OpenWebUI bis zum ersten generierten Titel zeigt,
  zählt als kein Titel (`""`). Titel bleiben eingefroren (wie bei den anderen Formaten), und ein
  Abruf mitten im ersten Austausch soll nicht für immer „New Chat“ festschreiben.
  *(Entscheidung des Entwurfs)*
- `ts` = `timestamp` der Nachricht (Epoch-Sekunden → ISO, `epoch_iso`).
- `meta`:
  - vom Chat: `chat_id`, `title` (oberste Ebene), `tags` (`meta.tags`), `archived`, `pinned`,
    `folder_id`;
  - von der Nachricht: `message_id`, `parent_id`, bei Antworten `model`;
  - `source_file`;
  - `source_name` (§8.4, setzt Ingest).

### 5.4 Gleiche Chats aus zwei Instanzen

Die Dokument-ID hängt **nur** an der Chat-ID, nicht am Quellnamen.
- Zwei Instanzen kollidieren nicht, denn Chat-IDs sind UUIDs.
- Eine Instanz, die nach einer Neuinstallation aus einem Backup wiederhergestellt wird (gleiche
  IDs, neuer Name oder neue URL), setzt ihre Dokumente fort, statt sie zu verdoppeln.

### 5.5 Anhänge

**Gemessen** (Beispiel-Chat „Funktion des Scripts“ auf `openwebui.example.com`, 2026-11-25, zwei
hochgeladene Dateien):
- Im Export ist eine Datei an einer Nutzernachricht ein Eintrag in `files`: `type: "file"`,
  `id`, `name`, `content_type`, `size` und `file` mit dem Datensatz. Dessen `data` enthält
  **nur** `status`, also **keinen Text**. Das gilt für den Browser-Export und für
  `/api/v1/chats/all` gleichermaßen.
- `GET /api/v1/files/{id}` liefert den vollständigen Datensatz, mit `data.content` = dem von
  OpenWebUI extrahierten Text (beim Shell-Skript: genau der Dateiinhalt, 4378 Zeichen).
  `/api/v1/files/{id}/data/content` liefert dasselbe als `{"content": …}`, `/content` die
  Originaldatei.
- `sources` an den Antworten trägt bei kleinen Dateien den ganzen Text, bei großen nur
  RAG-Auszüge (zweiter Export: 17 Stücke à ~1,4 KB). Das taugt nicht als Quelle für den
  vollständigen Text und wird nicht gelesen.
- Eine hochgeladene macOS-Alias-Datei (binär) hat OpenWebUI trotzdem „extrahiert“: 253 Zeichen
  Datenmüll mit Steuerzeichen, aber ohne NUL-Byte.

**Regel** (wie bei claude-chat: Der Konsolen-Abruf bringt die Anhänge, der offizielle Export
nicht):
- **Der Abruf** (§6.2) holt für jede Datei, auf die eine Nachricht verweist (`files[]` mit
  `type: "file"`), `GET /api/v1/files/{id}`. Den Text `data.content` setzt er in der
  abgerufenen Datei an den Verweis, also nach `files[i].file.data.content`, dorthin, wo
  OpenWebUI ihn im Datensatz selbst hat.
  - Ein 404 oder ein Datensatz ohne `data.content` (gelöschte Datei, noch in Arbeit) lässt den
    Verweis, wie er ist. Das ist kein Fehler des Abrufs.
  - Andere HTTP-Fehler lassen den ganzen Abruf scheitern (§6.2, Fehler), damit Anhänge nicht
    still fehlen.
- **Der Normalizer** macht aus jedem `files[i]` einer Nutzernachricht mit Text in
  `file.data.content` ein **eigenes Nutzer-Ereignis als Blatt** unter dem Haupt-Ereignis der
  Nachricht (oder, ohne eines, unter dem nächsten behaltenen Vorfahren). An einem Anhang hängt
  nie etwas. Die Hauptkette ist damit auf beiden Wegen gleich, der Abruf fügt nur Blätter hinzu.
  - Schlüssel: `<chat id>:<message id>:file:<file id>`.
  - `meta`: `attachment: true`, `file_id`, `file_name`, `content_type`.
- **Schutz vor Datenmüll:** Text mit einem NUL-Byte oder mit einem anderen Steuerzeichen
  (Unicode-Kategorie Cc: U+0000–U+001F und U+007F–U+009F, also auch C1) außer `\t`, `\n`,
  `\r` und `\f` gilt als nicht textuell und gibt kein Blatt. Das fängt den Alias-Fall: Seine
  als Latin-1 gelesenen Bytes enthalten C1-Steuerzeichen (U+0081, U+008F, U+0090).
  *(Entscheidung des Entwurfs)*
- **Bilder** (`type: "image"`, `data:`-URL) bleiben draußen und gehören zum späteren
  Bilder-Thema. Andere `type`-Werte in `files` werden ignoriert.
- Der Browser-Export bringt keine Anhangstexte. Die Doku sagt das: Für Anhänge braucht es den
  API-Abruf.

**Kosten:** Pro Lauf kommt eine Anfrage je verwiesene Datei dazu, weil der Abruf jedes Mal alles
holt. Bei den gemessenen Mengen (2 bzw. 6 Dateien) ist das vernachlässigbar. Ein Cache je
Datei-ID wäre ein späterer Schritt, falls es spürbar wird. *(Entscheidung des Entwurfs)*

Die Datei wird durch Bilder groß. Im zweiten Export entfallen 0,7 von 2,3 MB auf Bilder, und das
Archiv behält sie mit (es ist bytegenau).

## 6. Der Abruf

### 6.1 Konfiguration

Eine `openwebui`-Quelle kann zusätzlich diese Schlüssel haben:

```toml
[[sources]]
name         = "home"
format       = "openwebui"
path         = "knowledge/home"
url          = "https://openwebui.example.com"      # die Basis-URL der Instanz
api_key_file = "secrets/source-home-api-key"  # oder api_key_env = "…"
# timeout    = 300                            # Sekunden für den Abruf, Standard 300
```

- `url` ist die Basis-URL. Der Abruf hängt `/api/v1/chats/all` an. `url` wird geprüft wie
  `base_url` (`_check_base_url`).
- Mit `url` ist ein Key Pflicht: `api_key_env` oder `api_key_file` (`read_secret`).
- Ohne `url` ist die Quelle eine reine Upload-Quelle. `url` geht nur bei Formaten, die einen
  Abruf haben (heute nur `openwebui`), sonst lehnt die Config ab. Dasselbe gilt für Key- und
  Timeout-Schlüssel ohne `url`.

### 6.2 Ablauf

Für jede Quelle mit `url` ruft der Import **zuerst** den Abruf auf, dann `ingest_path` für ihren
Ordner. Uploads und der Abruf dürfen in derselben Quelle nebeneinander liegen.
1. `GET <url>/api/v1/chats/all` mit dem Key als Bearer-Token (`bearer_request`: der Header wird
   nicht an eine Weiterleitung mitgegeben) und `timeout`.
2. Die Antwort wird gestreamt gelesen: NDJSON zeilenweise, oder ein JSON-Array bei älteren
   Versionen (am ersten Nicht-Leerzeichen erkannt).
3. Für jede verwiesene Datei: `GET <url>/api/v1/files/{id}`, und ihr Text wird eingesetzt
   (§5.5).
4. Geschrieben wird **`chat-export-api.json`** als JSON-Array, atomar (`fsio`), in den Ordner der
   Quelle. Der Name ist fest und passt auf `files_glob`. Dann liest der normale Import diese
   Datei.

   Der feste Name verhindert, dass sich abgelehnte Abrufe stapeln. Wird ein Abruf abgelehnt (etwa
   weil das Format sich geändert hat), bleibt er zum Nachsehen liegen, und der nächste Abruf
   ersetzt ihn. So entsteht nicht bei jedem geplanten Lauf eine weitere volle Kopie. Uploads
   heißen `chat-export-<epoch ms>.json` und werden nie überschrieben. *(Entscheidung des
   Entwurfs)*

**Fehler** (keine Verbindung, HTTP ≠ 200, kaputtes NDJSON, Timeout):
- Der Abruf zählt als **abgelehnt**, mit dem Ort `<url>` und einem Grund wie
  `cannot fetch https://…: HTTP 403 …`.
- Der Grund nennt **nie** den Key.
- Bei 401/403 gibt es einen Hinweis auf die OpenWebUI-Einstellungen aus §2.
- Danach läuft der Import des Ordners trotzdem, denn es können Uploads darin liegen.
- `--strict` bricht beim fehlgeschlagenen Abruf ab, wie bei einer abgelehnten Datei.

### 6.3 Key-Datei per Terminal

Die Doku nennt diesen Befehl, mit dem Key in der Zwischenablage (macOS), im Ordner der Instanz:

```bash
umask 077 && mkdir -p secrets && pbpaste > secrets/source-home-api-key
```

In der App gibt es dafür das Key-Feld (§9).

## 7. Archiv: neuester Download plus Sicherung bei Verlust

Gilt für `openwebui`, und zwar für Upload und Abruf gleich. Eine `openwebui`-Datei wird nicht
mit `Archive.keep` (`<sha12>-name.xz`) abgelegt, sondern so:

```
<archiv>/openwebui/<name>/chat-export.json.xz                       ← neuester Download, bytegenau
<archiv>/openwebui/<name>/chat-export.json.<YYYYMMDDTHHMMSS>[-n].xz ← Sicherung, nie gelöscht
```

Regel für jede eingelesene Datei, in Dateireihenfolge:
1. Es gibt noch keinen neuesten Download: Die Datei wird zum neuesten.
2. Die Datei **deckt** den neuesten ab: Sie ersetzt ihn, und es entsteht keine Sicherung.
3. Sonst wird der bisherige neueste zur datierten Sicherung (seine eigene Zeit in UTC,
   bei belegtem Namen `-2`, `-3` …), und die Datei wird zum neuesten.

**„Deckt ab“** heißt: Für jede Nachricht `(chat id, message id)` im alten Download gibt es im
neuen eine Nachricht mit derselben ID, deren `content` mit dem alten `content` **beginnt**. Eine
Antwort, die beim alten Abruf noch lief, zählt also als abgedeckt. Ein gelöschter Chat, eine
gelöschte oder direkt bearbeitete Nachricht oder eine Neuinstallation von OpenWebUI erzeugen eine
Sicherung. Titel, Tags und andere Felder zählen nicht.

Ebenso muss jeder Anhangstext des alten Downloads (`file.data.content` an `(chat id, message id,
file id)`) im neuen gleich vorliegen. Sonst würde ein Browser-Upload nach einem API-Abruf den
neuesten Download ersetzen und die Anhangstexte aus dem Archiv verdrängen.

- Ein neuester Download, der sich nicht entpacken oder lesen lässt, gilt als „nicht abgedeckt“.
  Er wird zur Sicherung, so wie `Archive.mirror` mit kaputten Versionen umgeht.
- Schlägt das Archivieren fehl, wird die Datei nicht gelöscht. Sie kommt nach `unarchived`, wie
  heute bei `keep`.
- Im Archiv wird nie etwas gelöscht.

Zusammen ergeben der neueste Download und die Sicherungen jeden Stand, den es je gab. Das Archiv
wächst nur bei echtem Verlust. Erneutes Einlesen geht direkt mit
`spine ingest <entpackte Datei> --source openwebui`.

## 8. Ein Name für jede Quelle

### 8.1 Config

- `[[sources]]` bekommt den optionalen Schlüssel `name`. Ohne ihn ist der Name das Format
  (`format = "openwebui"` → Name `openwebui`).
- Namen sind eindeutig über alle Quellen. Zwei Quellen desselben Formats ohne Namen sind also ein
  Config-Fehler, der sagt: „gib jeder einen `name`“.
- Erlaubt ist `[a-z][a-z0-9_-]{0,39}`. Das ist `NAME` der Sinks plus `-`, denn die Formatnamen
  haben Bindestriche (`claude-chat-export`), und der Standardname muss gültig sein.
- `SourceEntry` bekommt `name` (und die Abruf-Felder aus §6.1).

### 8.2 Wo der Name gilt

- **Ausgabe von `spine ingest`/`run`:** `[<name>] <path>: …` statt `[<format>] …`. Dasselbe in
  `StrictAbort`, in `spine check` und in der Archiv-Zeile.
- **Ordner der App:** `knowledge/<name>` statt `knowledge/<format>`. Mit dem Standardnamen ist
  das derselbe Ordner wie heute.
- **Key-Datei der App:** `secrets/source-<name>-api-key`.
- **Archiv:** nur bei `openwebui` (`<archiv>/openwebui/<name>/`, §7). Die anderen Formate bleiben
  bei `<archiv>/<format>/`. Ihre Uploads sind nach Inhalt benannt, und Claude Code wird nach
  Ankerpfad gespiegelt, daher kollidieren zwei Quellen dort nicht.

### 8.3 Was der Name nicht ändert

- Die Ereignis-Quelle (`source`) bleibt die des Normalizers (`openwebui`, `claude-chat` …). Das
  ist der Wert, den Sinks, `async_sources` und das Routing vergleichen. „Quellname“ und
  Ereignis-Quelle sind zwei verschiedene Dinge, und Code und Doku halten sie auseinander.
- `--source` bei `spine ingest <path>` meint weiter das Format.
- `spine ingest <path> --source FORMAT` bekommt dazu ein optionales **`--name NAME`**, Standard
  ist das Format. Das ist der Name für `source_name` (§8.4) und den Archivordner (§7). Erneutes
  Einlesen aus dem Archiv oder ein Replay in eine frische DB schreibt also mit
  `--name home` den richtigen Namen, statt `openwebui` für immer in `meta` festzuschreiben.
  *(Entscheidung des Entwurfs)*

### 8.4 Der Name im SSOT

Ingest schreibt bei **jedem** Format `source_name: <name>` in `meta` jedes Ereignisses. Damit
lässt sich später nach Instanz unterscheiden, etwa um die Chats einer Instanz in eine eigene Bank zu routen.
`meta` geht nicht in die Ereignis-ID ein. Liefern zwei Quellen dasselbe Ereignis, gilt das `meta`
des ersten Imports.

## 9. App

**Quellen-Seite (Einstellungen › Quellen):**
- Das Formular „Quelle hinzufügen“ bekommt ein Feld **Name**. Es ist mit dem Format vorbelegt,
  solange der Name frei ist, sonst leer und Pflicht.
- Für `openwebui` kommen die Felder **URL** und **API-Key** dazu. Der Key wird mit
  `write_secret` nach `secrets/source-<name>-api-key` geschrieben (Muster `save_enrich`).
- Ohne URL ist es eine reine Upload-Quelle.
- An einer bestehenden `openwebui`-Quelle lassen sich URL und Key ändern oder entfernen.
- `openwebui` steht in `MAIN_FORMATS` und hat in `FORMAT_NAMES` den Namen „OpenWebUI“.
- Jede Quelle zeigt ihren Namen. Die Kartenzeile fasst nicht mehr nach Format zusammen, und zwei
  `openwebui`-Quellen sind zwei Zeilen.
- Der Upload nimmt `chat-export-*.json`. Hochladen geht auch an einer Quelle mit URL.
- Die Doppelt-Prüfung „gleiches Format, gleicher Ordner“ wird zur Prüfung „Name schon
  vergeben“.

**Übersicht und `source_line`:** Titel ist der Name. Ist er nicht der Standardname, kommt das
Format dahinter (`home · OpenWebUI`).

**Texte:** alle neuen Texte auf Englisch und Deutsch (i18n-Kataloge).

## 10. Was ein Nutzer von Hand tun muss

Hat eine `spine.toml` zwei Quellen desselben Formats, bekommt jede einen `name`. Mehr nicht:
Ohne `name` bleibt alles wie heute.

## 11. Doku

- `docs/sources.md`: Abschnitt OpenWebUI. Er enthält beide Wege, die drei OpenWebUI-Einstellungen
  und die Gruppenberechtigung aus §2, den Key-Befehl aus §6.3, das Archiv-Verhalten aus §7, den
  Anhänge (nur über die API, keine Bilder) und zwei Instanzen mit Namen.
- `name` für alle Quellen in `docs/sources.md` und `spine.toml.example`, dort mit einem
  auskommentierten `openwebui`-Beispiel.
- `docs/extending.md`: die neuen optionalen Normalizer-Teile (Abruf, Archiv-Regel).
- `docs/app.md`: die neuen Felder.

## 12. Tests und Prüfung

- **Synthetische Fixtures**, strukturgetreu aus dem echten Export abgeleitet:
  - ein Baum mit Verzweigung (neu erzeugte Antwort);
  - eine abgebrochene Antwort mit leerem `content`;
  - `output` mit `reasoning` und `function_call`;
  - eine Antwort mit leerem `content` und Text nur in `output` (Fall der zweiten Instanz), eine mit mehreren
    Textteilen, eine Nutzernachricht nur mit Bild (`files` mit `data:`-URL, leerer `content`);
  - ein archivierter Chat;
  - Anhänge: eine Datei mit eingesetztem Text (Blatt), eine ohne Text (Browser-Export, kein
    Blatt), eine mit Datenmüll (Steuerzeichen, kein Blatt);
  - eine laufende Antwort (`done: false`) und ein Chat mit dem Titel `New Chat`;
  - altes Format: eine Antwort mit `reasoning`-, `tool_calls`- und `code_interpreter`-Blöcken
    im Text (werden entfernt) und eine mit unbekanntem `<details type>` (Ablehnung).
  Der echte Export bleibt lokal (`knowledge/`, gitignored).
- **Abruf:** ein lokaler HTTP-Server im Test, der NDJSON liefert und alternativ ein Array, 401,
  abgebrochenes NDJSON und Timeout. Dazu `/api/v1/files/{id}` mit Text, mit 404 (Verweis
  bleibt) und mit 500 (Abruf scheitert). Geprüft wird auch, dass der Key in keiner Meldung
  steht.
- **Archiv:** abgedeckt (wachsende Antwort) → ersetzt; gelöschter Chat → Sicherung; gelöschte
  Nachricht → Sicherung; kaputter neuester → Sicherung; Browser-Upload ohne Anhangstexte nach
  einem API-Abruf → Sicherung.
- **Echte Prüfung der Anhänge:** Ein Abruf gegen `openwebui.example.com` bringt für „Funktion des
  Scripts“ genau ein Anhang-Blatt (`start_all.sh`). Die Alias-Datei gibt keines.
- **Echte Prüfung:**
  - Der Browser-Export und ein Abruf gegen `openwebui.example.com` ergeben dieselben Ereignisse. Der
    zweite Import ist vollständig doppelt (`n_new=0`).
  - Ein Archiv-Lauf ändert nichts, wenn sich nichts geändert hat.
  - Der zweite Export geht ohne Ablehnung durch. Keine Antwort mit Text in `output` geht
    verloren: Die Zahl der Antwort-Ereignisse entspricht der Zahl der Antworten mit Text in
    `content` oder `output`.
- Testlauf: `uv run --extra app --with pytest pytest` (ohne `--with pytest` werden die App-Tests
  still übersprungen).

## 13. Dem Builder überlassen

- Wo der Abruf-Code liegt: am Normalizer als optionales Mitglied (wie `read`/`consume`) oder in
  einem eigenen Modul, das das Format nennt.
- Wie IngestRun Einträge trägt (`SourceEntry` statt `(path, source)`-Paaren o. ä.).
- Die genauen Texte der Meldungen und die Form der Archiv-Hilfsfunktion (eine Variante von
  `keep`, die eine „deckt ab“-Funktion des Formats bekommt).
- Ob `timeout` ein Formularfeld der App wird. Standard: nein, nur in `spine.toml`.
