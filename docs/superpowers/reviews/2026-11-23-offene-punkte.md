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

## Offen, nach Priorität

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

### 3. Vorlagen (W12)

- Seitenvorlagen je Wiki, im Frontend bearbeitbar, neue anlegbar, eine wählbar je Wiki.
- Eine Zusammenfassungsvorlage je Instanz mit Sprachvarianten (DE/EN).

### 4. Daten von V1 nach V2

Der Mini läuft noch mit V1 (`main`). Gebraucht wird ein einmaliger Weg, dessen Daten nach V2 zu
bringen, eventuell durch erneutes Einlesen der Rohdaten. Der V1-Schutz bleibt bis dahin. Offen ist
auch, wo V2 produktiv laufen soll; davon hängt ab, wohin der Hermes-Export geliefert wird.

### 5. Klein: Kerntexte im Terminal

Die englischen Kerntexte sagen noch „your own wiki“:
- `config.no_home_wiki` in `spine/messages.py`;
- `docs/wiki.md` und `docs/sinks.md`;
- die README.

Die Freigabe-Vorschau (`spine/approval_view.py`) druckt „(waiting for the enrichment)“. In der App
erscheinen diese Stellen schon übersetzt; betroffen ist nur die Ausgabe im Terminal.

## Vormerken, nicht entschieden

- **htmx:** Es wird nur für ein einziges Polling gebraucht. Ersetzen, wenn das Frontend fertig ist
  (F25).
- **ruff C901:** sechs Funktionen sind noch zu komplex (load_config, _check_wikis, _cmd_delete,
  ingest_path, validate_page, _prepare_wiki).
- **Kleinigkeiten zur Übersicht** aus den Reviews, bewusst nicht umgesetzt:
  - „läuft“ ist nicht von „abgebrochen“ zu trennen; das bräuchte ein Lebenszeichen im Schema.
  - Die Bilanz des Einlesens steht nicht auf der Übersicht.
  - Chats je Quelle werden nicht gezählt.
