# Offene Punkte V2 (Stand 2026-11-23)

Stand des Codes: `v2/develop` 170d299, auf forgejo gepusht.

## Seit dem 18.11. erledigt

- **„Jetzt aktualisieren“:** eine Portion pro Klick, ohne „Anhalten“. Die Einstellung heißt „Chats je
  Aktualisierung“.
- **Sicherung aus drei Teilen:** Datenbank, Home-Wiki und Konfiguration. Schlüssel kommen nie mit.
  Beim Sichern und beim Wiederherstellen wählt man die Teile. Dateien in Wiki-Ordnern gehören nie zur
  Konfiguration. Spec: `specs/2026-11-19-v2-sicherung-design.md`.
- **Karte „Rohdaten archivieren“:** Name und Text sagen jetzt, dass sie für die Weiterentwicklung
  da ist.
- **Begriffe:** Deutsch „Home-Wiki“ und durchgehend „das Wiki“, Englisch „home wiki“.
- **Nachvollziehbare Übersicht und Lauf-Panel:** Jede Zahl sagt, was sie zählt und warum. Es gibt
  ein Wort je Bedeutung und den Hilfetext „Was heißt das?“. Spec und Inventar:
  `reviews/2026-11-19-uebersicht-*.md`.
- **Hermes ohne den eigenen Skill (23.11.):** Spine liest das offizielle `hermes sessions export`
  als Format `hermes`. Das alte Format heißt jetzt `hermes-legacy`, und Cron-Sitzungen bleiben
  draußen. Der Export-Job auf dem Hermes-Host ist Sache des Nutzers; wie er aussehen soll, steht
  in `docs/sources.md` unter „Hermes: the export job“.

- **Kerntexte im Terminal (23.11.):** Statt „your own wiki“ heißt es „the home wiki“. Die
  Freigabe-Vorschau und `spine approve` sagen „(not summarized yet)“ und „(not in the home wiki
  yet)“, wie die App.

- **Commit-Lücke bei Korrekturen (a647778):** Speichern in der App committet die Chat-Datei
  sofort; ein Lauf committet eine geänderte Chat-Datei für sich, bevor er sie für einen
  gewachsenen Chat neu schreibt.
- **W12 Sprachen und lesbarer Einstieg:** Sprachpakete `de`/`en` (eigene unter `languages/<id>/`),
  `[enrich] language` und `language` am Wiki sind Paket-Kennungen, `README.md` als Einstieg,
  `INDEX.md` als voller Index, Auswahl in der App. Spec und Plan:
  `specs/2026-11-23-v2-sprachen-und-index-design.md`, `plans/2026-11-23-v2-sprachen-und-index.md`.

- **Frühere Fassungen (2026-11-24):** Wächst ein Chat, geht die bisherige Zusammenfassung als
  Einfluss in die neue ein (ENRICH_VERSION 6); angehakte Fakten und Notizen bleiben; die Chat-Seite
  zeigt frühere Fassungen aus Git mit „Ins Feld übernehmen“ (`[app] summary_versions`, Vorgabe 10).
  Umbenennungen verfolgt die Historie nicht (Gits Erkennung paart Chats mit gleicher Vorlage).
- **Sprache am Home-Wiki:** Die Sprache der Zusammenfassungen wählt man in der Zeile des
  Home-Wikis (Ziele), nicht mehr unter Verarbeitung.

- **Autor an jedem Commit:** `author` und neu `author_email` aus `spine.toml` stehen als Git-Autor
  an jedem Commit von Spine (selbst angegeben); die App hat beide Felder in der Karte „Autor“.
- **Schmale Fenster:** die aufklappbaren Karten waren unter 760 px unsichtbar (Klassenname der
  Seitenleiste); behoben.

## Offen, nach Priorität

### 0. Erster Prototyp für neue Nutzer (Entscheidung offen)

Importierte Chats bleiben über Updates erhalten (SSOT-Schema bleibt). Zu entscheiden vor der
Herausgabe: Ab dann wird eine Konfiguration, die nach einem Update nicht mehr gilt, automatisch
umgestellt oder die App sagt genau, was zu ändern ist (statt „vor v1 ohne Übergang“). Dazu das
geplante Zurücksetzen der ENRICH_VERSION.

### 0a. „Alles neu zusammenfassen“ (Idee, braucht Entwurf)

Eine Chat-Datei folgt künftig ihrer Zusammenfassung, nicht nur dem Wachsen des Chats: Wird ein
Chat neu zusammengefasst (neue ENRICH_VERSION, versteckter Knopf in Verarbeitung mit
Bestätigungsseite), schreibt Spine seine Datei über denselben Weg wie bei einem gewachsenen Chat
neu (alte Fassung committet, Haken bleiben, bisherige Fassung als Einfluss). Immer mit Einfluss,
keine Wahl „frisch“, kein Knopf je Chat (Nutzer, KISS). Der Knopf markiert nur; die Arbeit machen
die normalen Klicks in Portionen.

### 1. OpenWebUI (wartet auf das Gespräch mit dem Admin)

Der Ansatz ist ein Pull über die API mit dem **eigenen** User-Key, nie mit einem Admin-Key. Laut
Nutzer dürfen alle schon Keys anlegen. Freigeschaltet würde nur, dass ein Key auch Chats lesen darf.

- **Risiko:** Ein gestohlener Key könnte dann den Chat-Verlauf seines Besitzers lesen, und das bei
  jedem Nutzer der Instanz. Ein API-Key ist kein 2FA.
- **Fragen an den Admin:**
  - Lässt sich das Lesen von Chats per Key auf eine Gruppe beschränken?
  - Lassen sich Keys auf bestimmte Endpunkte beschränken?
  - Haben Keys ein Ablaufdatum, und lassen sie sich zentral sperren?
  - Ist die API nur intern bzw. über VPN erreichbar?
  - Gibt es ein Protokoll, in dem API-Abrufe sichtbar sind?
- **Zwischenlösung ohne neue Tür (angeboten, noch nicht beauftragt):** den eigenen JSON-Export aus
  OpenWebUI einlesen, so wie den offiziellen Claude-Export. Ein späterer Pull nutzt dieselben IDs,
  liest also nichts doppelt ein.

### 2. Fakten-Wiki (Idee, braucht ein kurzes Brainstorming)

Spine schlägt Fakten aus Chats für das Fakten-Wiki vor.

- **Grundlage:** die `hard_facts` der Zusammenfassungen, mit den Feldern topic, kind, key, value,
  scope, status (`confirmed`/`discussed`) und origin. Fakten mit der Herkunft „recalled“ verwirft
  Spine schon heute.
- **Bewerten im Review (umgesetzt, 3943b1a):** Harte Fakten stehen in der Chat-Datei als
  Aufgabenliste (`- [ ] …`). Wer die Zusammenfassung korrigiert, setzt ein x bei Fakten, die stimmen
  und sich zum Nachschlagen lohnen, und darf eine Notiz dahinter schreiben. Die Entscheidungen
  stehen damit in der Git-Historie des Home-Wikis, ohne neuen Zustand in der Datenbank. Der Prompt
  ist geschärft (keine Code-Interna, keine Momentaufnahmen, nur der letzte Wert, Geltungsbereich mit
  Test/Live), und der Code macht Fakten ohne Geltungsbereich oder nur vom Assistenten zu
  „besprochen“ (ENRICH_VERSION 5).
- **Offen, Weg 2:** die angehakten Fakten als Merge-Request ins Fakten-Wiki bringen (Eingangsseite:
  eine Datei je Vorschlag oder je Tag, Tabelle oder Liste), und die Haken auswerten, um den Prompt
  zu messen.
- **Bestehende Chat-Dateien** bekommen die Kästchen erst, wenn der Chat wächst; eine Chat-Datei
  wird nur bei geändertem Inhalt neu geschrieben.
- **KISS-Bedenken des Nutzers:** Deshalb soll es nur klein werden (Weg 2).
- **Meeting-Mitschnitte** kommen **nicht** in Spine, sondern in ein eigenes Projekt mit einem
  zentralen Service, damit alle Teilnehmer dieselbe Zusammenfassung bearbeiten können. Es könnte das
  Schema und den Prompt der `hard_facts` übernehmen.

### 3. Kompatibilität knowledge-proxy ↔ Pipeline

- `INDEX.md` als Index (siehe unten).
- Commit-Autor anzeigen/auswerten, falls der Proxy Commits liest; der Chat-Autor bleibt `author`
  im Kopf der Chat-Datei.

### 3a. knowledge-proxy: `INDEX.md` als Index

Spine schreibt jetzt `README.md` (Einstieg) und `INDEX.md` (voller Index). Der Proxy zählt nur
`README.md` als Index (`rules.py` `is_index`) und warnt deshalb bei Unterseiten „not linked from
any README.md“. Die Punkte sind an den Proxy weitergegeben (2026-11-23). Danach nimmt Spine
`INDEX.md` wieder aus `ignore` in `spine/wiki/templates/wiki-schema.toml`.

### 4. Daten von V1 nach V2

Der Mini läuft noch mit V1 (`main`). Gebraucht wird ein einmaliger Weg, dessen Daten nach V2 zu
bringen, eventuell durch erneutes Einlesen der Rohdaten. Der V1-Schutz bleibt bis dahin. Offen ist
auch, wo V2 produktiv laufen soll; davon hängt ab, wohin der Hermes-Export geliefert wird.

### Neu: Kunden als Ordnung eines Wikis

Manche Teams arbeiten pro Kunde, und potentielle Nutzer richten ihre LLM-Wikis nach Kunden
aus. Vermutlich geht das schon heute über Bereiche: Ein Kunden-Wiki bringt in `_meta/areas.txt`
seine Kunden als Bereiche mit (`kunde-mueller: Müller GmbH, SAP-Migration`); ein Chat bekommt
dann `kunde-mueller` und z. B. `sap`, seine Themen liegen unter dem Kunden, und `tags` leitet nur
dessen Chats ins Wiki. Erst mit einem Test-Wiki ausprobieren (wie gut wählt das Modell bei vielen
Kunden?). Eigene Felder der Zusammenfassung („besprochener Kunde“) wären ein eigener, größerer
Schritt: dynamisches Schema, jede Änderung macht alle Zusammenfassungen veraltet.

## Vormerken, nicht entschieden

- **Rest aus den früheren Fassungen** (bewusst nicht umgesetzt): ein JSON-Ende-zu-Ende-Test für
  `chat_file.unreadable`; ein Test „leerer Rumpf = keine bisherige Fassung“; `keep_ticks` nimmt nach
  einer unausgeglichenen `)` im alten Kontext einen Rest als Notiz; ein `git show` je Fassung bei
  jedem Seitenaufruf (bei Bedarf `git cat-file --batch`); Bearbeitungen im Web-Editor der Forge
  erscheinen als „Lauf“.
- **Rest aus W12** (bewusst nicht umgesetzt):
  - Daten in kurzer Form (`20260515`, nur in von Hand geänderten Chat-Dateien) sortieren falsch
    zwischen `2026-05-14`-Daten (Jahreslisten, „Zuletzt dazugekommen“, erster/letzter Chat).
  - Themenseiten zeigen Daten als ISO und „$chat_count Chats“ fest in der Mehrzahl („1 Chats“ bei
    `promote_chats = 1`); das Paket könnte beides liefern.
  - Die App wiederholt die Regel „Sprache der Zusammenfassung“ an zwei Stellen
    (`spine_app/web/settings/sinks.py`, `processing.py`).

- **htmx:** Es wird nur für ein einziges Polling gebraucht. Ersetzen, wenn das Frontend fertig ist
  (F25).
- **ruff C901:** sechs Funktionen sind noch zu komplex (load_config, _check_wikis, _cmd_delete,
  ingest_path, validate_page, _prepare_wiki).
- **Kleinigkeiten zur Übersicht** aus den Reviews, bewusst nicht umgesetzt:
  - „läuft“ ist nicht von „abgebrochen“ zu trennen; das bräuchte ein Lebenszeichen im Schema.
  - Die Bilanz des Einlesens steht nicht auf der Übersicht.
  - Chats je Quelle werden nicht gezählt.
