# Sprachen der Wikis und ein lesbarer Einstieg (W12): Entwurf

Status: **Freigegeben (2026-11-23).** Stand: v2/develop f1aad0a.

## 1. Warum

- **Sprache:** Manche Teams arbeiten intern auf Englisch und mit anderen auf Deutsch. Heute haben die mitgelieferten Vorlagen deutsche Überschriften, und
  `README.md`, die Jahreslisten, `_meta/review.md` und `SCHEMA.md` sind fest englisch.
  `language` steuert nur den Fließtext. Ein englisches Wiki hat also deutsche Überschriften, ein
  deutsches einen englischen Index.
- **Einstieg:** Wer ein Wiki in Git öffnet, landet auf der `README.md`. Sie listet heute alle
  Seiten bis drei Ebenen tief, jede mit Beschreibung, Chat-Zahl und Zeitraum (im Test-Wiki 78
  Seiten). Als Einstieg ist das unlesbar.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- **Was Menschen im Wiki lesen, folgt der Sprache des Wikis:** Themenseiten, `README.md`,
  `INDEX.md`, die Jahreslisten `chats/<Jahr>/README.md`.
- **Was Werkzeuge und Agenten lesen, bleibt Englisch:** `_meta/` (auch `review.md`),
  `SCHEMA.md`, `wiki-schema.toml`, die Köpfe (Front Matter) der Dateien, Dateinamen,
  Themen-Slugs. Die CLI bleibt Englisch, die App ist zweisprachig wie bisher.
- **Die Zusammenfassung hat eine Sprache je Instanz,** mit passenden Überschriften.
- **Deutsch und Englisch werden vollständig mitgeliefert.** Eine weitere Sprache ist eine weitere
  Paket-Datei, ohne Codeänderung.
- **In der App wählt man die Sprachen aus einer Liste**: einmal für die Zusammenfassung, einmal je
  Wiki.
- **Die `README.md` wird ein kurzer Einstieg,** der volle Index kommt nach `INDEX.md`.

**Nicht-Ziele (jetzt)**
- **Vorlagen in der App bearbeiten oder hochladen.** Eigene Vorlagen für den Aufbau bleiben
  Dateien, die man von Hand setzt (`chat_template`, `page_template`, wie heute).
- **Eine weitere Sprache in der App anlegen.** Eine dritte Sprache ist eine Datei (Abschnitt 5);
  die App bekommt dafür kein Hochladen.
- **Eigene Felder der Zusammenfassung** (etwa „besprochener Kunde“). Das ist ein eigener späterer
  Schritt. Kunden lassen sich vermutlich schon heute als Bereiche (`_meta/areas.txt`) abbilden;
  das wird eigens ausprobiert.
- **`_meta/`, `SCHEMA.md` und die CLI übersetzen.**

**Anti-Ziele (das wäre ein Fehlschlag, auch wenn es läuft)**
- **Zusammenfassungen je Wiki-Sprache.** Eine Zusammenfassung wird zum Original: Der Nutzer
  korrigiert sie von Hand, ergänzt sie und benutzt Fachbegriffe, die sich nicht 1:1 übersetzen
  lassen. Es gibt genau eine Zusammenfassung je Chat, in der Sprache ihres Autors. Ein Team-Wiki
  hat deshalb Chat-Dateien in mehreren Sprachen. Das ist gewollt.
- **Ein geteiltes Wiki bricht, weil jemand anderes eine Vorlage ändert.**
- **Spine vermischt im selben Wiki zwei Sprachen in dem, was es selbst erzeugt** (Seiten, Index,
  Jahreslisten), außer übergangsweise nach einem Sprachwechsel (Abschnitt 7).

## 3. Ansätze

- **A. Sprachpakete (gewählt).** Spine liefert je Sprache ein Paket mit allem, was Menschen im
  Wiki lesen. Die Sprache wählt man aus den vorhandenen Paketen. Den Aufbau ändert nur, wer eine
  Vorlagendatei von Hand setzt.
- **B. Vorlagen je Sprache, in der App bearbeitbar.** Eine Sprache ist ein Ordner mit Vorlagen,
  die man in der App kopiert und anpasst. Sprache und Aufbau hängen zusammen, die App braucht
  Editor, Prüfung und Fehlermeldungen für fünf Dateiarten.
- **C. Alles frei.** Jede Datei ist eine Vorlage, bearbeitbar in der App und im Wiki. Am
  flexibelsten und am teuersten. Ändert jemand im Team-Wiki eine Überschrift, ändern sich alle
  Seiten; eine kaputte Vorlage hält das Wiki an.

Gewählt ist A (Nutzer, 2026-11-23). Was den Nutzer und andere Nutzer trifft, ist die Sprache und
ein unlesbarer Index, nicht der Aufbau. B und C bauen für einen Fall, den es vielleicht nie gibt.
Die Zusammenfassung lässt sich ohnehin kaum umbauen: Ihre Abschnitte liefert die Anreicherung fest
(Entscheidungen, Verworfen, harte Fakten …).

## 4. Was entschieden ist

1. **Eine Sprache je Zusammenfassung, je Instanz.** Sie gilt für die Chat-Dateien im Home-Wiki und
   für alles, was Zusammenfassungen bekommt (auch Hindsight mit `content = "summary"`). Ein Ziel,
   das den ganzen Chat bekommt, bekommt ihn in der Sprache, in der er geführt wurde.
2. **Eine Sprache je Wiki.** Sie gilt für Themenseiten, `README.md`, `INDEX.md` und die
   Jahreslisten. Zwei Wikis derselben Instanz können verschiedene Sprachen haben.
3. **Chat-Dateien werden nicht übersetzt.** Jedes andere Wiki kopiert sie wie heute aus dem
   Home-Wiki, in der Sprache ihres Autors.
4. **Die Sprache wählt man aus einer Liste der vorhandenen Pakete,** kein freier Text mehr.
5. **`INDEX.md`** ist der Name des vollen Index (statt eines anderen Namens).
6. **Dateinamen bleiben in jeder Sprache gleich,** damit Links und Werkzeuge sie finden.

## 5. Sprachpakete

*Vorschlag (Entscheidung des Entwurfs):* Ein Paket ist ein Ordner `spine/wiki/lang/<id>/`, `<id>`
ein kurzer Slug (`de`, `en`). Er enthält:

- `pack.toml`:
  - `name`: der Name in der Auswahlliste, in der eigenen Sprache („Deutsch“, „English“);
  - `llm_language`: der Name der Sprache für die Prompts (`$language`: „German“, „English“);
  - die Texte, die Spine in Listen einsetzt: Zählungen mit Einzahl und Mehrzahl („1 Chat“,
    „7 Chats“), „keine“, „Zuletzt dazugekommen“ und Ähnliches. Welche Texte es genau sind, folgt
    aus den Vorlagen unten.
- Die Vorlagen `chat.md`, `page.md`, `readme.md`, `index.md`, `year.md` im heutigen
  Vorlagenformat (`$platzhalter`, `$$` für `$`).

Weitere Pakete liest Spine zusätzlich aus `languages/<id>/` im Konfigurationsordner der Instanz
(neben `spine.toml`). Ein Paket dort mit derselben `<id>` wie ein mitgeliefertes ersetzt es. Ein
unvollständiges oder ungültiges Paket ist ein Konfigurationsfehler, sobald es gewählt ist; eines,
das nicht gewählt ist, darf die anderen nicht stören, erscheint aber nicht in der Liste, und die
App nennt den Grund.

Gehören die Dateien in `languages/` zum Konfigurationsteil der Sicherung? Ja, wie jede Datei im
Konfigurationsordner außerhalb der Wiki-Ordner (Entscheidung 9 der Sicherung).

## 6. Konfiguration

- **`[enrich] language`** wird die `<id>` eines Pakets (`"de"`, `"en"`). Spine gibt dem Prompt
  dessen `llm_language` und nimmt dessen `chat.md` für die Chat-Dateien des Home-Wikis. Ein
  gesetztes `chat_template` geht vor (wie heute); die Sprache für den Prompt kommt dann trotzdem
  aus dem Paket.
- **`language` beim Wiki-`[[sink]]`** wird ebenfalls eine `<id>`. Fehlt es, gilt die Sprache der
  Zusammenfassung (wie heute). Das Paket liefert `page.md`, `readme.md`, `index.md`, `year.md`
  und `$language` für die Prompts der Seiten. Ein gesetztes `page_template` geht vor.
- **Ein unbekannter Wert** ist ein Konfigurationsfehler, der die vorhandenen `<id>` nennt.
- **Vor v1, ohne Übergang:** Ein heutiges `language = "German"` wird ein Fehler. Der Nutzer stellt
  es einmal **von Hand** in `spine.toml` um (an jeder Stelle, `[enrich]` und jedes Wiki); Spine
  liest den alten Wert nicht weiter. Die App braucht dafür keinen eigenen Weg: Sie speichert nur
  eine `spine.toml`, die als Ganzes lädt, und zeigt bis dahin den Konfigurationsfehler. Die Doku nennt
  das nicht als Migration (Projektregel), die Abschlussmeldung an den Nutzer schon.

## 7. Wann eine Änderung greift

- **Sprache der Zusammenfassung:** Der Wechsel gilt für neue Chats und für Chats, die wachsen.
  Bestehende Zusammenfassungen bleiben, wie sie sind: Es wird nichts neu erstellt und nichts neu
  geschickt. Das folgt aus dem Anti-Ziel „Die Zusammenfassung wird zum Original“, und es ist
  heute schon so: Die Sprache gehört nicht zum Fingerabdruck einer Anreicherung
  (`spine/enrich/store.py` `is_current`), und eine Chat-Datei wird nur bei geändertem Inhalt neu
  geschrieben (`WikiSink.upsert`). Wer trotzdem alles neu will, hat wie heute `spine enrich --all`
  und `spine sync --replay`; die App bietet das nicht an. Die App sagt beim Wechsel genau das:
  „Gilt für neue und wachsende Chats; bestehende Zusammenfassungen bleiben.“
- **Sprache eines Wikis:** `README.md`, `INDEX.md` und die Jahreslisten schreibt jeder Lauf neu,
  sie wechseln sofort. Die Überschriften der Seiten kommen aus der Vorlage und wechseln beim
  nächsten Lauf auf allen Seiten; der Fließtext einer Seite wechselt erst, wenn die Seite neu
  geschrieben wird. Bis dahin hat eine Seite Überschriften in der neuen und Text in der alten
  Sprache. `spine wiki regen --all` schreibt alle Seiten neu; die App sagt das beim Wechsel.
- **Ein Wiki mit `maintain_pages = false`** schreibt keine Seiten, keinen Index und keine
  Jahreslisten; seine Sprache wirkt nicht. Die App zeigt die Auswahl dort nicht oder gesperrt.

## 8. README und INDEX

**`README.md`, der Einstieg** (Skizze, deutsches Paket):

```
# Wiki „team-ada“

Stand 15.11.2026 · 372 Chats · 78 Themenseiten
→ Alle Seiten (INDEX.md) · Chats nach Jahr (chats/)

## Zuletzt dazugekommen
- Knowledge Pipeline Entwicklung · 15.11.2026
- Hindsight Datenbank-Schema · 11.11.2026

## ai
Claude Code · Hermes Agent · Hindsight · LiteLLM · llama.cpp · …

## homelab
…
```

- Je Bereich eine Zeile mit den Themen der obersten Ebene, als Links auf ihre Seiten, ohne
  Beschreibung und Zahlen. Ein Thema ohne Seite erscheint nicht.
- „Zuletzt dazugekommen“: die Themen mit Seite, deren neuester Chat am jüngsten ist, die
  neuesten zuerst, mit dem Datum dieses Chats. Wie viele, entscheidet der Builder (Abschnitt 10).
- Die Zahlen der Kopfzeile wie heute, nur verständlich benannt; „Kandidaten“ gehören nicht in den
  Einstieg.

**`INDEX.md` gehört Spine** wie die `README.md` an der Wurzel: Jeder Lauf schreibt sie neu, auch
wenn dort vorher eine von Hand lag (die alte steht in der Git-Historie). Sie kommt in die Liste der
erzeugten Dateien (`remote.py` `_GENERATED`). *Entscheidung des Entwurfs.*

**`INDEX.md`, der volle Index:** was die `README.md` heute ist (alle Themen als Baum, mit
Beschreibung, Chat-Zahl und Zeitraum, darunter die Kandidaten), in der Sprache des Wikis.

**Jahreslisten:** wie heute, in der Sprache des Wikis.

**Was ein Nutzer anpassen kann:** nichts davon in der App. Die Vorlagen `readme.md` und
`index.md` sind Teil des Pakets; wer sie ändern will, legt ein eigenes Paket an (Abschnitt 5).

## 9. App

- **Einstellungen → Verarbeitung:** Das Feld „Sprache“ wird eine Auswahl aus den Paketen (ihr
  `name`). Darunter steht, dass ein Wechsel für neue und wachsende Chats gilt und bestehende
  Zusammenfassungen bleiben (Abschnitt 7).
- **Einstellungen → Ziele, Wiki:** eine Auswahl „Sprache des Wikis“, Vorgabe „wie die
  Zusammenfassung“. Beim Wechsel sagt die App, was sofort wechselt und was erst nach
  `spine wiki regen --all`. Bei `maintain_pages = false` keine Auswahl (Abschnitt 7).
- Ein Paket, das Spine nicht lesen kann, erscheint nicht in der Liste; die App nennt es mit Grund.

## 10. Dem Builder überlassen

- Das genaue Format von `pack.toml` und die Liste der Texte darin.
- Die Platzhalter von `readme.md`, `index.md` und `year.md`. Die Listen (Bereichszeilen, Baum,
  Kandidaten, „Zuletzt dazugekommen“) rendert Spine und setzt sie als Ganzes ein, so wie
  `$sections` bei der Seite.
- Die Zahl der Einträge unter „Zuletzt dazugekommen“ (ein fester Wert ist in Ordnung; wird er
  einstellbar, dann beim Wiki-`[[sink]]`, nicht im Code verstreut).
- Wie Datumsangaben je Sprache aussehen (`15.11.2026` / `2026-11-15`).
- Was ausser `README.md` noch an `INDEX.md` angepasst werden muss: die Liste der erzeugten Dateien
  für Konfliktauflösung (`spine/wiki/remote.py`, `_GENERATED`), `SCHEMA.md`, die Prüfung des
  knowledge-proxy (`wiki-schema.toml`), Sicherung und Löschen, die Doku (`docs/wiki.md`).
- Die Tests, insbesondere dass kein deutsches oder englisches Wort mehr fest im Code der erzeugten
  Dateien für Menschen steht.
