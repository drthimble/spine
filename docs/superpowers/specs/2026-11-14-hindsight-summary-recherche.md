# Notiz: Zusammenfassungen statt Chats in Hindsight (`content = "summary"`)

Stand 2026-11-14. Frage aus Spec §6 (Projekt 2, Team-Hindsight): Ergibt ein Hindsight-Sink Sinn,
der je Chat die Zusammenfassung aus der eigenen Wiki bekommt statt der Transkripte?

## Wie Hindsight ein Dokument verarbeitet

Quellen: Hindsight-Doku (Retain, Best Practices, Configuration, Observations), Code von
`hindsight_api/engine/retain/` (über eine Zusammenfassung gelesen), Hindsight auf dem Mini
(Version 1.2.1), frühere Erfahrungen im eigenen Hindsight.

- **Chunks und Extraktion.** Der Text wird in Stücke von 3000 Zeichen geteilt (Absatz, Zeile,
  Satz). Je Stück läuft ein LLM-Aufruf, der nur dieses Stück sieht, dazu `context` und das Datum.
  Im Standardmodus `concise` werden „signifikante“ Fakten gezogen: was, wann, wo, wer, warum,
  Entitäten, Ursachen. Danach verdichtet die Konsolidierung die Fakten zu Observations und führt
  fast gleiche zusammen. Beim Retain selbst wird nichts gegen die Bank dedupliziert.
- **`context`** geht wörtlich in den Prompt. Laut Doku ist er der wichtigste Hebel für die
  Qualität und für die Zuordnung (wer hat was gesagt). T hat das bestätigt: Der Autorname aus dem
  `context` steht an jedem Fakt.
- **Datum.** Je Dokument gibt es genau ein Datum (`timestamp`). Unsere Transkripte haben keine
  Zeitstempel je Turn. Ein Verlauf „erst X, dann Y“ steckt also schon heute nur im Text der
  Fakten. Eine Zusammenfassung verliert hier nichts, was die Transkripte heute liefern.
- **Format.** Der Prompt erwartet kein Gespräch; Markdown und Notizen gehen ebenso.
- **Herstellerrat:** „Pass the richest representation available. Never pre-summarize.“ Das steht
  in den Best Practices unter den Anti-Patterns. Die Begründung: Beziehungen, Zeitmarken und
  Struktur gehen verloren.
- **Echo.** Hindsight erkennt nicht, wenn ein Chat Recall-Ergebnisse zitiert und wieder
  eingelesen wird. Das bleibt Sache des Clients. Eigene Erfahrung (2026-10): Doppelte kurze Fakten
  aus vielen Chats verdrängen im Recall die längeren, aktuellen Observations.

## Versuch auf dem Mini

Drei Chats aus der SSOT-Kopie `~/m1-gate/abschluss-stufe4`:
- ein Hermes-Chat mit korrigierter Halluzination (3.900 Zeichen),
- ein Gartenchat (5.100 Zeichen),
- ein Fehlersuch-Chat zu einem launchd-Skript (26.900 Zeichen).

Jeder Chat ging zweimal ins Hindsight auf dem Mini, je in eine eigene Wegwerf-Bank (beide danach
gelöscht):
- als Transkript, genau so, wie `HindsightSink.render` ihn heute schickt;
- als Rumpf der Chat-Datei aus der Wiki, ohne Front Matter, mit dem Titel als `context` und
  demselben `timestamp`.

| | Transkript | Zusammenfassung |
|---|---|---|
| Fakten (Halluzination / Garten / launchd) | 6 / 7 / 27 | 6 / 6 / 8 |
| Extraktion, Input-Tokens gesamt | 37.011 | 10.287 |
| Extraktion, Output-Tokens gesamt | 7.670 | 4.119 |

Was auffiel:
- **Langer Chat, Transkript:** Er bringt das Erklärwissen mit, etwa warum ein erfolgreiches
  `diskutil eject` das Abschalten sicher macht, oder dass APFS-Container eigene Disk-Knoten
  haben. Er bringt aber auch Rauschen:
  - Werkzeugkram des Assistenten (dash statt bash wegen `<<<`);
  - dieselbe Aussage dreimal aus drei Stücken („User is modifying a launchd schedule …“);
  - mal „Thimo“, mal „user“ als Person;
  - englische Fakten aus einem deutschen Gespräch.
- **Langer Chat, Zusammenfassung:** Entscheidungen, Zustandsänderungen (vorher → nachher), Pfade
  und Befehle kommen sauber an, mit Datum und klarer Zuordnung („Der Assistent empfahl …“). Das
  Warum fehlt größtenteils.
- **Kurze Chats:** etwa gleichwertig. Die Zusammenfassung behielt Antworten, die die Extraktion
  aus dem Transkript wegließ (Absenker als Vermehrung, 50–60 % Erfolgschance im August). Offene
  Fragen werden zu Fakten („Offen bleibt, ob …“).
- **Recall:**
  - Bei Warum- und Wie-Fragen („Ist es sicher, nach dem Eject sofort den Strom abzuschalten?“)
    antwortet die Transkript-Bank deutlich besser.
  - Bei Was-wurde-entschieden-Fragen (Reload-Befehl, Port, Vermehrung) antworten beide. Die
    Zusammenfassungs-Bank antwortet knapper und ohne Rauschen.
  - Die kleine Zusammenfassungs-Bank liefert für fast jede Frage dieselben fünf, sechs
    Observations.

## Die Argumente der Spec, geprüft

- **Weniger Rauschen:** stimmt, vor allem bei langen Chats (27 → 8 Fakten). Der Preis: Das
  Erklär- und Fehlersuchwissen geht verloren.
- **Keine Recall-Wiederholungen:** stimmt eher. Was ein Chat aus dem Recall zitiert, wird nur
  dann zum Fakt, wenn die Anreicherung es als Entscheidung oder harten Fakt übernimmt. Geprüft
  habe ich das nicht.
- **Vergleich Wiki ↔ Hindsight auf denselben Zusammenfassungen:** stimmt und passt zur Pluralität
  (Kernfeature C).
- **Nicht in der Spec, aber wohl das stärkste Argument für ein Team:** Der Autor gibt genau den
  Text frei, den er gesehen hat. Bei `chat` geht das ganze Transkript hinaus, mit allem, was im
  Gespräch nebenbei stand.
- **Dagegen:** Der Hersteller rät ab. Außerdem verdichtet ein LLM dann zweimal hintereinander:
  Ein Fehler der Anreicherung wird zu einem Fakt, der so glaubwürdig aussieht wie jeder andere.

## Mischform (Gedanke des Nutzers)

Gemeint ist ein Hindsight-Sink, der beides annimmt; der Nutzer wählt bei der Freigabe. Das ginge
nur so:
- In einer Bank lägen zwei Arten von Dokument-IDs (Zweige oder Chat).
- Ein Wechsel der Wahl müsste die andere Art löschen.
- Die Freigabe bekäme eine dritte Antwort.
- Der Recall mischte zwei Körnungen.

Dasselbe gibt es schon ohne neuen Code: zwei `[[sink]]` auf zwei Banken (`content = "chat"` und
`content = "summary"`), jeder mit eigener Freigabe. Der Nutzer entscheidet dann je Chat und Bank.
Ein gemeinsamer Sink lohnt sich deshalb nicht.

## Empfehlung

- **Eigene Bank: `chat` bleibt Standard.** Sie hält mehr Wissen, folgt dem Herstellerrat und dem
  Grundsatz der Pipeline (verlustfrei speichern, Schichten ableiten).
- **`summary` bauen, als Option für Team-Banken.** Die Gründe: Freigabe des gesehenen Textes,
  Entscheidungen und Fakten statt Gesprächsrauschen, etwa ein Drittel der Extraktionskosten und
  der direkte Vergleich mit der Wiki. Bauen wie in der Spec, mit diesen Festlegungen:
  - Inhalt ist der Rumpf der Chat-Datei aus der eigenen Wiki, ohne Front Matter.
  - `context` ist der Titel; mit `with_author` steht wie bisher der Autor davor.
  - `timestamp` ist der letzte Turn, wie bei `chat`.
  - Die Tags sind die Bereiche, die `document_id` ist die Chat-ID.
  - Der Sink wartet wie eine andere Wiki auf die aktuelle Chat-Datei der eigenen Wiki.
  - Wächst der Chat, wird das Dokument ersetzt; `spine delete` und `spine reject` löschen die
    Chat-ID.
  - `spine approvals --show` zeigt genau diesen Text.
- **Offen für die Planung:** Soll eine Korrektur von Hand in der eigenen Wiki das Dokument
  ebenfalls ersetzen, wie bei anderen Wikis (`chats_synced`)? Wenn nicht, käme sie erst mit dem
  nächsten Wachstum des Chats oder mit `sync --replay` an. KISS spricht für Letzteres und einen
  Satz in der Doku.
- **Für die Team-Bank empfohlen, ohne Code:** eine `retain_mission` je Bank in Hindsight, etwa
  „Entscheidungen, Zustandsänderungen und harte Fakten; Verworfenes als verworfen“.

## Entscheidung (Nutzer, 2026-11-14)

**`summary` wird gebaut, mit Korrekturen.** Ändert sich die Chat-Datei eines zugestellten Chats in
der eigenen Wiki (eine Korrektur von Hand), ersetzt der nächste Lauf das Dokument. Dafür braucht
es keinen eigenen Zustand: Hindsight führt je Dokument `content_hash`, den SHA-256 des Textes; am
Versuch geprüft, alle drei stimmten. Ein Lauf vergleicht diesen Hash seitenweise mit den
Chat-Dateien. Weicht er ab, wird zur Sicherheit über `original_text` verglichen, denn
`content_hash` ist kein dokumentierter Vertrag. `chat` bleibt Standard. Die Mischform entfällt
(zwei Sinks auf zwei Banken leisten dasselbe). Bei der Durchsicht des Plans kam hinzu: Ein
Summary-Dokument heißt `<chat-id>#summary` statt nur `<chat-id>`. Das ist übersichtlicher und hält
eine Misch-Bank für später offen; geplant ist sie nicht. Umsetzung: Plan
`docs/superpowers/plans/2026-11-14-v2-summary-und-sprache.md`.
