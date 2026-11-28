# Einstellungen: „fehlt“ sagt, was fehlt – und schlägt nicht mehr falsch an

## Warum

Die Reiterleiste der Einstellungen markiert eine Seite mit einem roten Chip „fehlt“ (englisch
„incomplete“), sobald eine ihrer Karten etwas braucht (`needs_attention`). Zwei Probleme:

1. **Fehlalarm.** Der Eingang schlägt an, wenn eine Quelle keine Datei ihres Formats enthält –
   außer bei einer Quelle mit `url`. Eine Quelle, deren Format seine Dateien verbraucht
   (`consume`: claude-chat, chatgpt, hermes, openwebui, perplexity, hermes-legacy), ist nach
   jedem erfolgreichen Lauf leer, weil der Lauf die gelesenen Dateien löscht. Ihr leerer Ordner
   ist der Normalzustand, kein Mangel. Auf der lokalen Instanz löst genau das den Chip aus
   (Quelle `claude-chat`, Ordner `knowledge/claude-chat` leer).
2. **Das Wort sagt nichts.** „fehlt“ nennt weder was noch wo. Auf der aufgeklappten Karte steht
   beim Fehlalarm nur „0 Dateien“, das sieht normal aus. Leitlinie: jede Anzeige sagt selbst, was
   sie meint.

## Ziele

- Ein leerer Ordner einer Quelle, deren Format seine Dateien verbraucht, schlägt nicht mehr an.
- Der Chip in der Reiterleiste nennt den Grund statt „fehlt“.
- Wo eine Karte anschlägt, zeigt sie den Grund auch selbst; besonders die Quelle, die nichts zu
  lesen hat, bekommt einen roten Chip mit Grund statt „0 Dateien“.

## Nicht-Ziele

- Keine neuen Prüfungen, keine neuen Gründe; welche Karten öffnen, bleibt bis auf den
  Fehlalarm gleich (`open_cards`, die Weiterleitung von GET /settings, `_attention_parts`).
- Kein Chip-Entfernen: die Reiterleiste markiert weiter (Alternative unten verworfen).
- Nichts an der Übersicht.

## Ansätze

- **A – Grund statt Wort (gewählt).** Der Chip trägt kurze Gründe, die betroffene Karte zeigt
  sie in ihren Zeilen. Man sieht auf jeder Seite, was wo fehlt.
- **B – Chip streichen**, nur Karte aufklappen und erklären. Ruhiger, aber ein echtes Problem auf
  einer anderen Seite fällt erst beim Hinklicken auf. Verworfen.
- **C – „fehlt“ behalten, Gründe nur im Tooltip.** Kleinste Änderung, aber auf Touch und beim
  Überfliegen unsichtbar; löst das Problem nicht. Verworfen.

## Entwurf

**Regel für leere Quellen.** Anschlagen, wenn
- keine Quelle eingetragen ist,
- der Pfad einer Quelle fehlt (wie bisher, auch bei `url`),
- eine Quelle, deren Format seine Dateien **nicht** verbraucht (heute nur claude-code), keine
  Datei ihres Musters enthält – vermutlich der falsche Ordner.

Maßgeblich ist das `consume` des Normalizers im Kern (`NORMALIZERS[format].consume`), nicht der
Ort des Ordners: auch ein von Hand eingetragener Ordner einer verbrauchenden Quelle wird geleert.
Die Ausnahme für `url` geht darin auf (openwebui verbraucht).

**Gründe.** `needs_attention` liefert künftig je Karte ihre Gründe (Schlüssel der Kataloge);
die bisherigen Aufrufer nutzen weiter nur die Karten. Gründe und ihr kurzer Text im Chip:

| Karte | Grund | Chip (de) | Chip (en) |
|---|---|---|---|
| sources | keine Quelle | keine Quelle | no source |
| sources | Pfad fehlt | Ordner fehlt | folder missing |
| sources | keine passende Datei (nicht verbrauchend) | keine Datei | no file |
| tags | Liste ungültig oder fehlt, obwohl gelesen | Tags ungültig / Tag-Liste fehlt | tags invalid / tag list missing |
| enrich | [app] unbrauchbar | [app] fehlerhaft | [app] invalid |
| enrich | Tags da, kein Sprachmodell | Sprachmodell fehlt | no language model |
| wiki | Wiki ohne Arbeitskopie | Arbeitskopie fehlt | no working copy |

Der Chip einer Seite reiht die verschiedenen Gründe ihrer Karten mit „ · “ aneinander (in der
Praxis einer, selten zwei). Bei einer Quelle nennt der Chip ihren Namen in Klammern, z. B.
„Ordner fehlt (claude-chat)“; bei mehreren Quellen desselben Grundes alle Namen. Der Tooltip
bleibt der allgemeine Satz.

**In der Karte.** Die Zeile einer nicht verbrauchenden Quelle ohne passende Datei zeigt statt
„0 Dateien“ einen roten Chip „keine Datei nach dem Muster …“. Die übrigen Gründe zeigen ihre
Karten schon heute (Hinweis „Zuerst eine Quelle eintragen“, roter Chip „Datei oder Ordner
fehlt“, Zustand „Liste ungültig“ mit Warnung, „nicht eingerichtet“, „ohne Arbeitskopie“). Eine
verbrauchende Quelle mit leerem Ordner zeigt weiter neutral „0 Dateien“.

## Meine Entscheidungen (zum Prüfen)

- `consume` statt „Ordner der Instanz“ als Regel – trifft auch von Hand eingetragene Ordner.
- Die genauen Chip-Texte oben; Gründe mit Quellennamen nur beim Eingang.
- Der bestehende Test, der einen leeren Ordner einer claude-chat-Quelle als Mangel erwartet,
  kehrt sich um.

## Dem Umsetzer überlassen

Form der Rückgabe (dict Karte → Gründe o. Ä.), wo die Chip-Texte gebaut werden, Testaufbau.
