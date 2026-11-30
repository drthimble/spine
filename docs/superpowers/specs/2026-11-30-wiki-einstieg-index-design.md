# Wiki-Einstieg über INDEX.md (Spine und Thalamus): Design, Stand 2026-11-30

Folgt auf `2026-11-30-source-routing-design.md` (Plan 23, gebaut). Gleiches Dokument in beiden Repos
(`thalamus` und `spine`, je `docs/superpowers/specs/`).

## Anlass

Plan 23 lässt Thalamus jedem Client eine Reihenfolge über seine Quellen vorschlagen; bei Wikis steht `<wiki>_list`
vorn. Gemessen am echten `spine_wiki_full` (1043 Seiten, davon 969 Chats, 66 Themenseiten):

| Abruf | Größe |
|---|---|
| `_list` ohne Filter | 158 KB (mit den neuen Feldern aus Plan 23: 196 KB) |
| `_list` mit `type=topic` | 8 KB (neu: 22 KB) |
| `INDEX.md` ganz | 49 KB, davon Themen 15 KB, Kandidaten 34 KB |

Ein ungefiltertes `_list` kostet so viel wie ein Hindsight-`explore` und macht den Vorteil „Wiki zuerst“ zunichte.
Den passenden Filter (`type=topic`) kann Thalamus nicht generisch empfehlen: `topic` ist ein Spine-Begriff. Eine
Abfrage, die je nach Seitenzahl anders antwortet, ist verworfen (für Nutzer unübersichtlich).

## Ziel und Begründung

Der Einstieg in ein Wiki ist seine Indexseite: `INDEX.md`, sonst `README.md`, sonst die Liste. Wer das Wiki
erzeugt, weiß, was ein Einstieg ist (Spine kennt seine Themen und Lücken); Thalamus kennt nur Dateien und
Seitenköpfe. Die INDEX.md war von Anfang an als Ausgangspunkt für Agenten gedacht. Sie ist kompakter (Markdown,
gruppiert, Unterthemen eingerückt) und auch ohne Thalamus nutzbar. Die Liste bleibt der generische Rückfall.

## Ziele, Nicht-Ziele

- Ziel (Spine): Jede Themenzeile der INDEX.md zeigt, ob ihre Seite aktuell ist.
- Ziel (Spine): Die INDEX.md bleibt klein; der lange Kandidaten-Schwanz zieht aus.
- Ziel (Thalamus): Die erzeugte Reihenfolge nennt pro Wiki dessen Indexseite als ersten Schritt, mit dem echten
  Dateinamen, nur wenn es sie gibt.
- Nicht-Ziel: ein gemeinsames, von Thalamus erzeugtes INDEX-Format (Idee A der Wiki-Index-Notizen vom 23.11.);
  bleibt offen.
- Nicht-Ziel: Änderungen an README.md von Spine oder an der handgeschriebenen README der Facts-Wiki.
- Anti-Ziel: Eine Indexseite, die einen Agenten auf eine veraltete Seite schickt, ohne dass er es sehen kann.

## Ansätze

1. **INDEX.md als Einstieg, von Spine um Aktualität ergänzt, Thalamus verweist darauf (gewählt).**
2. `_list type=topic` als Einstieg: gleicher Inhalt, aber 22 KB JSON flach statt 15 KB gruppiert, und der Filterwert
   ist wikispezifisch. Verworfen als Einstieg, bleibt als Rückfall.
3. `_list` ohne Filter fasst große Wikis zu Ordnern und Typen zusammen. Verworfen: Antwort hängt von der Seitenzahl ab.

## Design: Spine

### Themenzeile (`spine/wiki/report.py`, `_page_line`)

Heute: `- [Titel](pfad) — Beschreibung · 5 Chats · 29.07.2026 – 27.08.2026[ · ruht]`

Neu, nur für eine Seite, die es gibt (`PageStatus.linkable`), angehängt:
- ` · Seite vom 28.11.2026`: `PageStatus.regenerated`, im Datumsformat der Sprache; fehlt ohne Datum.
- ` · 3 Chats fehlen`: `PageStatus.behind` (Chats, die in die Seite gehören, aber noch nicht drin sind); nur wenn > 0.

Das Ende des Zeitraums (Datum des neuesten Chats) bleibt das Inhaltsdatum. Zusammen sieht ein Agent: Inhalt bis
27.08., Seite vom 28.11. neu geschrieben, nichts fehlt — oder eben, dass Chats fehlen. Beide Werte sind Daten von
Seiten, kein heutiges Datum: ein unveränderter Lauf schreibt weiterhin dieselben Bytes.

Die Wörter kommen aus dem Sprachpaket (zwei neue Einträge, z. B. `page_from` und `missing` mit Zählform wie
`count`). Ein eigenes Sprachpaket ohne diese Einträge muss weiter funktionieren (Rückfall auf das ausgelieferte
Paket derselben Sprache oder Englisch) und darf nicht als kaputt gelten.

### Kandidaten (`render_index`, `lang/*/index.md`)

- Die Kandidaten mit mindestens `vocabulary_chats` Chats bleiben in der INDEX.md (eine Zeile, Lücken mit Gewicht).
- Die übrigen (heute 1012 mit einem Chat, 34 KB) ziehen in eine neue erzeugte Datei `_meta/candidates.md`; die
  INDEX.md nennt nur ihre Zahl und verlinkt die Datei.
- Ausgelieferte Pakete: `index.md` ohne `$fewer`, mit Link auf `_meta/candidates.md`. `$fewer` und `$fewer_count`
  bleiben gültige Platzhalter, damit eigene Pakete nicht brechen.
- `_meta/candidates.md` ist wie `review.md` englisch und ohne heutiges Datum; sie steht in der Liste der erzeugten
  Dateien (Konflikt: Spine gewinnt) und in `WIKI_PATHS`, wo nötig.

Erwartete Größe danach: INDEX.md etwa 17–19 KB.

## Design: Thalamus

- Die Wiki-Quelle merkt sich bei jedem Laden des Index ihre Einstiegsseite: `INDEX.md`, wenn vorhanden, sonst
  `README.md`, sonst keine (gleiche Dateien, die `is_index` schon als Indexseiten kennt). Attribut `entry_page:
  str | None`; der Guard reicht Attribute durch.
- `Route` bekommt `entry: str | None`; `Stand.routes` liest `entry_page`, falls die Quelle eins hat.
- Wiki-Zeile in „How to choose“, wenn `entry` gesetzt ist und die Quelle `<name>_read` anbietet, als erster Hinweis:
  `<name>_read '<entry>' to see what the wiki holds and how recent it is`. Danach wie bisher. Der Hinweis zu
  `<name>_list` lautet allgemein `<name>_list to list pages (narrow with prefix or type)`, weil ein ungefiltertes
  `_list` bei großen Wikis teuer ist.
- Ohne Indexseite bleibt `_list` der erste Hinweis.
- `_list` aus Plan 23 bleibt mit allen Feldern: für Wikis ohne Index ist die Beschreibung der Einstieg.

## Dem Bauenden überlassen

Genaue Wörter im Sprachpaket (de/en), Formulierung der Thalamus-Hinweise, wann `entry_page` aktualisiert wird (nach
jedem erfolgreichen Abgleich genügt), Tests. Doku: Spine `docs/wiki-pages.md` (Sprachpaket, Platzhalter),
`docs/wiki-files.md` (neue Datei); Thalamus `docs/tools.md`.

## Reihenfolge und Messen

Spine und Thalamus sind unabhängig baubar; Thalamus verweist schon auf die heutige INDEX.md, die Aktualitätsfelder
kommen mit Spine dazu. Danach misst `scripts/probe_routing.py` (Thalamus) vorher/nachher; eine Hermes-Runde mit
den fünf Fragen prüft, ob der erste Aufruf jetzt die Indexseite ist.

Grenze: Der WoW-Fehlgriff der Testrunde wird dadurch nicht behoben. `gaming/wow-wotlk` hat `behind: 0`; die neueren
Playerbots-Chats sind einem anderen der vier WoW-Themen zugeordnet. Die INDEX.md zeigt die vier Seiten nebeneinander
mit ihren Zeiträumen (bis 27.08. gegen bis 03.09.), das hilft einem aufmerksamen Agenten; die eigentliche Ursache,
doppelte Themen, ist ein eigenes Spine-Thema.
