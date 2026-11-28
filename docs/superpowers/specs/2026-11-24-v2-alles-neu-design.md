# Alles neu zusammenfassen: Entwurf (kurz)

Status: **Freigegeben (2026-11-24).** Stand: v2/develop 6ee9a08.

## Warum

An vielen Stellen gilt: Eine Änderung (neue ENRICH_VERSION, Prompt, Modell, Sprache, Vorlage)
erreicht alte Chats nicht, denn eine Chat-Datei wird nur neu geschrieben, wenn der Chat wächst. Das
hat gute Gründe. Für den Sonderfall „jetzt soll alles einmal neu“ fehlt aber ein Weg, der keine
Korrekturen wegwirft. Seit den früheren Fassungen gibt es ihn: Die alte Fassung wird vor dem
Neuschreiben committet, Haken bleiben, die bisherige Fassung geht als Einfluss ein.

## Entschieden (Nutzer, 2026-11-24)

1. **Ein Sonderfall, keine neue Regel.** Ein versteckter Knopf startet einen Lauf, der alles neu
   macht. Sonst bleibt alles wie heute: Eine neue ENRICH_VERSION schreibt keine Dateien neu.
2. **Mit oder ohne bisherige Fassung.** Auf der Bestätigungsseite wählt man „mit der bisherigen
   Zusammenfassung als Grundlage“ (vorausgewählt) oder „frisch aus dem Chat“.
3. **Randfälle werden ignoriert** (KISS). Die neue Zusammenfassung sieht per Vorgabe die alte samt
   den bis dahin gespeicherten Korrekturen.
4. **Fortsetzen nach einem Abbruch** nur, wenn es sehr simpel bleibt (Zeitgrenze, Start aus dem
   Laufprotokoll); sonst nicht.

## Entwurf

- **Knopf:** unter Einstellungen → Verarbeitung, eingeklappt. Er führt auf eine Bestätigungsseite:
  - die Zahl der Chats und dass jeder einen LLM-Aufruf kostet, dazu die Themenseiten, die durch
    neue Chat-Dateien neu entstehen;
  - dass Formulierungen sich ändern und jede alte Fassung unter „Frühere Fassungen“ zurückholbar
    bleibt;
  - die Wahl aus Entscheidung 2.
- **Ein Lauf, drei Schritte:**
  1. Alle Chats neu zusammenfassen: `spine enrich --all`, neu mit `--fresh` für „ohne bisherige
     Fassung“.
  2. Alle Chat-Dateien des Home-Wikis aus ihrer aktuellen Zusammenfassung neu schreiben, über den
     Weg eines gewachsenen Chats (alte Fassung committen, Haken und Teilungen behalten): neu
     `spine wiki rewrite`. Eine unveränderte Datei bleibt unberührt.
  3. Ein normaler Abgleich, damit andere Wikis, Hindsight mit Zusammenfassungen und die
     Themenseiten nachziehen.
- **Fortsetzen (wenn simpel):** `spine enrich --all --before <Zeitpunkt>` fasst nur Chats neu
  zusammen, deren Zusammenfassung älter ist. Ist der letzte Neu-Lauf laut Laufprotokoll nicht fertig
  geworden, bietet die Bestätigungsseite „Fortsetzen (n übrig)“ oder „von vorn“. Schritte 2 und 3
  laufen einfach wieder über alles (keine LLM-Aufrufe für Chat-Dateien).
- **Fortschritt** zeigt das Lauf-Panel wie bei jedem Lauf. Ein Abbruch kostet keine Daten.

## Ansätze

- **Gewählt: ein eigener Lauf auf Knopfdruck.** Keine neue Regel, kein neuer Zustand.
- Verworfen: „Chat-Datei folgt ihrer Zusammenfassung“ als allgemeine Regel, mit Zeitvergleich
  (Änderungsdatum wacklig) oder Vermerk `enriched_at` im Kopf der Datei (neuer Zustand, Randfälle).
  Für einen Sonderfall zu viel (Nutzer: KISS).

## Dem Builder überlassen

Wie der Lauf in der App zusammengesetzt wird (der Job-Runner kennt Schritte); wie ein Neu-Lauf im
Laufprotokoll erkennbar ist (z. B. ein Merkmal in seinen Details); die Texte der Bestätigungsseite
(zweisprachig, sagen, was sie meinen); ob das Fortsetzen simpel genug ist — wenn nicht, entfällt es
und die Seite sagt, dass ein erneuter Klick von vorn beginnt.
