# Fakten ohne Seite (Prio 5): Entwurf zum Besprechen, Stand 2026-12-03

Entwurf, nichts davon ist gebaut. Erst besprechen, dann bauen (Branch `feature/fakten-abgleich`).

## Anlass: was im Korb liegt

Stand der Kopie `facts_test` (Sink `facts`), gezählt in der SSOT:

| Zustand | Einträge |
|---|---|
| ohne Seite (`unrouted`) | 354 |
| steht schon so da (`same`) | 16 |
| abgelehnt | 1 |
| offen | 3 |

Von den 354 ohne Seite gehören 335 zu `homelab/…`, 13 zu `ai/…`, 5 zu `gaming/…`. Die häufigsten Arten
(`kind`): `version` 35, `commit` 34, `path` 30, `commit-hash` 22, `branch` 20, `config-value` 19, `url` 18,
`test-count` 11. Die größten Themen: `homelab/knowledge-pipeline` 84, `homelab/thalamus` 34,
`homelab/knowledge-proxy` 22, `homelab/drthimble` 13, `homelab/spine` 12.

Das heißt: Der größte Teil ist **Kleinkram aus der Entwicklung** (Commit-Hashes, Branch-Namen, Testzahlen, die
Version von heute), der in eine Facts-Wiki nicht gehört und morgen schon falsch ist. Ein kleinerer Teil sind echte
Fakten, für die es nur noch keine Seite gibt (Volume-UUIDs der Backups, der Bundle-Identifier von Dr.Thimble, die
Hindsight-Bank). Prio 5 („neue Seiten vorschlagen“) allein würde aus dem Kleinkram Seiten machen wollen.

## Drei Probleme, nicht eines

1. **Rauschen:** Fakten, die nie in die Facts-Wiki gehören. Heute kosten sie einen Routing-Aufruf und liegen
   dann als `unrouted` herum.
2. **Echte Fakten ohne Seite:** Sie bleiben liegen, bis jemand eine Seite anlegt.
3. **Eine neue Seite holt sie nicht:** Ein `unrouted`-Grabstein wird nie wieder zugeordnet, auch wenn später
   eine passende Seite entsteht; und solange Chats den Fakt wiederholen, altert er nicht einmal aus
   (Review-Befund: `put` frischt das Datum auf).

Dazu gehört ein vierter Befund aus dem Review, der dieselbe Stelle betrifft: Ein Fakt, dessen Änderung immer wieder
scheitert (`FACTS DROPPED`/`FACTS FAILED`), wird bei jedem Lauf neu zugeordnet; dabei rechnet Spine die ganze Seite
neu, ersetzt ihre offenen Vorschläge (neue Nummern) und zahlt jedes Mal die Aufrufe.

## Optionen

**A) Filter vor dem Korb (S).** Eine Liste von Arten, die nie in den Korb gehen, mit Vorgabe, etwa
`commit`, `commit-hash`, `branch`, `test-count`. In der `spine.toml` am Facts-Sink änderbar
(`skip_kinds = [...]`), ohne App-Feld. Besser noch an der Quelle: der Anreicherungs-Prompt markiert solche Fakten
gar nicht erst als harte Fakten. Billig, wirkt sofort auf Kosten und Rauschen. Haken: `kind` ist frei vom LLM
vergeben (`commit` und `commit-hash`, `config_value` und `config-value`); eine Liste fängt nicht alles.

**B) Seite „Fakten ohne Seite“ in der App, der Mensch stößt an (M).** Eine zweite Liste auf der Seite
„Unbestätigte Fakten“ (eingeklappt): die `unrouted`-Fakten nach Thema gruppiert, je Thema die Zahl, die Fakten und
zwei Knöpfe:
- **Seite anlegen:** ein LLM-Aufruf entwirft eine Seite für dieses Thema nach `_template.md` der Facts-Wiki,
  mit genau diesen Fakten; sie erscheint als Vorschlag (neue Datei, ganz gezeigt). Ja legt die Datei an und
  committet sie wie ein Ja heute; Nein verwirft den Entwurf, die Fakten bleiben.
- **Ignorieren:** die Fakten des Themas sind abgelehnt (Grabsteine wie bei Nein).

Kein automatischer Aufruf: Spine zahlt nur, wenn du eine Seite willst. Der Pfad der neuen Seite kommt aus dem Thema
(`homelab/backup-mac` → `homelab/backup-mac.md`), änderbar im Vorschlag? (offene Frage 3).

**C) Automatisch neue Seiten vorschlagen (M–L).** Themen mit mindestens N Fakten bekommen bei jedem Lauf einen
Seitenentwurf. Mehr Rauschen, mehr Kosten, und der Kleinkram (84 Fakten zu `knowledge-pipeline`) würde zu Seiten.
Nicht empfohlen, solange A nicht greift.

**D) Thalamus nutzen.** `facts_wiki_propose` gibt es schon: ein Agent schlägt eine Seite per Pull Request vor.
Spine müsste nur die `unrouted`-Fakten für den Agenten lesbar machen. Bricht aber mit „keine Pull Requests in der
Facts-Wiki“ und verteilt das Bestätigen auf zwei Orte.

**Zu Problem 3 und dem Review-Befund (S, unabhängig von A–D):**
- Ändert sich der Seitenindex (eine Seite kommt dazu), öffnet Spine die `unrouted`-Grabsteine wieder; der nächste
  Lauf ordnet sie neu zu (ein Aufruf je 60). Günstiger: nur die, deren Thema zum Ordner der neuen Seite passt.
- Ein Grabstein altert vom Datum seines Entscheids an, nicht vom letzten Chat (ein wiederholter Fakt bleibt sonst
  ewig).
- Ein Fakt, dessen Änderung scheitert, wird Grabstein `failed` statt wieder zugeordnet; „Neu abgleichen“ (oder ein
  neuer Wert) holt ihn zurück. Dann rechnet Spine eine Seite nicht mehr bei jedem Lauf neu.

## Empfehlung

Zuerst **A** (Filter, Vorgabe im Prompt der Anreicherung und als Liste am Sink) und die kleinen Fixes zu Problem 3
und zum Review-Befund. Dann ein paar Läufe ansehen: Wie viel echte Fakten bleiben ohne Seite? Erst danach **B**,
weil der Mensch dort anstößt und Spine nur zahlt, wenn eine Seite gewollt ist. **C** und **D** nicht.

Grober Aufwand: A und die Fixes S (ein Abend), B M (Store: Vorschlagsart „neue Seite“, ein Prompt, App-Liste,
confirm für eine neue Datei).

## Offene Fragen an dich

1. **Filter:** Welche Arten sollen nie in den Korb? Mein Vorschlag: `commit`, `commit-hash`, `branch`,
   `test-count`. Und `version` von eigenen Entwicklungsprojekten (Spine 2.0.0rc1), aber nicht die von Software,
   die du betreibst (Apple Container CLI 1.7.1)? Das trennt eine Liste nicht; dafür bräuchte es den Prompt.
2. **Filter an der Quelle oder am Sink?** Im Anreicherungs-Prompt (wirkt für alle, kostet nichts, ändert aber die
   Anreicherung aller Chats beim nächsten Lauf nicht rückwirkend) oder als Liste am Facts-Sink (wirkt sofort, auch
   auf alte Anreicherungen)? Beides?
3. **Neue Seite:** Pfad aus dem Thema ableiten, oder im Vorschlag änderbar? (Änderbar heißt: ein Feld in der App.)
4. **Grabsteine wieder öffnen:** alle `unrouted` bei jeder neuen Seite, oder nur die mit passendem Thema?
5. **Fehlgeschlagene Änderungen:** Grabstein `failed` nach dem ersten Fehlschlag, oder erst nach zweien?

## Stand nach dem Gespräch (2026-12-03)

Gebaut (aus „Zu Problem 3“ und dem Review): ruhende Fakten (`failed`, nur ein neuer Wert holt sie zurück, nach dem
ersten Lauf mit ungültiger Antwort), Grabsteine altern ab ihrer Entscheidung (alle, eine Regel), eine neue Seite öffnet
alle `unrouted` wieder. Siehe die Spec `2026-12-01-fakten-abgleich-design.md`.

Neue Richtung für die neuen Seiten (ersetzt B/C oben, noch nicht entworfen):

- **Ein Auslöser für beide Wiki-Arten:** Hat ein Thema genug Chats, wird eine Seite fällig, wie die Themenseiten der
  Spine-Wikis. Die Spine-Wiki schreibt sie direkt, die Facts-Wiki bekommt einen Vorschlag (Ja/Nein). Unterschiedlich
  ist nur, wie viel die KI selbst darf.
- **Tags im Kopf der Seite, nicht im Ordnernamen:** Ordnernamen als Tags würden Format und Tags zugleich festschreiben.
  Die Facts-Wiki sieht `tags` im Front Matter schon vor (`SCHEMA.md`). Ein Fakt, dessen Chat-Tags auf keiner Seite
  stehen, braucht keinen Zuordnungsaufruf.
- **Eigener Prompt für Facts-Themenseiten:** nicht der Seiten-Prompt der Spine-Wiki. Nur dauerhafte Fakten, Form nach
  `_template.md`/`SCHEMA.md` der Facts-Wiki.
- **Spine-Themenseite als Hintergrund, nicht als Kopie:** Beim Entwurf bekommt das LLM die Themenseite derselben
  Spine-Wiki dazu (Zusammenfassung, Entscheidungen) und die bestätigten harten Fakten; kopiert wird nichts.
- Der Filter A (Arten, die nie in den Korb gehen) bleibt offen; der Prompt der Facts-Themenseiten übernimmt einen Teil.
