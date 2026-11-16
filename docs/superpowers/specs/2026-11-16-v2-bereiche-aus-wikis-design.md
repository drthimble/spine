# Bereiche aus den Wikis (Entwurf)

Status: vom Nutzer zu bestätigen. Ergänzt §5.3 und §5.5.5 der V2-Spec
(`2026-11-10-v2-wiki-team-app-design.md`). Brainstorming vom 2026-11-16; die drei Punkte nach dem
Builder-Check hat der Nutzer am selben Tag wie vorgeschlagen entschieden („Ja, passt alles.“).

## Anlass und Ziel

Heute hat jede Instanz genau eine Bereichsliste, `areas.txt` neben der `spine.toml`. Die
Anreicherung ordnet jeden Chat nur Bereichen aus dieser Liste zu. Der Filter (`tags`) einer
Team-Wiki darf nur Bereiche aus ihr nennen. Die Team-Wiki selbst führt ihre Bereiche nirgends
ausdrücklich; sie stehen nur als erstes Segment der Themen-IDs (`pages/<bereich>/…`).

Die Sorge des Nutzers, wörtlich: „Dass die Leute ihre Bereiche nicht pflegen und entsprechend in
den TeamWikis die Einträge nicht sauber zugeordnet werden.“ Fehlt einem Mitglied ein Bereich des
Teams, bekommt keiner seiner Chats diesen Bereich. Sie landen dann unter einem anderen Bereich oder
gar nicht in der Team-Wiki, weil der Filter sie aussiebt. Dazu kommt ein stiller Verlust beim
Vokabular: Es wird schon heute über alle Wikis vereinigt, aber auf die eigene Bereichsliste
beschnitten (`Vocabulary.within`). Die Themen der anderen Mitglieder in einem Bereich, den man selbst nicht
hat, verschwinden aus dem Prompt.

**Ziel:** Eine Wiki bringt ihre Bereiche selbst mit. Wer einer Team-Wiki beitritt, ordnet seine
Chats ab dem nächsten Lauf nach den Bereichen des Teams, ohne etwas zu pflegen. Ergänzt das Team
später einen Bereich, gilt er ebenso ab dem nächsten Lauf.

Der Nutzer erwartet nur wenige Team-Wikis je Person. Die wachsende Liste ist deshalb kein Ziel,
das dieser Entwurf bekämpft.

## Ziele

- Jede Wiki darf eine Datei `_meta/areas.txt` führen, im Format von `areas.txt`. Sie ist
  optional und wird von Menschen gepflegt, wie `_meta/topics.toml`.
- Die **wirksame Bereichsliste** einer Instanz ist die eigene `areas.txt` vereinigt mit
  `_meta/areas.txt` jeder Wiki. Sie wird bei jedem Lesen neu gebildet und nirgends gespeichert.
- Überall, wo heute die Bereichsliste gilt, gilt die wirksame Liste: Prompt (`$areas`), Schema
  der Antwort (`enum`), Prüfung der Antwort, Beschneiden des Vokabulars, Prüfung der `tags`-Filter
  im Kern und in den Formularen der App.
- Ein Bereich, den mehrere Listen mit **verschiedenen Beschreibungen** führen, bekommt alle
  Beschreibungen, jede einmal. Die App zeigt den Unterschied an.
- Hat eine Wiki einen `tags`-Filter und nennt ihre `_meta/areas.txt` Bereiche, die der Filter
  nicht enthält, zeigt die App das an ihrer Zeile an. Mit einem Klick nimmt man sie in den Filter
  auf.

## Nicht-Ziele

- **Der Filter wächst nicht von selbst.** Der `tags`-Filter ist die Zustimmung des Nutzers, was
  er teilt. Ein Team, das einen Bereich ergänzt, darf bei `approval = "auto"` nicht den Fluss aus
  der eigenen Wiki aufweiten. Nur die Liste der möglichen Bereiche wächst von selbst.
- **Keine Neu-Anreicherung alter Chats.** Wie heute bei einer geänderten Bereichsliste (Spec,
  „Prompts sind Konfiguration“) folgen `spine enrich --all` und `spine sync --replay` nur von Hand.
  Ein neuer Team-Bereich gilt für neue und gewachsene Chats.
- **Keine Abbildung zwischen Bereichen** (`homelab` bei mir = `infra` im Team). Das wäre neue
  Pflege, genau das, was vermieden werden soll. Gleiche Bereiche heißen gleich.
- **Die App schreibt keine `_meta/areas.txt`.** Weder beim Anlegen einer Wiki noch später. Sonst
  landete die private Liste dessen, der die Team-Wiki anlegt (etwa `garden`), in der Team-Wiki.
- Kein eigener Code-Pfad für Team-Wikis. Jede Wiki wird gleich behandelt, auch die eigene
  (§5.5.5: „ob es Team oder nicht Team ist, sollte für diese Applikation keinen Unterschied
  machen“). Ein Mitglied, dessen einzige Wiki die Team-Wiki ist, bekommt deren Bereiche so über
  seine eigene Wiki.

## Wege (Approaches)

Erwogen wurden:

- **A. Abgleich beim Hinzufügen** (Vorschlag des Nutzers): Die Team-Wiki führt ihre Bereiche, die
  App schlägt beim Hinzufügen vor, fehlende in die eigene `areas.txt` zu übernehmen. Einfach und
  sichtbar, wirkt aber nur einmal. Ergänzt das Team später einen Bereich, ist das Pflegeproblem
  zurück.
- **B. Vereinigen bei jedem Lesen** (gewählt): wie A, aber ohne Kopie. Die wirksame Liste wird
  immer aus der eigenen Datei und den Dateien aller Wikis gebildet, nach demselben Muster wie das
  Vokabular aller Wikis (§5.5.5). Null Pflege; die Liste wächst mit jeder Wiki, was bei wenigen
  Team-Wikis tragbar ist.
- **C. Eigene Bereiche auf Team-Bereiche abbilden.** Verworfen: noch mehr Pflege.

Der Nutzer hat B gewählt, zusammen mit dem Hinweis am Filter: „B mit dem Hinweis, mach so.“

## Entscheidungen

### Die Datei in der Wiki

- Pfad `_meta/areas.txt` im Wurzelverzeichnis der Arbeitskopie (`repo` des `[[sink]]`). Format
  und Prüfung wie `areas.txt` (`load_areas`): ein Bereich je Zeile als Slug, optional `: Hinweis`,
  Leerzeilen und `#`-Zeilen zählen nicht.
- Fehlt die Datei, bringt die Wiki keine Bereiche mit. Das ist kein Fehler.
- Gelesen wird die Arbeitskopie so, wie der letzte Lauf sie hinterlassen hat, wie beim Vokabular.
  Eine Änderung des Teams wirkt also, nachdem ein Lauf sie geholt hat.
- Die Datei ist von Hand gepflegt. Bei einem Merge-Konflikt gilt sie wie `_meta/topics.toml`
  nicht als generiert (`remote._GENERATED` bleibt, wie er ist).
- Die Doku der Wiki (`docs/wiki.md`, Abschnitt zu mehreren Wikis) sagt: Wer eine Team-Wiki
  anlegt, legt `_meta/areas.txt` mit den Bereichen des Teams an.

### Vereinigen

- Reihenfolge: zuerst die eigene `areas.txt` in ihrer Reihenfolge, dann jede Wiki in der
  Reihenfolge der `spine.toml`. Ein Bereich erscheint einmal, an der Stelle seines ersten
  Vorkommens.
- Beschreibungen eines Bereichs: in derselben Reihenfolge, jede einmal (gleich nach Entfernen der
  Leerzeichen am Rand), verbunden mit `; `. Ein Bereich ohne Beschreibung in einer Liste trägt
  nichts bei. Die Quelle (welche Wiki) erscheint nicht im Prompt.
  - Beispiel: eigene `homelab: servers, network`, Team `homelab: company servers, VPN` ergibt
    `- homelab: servers, network; company servers, VPN`.
  - Begründung (mit dem Nutzer, 2026-11-16): Gefiltert wird nach dem Namen; der Bereich ist also
    schon die Vereinigung beider Bedeutungen, und die Beschreibung sagt das dem LLM. Gewinnt nur
    eine Seite, ordnet das LLM gerade die Chats falsch zu, um die es geht.
- Die eigene `areas.txt` bleibt Pflicht wie heute (`[enrich] areas`, in der App die Karte
  Bereiche vor dem Sprachmodell; entschieden 2026-11-16). Ein Mitglied, dessen einzige Wiki die
  Team-Wiki ist, trägt die Liste des Teams ein; gleiche Einträge fallen beim Vereinigen zusammen.
  Sie optional zu machen, ginge durch Konfiguration, Prüfung und Einrichtung der App und ist
  verschoben, bis es jemand braucht.

### Fehler beim Lesen

Wie beim Vokabular aller Wikis (§5.5.5):

- Eigene `areas.txt` unlesbar oder ungültig: wie heute ein Fehler (Anreicherung stoppt vor dem
  ersten Aufruf, Sinks mit Filter melden ihn).
- `_meta/areas.txt` der **eigenen Wiki** unlesbar oder ungültig: ebenso ein Fehler.
- `_meta/areas.txt` einer **anderen Wiki** unlesbar oder ungültig, oder ihre Arbeitskopie fehlt:
  Diese Wiki trägt keine Bereiche bei. Eine Warnung nennt den Sink, die Anreicherung läuft mit den
  übrigen Listen, der Befehl endet mit rc 2. Begründung wie beim Vokabular: Ein Tippfehler eines
  Mitglieds darf nicht jede Instanz stoppen, und erst der Sync holt die Korrektur.
  - Bekannter Preis: Chats, die in dieser Zeit angereichert werden, bekommen die Bereiche dieser
    Wiki nicht und werden nicht von selbst neu angereichert. Ein `tags`-Filter, der einen ihrer
    Bereiche nennt, warnt in dieser Zeit wie unten („Ein Filter nennt einen Bereich, der in keiner
    Liste steht“) und läuft weiter. Das bleibt sichtbar (rc 2, Warnungen) und ist hingenommen.

### Wo die wirksame Liste gilt

Heute laufen alle Leser über `wiring.area_list(enrich)` (Sync, Anreicherung, Ingest mit
`--enrich`, `approval_view`, `spine check`) und in der App über `queries.settings.area_names`.
Beide lesen künftig die wirksame Liste. Die Vereinigung selbst gehört in eine Funktion des Kerns,
die die App mitbenutzt; die App rechnet nichts selbst.

- Die Kern-Funktion nimmt Pfade (die eigene Liste und die Arbeitskopie je Wiki), keine `Config`.
  So kann die App sie auch aufrufen, wenn `load_config` die `spine.toml` gerade ablehnt; die
  Arbeitskopien liest sie dann aus der rohen TOML, wie ihre Formulare es schon tun.
- Als eigene Liste nimmt die App weiter ihre `areas.txt` (wie heute `area_names`), der Kern
  `[enrich] areas`. Nennt `[enrich] areas` von Hand eine andere Datei, weichen beide ab wie
  heute schon; die Karte nennt das bereits (`areas_elsewhere`). (Entscheidung des Entwurfs.)

- `spine check` nennt im Ergebnis zu `[enrich]` die Zahl der Bereiche und, je Wiki mit
  `_meta/areas.txt`, wie viele sie beiträgt. Eine unlesbare Datei einer anderen Wiki ist dort eine
  Warnung, die der eigenen Wiki ein Fehler.
- Die Abdeckungsregel (§5.5.5: die Bereiche jeder anderen Wiki liegen in denen der eigenen) bleibt
  unverändert. Sie betrifft die Filter, nicht die Liste.

### Ein Filter nennt einen Bereich, der in keiner Liste steht

Entschieden 2026-11-16. Heute ist das ein harter Fehler (`wiring.preconditions_for`: „tags filter
names unknown area(s)“), der Sink läuft nicht. Mit der Vereinigung entsteht der Fall auch, wenn ein
Team einen Bereich aus seiner `_meta/areas.txt` entfernt oder umbenennt. Bliebe es ein Fehler,
stünde die Team-Wiki bei jedem Mitglied still, bis jeder seinen Filter von Hand anpasst.

- Künftig ist es eine **Warnung**: Der Sink läuft und filtert wie geschrieben (der alte Bereich
  trifft weiter die Chats, deren Anreicherung ihn trägt). Die Warnung nennt Sink und Bereiche, der
  Befehl endet mit rc 2. So bleibt ein Tippfehler im Filter sichtbar, legt aber nichts still.
- Das gilt überall, wo heute der Fehler kommt: `sync`, `run`, die Freigabe-Befehle
  (`approval_view`) und `spine check` (dort eine Warnung statt eines Fehlers).
- Unverändert ein Fehler bleibt: Ein Sink mit Filter, während die **eigene** Liste unlesbar ist
  (`area_error`); ohne sie gibt es keine wirksame Liste.

### App

- **Karte Bereiche:** Das Textfeld bearbeitet weiter nur die eigene `areas.txt`. Darunter zeigt
  die Karte je Wiki mit `_meta/areas.txt` deren Bereiche (nur lesend), etwa „aus Wiki team:
  kunden, netzwerk“. Die Zahl im Kopf der Karte ist die der wirksamen Liste.
- **Abweichende Beschreibung:** Führen zwei Listen denselben Bereich mit verschiedenen
  Beschreibungen, zeigt die Karte das an: „homelab ist in Wiki team anders beschrieben: company
  servers, VPN“. Ein Hinweis, kein Fehler.
- **Filter-Kästchen** in den Sink-Formularen: ein Kästchen je Bereich der wirksamen Liste.
  „nicht in der Liste“ gilt künftig für einen Bereich, der in keiner Liste steht (etwa nachdem das
  Team ihn entfernt hat).
- **Hinweis an der Wiki-Zeile:** Hat eine Wiki einen `tags`-Filter, und nennt ihre eigene
  `_meta/areas.txt` Bereiche, die der Filter nicht enthält, steht an ihrer Zeile: „Die Wiki führt
  Bereiche, die dein Filter nicht enthält: x, y“ mit einem Knopf **Aufnehmen**.
  - Der Knopf schreibt die Bereiche in `tags` dieses Sinks.
  - Hat die eigene Wiki einen Filter ohne diese Bereiche, verlangt die Abdeckungsregel, sie dort
    auch aufzunehmen. Der Hinweis sagt das vorher ausdrücklich („nimmt x, y auch in deine eigene
    Wiki auf“), und der Knopf schreibt beide. Ohne diese Zeile im Hinweis schreibt er nichts in
    die eigene Wiki.
  - Ohne `tags`-Filter nimmt die Wiki ohnehin alle Bereiche; dann gibt es keinen Hinweis.
  - Gilt nur für Wiki-Sinks: Nur sie führen `_meta/areas.txt`. Eine Team-Bank in Hindsight hat
    keine Bereichsdatei.
  - Wegklicken ohne Aufnehmen gibt es nicht. Der Hinweis bleibt, solange die Lücke besteht. Wer
    einen Bereich bewusst nicht teilen will, sieht ihn also dauerhaft; das ist hingenommen
    (wenige Team-Wikis, wenige Bereiche).
- **Gegenstück Entfernen** (entschieden 2026-11-16): Nennt der `tags`-Filter eines Sinks Bereiche,
  die in keiner Liste mehr stehen, steht an seiner Zeile „nicht mehr in der Liste: x“ mit einem
  Knopf **Entfernen**, der sie aus `tags` nimmt. Bleibt danach kein Bereich übrig, fragt der
  Hinweis nicht nach, sondern sagt vorher, dass der Sink dann alle Bereiche nimmt; der Knopf heißt
  dann **Entfernen (Filter fällt weg)**. Das gilt für jeden Sink mit Filter, auch eine Team-Bank.
- **Beitreten bei gefilterter eigener Wiki** (entschieden 2026-11-16: zweistufig hingenommen). Hat
  die eigene Wiki einen `tags`-Filter, verlangt die Abdeckungsregel schon beim Hinzufügen der
  Team-Wiki einen Filter. Ihre Bereiche kennt die App aber erst nach **Arbeitskopie anlegen**. Der
  Ablauf ist deshalb: mit einem gemeinsamen Bereich hinzufügen, Arbeitskopie anlegen, dann zeigt
  die Zeile die Bereiche des Teams mit **Aufnehmen**. Die Hilfe des Formulars sagt das in einem
  Satz, wenn die eigene Wiki einen Filter hat. Verworfen: `_meta/areas.txt` schon im Formular über
  die Forgejo-API zu lesen (deutlich mehr Bau für einen Fall, der nur mit gefilterter eigener Wiki
  auftritt).
- Wie alle Speicher-Wege der App prüft der Kern die geänderte `spine.toml` vor dem Schreiben.

### Doku

- `docs/wiki.md`: `_meta/areas.txt`, wer sie anlegt, wie die Vereinigung wirkt, dass alte Chats
  erst nach `spine enrich --all` und Replay neue Bereiche bekommen.
- `docs/app.md`: Karte Bereiche, Hinweis an der Wiki-Zeile.
- `areas.txt.example`: ein Satz, dass Wikis Bereiche beitragen können.
- V2-Spec: §5.3 und §5.5.5 bekommen je einen Verweis auf diese Entscheidungen, die Liste der
  Entscheidungen am Ende einen Eintrag.

## Dem Umsetzer überlassen

- Name und Form der Kern-Funktion für die wirksame Liste und wie sie die Warnungen zurückgibt
  (heute `(AreaList | None, str | None)`).
- Ob `AreaList` die Quelle je Bereich mitführt (für die App) oder die App die Dateien je Wiki
  einzeln über den Kern liest.
- Texte der Hinweise in der App, im Ton der bestehenden.
- Tests nach dem Muster der bestehenden für das Vokabular aller Wikis.
