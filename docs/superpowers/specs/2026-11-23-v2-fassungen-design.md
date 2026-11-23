# Frühere Fassungen einer Zusammenfassung: Entwurf (kurz)

Status: **Freigegeben (2026-11-23).** Stand: v2/develop a647778. Umsetzung nach W12 (beide ändern
`spine/wiki/chatfile.py`).

## Warum

Eine Zusammenfassung wird zum Original: Der Nutzer korrigiert sie, ergänzt sie, hakt harte Fakten
an. Wächst der Chat, schreibt Spine die Chat-Datei aus einer ganz neuen Zusammenfassung neu, und
alles davon ist weg. Seit a647778 steht der alte Stand wenigstens sicher in der Git-Historie des
Home-Wikis, aber zurückholen kann man ihn nur mit Git. Das ist für Claude-Code-Sitzungen, die oft
wachsen, zu mühsam.

Das kehrt eine Entscheidung vom 2026-11-16 um (`2026-11-16-v2-zusammenfassung-lokal-bearbeiten-
design.md`, Nicht-Ziel „Eine Korrektur über das Wachsen eines Chats retten … kein Startwert für das
LLM“). Der Nutzer will es jetzt (2026-11-23).

## Entschieden (Nutzer, 2026-11-23)

1. **Die bisherige Zusammenfassung geht immer ein.** Fasst Spine einen Chat zusammen, für den es
   eine Chat-Datei im Home-Wiki gibt, bekommt das Modell deren Rumpf mit, so wie er jetzt ist
   (Korrekturen eingeschlossen), auch wenn er nie korrigiert wurde: Eine unkorrigierte kann
   einfach gut gewesen sein. Auftrag sinngemäß: „Bisherige Zusammenfassung dieses Chats,
   eventuell vom Nutzer korrigiert. Übernimm, was der Chat noch trägt, mit ihrer Wortwahl;
   ergänze, was neu ist; Korrekturen des Nutzers haben Vorrang.“ Einfluss, kein Diktat.
2. **Frühere Fassungen ansehen** auf der Chat-Seite, ohne sie zu übernehmen, zum Vergleichen und
   zum Kopieren einzelner Absätze; „Ins Feld übernehmen“ ersetzt das Feld, nur auf Wunsch.
3. **Keine Vergleichsansicht mit markierten Unterschieden**, bis jemand danach ruft.

## Entwurf

- **Woher die bisherige Fassung kommt:** der Rumpf der Chat-Datei des Home-Wikis
  (`chatfile.home_chat_file`, ohne Front Matter). Ohne Home-Wiki gibt es keine Korrekturen; dann
  die gespeicherte Zusammenfassung (`summary` der Anreicherung), sonst nichts.
- **Wo sie eingeht:** in den einen Aufruf eines Chats; bei einem Chat, der in Teile zerlegt wird,
  in den Aufruf, der die Teile zusammenführt (`merge.md`). Eigene Prompt-Regel in `enrich.md`
  und `merge.md`. Die Nachricht ans Modell ändert sich: `ENRICH_VERSION` 6.
- **Die Haken bleiben:** Spine setzt nach dem Rendern der neuen Chat-Datei die Haken selbst
  wieder (feste Logik, kein Modell): Ein harter Fakt der neuen Fassung, der in der alten mit
  demselben Thema, Schlüssel und Wert als `- [x]` stand, bekommt `[x]` und den Text, der dort
  hinter der Zeile stand (die Notiz), zurück. Alle anderen stehen als `- [ ]`.
- **Fassungen:** auf der Chat-Seite ein eingeklappter Abschnitt „Frühere Fassungen (n)“. Jede
  Fassung ist ein eigener eingeklappter Abschnitt mit Datum, Uhrzeit und Art, aufgeklappt der Rumpf
  nur zum Lesen und „Ins Feld übernehmen“. Aufklappen wechselt die Seite nicht (getipptes bleibt),
  geht ohne JavaScript; breit nebeneinander mit dem Feld, schmal darunter.
  - Quelle: `git log` des eigenen Pfads der Chat-Datei im Home-Wiki; keine neue Tabelle, kein
    neuer Zustand. Ohne Umbenennungen zu folgen: Gits Umbenennungs- und Kopie-Erkennung mischt
    Chats, die eine Vorlage teilen.
  - Art aus der Commit-Nachricht: `spine: edit …` = „Korrektur“; `spine: keep … before rewriting
    it` = „gesichert vor dem Neuschreiben“; „Restore from backup …“ = „Wiederherstellung“; sonst
    „Lauf“.
  - Höchstens die letzten N Fassungen, N in der Konfiguration (`[app]`, Vorschlag 10), mit dem
    Hinweis, dass ältere in der Git-Historie liegen. Die aktuelle Fassung steht nicht in der Liste
    (sie ist im Feld).
- **Bleibt wie heute:** Ein unveränderter Chat bekommt keine neue Datei, auch nicht nach
  `spine enrich --all` oder einer neuen `ENRICH_VERSION`; andere Wikis kopieren das Home-Wiki und
  haben keine eigene Fassungsliste.

## Ansätze

- **Gewählt: immer die bisherige Fassung als Einfluss, Fassungen aus Git.** Einfach, kein neuer
  Zustand, stabile Zusammenfassungen auch ohne Korrektur.
- Nur korrigierte Fassungen eingeben: effizienter, aber braucht eine Erkennung der Korrektur und
  verschenkt gute unkorrigierte Fassungen (Nutzer: „unnötig komplex“).
- Eine korrigierte Datei gar nicht neu schreiben, die App fragt: am sichersten, aber jeder
  gewachsene Chat wird Handarbeit.

## Dem Builder überlassen

Der genaue Prompt-Text; wie die bisherige Fassung in der Nachricht steht (eigener Abschnitt,
klar als frühere Zusammenfassung markiert, damit das Modell sie nicht für den Chat hält); wie die
Fassungsliste geladen wird (ein `git log`, die Rümpfe je Fassung erst beim Rendern der Seite);
die Tests, besonders dass ein angehakter Fakt mit Notiz einen gewachsenen Chat übersteht und ein
geänderter Wert seinen Haken verliert.
