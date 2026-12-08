# Facts-Wiki mit eigenen Übersichten; Listen folgen den Ordnern (2026-12-07)

**Status: gebaut, gemergt, installiert.** In `feature/fakten-abgleich` (spine, lokal; nicht nach origin gepusht),
installiert als DrThimble-Build `26l08k08`. Die Facts-Wiki läuft seit dem 8.12. wieder mit `pages = true`. Thalamus ist
unverändert. Ändert die Entscheidung aus `2026-12-03-wiki-seitenmodell-design.md` §5 („In der Facts-Wiki ersetzt das
die handgeschriebene `README.md`“).

**Stand 8.12.:** Nach dem Gespräch am 8.12. gilt der Abschnitt „README je Ordner“ unten. Er ersetzt für Wikis ohne
Chats, was „Listen folgen den Ordnern“ beschreibt; das gilt weiter für Wikis mit Chats.

## Absicht

Die Facts-Wiki hatte vor der Umstellung auf das Seitenmodell eine handgeschriebene Gliederung: Startseite →
Bereichs-Index (`kitchen/README.md`) → Unter-Index (`kitchen/bread/README.md`, gruppiert nach Brote, Baguettes,
Brötchen, mit einem Satz je Rezept) → Seite. Nach der Umstellung war sie unübersichtlich. Gesucht: so viel wie möglich
von der alten Struktur zurück, mit heutigen Mitteln, im Zweifel alles als Mensch-Seiten.

## Befund

Die handgeschriebenen Index-Seiten waren nie weg: Alle sechs (`garden/`, `kitchen/` und die vier darunter) liegen
unverändert als Mensch-Seiten da. Verloren ging der Weg zu ihnen:

- `README.md` oben schrieb Spine neu: drei Links auf drei generierte Themenseiten, ohne Beschreibung. Die alte
  Startseite lag als `startseite-vorher.md` unter „Seiten ohne Thema“.
- Die Themenseite je Tag war eine flache Liste aller Seiten nach Pfad (34 Zeilen für `kitchen`), die Index-Seiten
  mittendrin als gewöhnliche Einträge.
- `INDEX.md` listete dieselben Seiten je Tag flach nach Titel; die Pflanzen standen so nach Sortenname, nicht nach
  Art.

Ursache: Spines Listen kannten nur Tags. Die Ordner, in die du die Seiten gelegt hast, und die `README.md` je Ordner
wurden als Gliederung nicht gelesen.

## Ziele, Nicht-Ziele, Anti-Ziele

- Ziel: Die Facts-Wiki hat ihre alte Gliederung wieder, und die Fakten-Vorschläge laufen weiter.
- Ziel: Eine Wiki mit eigenen Übersichten verliert sie nie wieder durch eine Einstellung, weder beim Einrichten noch
  beim Umstellen.
- Ziel (dein Hinweis vom Abend): Spines generierte Übersichten lesen die Ordner als Wissen.
- Nicht-Ziel: Gliederung aus Tags ableiten (schwerer und fehleranfälliger, wie du sagst).
- Anti-Ziel: Spine schreibt über eine handgeschriebene Seite.

## Ansätze

1. **`pages = false` für die Facts-Wiki (gewählt, heutige Mittel).** Spine schreibt dann weder `README.md` noch
   `INDEX.md`, `SCHEMA.md` oder Themenseiten; `accepts = ["facts"]` bleibt, also laufen die Vorschläge weiter
   (`decides_facts` gilt mit und ohne Seiten, von Tests gedeckt). Alles sind Mensch-Seiten, die Gliederung ist deine.
   Kostet: kein generierter Gesamtindex. Den braucht die Facts-Wiki nicht: Thalamus' `facts_wiki_list` listet alle
   Seiten, und seine Prüfung meldet jede Seite, die kein `README.md` verlinkt.
2. **Bei `pages = true` bleiben, feiner taggen** (`kitchen/bread`): gibt Unterthemen und einen Baum in `INDEX.md`,
   aber die Startseite bleibt generiert, die Titel kommen aus den Tags (`Bread`), und 65 Seiten wären umzutaggen.
   Verworfen: viel Pflege für eine schlechtere Gliederung als die vorhandene.
3. **Bei `pages = true` bleiben, Spine die Ordner lesen lassen:** siehe „Listen folgen den Ordnern“. Das ist für
   Wikis gebaut, die Chats und eigene Seiten mischen. Für die Facts-Wiki allein bleibt 1 besser, weil dort nur mit
   `pages = false` auch die Startseite deine ist.

## Was gemacht ist

### Facts-Wiki (`tcgoellnitz/facts`, `main`)

- `d1e462c`: `pages = false`; `startseite-vorher.md` ist wieder `README.md`; `INDEX.md`, die drei Themenseiten und
  `_meta/paths.toml`, `mapping.toml`, `candidates.md`, `review.md` entfernt; `SCHEMA.md` beschreibt wieder die
  Konventionen dieser Wiki, jetzt im Seitenmodell; die Hermes-Skill-Dateien und `kitchen/README.md` nennen die Dateien,
  die es gibt. Keine Seite inhaltlich geändert.
- `7bd146d` (Spine) und `5720378` (Revert): siehe „Der Fehler“.
- Geprüft: `thalamus validate` und `facts_wiki_check` 0 Befunde; Thalamus liest `README.md` als `curated`; der zweite
  `spine sync --sink facts_wiki` schrieb nichts außer der Fakten-Datei (`facts_shared=337`, `committed=False`).

Zurück geht es mit `spine wiki settings --sink facts_wiki --pages yes`; die Startseite überschreibt Spine dann wieder.

### Der Fehler: Einstellungen werden vor dem Holen gelesen (Commit `577d5ab`)

Der erste Spine-Lauf nach der Umstellung baute alle generierten Dateien neu und überschrieb die Startseite. Spine
baut den Sink aus der Arbeitskopie und holt erst danach den Stand der Forge; eine Einstellung, die anderswo geändert
wurde (auf der Forge, von einer anderen Instanz), galt also einen Lauf zu spät. Ausgelöst habe ich es, weil ich die
Einstellung per Commit auf die Forge gebracht habe statt mit `spine wiki settings`; treffen kann es genauso den
Maintainer-Wechsel in einer Team-Wiki.

Behoben: `WikiSink.pull` liest die Einstellungen nach dem Holen und schaltet ab, was sie nicht mehr erlauben (Seiten,
Chat-Dateien, Fakten-Datei, Korb). Was ein Holen einschaltet, beginnt mit dem nächsten Lauf. Eine Datei, die danach
unbrauchbar ist, stoppt den Lauf. Fünf Tests in `tests/test_sink_wiki_remote.py`.

Dazu Doku (`docs/facts.md`, `docs/wiki.md`) und der Hinweis in der App bei „Themenseiten bauen“: Mit Themenseiten
schreibt Spine `README.md`, `INDEX.md` und `SCHEMA.md` über vorhandene; für eine Wiki mit eigenen Übersichten „nein“.
Und: `pages` abschalten räumt nichts weg.

### Listen folgen den Ordnern (Commit `cea13f9`)

Eine Regel, überall wo Spine die Seiten eines Themas listet (Linkliste, `INDEX.md`): Die Seiten stehen nach den
Ordnern, in denen sie liegen. Das `README.md` eines Ordners ist seine Index-Seite und führt ihn an, der Rest des Ordners
steht eingerückt darunter. Ein Ordner ohne `README.md` wird genannt (`bread/`). Der Ordner, den alle Seiten teilen,
hat keine eigene Zeile. `README.md` oben verlinkt je Tag die Index-Seiten, die Menschen geschrieben haben.

Gerendert mit dem Code des Branches gegen eine Kopie der Facts-Wiki im Stand mit `pages = true`:

```markdown
## kitchen

[Kitchen](kitchen/kitchen-d9ab53.md)

- [Index — Map of Content for Kitchen](kitchen/README.md)
  - [Index der Brot-/ Baguette- und Brötchenrezepte](kitchen/bread/README.md)
  - [Index der Dessert-Rezepte](kitchen/desserts/README.md)
  - [Index der Getränkerezepte](kitchen/drinks/README.md)
  - [Index der vollwertigen Mahlzeiten](kitchen/mains/README.md)
```

(`README.md`, Ausschnitt) und in `INDEX.md` und auf der Themenseite:

```markdown
- [Kitchen](kitchen/kitchen-d9ab53.md) · 34 geprüfte Seiten
  - [Index — Map of Content for Kitchen](kitchen/README.md)
    - [Weizensauerteig](kitchen/weizensauerteig.md)
    - [Index der Brot-/ Baguette- und Brötchenrezepte](kitchen/bread/README.md)
      - [Feinbrot](kitchen/bread/feinbrot.md)
      - [Französisches Baguette](kitchen/bread/franzoesisches-baguette.md)
      …
```

Meine Entscheidungen dabei, alle leicht zu ändern:

- Innerhalb eines Ordners nach Pfad statt nach Titel: so stehen `apfelbaum-*` beieinander.
- Tags bleiben die oberste Ebene (`## kitchen`), weil ein Thema ein Tag ist; die Ordner gliedern darunter.
- `README.md` oben zeigt nur die Index-Seiten, nicht jeden Ordner; alle Seiten stehen in `INDEX.md`.
- Wikis ohne Mensch-Seiten (`spine_wiki_full`, `spine_wiki_partly`) rendern unverändert.

## README je Ordner (8.12., Commit „a wiki without chats is listed by its folders“)

### Was du wolltest

Die alten `README.md` machten das Repository begehbar wie Ordner auf einem PC. Das soll bleiben, nur soll Spine sie
schreiben: jedes `README.md` listet die Dateien, die direkt in seinem Ordner liegen, und die Unterordner als Link auf
deren `README.md`. Eine einfache Schleife, überall dieselbe Regel, wenige Sonderregeln. `INDEX.md` bleibt und ist der
Einstieg für die AI; es soll dem Index der LLM-Wikis ähneln.

### Ansätze

1. **Schleife für jede Wiki mit Seiten.** Verworfen: In den Spine-Wikis ist die Gliederung der Themenbaum, die Seiten
   eines Tags liegen flach in einem Ordner, und die Startseite dort ist gut, wie sie ist.
2. **Schleife nur in Wikis, die keine Chats annehmen (gewählt).** `accepts` ohne `chats` heißt: Hier schreiben
   Menschen, und ihre Ordner sind die Gliederung. Die Einstellung gibt es schon; kein neuer Schalter.
3. **Schleife dort, wo Mensch-Seiten liegen, sonst Themen.** Verworfen: Dann hinge die Form der Startseite am Inhalt
   und kippte mit der ersten eigenen Seite.

### Was gebaut ist

In einer Wiki ohne Chats, mit `pages = true`:

- **`README.md` in jedem Ordner**, in oder unter dem eine Seite liegt: die Seiten des Ordners nach Pfad, je mit
  `description`, dann die Unterordner als `[bread/](bread/README.md)`. Das oberste verlinkt zuerst `INDEX.md` und
  `SCHEMA.md`. Spines eigene tragen den Kopf `author: "spine"`; daran erkennt Spine sie wieder, und Thalamus liest
  sie damit schon richtig (nicht als geprüfte Seite).
- **Spine schreibt über kein `README.md` eines Menschen**, oben nicht und in keinem Ordner. Es schreibt nur, wo
  keines liegt oder sein eigenes. Das gilt für das oberste auch in Wikis mit Chats (war „Offen 1“).
- **`INDEX.md`**: jede Seite einmal, mit `description` und `updated`; die Seiten oben, dann ein Abschnitt je Ordner,
  Unterordner als Zeile mit eingerückten Seiten.
- **Keine Linklisten mehr** als Themenseite (`kitchen/kitchen-d9ab53.md`): Das `README.md` des Ordners macht das.
  Ein Thema, in das eine Agenten-Seite fließt, behält seine Zusammenfassung.
- **Aufräumen:** Ein Ordner ohne Seiten verliert Spines `README.md`. Wechselt `accepts`, tauscht der nächste Lauf
  Ordner-Listen gegen Linklisten oder umgekehrt.

Meine Entscheidungen dabei:

- Der Ordner heißt, wie er heißt (`bread/`), nicht nach dem Titel seines `README.md`: kein Henne-Ei, und es ist,
  was Forgejo zeigt.
- `SCHEMA.md` steht nicht in der Liste, sondern oben neben `INDEX.md`.
- Keine Seitenzahlen je Ordner, kein Link „nach oben“.
- Eine eigene Index-Seite von dir steht in `INDEX.md` als Seite wie jede andere; durch die Sortierung steht sie
  in ihrem Ordner oben.

### Gegen die Facts-Wiki gerendert

Zwei Kopien im Scratchpad, beide von Thalamus geprüft (0 Befunde):

- **Wie sie ist** (deine sieben `README.md` bleiben): Spine schreibt `INDEX.md`, `SCHEMA.md`, `wiki-schema.toml`,
  `_meta/…` und ein einziges `README.md`, für `homelab/`, wo keines lag. Deine Startseite bleibt.
- **Ohne deine Index-Seiten**, ihre Sätze in `description` übertragen (16 Seiten hatten einen): Spine schreibt alle
  acht `README.md`.

```markdown
# kitchen/bread

- [Feinbrot](feinbrot.md) — ein helles Weizenbrot mit Sauerteig
- [Französisches Baguette](franzoesisches-baguette.md) — ein klassisches, französisches Baguette mit frischer Hefe
```

### Was dabei verloren geht, wenn du deine Index-Seiten löschst

- Gruppen in einem Ordner (`garden`: Berries, Fruit Trees; `bread`: Brote, Baguettes, Brötchen). Wer sie will, legt
  Unterordner an.
- Text zum Bereich („Zutaten in Klammern sind optional“). Der braucht eine gewöhnliche Seite.

### Facts-Wiki umgestellt (8.12.)

- `6703f99` (`spine wiki settings --pages yes`) und `70d36de` (Spines Lauf): `INDEX.md`, `SCHEMA.md`,
  `wiki-schema.toml`, `_meta/…` und `homelab/README.md` geschrieben; deine sieben `README.md` unberührt.
- `68e73c2`: Der Hermes-Skill (`_skill/SKILL.md`, `_skill/_SKILL_template.md`) steigt wieder über `INDEX.md` ein.
- Geprüft: `thalamus validate` 0 Befunde; ein zweiter Lauf schrieb nichts (`committed=False`, `facts_shared=337`).
- Offen bei dir: ob deine Index-Seiten bleiben. Wenn nicht: ihre Sätze nach `description`, dann löschen; Spine
  schreibt die `README.md` dann selbst.

## Offen, nicht gebaut

1. **`pages` abschalten räumt auf oder nennt, was liegen bleibt.** Heute steht es nur in der Doku. Klein.
2. **Ein Titel für einen Ordner.** Heute der Ordnername. Wer mehr will, braucht eine Stelle dafür; die gibt es nicht.
3. **`description` in den Listen einer Wiki mit Chats.** Die Linkliste zeigt sie, `INDEX.md` dort nicht.
