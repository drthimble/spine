# Übersicht und Lauf-Panel nachvollziehbar machen: Vorschlag

Status: **Freigegeben (2026-11-19).** Stand: v2/develop 392c4ea. Anlass: „home: 2 wartet“ war nicht zu deuten. Regel des
Nutzers: **Eine Übersicht muss nachvollziehbar sein.** Daraus folgt:

- Jede Zahl sagt, *was* sie zählt.
- Alles Zurückgehaltene, Gescheiterte oder Offene sagt *warum*.
- Kein interner Jargon.
- Zwei verschiedene Zählungen teilen sich kein Verb.

Das vollständige Inventar mit 93 Elementen, jeweils was sie zählen, welches Problem sie haben und
welcher Text vorgeschlagen wird, steht in
[`2026-11-19-uebersicht-inventar.md`](2026-11-19-uebersicht-inventar.md). Hier ist das Ergebnis,
nach Entscheidungen gruppiert.

## 1. Ein Wort je Bedeutung (Entscheidung 1)

Heute steht „wartet/warten“ für drei verschiedene Dinge, „offen“ für zwei. Für die Zusammenfassung
gibt es zwei Wörter: „angereichert“ und „Zusammenfassung“.

| Bedeutung | heute | neu |
|---|---|---|
| ein Chat bekam in diesem Lauf seine Zusammenfassung | „angereichert“ | „zusammengefasst“ |
| ein Chat hat noch keine aktuelle Zusammenfassung | „offen“, „wartet noch auf den nächsten Klick“ | „noch nicht zusammengefasst“ |
| ein Ziel gibt einen Chat noch nicht heraus | „wartet“ | „zurückgehalten“ + Grund |
| eine Freigabe steht aus | „wartet auf Freigabe“, „offen“, „offene Freigaben“ | „Freigabe offen“ |
| eine Zusammenfassung scheiterte | „gescheitert“, sonst unsichtbar | „nicht zusammengefasst (Fehler)“ |
| eine Übertragung scheiterte | „{n} Fehler“ | „nicht übertragen (Fehler)“ |

## 2. Die Karte „Letzter Lauf“

Vorher (Beispiel vom 18.11.):
```
Letzter Lauf
run
18. November 2026, 10:04
ohne Fehler
5 angereichert, 84 offen
home: 2 wartet
my-test-wiki: 2 wartet
test-install: 2 wartet
```
Nachher:
```
Letzter Lauf
Aktualisierung · gestartet 18. November 2026, 10:04 · Dauer 1 min
fertig, ohne Fehler
5 Chats zusammengefasst · 84 noch nicht zusammengefasst, die nächsten 5 beim nächsten Klick
Home-Wiki home: 2 Chats zurückgehalten, noch ohne Zusammenfassung
my-test-wiki (Wiki): 2 Chats zurückgehalten, noch ohne Zusammenfassung
test-install (Hindsight): 2 Chats zurückgehalten, noch ohne Zusammenfassung
▸ Was heißt das?
```
- **Befehl statt Jargon:** Statt des rohen Befehls („run“, „wiki“, „sync“) steht, was passiert
  ist: Aktualisierung, Wiki-Änderung, Übertragen usw.
- **Zustand:** Die Zustandswörter sind in Übersicht und Lauf-Panel dieselben: „fertig, ohne
  Fehler“, „fertig, mit Warnungen“, „fertig, mit Fehlern“, „abgebrochen“, „läuft“ und „nicht
  beendet (läuft im Terminal oder wurde abgebrochen)“. Heute heißt derselbe Lauf auf der Übersicht
  „mit Meldungen“, im Panel „fertig, mit Fehlern (rc 2)“.
- **Zurückgehalten:** Jede Zeile nennt den Grund. Es gibt genau zwei: „noch ohne Zusammenfassung“
  oder „noch nicht im Home-Wiki“. Ein Chat, auf den beides zutrifft, zählt in beiden Zeilen.
- **Was jetzt unsichtbar ist, wird gezeigt:**
  - gescheiterte Zusammenfassungen, mit Chat und Grund;
  - gescheiterte Übertragungen je Ziel, mit Grund;
  - Chats, die nur auf eine Freigabe warten (heute „nichts Neues“);
  - die Texte der Warnungen (heute nur „{n} Warnungen“).

  Gründe stehen aufklappbar, nicht nur beim Darüberfahren.
- **„Was heißt das?“** ist ein kurzer Hilfetext, den die Übersicht heute nicht hat:
  - was ein Klick tut (einlesen, bis zu N Chats zusammenfassen, übertragen);
  - dass „noch nicht zusammengefasst“ auch veraltete Zusammenfassungen meint, die die Ziele schon
    in alter Fassung haben;
  - was „zurückgehalten“ heißt.

## 3. Kacheln, Quellen, Ziele

- „Chats“ wird „Chats in der Datenbank“.
- „+{n} diese Woche“ wird „{n} davon mit neuen Nachrichten in den letzten 7 Tagen“. Gezählt
  werden aktive Chats, nicht neue, und es geht um gleitende 7 Tage, nicht die Kalenderwoche.
- „{n} warten auf Freigabe“ wird „{n} Freigaben offen“. Bei 0 entfällt die Zeile.
- „Themen mit Seite“ wird „Themenseiten im Wiki „{name}““. Ein „–“ bekommt seinen Grund.
- Bei den Zielen:
  - Das Home-Wiki bekommt den Chip „Home-Wiki“.
  - Die Chips sagen, was das Ziel tut: „veröffentlicht direkt in main“, „erhält Zusammenfassungen“,
    „nennt den Autor“.
  - „nur freigegebene · 3 offen“ wird „nur freigegebene · 3 Freigaben offen“.
- Bei den Quellen: „fehlt“ wird „Datei oder Ordner fehlt – wird nicht eingelesen“.
- Ein gesperrter „Jetzt aktualisieren“ sagt per Titel, warum.

## 4. Lauf-Panel

- Die Überschrift heißt „Aktualisierung“ statt „Jetzt aktualisieren“.
- „5 von 89 angereichert“ wird „5 von 89 Chats zusammengefasst, die eine neue Zusammenfassung
  brauchten“.
- „1 gescheitert“ wird „1 Chat nicht zusammengefasst (Fehler)“, mit dem Grund.
- Der Satz unter dem Lauf nennt den Zusammenhang: „84 Chats sind noch nicht zusammengefasst. Der
  nächste Klick fasst bis zu 5 weitere zusammen; bis dahin halten Ziele, die Zusammenfassungen
  brauchen, sie zurück.“
- Die Zähler in den Abschnitten bekommen ihr Substantiv: „3 von 7 Chats“, „12 von 40 Dateien“.
- Der Balken beim Zusammenfassen läuft heute über alle Chats und wird bei „Chats je
  Aktualisierung“ nie voll. Er soll über die Chats laufen, die dieser Klick wirklich zusammenfasst.
- „rc 2“ steht nur noch im Titel des Zustands, nicht im Text.

## 5. Was der Kern dafür liefern muss

1. **Grund je Zurückhalten:** `SyncSummary` zählt die Chats je Vorbedingung (`n_waiting`:
   `{"enrichment": n, "home wiki": m}`) und schreibt das immer ins Laufprotokoll. Heute gibt es
   nur `n_deferred` und einen englischen Warntext, und den nur, wenn das Ziel gar nichts übertragen
   hat.
2. **Gründe sichtbar machen:** Die Gründe gescheiterter Chats (`enrich.failed`, `sinks[…].failed`)
   und die Warnungen liegen schon im Protokoll. Die App muss sie lesen und, wo sie noch englischer
   Freitext sind, codieren, damit sie übersetzt erscheinen.
3. **Fortschritt beim Zusammenfassen:** Der Zähler `[i/n]` soll über die Chats laufen, die dieser
   Lauf wirklich sendet.
4. **Kleinigkeiten:**
   - „Chats je Aktualisierung“ an Vorlage und Panel durchreichen;
   - der Name des Wikis bei „Themenseiten“ und beim fehlenden Home-Wiki;
   - `home` in `SinkInfo`.

**Ältere Laufeinträge** haben die neuen Zähler nicht. Für sie zeigt die Übersicht „2 Chats
zurückgehalten“ ohne Grund und keine Fehlerliste. Das gibt sich mit dem nächsten Lauf; eine
Migration braucht es nicht.

## 6. Bewusst nicht jetzt

- **„läuft“ von „abgebrochen“ trennen:** Dafür bräuchte ein Lauf ein Lebenszeichen in `runs`, also
  eine Schemafrage. Bis dahin steht ehrlich „nicht beendet (läuft im Terminal oder wurde
  abgebrochen)“.
- **Ergebnis des Einlesens auf der Übersicht** („12 neue Nachrichten eingelesen“): `n_new` zählt
  Nachrichten, nicht Chats. Das ist ein eigener Schritt.
- **Chats je Quelle** auf der Quellen-Karte: Die Zuordnung von Quelle zu Eintrag fehlt.
- **Freigaben als verschiedene Chats statt je Ziel zählen:** Heute zählt ein Chat bei zwei Zielen
  doppelt. Mit „Freigaben offen“ stimmt das Wort wieder.

## Entscheidungen (Nutzer, 2026-11-19)

1. **Wörter:** wie in Abschnitt 1.
2. **Umfang:** Abschnitte 2 bis 5 zusammen in einem Schritt.
3. **Englische Texte:** werden mitgezogen, mit derselben Logik in en.toml.
