# Mehrsprachigkeit der App (Englisch, Deutsch) – Design

Stand 2026-11-18, aus der Besprechung des V2-Gesamtreviews (Abschnitt 6, Punkt 9f, und „Englische
Kernmeldungen“). Umsetzung nach dem laufenden Refactoring, vor dem Template-System (W12).

## Absicht

Die App soll von Nutzern mit wenig Deutschkenntnissen genauso bedient werden können wie von deutschsprachigen.
Heute ist die Oberfläche fest deutsch, und englische Meldungen des Kerns erscheinen mitten in deutschen Hinweisen.
Zugleich liest die App englischen Kerntext per Teilzeichenkette oder Regex (`RUN_HINTS`, die Bereichslisten-Regexe
in `spine_app/web/settings/verarbeitung.py`), was bei jeder Umformulierung im Kern still bricht. Beides löst ein
Mechanismus: stabile Meldungs-Codes aus dem Kern, Übersetzungskataloge in der App.

## Ziele

- Die ganze Oberfläche der App in **Englisch (Basis)** und Deutsch: Templates, Meldungen und Hinweise der App,
  Texte in `app.js`, Datums- und Zahlenformate, das `lang`-Attribut der Seite.
- Meldungen des Kerns, die die App deutet oder als eigene Meldung zeigt, kommen als **Code mit Parametern** und
  werden in der Sprache der App gezeigt.
- Die App deutet Kernausgaben nur noch über Codes, nie mehr über englischen Text.
- Eine fehlende oder überzählige Übersetzung fällt im Test auf, nicht beim Nutzer.

## Nicht-Ziele

- **Die CLI bleibt englisch** (entschieden: Variante A). Ihre Ausgabe im Terminal ändert sich nicht.
- **Die rohe Laufausgabe** im Laufpanel bleibt das englische Protokoll des Kerns; übersetzt werden Abschnittsnamen,
  Zähler, Hinweise und Ergebnisse, die die App daraus macht.
- **Die Sprache der erzeugten Wiki** (`language`, Template-Überschriften, `SCHEMA.md`) gehört zum
  Template-System (W12), nicht hierher.
- Keine Sprachen über Englisch und Deutsch hinaus vorbereiten, die niemand pflegt; der Mechanismus erlaubt sie, mehr
  nicht.
- `claude_chat_export.js` (läuft in der Konsole von claude.ai, nicht in der App) bleibt englisch.
- Die Doku (`docs/`) ist schon englisch und bleibt es.

## Anti-Ziele

- Eine neue schwere Abhängigkeit oder ein Kompilierschritt (gettext/Babel wurde verworfen, siehe Ansätze).
- Ein Kern, dessen CLI-Ausgabe von einer Sprache abhängt: Skripte und Tests lesen sie.
- Eine Seite, die halb übersetzt ausgeliefert wird, weil ein Schlüssel fehlte (der Katalogtest verhindert das).

## Randbedingungen

- SSOT unangetastet. CLI-Ausgabe im Terminal byte-gleich.
- Server-gerendertes HTML, minimales JS (Haltung des Owners).
- Pre-v1: keine Kompatibilitätsschichten; alte Formulierungen dürfen wegfallen.
- Tunables in Dateien: Texte gehören in Kataloge, nicht in Code.

## Ansätze

1. **Eigene Kataloge (gewählt).** `spine_app/i18n/en.toml` und `de.toml`, Schlüssel → Text mit benannten
   Platzhaltern. `t("key", **params)` in Python und Jinja. Ein Test prüft beide Kataloge gegeneinander.
   Kein neues Paket, nichts zu kompilieren, leicht zu prüfen; Nachteil: Templates zeigen Schlüssel statt Text,
   Mehrzahl braucht eigene Schlüssel.
2. **gettext mit Flask-Babel.** Quelltext als Schlüssel, `.po`/`.mo`, Extrahieren und Kompilieren. Standard und
   lesbare Templates, aber neue Abhängigkeit, Build-Schritt, und eine geänderte Quellzeile zerreißt still ihre
   Übersetzung. Verworfen.
3. **Templates je Sprache kopieren.** 1430 Zeilen Markup doppelt, laufen auseinander. Verworfen.

## Entscheidungen

### Kataloge

- `spine_app/i18n/en.toml` ist die **Referenz**: Schlüssel, Platzhalter und Mehrzahlformen werden dort definiert.
  `de.toml` muss genau dieselben Schlüssel mit denselben Platzhaltern haben.
- Schlüssel englisch, nach Seite und Stelle gegliedert über TOML-Tabellen (`[settings.sources]`,
  `add = "Add source"`), verwendet als `settings.sources.add`.
- Platzhalter als `{name}` (str.format-Syntax, nur benannte). Werte werden in Jinja wie jeder Wert escaped; ein
  Katalogtext selbst ist kein HTML. Wo ein Text heute Markup enthält (`<code>`, `<b>`, Links in Hilfetexten),
  wird das Markup über Parameter oder getrennte Schlüssel gelöst; ein Katalogtext mit Markup ist die Ausnahme und
  dann ausdrücklich als solcher markiert (z. B. Schlüssel mit Endung `_html`, im Template mit `|safe`), damit
  nie ein Parameterwert ungeprüft als HTML durchgeht: Parameter werden auch in `_html`-Texten escaped.
- Mehrzahl: Schlüssel mit `one`/`other` als Untertabelle; `t("…", count=n)` wählt. Englisch und Deutsch brauchen
  nicht mehr.
- **Katalogtest:** gleiche Schlüsselmenge, gleiche Platzhaltermengen je Schlüssel, jeder Schlüssel, den Code oder
  Templates benutzen, existiert (statisch über die `t("…")`-Aufrufe), kein Schlüssel ungenutzt.
- Ein fehlender Schlüssel zur Laufzeit ist ein Fehler im Test und im Debug-Modus; im Betrieb zeigt die App den
  englischen Text, sonst den Schlüssel, und schreibt eine Warnung ins Log (die App soll nicht wegen eines Texts
  ausfallen; der Test ist die laute Stelle).

### Sprachwahl (meine Entscheidung)

- Je Browser, in einem Cookie `lang` (`en` | `de`), nicht in der `spine.toml`: Der Umschalter muss gerade dann
  gehen, wenn die `spine.toml` kaputt ist und die App ihre Fehler zeigt, und der Schreibweg der App
  (`config_edit.edit_config`) verweigert dann jede Änderung. Ein unbekannter Cookie-Wert gilt als nicht gesetzt.
- Ohne Cookie: die erste passende Sprache aus dem `Accept-Language` des Browsers, sonst Englisch.
- Ein Umschalter in der Seitenleiste (ein POST, CSRF wie die übrigen Formulare) setzt den Cookie und leitet auf die
  Seite zurück; er ist auch ohne Deutschkenntnisse zu finden (Sprachnamen in der eigenen Sprache: „English“,
  „Deutsch“).
- `<html lang>` folgt der Sprache.

### Formate

- Datum und Uhrzeit (heute `german_time` in `spine_app/web/filters.py`, „14. November 2026, 09:41“) und Zahlen
  kommen aus dem Katalog (Monatsnamen, Muster). Englisch: „14 November 2026, 09:41“. Keine Locale des Systems.

### Meldungs-Codes aus dem Kern

- Der Kern bekommt ein kleines Modul (z. B. `spine/messages.py`): eine Tabelle Code → englischer Text mit benannten
  Platzhaltern. Codes sind kurz, stabil, englisch, gepunktet (`wiki.edit.changed`, `config.area_list.unreadable`).
- Eine codierte Meldung wird überall wie heute als englischer Text ausgegeben oder geworfen (Ausnahmen tragen
  `code` und `params` als Attribute). Die Terminalausgabe bleibt byte-gleich.
- Setzt der Aufrufer `SPINE_MESSAGES=json` in der Umgebung (die App tut das für jeden Kindprozess), schreibt der
  Kern zu jeder codierten Meldung **zusätzlich** eine Zeile `MESSAGE_LINE + {"code": …, "params": {…}}` direkt vor
  der Textzeile, nach dem Muster der vorhandenen `THINKING_LINE` (`spine/enrich/thinking.py`, gelesen in
  `spine_app/thinking.py`). Die App blendet diese Zeilen aus der gezeigten Ausgabe aus und benutzt sie.
- Die App übersetzt Codes über ihren Katalog (`core.<code>`). Ein Code ohne Katalogeintrag zeigt den englischen
  Text des Kerns (und der Katalogtest kennt die Code-Tabelle des Kerns, also fällt auch das auf).
- **Reihenfolge der Codierung:**
  1. Alles, was die App heute an englischem Text erkennt: die Einträge von `RUN_HINTS`
     (`spine_app/web/run_panel.py`), die fünf Regexe in `verarbeitung.py`, die Abschnitts- und Zählerzeilen des
     Laufpanels (`spine_app/actions.py` `_SECTION_LINE`, `_COUNTER_LINE`, falls sie nicht strukturell bleiben
     sollen), `DELETE_ASK` und `RESTORE_ASK` (heute exakt verglichen in `spine_app/web/chats.py` und
     `spine_app/web/settings/daten.py`). Die `THINKING_LINE` von „Prüfen“ bleibt wie sie ist (sie steht auch im
     Terminal, das byte-gleich bleibt); eine `MESSAGE_LINE` trägt nur Code und Parameter, keine weiteren Daten.
  2. Ablehnungen des Kerns, die die App unverändert über einem Formular zeigt (`spine wiki edit`, Lösch- und
     Wiederherstellungsvorschau, Sicherung, Konfigurationsschreiben).
  3. Konfigurationsfehler beim Laden (`ConfigError`), die die App über ihren Seiten zeigt.
  Alles Übrige bleibt englisch, bis es gebraucht wird. **Prüfergebnisse (`spine check`)** erscheinen nur als rohe
  Zeilen im Laufpanel; ihre Codes dienen dort nur den Hinweisen, eine eigene übersetzte Ergebnisansicht ist nicht
  Teil dieses Designs (meine Entscheidung).
- **Verschachtelte Gründe bleiben englisch** (meine Entscheidung, nach „nicht um jeden Preis“): Übersetzt wird die
  äußere Meldung; ein eingebetteter Grund (`os_reason`, TOML-Parsefehler, der Grund in `AreaListError` oder einem
  inneren `ConfigError`) wird als Parameter unverändert eingesetzt. Ein deutscher Satz mit englischem Grund ist der
  akzeptierte Endstand.

### Was die App übersetzt

- Alle 22 Templates, die deutschen Zeichenketten im App-Python (Ablehnungen, Hinweise, `JOB_ERRORS`, Labels von
  Abschnitten, `FORGE_NAMES` falls sprachabhängig), die Texte in `app.js` („Kopieren“, „Kopiert“, …): `app.js`
  bekommt sie über `data-`-Attribute aus dem gerenderten HTML, keinen zweiten Katalog in JS.
- Die Tests der App, die heute deutschen Text prüfen, prüfen über die `data-*`-Hooks von `tests/app_html.py`
  oder über `t(…)`; je eine Stichprobe rendert jede Seite in beiden Sprachen ohne fehlenden Schlüssel.

## Dem Bauenden überlassen

- Genaue Schlüsselnamen und die Gliederung der Kataloge.
- Ob `t` als Jinja-Global oder -Filter kommt, und wie der Katalog geladen und gecacht wird.
- Wie die Codierung im Kern die vorhandenen Fehlerklassen trägt (Attribut, Basisklasse, Hilfsfunktion).
- Die Aufteilung in Schritte (sinnvoll: Mechanismus + Kataloge mit einer Seite; dann Seite für Seite; dann
  Kern-Codes in der Reihenfolge oben).
