# Anreicherung: ein falscher Eintrag lässt nicht mehr den ganzen Chat scheitern

## Warum

Beim ersten großen Lauf auf dem Mac Mini (2026-11-27, 969 migrierte Chats, ExampleLLM = Qwen über
vLLM) scheiterten einzelne Chats an kleinen Formfehlern des Modells, auch nach der
Reparaturrunde, obwohl der Rest brauchbar war:

1. `topics[0].raw: 'baking/br%C3%B6tchen-sauerteig-rezept' is not a lowercase slug path`: das
   Modell kodiert Umlaute als URL-Escapes.
2. `topics[0].raw: '' is not a lowercase slug path`: leeres Thema.
3. `rejected[1].topic: '' is not one of this chat's topics` bzw.
   `'ai/memory-backends/chronos' is not one of this chat's topics`: ein Eintrag verweist auf ein
   Thema, das nicht in `topics` steht.

`validate_result` (`spine/enrich/schema.py`) bricht beim ersten Fehler ab; nach der einen
Reparaturrunde scheitert der ganze Chat.

## Ziele

- Themen-Pfade werden vor der Prüfung bereinigt; ein Pfad wie in Fall 1 wird gültig.
- Ein ungültiges Thema fällt weg, ein Eintrag mit unbekanntem Thema kommt unter das primäre
  Thema. Beides ist eine Warnung, kein Fehler, und kostet keine Reparaturrunde.
- Ein Chat scheitert nur, wenn das Modell Themen nannte und keines gültig ist.
- Warnungen stehen in der Zeile `-> enriched …` des Chats.

## Nicht-Ziele

- Andere Formfehler (fehlende Felder, falsche Typen, leerer Titel oder Text, unbekannter Tag in
  `tags`, falsche `role`) bleiben Fehler mit Reparaturrunde.
- Kein neuer Zähler in den Summen des Laufs, nichts Gespeichertes ändert sich.
- `ENRICH_VERSION` bleibt 7: jedes bisher gültige Ergebnis kommt unverändert heraus; eine
  Erhöhung würde alle Chats neu anreichern, ohne dass sich an ihnen etwas ändert.

## Ansätze

- **Nachsichtig im Code (gewählt):** bereinigen, verwerfen bzw. dem primären Thema zuordnen, als
  Warnung zählen. Kein zusätzlicher Aufruf, verlässlich.
- **Mehr Reparaturrunden / Sampling:** half im Lauf oft, aber nicht verlässlich (ein Chat
  scheiterte zweimal am selben Fehler) und kostet Aufrufe.
- **Einträge mit unbekanntem Thema verwerfen statt zuordnen:** sauberer, aber die Information
  geht verloren; der Nutzer wählte das Zuordnen.

## Wie

- **Bereinigen** (`_topic_path`): URL-Escapes dekodieren, ä→ae, ö→oe, ü→ue, ß→ss (auch groß),
  übrige Akzente entfernen, klein schreiben, je Segment jede Folge anderer Zeichen zu `-`,
  äußere `-` und leere Segmente weg. Gilt für `topics[].raw` und für das `topic` jedes Eintrags.
  Ein Thema, das sich dabei ändert, ist eine Warnung.
- **Thema verwerfen**, mit Warnung: wenn es nach dem Bereinigen kein Slug-Pfad ist (leer, nur
  ein Segment, kein Text), mehr als `NEW_TOPIC_SEGMENTS` Segmente hat und nicht im Vokabular
  steht, oder sein erstes Segment kein Tag ist.
- **Keines gültig:** nannte das Modell Themen und bleibt keines, ist das ein `ResultError`
  (Reparaturrunde), der die verworfenen nennt.
- **Eintrag umhängen**, mit Warnung: ein `topic`, das nach dem Bereinigen keines der Themen des
  Chats ist, wird das erste primäre Thema (ohne primäres das erste, ohne Themen `""`).
- **Warnungen sammeln:** `validate_result(..., warnings=list)` hängt sie an; der Enricher nimmt
  nur die des gültigen Versuchs, `EnrichOutcome.warnings` trägt sie, der Runner hängt
  `; warned: a | b` an die Zeile, wie `; repaired:`.
- Tests für die drei Fälle, Doku in `docs/enrichment.md`, Release 2.0.0rc4.
