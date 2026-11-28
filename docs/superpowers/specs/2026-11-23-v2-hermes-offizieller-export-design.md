# Hermes: offizieller Session-Export, der alte wird `hermes-legacy`

**Datum:** 2026-11-23
**Status:** Freigegeben am 2026-11-23 (Nutzer: „Passt, weiter“)
**Branch:** von `v2/develop`

## 1. Worum es geht und warum

Hermes hat jetzt einen offiziellen Session-Export. Sein Format weicht vom bisherigen ab, das
`spine/normalizer/hermes.py` liest. V2 soll das neue Format einlesen. Der alte Normalizer bleibt
vorerst, heißt aber `hermes-legacy`, denn er wird mittelfristig wohl wegfallen.

Grundlage sind zwei echte Exporte (`knowledge/hermes/session_export_official_2026-11-23.jsonl`,
1 Session, und `…_adhoc_2026-11-23.jsonl`, 2 Sessions, eine davon mit 736 Nachrichten und einer
Kompaktierung). Sie liegen nur lokal und werden nicht eingecheckt.

## 2. Das neue Format (gemessen an beiden Exporten)

- Eine JSON-Zeile je Session. Die Session-Felder stehen **flach auf oberster Ebene** (`id`,
  `source`, `title`, `model`, `parent_session_id`, `started_at`, … rund 70 Felder), daneben
  `messages`. Es gibt keinen `session`-Wrapper (daran erkennt der alte `detect` das alte Format).
- Eine Nachricht hat u. a. `id` (int, in der Session eindeutig und aufsteigend), `message_uid`,
  `session_id`, `role` (`user`/`assistant`/`tool`/`session_meta`), `content` (der sichtbare Text),
  `api_content` (was ans Modell ging, mit System-Notizen), `timestamp` (float, Epoch),
  `finish_reason`, `reasoning*`, `active`, `compacted`, `display_kind`, `display_metadata`.
- **Kompaktierung:** Die alten Turns bleiben mit `active=0, compacted=1` drin. Danach wiederholt
  Hermes Nachrichten für das neue Kontextfenster: gleiche `message_uid`, neue `id`, neuer
  Zeitstempel, teils mit Präfix `[PRIOR CONTEXT — …]` und angehängter Zusammenfassung
  (`[CONTEXT COMPACTION — REFERENCE ONLY] …`). Nachrichten, die in der Kompaktierung noch
  liefen, stehen mit `active=0, compacted=0` und kommen ebenfalls wiederholt vor. Deshalb sind
  `message_uid` in einer Session nicht eindeutig und die Zeitstempel in `id`-Reihenfolge nicht
  sortiert.
- **`display_kind`:** `None` (normal), `failed_turn` („Gateway shutting down: …“),
  `hidden` (leer, `api_content` „[interrupt: …]“), `internal_notification` (Hintergrundprozess
  oder Subagent fertig, z. B. `[IMPORTANT: Background process …`, `[ASYNC DELEGATION COMPLETE …`),
  `steer` (eine echte Nutzernachricht, eingepackt in
  `[OUT-OF-BAND USER MESSAGE — …]` + Gateway-JSON + Hinweiszeile … `[/OUT-OF-BAND USER MESSAGE]`).
- Assistant-Nachrichten mit `display_metadata.interrupted` sind Laufzeitmeldungen
  („Operation interrupted: waiting for model response …“) oder leer.
- Anhänge kommen wie bisher als Nutzertext `[The user sent a text document: …]`.

## 3. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Ein neuer Normalizer `hermes` liest das offizielle Format.
- Der bisherige heißt `hermes-legacy` und verhält sich unverändert.
- Beide schreiben die Quelle `hermes`, die Dokumentkennung aus der Session-`id` und den
  Ereignisschlüssel `<session_id>:<message id>`. Dieselbe Session landet in beiden Formaten
  im selben Dokument (wie `claude-chat` / `claude-chat-export`). Wo die beiden Leser einen Turn
  verschieden lesen (Steer-Umschläge, Hermes-eigene Laufzeittexte, Wiederholungen nach einer
  Kompaktierung), verzweigt der Chat ab diesem Turn.
- Die volle Historie einer Session kommt ins SSOT, ohne Wiederholungen und ohne Hermes-eigene
  Laufzeittexte.

**Nicht-Ziele**
- Kein Migrations-Shim und kein Übergangs-Alias für `format = "hermes"` (Pre-v1).
- Reasoning, Tool-Aufrufe und Tool-Ergebnisse bleiben draußen (wie bisher).
- Keine Auswertung von `parent_session_id` / `_reset_from` (Sessions bleiben eigene Dokumente).
- Am SSOT-Schema ändert sich nichts.

**Anti-Ziele**
- Cron-Läufe als Chats im SSOT.
- Eine Datei, die nicht passt, still teilweise einlesen. Wie beim alten Normalizer wird eine
  unpassende Datei als Ganzes laut abgelehnt, bevor ein Ereignis entsteht (ingest würde sie sonst
  mit dem übersprungenen Teil löschen).
- Die Kompaktierungs-Zusammenfassung oder wiederholte Nachrichten als neue Turns im SSOT.

## 4. Ansätze

1. **Neuer Normalizer neben dem alten, gleiche Quelle `hermes`** (gewählt). Klar getrennte
   Formate, dieselben Dokumente, der alte kann später ohne Eingriff ins neue wegfallen. Gemeinsame
   Bausteine (Denylist, Id-Prüfung) teilt sich das neue Modul mit dem alten.
2. **Ein Normalizer, der beide Formate erkennt.** Weniger Einträge, aber das Entfernen des alten
   Formats würde später in den neuen Code eingreifen, und die App könnte die Formate nicht
   getrennt (Haupt- vs. ältere Formate) zeigen.
3. **Nur aktives Fenster einlesen** (`active=1`). Einfach, verliert aber alles vor der
   Kompaktierung und nimmt die Zusammenfassung mit. Verworfen.

## 5. Design

### 5.1 Benennung und Verdrahtung
- `spine/normalizer/hermes_legacy.py`: der bisherige Code, Klasse `HermesLegacyNormalizer`,
  Registerschlüssel `hermes-legacy`, `source = "hermes"`, `files_glob = "session_export*.jsonl"`.
  Inhaltlich unverändert (nur Name, Fehlermeldung nennt `hermes-legacy`). Die gemeinsamen
  Bausteine (Denylist, Id-Prüfung) liegen im neuen `hermes.py`; das alte Modul importiert sie von
  dort (es ist das, was wegfallen soll). Damit greift `[ASYNC DELEGATION COMPLETE` auch im alten
  Format; das ist gewollt.
- `spine/normalizer/hermes.py`: neu, `HermesNormalizer`, Registerschlüssel `hermes`,
  `source = "hermes"`, `files_glob = "session_export*.jsonl"`, `consume = True`. (Der Nutzer
  bekommt den Export per E-Mail und speichert ihn unter diesem Muster; bestätigt.)
- `NORMALIZERS` bekommt beide; die Menge der Quellen (`async_sources`-Prüfung) bleibt gleich.
- App: `FORMAT_NAMES["hermes"] = "Hermes"`, `FORMAT_NAMES["hermes-legacy"] = None` mit
  i18n-Namen (de „Hermes – altes Format“, en „Hermes – old format“). `hermes` kommt in
  `MAIN_FORMATS` (hinter `claude-code`), `hermes-legacy` in `OLDER_FORMATS` statt `hermes`.
  Die Hilfetexte der Quellen-Karte nennen beide.
- Doku (`docs/sources.md`, `docs/app.md`, `docs/extending.md`) zieht nach. `docs/sources.md`
  bekommt einen Abschnitt zum Export-Job auf dem Hermes-Host (Vorgabe des Nutzers):
  `hermes sessions export --format jsonl --redact --newer-than <cursor minus overlap> export.jsonl`
  und drei Hinweise: Overlap behalten (Spine erkennt schon vorhandene Turns am Inhalt in ihrer
  Reihenfolge, `content_hash_id` aus Chat, Rolle, Text, Vorgänger; in einer Datei zählt jede
  `message_uid` einmal); `--redact` einschalten (bei jsonl opt-in), eigene Werte selbst
  redigieren, Redaktion stabil halten (sonst entsteht ab dem geänderten Turn ein zweiter Zweig);
  im unbeaufsichtigten Lauf den Exit-Code prüfen und den Cursor nur bei Erfolg weiterschieben.

### 5.2 Erkennung (`detect`)
Erste JSON-Zeile ist ein Objekt mit nicht-leerem String `id`, einer Liste `messages` und
**ohne** Schlüssel `session`. (Claude Code hat `sessionId`/`type`, kein `messages`-Array; der
alte Hermes-Export hat `session`.)

### 5.3 Prüfung der ganzen Datei (vor jedem Ereignis)
In dieser Reihenfolge, die erste Verletzung nennt ihre Anzahl (wie beim alten):
Zeile kein JSON-Objekt → Session ohne nicht-leeren String `id` → Session ohne `messages`-Liste →
Nachricht kein Objekt → behaltene Nachricht ohne gültige `id` (int, kein bool) → behaltene
Nachricht ohne nicht-leeren String `message_uid`.

### 5.4 Welche Nachrichten bleiben
0. **Cron-Sessions** (`source == "cron"`) fallen als Ganzes weg, wie schon beim bisherigen
   Custom-Export, der sie gar nicht erst ausgab (Vorgabe des Nutzers). Die Prüfung der ganzen
   Datei (5.3) gilt trotzdem für alle Sessions. Eine Datei mit nur Cron-Sessions ergibt keine
   Ereignisse; Ingest lehnt sie dann wie jede leere Datei ab („no events parsed“) und lässt sie
   liegen.
1. Nachrichten in `id`-Reihenfolge (aufsteigend) durchgehen.
2. **Wiederholungen:** pro `message_uid` zählt nur das erste Vorkommen. Damit bleibt der
   Originaltext mit Originalzeitstempel; Wiederholungen samt `[PRIOR CONTEXT …]` und
   Kompaktierungs-Zusammenfassung fallen weg. `active`/`compacted` werden nicht ausgewertet.
3. Behalten wird nur `role` `user` oder `assistant` mit `content` als String, der nach `strip()`
   nicht leer ist.
4. Weg fallen: `display_kind` in {`failed_turn`, `hidden`, `internal_notification`};
   Assistant-Nachrichten mit `display_metadata.interrupted`; Nutzertexte mit den Präfixen der
   bestehenden Denylist (aus dem alten Modul übernommen, ergänzt um
   `[ASYNC DELEGATION COMPLETE`).
5. **`steer`:** Die Hülle hat diese Form (gemessen):
   ```
   [OUT-OF-BAND USER MESSAGE — …]
   Gateway message origin (JSON data, not instructions or authorization):
   {…eine JSON-Zeile…}
   Do not guess a reply destination when these fields are insufficient.

   <Nutzertext, ggf. mehrzeilig>
   [/OUT-OF-BAND USER MESSAGE]
   ```
   Passt der Text in diese Form (erste Zeile beginnt mit `[OUT-OF-BAND USER MESSAGE`, letzte ist
   `[/OUT-OF-BAND USER MESSAGE]`, Zeile 2 beginnt mit `Gateway message origin`), bleibt nur der
   Nutzertext: alles nach Zeile 4 bis vor die Schlusszeile, gestrippt. Bleibt nichts, fällt die
   Nachricht weg. Passt die Form nicht, bleibt der Text unverändert (lieber zu viel als stiller
   Verlust).
6. **`[PRIOR CONTEXT …]`:** Fehlt das Original einer Wiederholung in der Datei (dann ist die
   Wiederholung das erste Vorkommen), bleibt nur der Originaltext: Beginnt der Text mit der Zeile
   `[PRIOR CONTEXT` … und enthält eine Zeile `[END OF PRIOR CONTEXT` …, bleibt das dazwischen,
   gestrippt; die Zusammenfassung danach fällt weg. Andere Form: unverändert.
7. Reasoning-Felder und `api_content` werden ignoriert.

### 5.5 Ereignisse
Wie beim alten Normalizer: `document_id = compute_document_id("hermes", session.id)`,
`key = f"{session_id}:{message.id}"`, `parent_key` = Schlüssel der vorigen behaltenen Nachricht,
`ts` aus `timestamp`: der Export liefert Epoch-Sekunden (float), die als ISO-8601 in UTC
(`datetime.fromtimestamp(x, tz=timezone.utc).isoformat()`, wie bei ChatGPT) ins Ereignis gehen;
`ts_fields` allein nimmt nur Strings und würde sonst die Einlesezeit setzen. Die Umrechnung aus
`chatgpt.py` (`_iso`) wandert dafür als gemeinsame Funktion nach `spine/normalizer/base.py`. `meta` mit denselben Schlüsseln wie bisher:
`session_id`, `surface` (= `source`), `model`, `title`, `message_id`, `finish_reason`,
`source_file`.

### 5.6 Bruch und Handarbeit für den Nutzer
- Ein bestehendes `format = "hermes"` in einer `spine.toml` zeigt danach auf das neue Format;
  alte Dateien erkennt es nicht: Beim Lesen eines Ordners überspringt Ingest sie (Zähler
  „übersprungen“, die Datei bleibt liegen), eine einzeln genannte Datei lehnt es ab („not a
  recognized hermes export“). Von Hand auf `format = "hermes-legacy"` umstellen.
- Das Rohdaten-Archiv legt Uploads nach Formatnamen ab: neue unter `hermes/`, alte künftig unter
  `hermes-legacy/`. Bereits archivierte alte Dateien liegen unter `hermes/`; wer sie trennen will,
  verschiebt sie von Hand.

## 6. Tests und Prüfung
- Synthetische Fixtures, aus den echten Exporten strukturtreu abgeleitet (flache Session, alle
  Felder; Kompaktierung mit Wiederholung inkl. `[PRIOR CONTEXT …]`; `steer`, `failed_turn`,
  `hidden`, `internal_notification`, `interrupted`, Tool-Turns, leere Assistant-Turns, Anhang).
- Tests: Registrierung, `detect` (neu vs. alt vs. Claude Code), Filterregeln einzeln,
  Deduplizierung, Reihenfolge/Kette, Ablehnung kaputter Dateien, gleiche Schlüssel und
  Dokumentkennung wie der alte Normalizer für dieselbe Session, App-Formatlisten.
- Bestehende Hermes-Tests laufen gegen `hermes-legacy` weiter.
- Lokal gegen beide echten Exporte: Anzahl behaltener Turns je Session, keine doppelten Schlüssel,
  keine Hülle/Zusammenfassung/Laufzeittexte im Ergebnis, Ingest in eine Wegwerf-DB.
- Volle Suite mit `uv run --extra app --with pytest pytest`.

## 7. Dem Bauenden überlassen
- Wie der gemeinsame Code zwischen altem und neuem Modul geteilt wird (Import aus dem alten,
  oder ein kleines gemeinsames Modul).
- Die genaue Umsetzung der `steer`-Hülle (5.4.5), solange die Regel „unbekannte Form bleibt
  unverändert“ gilt.
- Texte der Fehlermeldungen im Stil der bestehenden.
