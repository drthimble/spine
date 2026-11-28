# Sicherung aus drei Teilen (Datenbank, Home-Wiki, Konfiguration), und die Karte „Rohdaten“ neu beschrieben

Status: **Freigegeben (2026-11-19)**. Die Entscheidungen 1–8 hat der Nutzer getroffen (siehe Ende).
Grundlage: Gespräch vom 2026-11-19. Die Spec baut auf `2026-11-17-v2-app-chats-und-sicherung-design.md`
auf und ersetzt dort die Nicht-Ziele „die Wiki-Repos mitsichern“ (für das Home-Wiki) und
„die Konfiguration mitsichern“.

## Anlass und Ziel

Die Sicherung (`spine backup` / `spine restore`, Karte „Sicherung“ in der App) sichert heute nur
`spine.db`. Die Zusammenfassungen liegen aber im **Home-Wiki** (`home = true`, von der App als
`wikis/home` angelegt, lokal, ohne Forge), zusammen mit den Korrekturen des Nutzers. Die
Einstellungen stehen in `spine.toml`. Wer nur die Datenbank sichert, hat also nur ein Drittel.

1. **Endgültig löschen, auch aus der Git-Historie.** Ein Chat muss dringend überall weg. Ablauf:
   Chat löschen, Sicherung ziehen, `wikis/home` löschen, Sicherung einspielen. Danach gibt es ein
   frisches Repo mit einem Commit, und der Chat steht in keinem Verlauf mehr.
2. **Etwas ist kaputt gegangen.** Datenbank und Zusammenfassungen kommen auf denselben Stand zurück.
3. **Neuer PC.** Datenbank, Zusammenfassungen und Konfiguration ziehen mit. Nur die Schlüssel legt
   der Nutzer neu an.
4. **Vorlage für einen anderen Nutzer.** Er übernimmt die Konfiguration (Quellen, Ziele, Prompts,
   Bereiche) und passt sie an. Datenbank und Wiki übernimmt er nicht.

Ziel: **eine** Art Sicherungsdatei mit bis zu drei Teilen. Beim Sichern wählt man, welche Teile
hineinkommen, und beim Wiederherstellen, welche zurückkommen.

## Ziele

- `spine backup <datei> [--only <teile>]` schreibt ein Zip mit der Datenbank, dem Home-Wiki und der
  Konfiguration, oder mit den gewählten Teilen.
- `spine restore <datei> [--only <teile>] [--yes]` stellt die gewählten Teile wieder her, ohne
  `--only` alle, die das Zip enthält. Fehlt die Arbeitskopie des Home-Wikis, wird ein neues Repo
  angelegt.
- In der App kreuzt man beim Download an, welche Teile hineinkommen, und in der Vorschau der
  Wiederherstellung, welche zurückkommen.
- Die Karte „Rohdaten“ bekommt einen Namen und eine Beschreibung, die sagen, wofür sie da ist: für
  die Weiterentwicklung, nicht für den normalen Betrieb.

## Nicht-Ziele

- **Kein Remote, nirgends.** Kein Push, kein Klonen, keine Forge-Adresse. Was nach einer
  Wiederherstellung zu einem Forge geht, entscheidet wie bisher der nächste normale Lauf.
- **Andere Wikis** (Team-Wikis, Wikis mit Forge) werden nicht gesichert. Sie kopieren ihre
  Chat-Dateien ohnehin aus dem Home-Wiki.
- **Ein Home-Wiki mit Forge** (erlaubt, wenn es das einzige Wiki ist) wird nicht gesichert, denn
  sein Stand liegt auf dem Forge. `backup` sagt in einer Zeile, dass das Wiki fehlt und warum.
- Der Verlauf des Home-Wikis (`.git`) wird nicht gesichert. Genau das macht Fall 1 möglich.
- **Schlüssel** (`api_key_file`, `token_file`, meist unter `secrets/`) gehören nie in die Sicherung.
  Eine Sicherung, die man weitergibt (Fall 4), darf keinen Schlüssel enthalten.
- Das Rohdaten-Archiv bleibt draußen und wird auch beim Löschen nicht angefasst (bleibt so, siehe
  Teil 5).
- Alte Sicherungen (eine nackte `.db`) werden nicht mehr gelesen. Pre-v1, keine Kompatibilität;
  `restore` weist sie laut ab.

## Anti-Ziele

- Eine Wiederherstellung holt einen gelöschten Chat zurück, auch nicht als Datei im Home-Wiki.
- Eine Wiederherstellung überschreibt still Änderungen im Home-Wiki oder in der Konfiguration, ohne
  dass die Vorschau sie nennt und ohne dass der alte Stand erhalten bleibt.
- Zwei Sicherungen in der App, zwischen denen man wählen muss.
- Ein Schlüssel in einer Sicherungsdatei.

## Ansätze

- **A) Ein Zip mit bis zu drei Teilen; gewählt wird beim Sichern und beim Wiederherstellen.**
  Gewählt. Eine Datei, ein Download, ein Upload. Datenbank und Wiki stammen sicher aus demselben
  Moment.
- **B) Drei Dateien.** Jeder Teil wäre einzeln wählbar, aber der Nutzer müsste drei Dateien
  zusammenhalten. Das widerspricht dem Anti-Ziel „zwei Sicherungen“.
- **C) Das ganze Repo samt `.git` sichern** (`git bundle`). Fall 1 ginge damit nicht, denn der
  gelöschte Chat steckt im Verlauf.

## Teil 1: Das Format

Ein Zip `spine-<JJJJ-MM-TT>.zip`:

```text
backup.json        # {"format": 1, "created": "<UTC>", "parts": ["db", "wiki", "config"], ...}
spine.db           # Teil „db“: wie heute über sqlite3 backup()
home/<pfad>        # Teil „wiki“: die Dateien des Home-Wikis, relativ zur Wurzel der Arbeitskopie
config/spine.toml  # Teil „config“: die Konfiguration, wie sie auf der Platte steht
config/<pfad>      # Teil „config“: die Dateien, die spine.toml nennt (unten), relativ zu ihrem Ordner
```

- `backup.json` ist der Stempel. Daran erkennt `restore` eine Spine-Sicherung, ihre Version und
  ihre Teile (`parts`), dazu Zählwerte für die Vorschau (Dateien je Teil).
- **Home-Wiki:** was git in der Arbeitskopie sieht, also versionierte und neue Dateien ohne
  ignorierte (`git ls-files --cached --others --exclude-standard`). Jede Datei kommt mit ihrem Stand
  **auf der Platte**, auch wenn er noch nicht committet ist. Gelöschte, aber noch versionierte
  Dateien fehlen. Das ist genau der Zustand ohne Verlauf (Entscheidung 2); ignorierte Dateien
  gehören per Definition nicht dazu. Mit dabei sind auch Dateien, die spine nie committet
  (`_meta/topics.toml`, `_meta/areas.txt`, `notes/`), und Korrekturen, die noch auf den nächsten
  Lauf warten.
- **Konfiguration:** `spine.toml` so, wie sie auf der Platte steht (mit Kommentaren). Dazu jede Datei,
  die `spine.toml` als eigene Einstellung nennt: `[enrich]` `areas`, `prompt`, `merge_prompt` und
  `thinking_off`, an den Wiki-Sinks `chat_template`, `page_template`, `page_prompt` und
  `split_prompt`. Mit dabei ist eine solche Datei nur, wenn sie im Ordner der `spine.toml` oder
  darunter liegt und nicht in einem Wiki-Ordner (irgendeiner Wiki, Entscheidung 9). Eine Datei
  außerhalb des Ordners oder in einem Wiki-Ordner nennt `backup` in einer Zeile, sichert sie aber
  nicht als Konfiguration; der Restore schreibt nie in einen Wiki-Ordner.
  **Nie dabei:** `api_key_file` und `token_file` (Schlüssel), die Quellen (`[[knowledge]] path`), die
  Wiki-Repos (`repo`), die Datenbank (`db`) und das Archiv. Das sind Daten, nicht Einstellungen.
- Symlinks und Dateien außerhalb der Arbeitskopie des Home-Wikis werden abgewiesen (der vorhandene
  Wächter `refuse_linked` in `spine/wiki/repo.py`). `backup` bricht dann ab (rc 2) und nennt die
  Datei, statt sie still auszulassen (Entscheidung 5).

## Teil 2: Kern, `spine backup <datei> [--only db,wiki,config]`

- Wie heute: `spine.db` per Backup-Funktion in eine Temp-Datei, dann alles ins Zip. Das Ziel wird
  erst ersetzt, wenn das Zip fertig ist. Dateirechte wie heute (0600, denn auch die Konfiguration
  nennt interne Adressen und Pfade).
- **Welche Teile:** Ohne `--only` alle, mit `--only` nur die genannten (Entscheidung 8). Ein
  unbekannter Name ergibt rc 2. `backup.json` hält fest, welche Teile im Zip stecken.
- Ohne „db“ entfällt der Schritt mit der Datenbank, aber `spine.toml` muss der Kern trotzdem
  annehmen: Ohne sie läuft `backup` nicht.
- Teil „wiki“ entfällt ohne Abbruch, wenn es kein Home-Wiki gibt (kein Wiki-Sink mit `home = true`
  und nicht genau ein Wiki-Sink), wenn das Home-Wiki einen Forge hat oder wenn seine Arbeitskopie
  fehlt. Die Ausgabe sagt das in einer Zeile. Das gilt auch, wenn „wiki“ ausdrücklich gewählt ist:
  Der Teil bleibt dann leer, die Zeile sagt warum, und `backup.json` führt ihn nicht.
- Ausgabe: wie heute (Pfad, Größe, Chats, Events, Freigaben), soweit die Datenbank dabei ist. Dazu
  „Home-Wiki: <n> Dateien“ und „Konfiguration: spine.toml und <n> Dateien“, je nachdem, was dabei
  ist.

## Teil 3: Kern, `spine restore <datei> [--only db,wiki,config] [--yes]`

### Welche Teile

- Ohne `--only` kommen alle Teile zurück, die das Zip enthält. Mit `--only` nur die genannten.
- Nennt `--only` einen Teil, den das Zip nicht hat, oder einen unbekannten Namen: rc 2, nichts
  geändert (laut, nicht still übergangen).
- Reihenfolge: **config → db → wiki.** Kommt die Konfiguration mit zurück, nennt die
  wiederhergestellte `spine.toml`, wo Datenbank und Home-Wiki liegen. Sonst nennt es die aktuelle.
  Prüfung und Vorschau rechnen schon mit der Konfiguration, die danach gilt.

### Prüfungen vor jeder Änderung (rc 2, nichts verändert)

- Die Datei ist ein Zip mit `backup.json` in einem bekannten `format`. Eine nackte SQLite-Datei:
  „keine Spine-Sicherung (eine Sicherung vor dem 2026-11-19 ist eine nackte .db und wird nicht mehr
  gelesen)“. Den genauen Text klären wir beim Bau; er soll kurz und hilfreich sein.
- Kein Eintrag im Zip zeigt nach außen (absolute Pfade, `..`, Laufwerksbuchstaben), und kein
  Eintrag ist ein Symlink.
- **config:** Die `spine.toml` aus dem Zip besteht `load_config`, verankert im Ordner der aktuellen
  `spine.toml`, so als hätte sie der Nutzer dort von Hand hingelegt. Die mitgebrachten Dateien
  werden dabei mitgedacht.
- **db:** `spine.db` aus dem Zip besteht die heutigen Prüfungen (Integrität, Tabelle `events`, keine
  V1-SSOT).
- **wiki:** Die geltende Konfiguration hat ein Home-Wiki ohne Forge. Seine Arbeitskopie fehlt (sie
  wird dann angelegt) oder ist die Wurzel eines Git-Repos (die heutige Prüfung der Wiki-Sinks).
  Sonst bricht der Restore mit Grund ab.

### Vorschau (ohne `--yes`)

Je gewähltem Teil:

- **config:** welche Dateien ersetzt oder neu angelegt würden. Danach Hinweise, ohne Abbruch, auf
  das, was auf diesem Rechner noch fehlt: Schlüssel, deren Datei oder Umgebungsvariable es nicht gibt
  (Fall 3: „vor dem ersten Lauf anlegen“), und Quellen, deren Pfad es nicht gibt. Dazu der `author`,
  den die Konfiguration einträgt (Fall 4: Der andere Nutzer soll ihn sehen und ändern).
- **db:** wie heute.
- **wiki:** wie viele Dateien neu, geändert oder entfernt würden. Ob es Änderungen gibt, die noch
  nicht committet sind; sie werden vorher in einem eigenen Commit festgehalten (Ablauf 3.2), es
  gibt keine eigene Warnung (Entscheidung 3). Dass die Arbeitskopie fehlt und neu angelegt wird
  (Fall 1).
- Teile, die das Zip hat und die nicht gewählt sind, nennt die Vorschau in einer Zeile: „bleibt, wie
  es ist“.

Während ein Job läuft, ist der Restore in der App ohnehin gesperrt.

### Ablauf mit `--yes`

1. **Konfiguration:** Jede Datei, die ersetzt wird, wird vorher daneben als `<name>.before-restore`
   aufgehoben (wie heute `spine.db.before-restore`). Danach werden die Dateien aus dem Zip
   geschrieben, `spine.toml` als letzte. Schlüsseldateien werden nie angefasst. Scheitert ein
   Schreibvorgang, kommen die aufgehobenen Dateien zurück, und der Restore bricht mit rc 2 ab, bevor
   er Datenbank oder Wiki anfasst.
2. **Datenbank** wie heute, inklusive Nachziehen der aktuellen Löschliste und Rückfall bei Fehlern.
3. **Home-Wiki:**
   1. Fehlt die Arbeitskopie: `init_local_wiki` (`spine/wiki/init.py`), wie `spine wiki init`.
   2. Hat die Arbeitskopie Änderungen, die noch nicht committet sind: ein Commit „State before
      restore“ mit allem (`git add -A`). So bleibt der Stand vor der Wiederherstellung im Verlauf.
   3. Der Dateibaum wird ersetzt: Jede Datei, die git sieht (Regel aus Teil 1), wird entfernt, wenn
      sie nicht im Zip steht, und jede Datei aus dem Zip wird geschrieben. `.git` und ignorierte
      Dateien bleiben unberührt.
   4. **Gelöschte Chats bleiben gelöscht:** Für jeden Chat auf der *aktuellen* Löschliste wird seine
      Chat-Datei entfernt, wenn das Zip sie mitbrachte (`find_chat_file` in
      `spine/wiki/chatfile.py`). Ohne diesen Schritt holte die Wiederherstellung einen gelöschten
      Chat als Datei zurück.
   5. Ein Commit „Restore from backup <created>“ mit allem (`git add -A`). Anders als ein normaler
      Lauf nimmt er auch `topics.toml`, `areas.txt` und `notes/` mit, damit das frische Repo den
      ganzen Zustand enthält. Er läuft über die Commit-Logik der Wiki, auch für die Identität, falls
      git keine kennt. Ist nichts anders, gibt es keinen Commit.
4. Ins Laufprotokoll kommt, dass, woraus und welche Teile wiederhergestellt wurden, und wie viele
   Dateien es je Teil waren.

**Teilerfolg:** Was bis zum Fehler wiederhergestellt ist, bleibt es; rc 2 mit klarer Meldung, die
sagt, welche Teile fertig sind (Entscheidung 4). Mit `--only` und den restlichen Teilen holt man den
Rest nach. Ein Rückfall über alle Teile lohnt nicht: Die Konfiguration hat ihre
`.before-restore`-Kopien, die Datenbank ihre, und das Wiki ist ein Git-Repo, dessen alter Stand im
Verlauf bleibt (außer in Fall 1, wo der Nutzer ihn selbst gelöscht hat). Die Prüfungen oben fangen
die meisten Fehler ab, bevor etwas ersetzt wird.

### Was danach gilt (Vorschau und Doku)

- Alles aus der heutigen Spec gilt weiter: Seit der Sicherung Eingelesenes fehlt, Freigaben fehlen,
  und die Ziele bekommen die Differenz noch einmal.
- Chat-Dateien von Chats, die seit der Sicherung eingelesen wurden, fehlen danach auch im Home-Wiki.
  Der nächste Lauf schreibt sie neu, soweit die Chats wieder eingelesen werden.
- Andere Wikis kopieren beim nächsten Lauf aus dem wiederhergestellten Home-Wiki.
- Mit der Konfiguration können Sinks dazukommen oder wegfallen. Was das für die Ziele heißt, regelt
  der nächste Lauf wie nach einer Änderung von Hand.
- Nur Datenbank und Wiki, ohne Konfiguration: Passen die Sinks der aktuellen Konfiguration nicht zu
  denen der Sicherung, gilt dasselbe wie heute nach einem Restore der Datenbank.

### Fall 1 Schritt für Schritt (für `docs/deleting.md`)

1. Chat löschen (App: Seite „Chats“, oder `spine delete <id>`).
2. Sicherung ziehen.
3. Den Ordner des Home-Wikis löschen (`wikis/home`).
4. Sicherung einspielen (Konfiguration braucht es dafür nicht). Das Home-Wiki hat danach einen
   einzigen Commit.
5. Wikis mit Forge, Team-Wikis und Hindsight sind damit nicht erledigt, denn ihr Verlauf liegt
   anderswo. Mit `[archive]` liegt die Rohdatei noch im Archiv und muss von Hand weg.

App-Fall: Startet die App neu, solange `wikis/home` fehlt, legt sie selbst ein leeres Repo an
(`ensure_home_wiki`). Das stört nicht: Der Restore schreibt seinen Commit über den leeren Anfang,
und der gelöschte Chat steht trotzdem in keinem Verlauf. Das muss beim Bau geprüft werden.

### Fall 3 und 4 kurz (für `docs/app.md`)

- Neuer PC: App installieren, starten, Sicherung einspielen, alle drei Teile. Dann die Schlüssel
  anlegen, die die Vorschau als fehlend nannte, und die Pfade der Quellen prüfen.
- Vorlage für einen anderen Nutzer: Sicherung nur mit „Konfiguration“ ziehen (App: nur diesen Haken;
  CLI: `spine backup <datei> --only config`). So bekommt der andere Nutzer keine Chats. Er spielt sie
  ein, trägt seinen `author` und seine Quellen ein und legt seine Schlüssel an.

## Teil 4: App

- **Karte „Sicherung“:** Über „Herunterladen“ drei Haken „Datenbank“, „Home-Wiki“ und
  „Konfiguration“, anfangs alle gesetzt. Ohne Home-Wiki (oder mit Forge) ist „Home-Wiki“ ausgegraut
  und sagt warum. Ohne Haken ist „Herunterladen“ gesperrt. Der Satz unter „Konfiguration“ sagt kurz,
  dass eine Sicherung nur mit Konfiguration keine Chats enthält und sich als Vorlage weitergeben
  lässt.
  Download `spine-<JJJJ-MM-TT>.zip`, der Upload nimmt `.zip`. Der Satz, was
  gesichert wird, nennt jetzt Datenbank, Home-Wiki und Konfiguration und weiterhin, was nicht
  gesichert wird (Schlüssel, andere Wikis, Rohdaten). Die Upload-Grenze (512 MB) bleibt; Wiki und
  Konfiguration sind Text und fallen daneben kaum ins Gewicht.
- **Vorschau der Wiederherstellung** (`restore.html`): je Teil im Zip ein Abschnitt mit Haken,
  anfangs alle angehakt, darunter die Zeilen aus Teil 3. Ein Teil, den das Zip nicht hat, steht
  ausgegraut mit „nicht in der Sicherung“ da. Ändert man den Haken bei „Konfiguration“, kann sich
  die Vorschau von Datenbank und Wiki ändern (Reihenfolge in Teil 3). Darum schickt ein Haken das
  Formular neu und holt die Vorschau neu, ohne Upload, denn das Zip liegt schon beim Server. „Wiederherstellen“
  stellt genau die angehakten Teile wieder her und ist ohne Haken gesperrt.
- Nach einem Restore mit Konfiguration lädt die App sie neu wie nach einer Änderung in den
  Einstellungen. Die Seite zeigt danach, was der Kern an ihr bemängelt, etwa fehlende Schlüssel.

### Karte „Rohdaten“: neuer Name und neue Beschreibung

Heute heißt die Karte „Rohdaten“, mit dem Haken „Alle Rohdaten behalten“. Das klingt nach etwas,
das man haben sollte. Tatsächlich ist sie für die Weiterentwicklung da: Das Archiv wächst bei jedem
Einlesen, Spine räumt es nie auf, auch nicht beim Löschen eines Chats, und die meisten brauchen es
nie. Name vom Nutzer: „Rohdaten archivieren“ (Entscheidung 6). Texte (DE / EN):

| Schlüssel | heute | neu |
|---|---|---|
| `settings.sources.archive` (Karte) | Rohdaten / Raw data | Rohdaten archivieren / Archive raw data |
| `settings.sources.keep` (Haken) | Alle Rohdaten behalten / Keep all raw data | Jede eingelesene Datei archivieren / Archive every imported file |
| `settings.sources.archive_help` | (beschreibt nur, was passiert) | Für die Weiterentwicklung: Spine archiviert jede eingelesene Datei gepackt, damit sich Chats nach einer Verbesserung des Einlesens aus dem Original neu einlesen lassen. Das Archiv wächst mit jedem Einlesen und wird nie aufgeräumt, auch nicht, wenn du einen Chat löschst. Im Normalfall nicht nötig, dann bleibt der Haken aus. |
| `settings.sources.help` | „Rohdaten“ legt fest, ob Spine die eingelesenen Dateien aufbewahrt. | „Rohdaten archivieren“ ist für die Weiterentwicklung da und bleibt im Normalfall aus. |
| `run.sections.archive` (Abschnitt der Laufausgabe) | Rohdaten sichern / Archiving raw data | Rohdaten archivieren / Archiving raw data |

Dazu angepasst werden:
- `docs/sources.md`, Abschnitt „Keeping the raw files“: wofür das Archiv da ist, und dass es aus
  bleiben darf;
- `docs/app.md`: der Name der Karte;
- die Löschvorschau (`chats.delete_page.stays_sources`): Sie bleibt inhaltlich gleich, übernimmt
  aber den neuen Namen.

`[archive]` als TOML-Schlüssel bleibt.

## Reihenfolge

1. Kern: Format und `spine backup` mit `--only`.
2. Kern: `spine restore` mit `--only`, Konfiguration, Wiki-Teil, Vorschau, Schutz gegen gefährliche
   Zip-Einträge.
3. App: Karte „Sicherung“ mit Haken beim Download und Vorschau mit Haken.
4. Texte der Karte „Rohdaten“ (unabhängig, kann auch zuerst).
5. Doku: `docs/deleting.md` (Fall 1), `docs/app.md` (Fälle 3 und 4), `docs/sources.md` und die
   README, wo `backup` beschrieben ist.

Tests:
- **Rundlauf:** sichern, Home-Wiki löschen, wiederherstellen; danach gibt es einen Commit, und die
  Dateien sind gleich.
- **Bestehendes Repo:** Der Commit landet oben drauf, entfernte Dateien sind weg, ignorierte bleiben.
- **Gelöschter Chat** bleibt nach dem Restore als Datei weg.
- **Gefährliche Einträge:** Ein Zip mit `../`, mit absolutem Pfad oder mit Symlink wird abgewiesen.
- **Nackte `.db`** wird abgewiesen.
- **Nur Datenbank:** Home-Wiki mit Forge und Instanz ohne Wiki sichern kein Wiki.
- **Konfiguration:**
  - Kein Schlüssel landet im Zip (Test mit `api_key_file` und `token_file` im Ordner).
  - Genannte Dateien unter dem Ordner sind dabei, Dateien außerhalb werden genannt und nicht
    gesichert.
  - Beim Restore werden `.before-restore`-Kopien angelegt.
  - Eine `spine.toml` aus dem Zip, die `load_config` nicht besteht, bricht ab, bevor sich etwas
    ändert.
  - Fehlende Schlüssel und Quellen stehen in der Vorschau.
- **`--only` beim Sichern:**
  - `--only config` ergibt ein Zip ohne `spine.db` und ohne `home/`.
  - Ist `wiki` gewählt, aber kein Home-Wiki ohne Forge vorhanden, steht in der Ausgabe eine Zeile,
    und `backup.json` führt den Teil nicht.
  - Ein unbekannter Name ergibt rc 2.
- **`--only` beim Wiederherstellen:** Nur der gewählte Teil ändert sich. Ein Teil, der nicht im Zip
  ist, und ein unbekannter Name ergeben rc 2.
- **Fall 4 als Rundlauf:** Eine Sicherung nur mit Konfiguration wird in eine frische Instanz
  eingespielt. Danach sind Datenbank und Home-Wiki unberührt, und die Vorschau nennt die fehlenden
  Schlüssel.
- **Reihenfolge:** Eine wiederhergestellte Konfiguration mit einem anderen `repo` des Home-Wikis
  wirkt auf den Wiki-Teil.
- **Teilerfolg** ergibt rc 2, und die Meldung nennt die fertigen Teile.
- **App:**
  - Download und Upload mit Zip.
  - Die Haken beim Download wählen die Teile. Ohne Haken ist der Download gesperrt.
  - Die Haken wählen die Teile, und ein Haken bei „Konfiguration“ holt die Vorschau neu.

## Entscheidungen (Nutzer, 2026-11-19)

1. Ein Zip (Ansatz A).
2. Gesichert wird alles, was den Zustand ohne Verlauf ausmacht: was git sieht, ohne ignorierte
   Dateien.
3. Keine Warnung für Änderungen, die noch nicht committet sind. Stattdessen hält der Restore sie
   vorher in einem Commit „State before restore“ fest, damit nichts verloren geht. Das Backup selbst
   ändert die Arbeitskopie nicht: Es nimmt den Stand auf der Platte, also sind solche Änderungen
   ohnehin im Zip.
4. Teilerfolg: Was wiederhergestellt ist, bleibt es; rc 2 mit Meldung.
5. Symlink im Home-Wiki beim Sichern: abbrechen und die Datei nennen. Jemand hat an einer Ecke
   gebastelt, die nicht vorgesehen ist; das soll auffallen, nicht still fehlen.
6. Die Karte heißt „Rohdaten archivieren“. Die Texte nennen als Zweck die Weiterentwicklung (neu
   einlesen nach einer Verbesserung des Einlesens), nicht „Fehlersuche“ oder „Sonderfälle“.
7. `spine.toml` ist der dritte Teil der Sicherung, samt der Dateien, die sie nennt, aber ohne
   Schlüssel. Beim Wiederherstellen wählt man die Teile (CLI `--only`, App: Haken in der Vorschau).
8. Auch beim Sichern wählt man die Teile (CLI `--only`, App: Haken beim Download, anfangs alle).
   So bekommt ein anderer Nutzer für Fall 4 eine Sicherung nur mit der Konfiguration, ohne Chats.
9. (Nachtrag beim Bau) Dateien in einem Wiki-Ordner gehören nie zur Konfiguration: Sie sind Inhalt
   dieser Wiki, dort versioniert; das Home-Wiki bringt sie im Teil „wiki“ mit, eine Wiki mit Forge
   beim Klonen. So schreibt ein Restore nie in einen Wiki-Ordner, und ein späterer Klon scheitert
   nicht an einem schon belegten Ordner.
