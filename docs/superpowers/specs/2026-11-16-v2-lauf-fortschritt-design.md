# Lauf-Fortschritt in der App (Befund 37, erster Teil): Entwurf

Kurzer Entwurf, vom Nutzer am 2026-11-16 freigegeben („Ja, so bauen“).

## Absicht

Ein Nutzer sieht während eines Laufs, wie weit er ist, statt durch die englische Ausgabe des
Kerns zu lesen. Die Ausgabe selbst ist eingeklappt. Der Balken muss nicht genau sein, er soll vor
allem Fortschritt zeigen. Er darf mehrfach neu beginnen, etwa „Chat 1/200 in die Wiki“, danach
„1/200 in Hindsight“, wenn das die Umsetzung wesentlich einfacher macht (Wunsch des Nutzers).

**Nicht jetzt:** deutsche Hinweise zu den Warnungen eines Laufs (zweiter Teil von Befund 37).
Englisch in der Ausgabe bleibt. **Anti-Ziel:** keine aufwendige Umsetzung, keine Änderung am
Kern.

## Ansätze

- **A (gewählt): Die App liest die Zeilen, die der Kern schon schreibt.** `spine run` schreibt
  Abschnittszeilen (`--- enrich ---`, `--- sync ---`, bei mehreren Zielen `--- sink: <name> ---`)
  und je Chat eine Zählerzeile (`[i/n] <id> -> enriched …`, `[i/n] <id> -> FAILED: …`,
  `[i/n] <id> -> k items`; `spine/cli.py`, die Tests des Kerns halten die Formen fest). Die App
  merkt sich je Schritt den letzten Abschnitt und den letzten Zähler danach. Keine Änderung am
  Kern; ändert sich eine Form, zeigt der Balken nur keine Zahl mehr.
- B: Der Kern schreibt den Fortschritt strukturiert (eine Datei, JSON-Zeilen). Genauer, braucht
  aber Änderungen am Kern und an seinen Tests, für einen Balken, der nicht genau sein muss.
- C: Fortschritt aus den Lauf-Einträgen der Datenbank. Die gibt es erst am Ende eines Schritts,
  also nur von Portion zu Portion; das zeigt die Zeile „x von y angereichert“ schon heute.

## Verhalten

- **Erfassen:** Jede Zeile eines Schritts, sobald sie ankommt (nicht aus den letzten 200 Zeilen
  im Nachhinein: ein Abschnitt mit vielen Chats schöbe seine Abschnittszeile hinaus). Zu Beginn
  jedes Schritts von vorn. Abschnittszeile: die ganze Zeile `--- <text> ---`; sie setzt den
  Abschnitt und löscht den Zähler. Zählerzeile: beginnt mit `[<i>/<n>] ` (Ziffern); die Zeilen
  des Einlesens (`  [<quelle>] <pfad>: …`) sind keine.
- **Beschriftung (deutsch):** `enrich` → „Zusammenfassungen“, `sync` → „Übertragen“,
  `sink: <name>` → „Übertragen nach <name>“, ein anderer Abschnitt so, wie er ist. Vor dem ersten
  Abschnitt eines Schritts `run` oder `ingest`: „Quellen einlesen“; bei anderen Schritten (Prüfen,
  Arbeitskopie anlegen, Freigeben, Ablehnen) keine Beschriftung.
- **Balken:** nur solange der Job läuft, über der Ausgabe. Mit Zähler ein Balken mit Wert,
  daneben „<Beschriftung>: i von n“; ohne Zähler ein laufender Balken ohne Wert (natives
  `<progress>` ohne `value`), daneben die Beschriftung, falls es eine gibt. Beim Bauen der
  Wiki-Seiten nach den Chats eines Ziels bleibt der Balken voll stehen (keine Zählerzeile); das
  ist in Ordnung.
- **Ausgabe:** in einem eingeklappten Bereich „Ausgabe“ (`<details>`). Öffnet der Nutzer ihn,
  bleibt er offen, auch wenn htmx das Feld jede Sekunde neu holt (wenige Zeilen in `app.js`; ohne
  JavaScript klappt er nach jedem Neuladen wieder ein). Nach dem Ende (die Seite lädt neu):
  eingeklappt, wenn der Job fertig ist ohne Fehler; offen bei Fehlern (rc ≠ 0) oder Abbruch,
  damit die Meldungen zu sehen sind. „Kopieren“ bleibt im Kopf der Karte und kopiert die Ausgabe
  auch eingeklappt. Die Hinweise unter der Ausgabe bleiben außerhalb des eingeklappten Bereichs.
- **Bleibt:** die Zeile „x von y angereichert · k gescheitert“ über alle Portionen, „Anhalten“,
  „Abbrechen“, der Zustand im Kopf.

## Entscheidungen von mir

- Nachtrag nach dem Abschluss-Review: Ein beendetes „Prüfen“ (`spine check …`) zeigt die
  Ausgabe offen, auch ohne Fehler. Dort ist die Ausgabe das Ergebnis („ok“, „warn“, „all
  checks passed“), und ein Nutzer, der auf „Prüfen“ drückt, will es sehen. Während der
  Prüfung ist sie eingeklappt wie bei jedem Lauf.
- Bei nur einem Ziel heißt der Abschnitt „Übertragen“ ohne Namen: Der Kern schreibt die Zeile
  `--- sink: <name> ---` nur bei mehreren Zielen, und der Kern bleibt unverändert.
- Der Balken ist das native `<progress>`-Element, ohne eigenes JavaScript für die Anzeige.
- Ausgabe offen bei Fehlern oder Abbruch (siehe oben).

## Offen für den Bauenden

Namen, Aufteilung in Funktionen, die genauen CSS-Werte.
