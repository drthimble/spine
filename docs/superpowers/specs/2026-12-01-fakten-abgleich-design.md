# Fakten aus Chats in die Facts-Wiki (erste Scheibe): Design, Stand 2026-12-01

**Status: Entwurf, wartet auf Freigabe.** Gleiches Dokument in beiden Repos (`thalamus` und `spine`, je
`docs/superpowers/specs/`). Folgt auf `2026-12-01-wikis-zusammenfuehren-notizen.md` (dort Anlass, Recherche,
Zielbild und die ganze Feature-Liste); dies ist die erste Scheibe daraus. **Die Scheibe ist reine Spine-Arbeit;
Thalamus bleibt unverändert.**

## Absicht

Die Facts-Wiki (kuratiert, rund 70 Seiten: Homelab, Garten, Küche) leidet daran, dass niemand Zeit findet, zu
dokumentieren. In Chats entstehen die Fakten aber ohnehin, und Spine zieht sie schon heute als harte Fakten heraus.
Diese Scheibe schließt die Lücke: Spine gleicht die Fakten aus Chats mit der Facts-Wiki ab, schlägt Änderungen an
bestehenden Seiten vor, und ein Mensch sagt in der Spine-App pro Vorschlag Ja oder Nein. Ja schreibt die Änderung,
Nein wird gemerkt.

Die Scheibe ist zugleich der Test für die große Frage aus den Notizen: ist die Komplexität des Zielbilds dem Ziel
angemessen? Sie enthält dessen größtes technisches Risiko (trifft ein LLM Seite und Stelle?) und beantwortet, was
Code nicht beantworten kann: bestätigt im Alltag wirklich jemand?

**KISS gilt durchgehend:** Wo ein Wunsch die Komplexität hochtreibt, wird zuerst gefragt, ob Vorhandenes (Git, die
SSOT, die Freigabe-Seite) es schon leistet.

## Ziele

- Spine schlägt aus Chat-Fakten Änderungen an **bestehenden** Seiten der Facts-Wiki vor: geänderte Werte und neue
  Einträge auf einer passenden Seite.
- Eine App-Seite „Unbestätigte Fakten“ zeigt jeden Vorschlag mit Vorher/Nachher und Beleg; Ja oder Nein.
- Ja schreibt genau diese Änderung in die Facts-Wiki und markiert den Fakt in der Chat-Datei des Home-Wikis mit
  `[x]`; Nein markiert ihn mit `[-]`. Die Chat-Datei ist der einzige Ort, an dem Entscheidungen stehen.
- Ein entschiedener Fakt kommt nicht wieder.
- Die Facts-Wiki behält ihre Form (Listen, Tabellen, Rezepte), die der Mensch gewählt hat.

## Nicht-Ziele (spätere Scheiben)

- Neue Facts-Seiten oder neue Bereiche vorschlagen (Prio 5 der Notizen).
- Mensch-Seite/KI-Seite/Endseite (Prio 4), Korrekturnotizen über Thalamus (Prio 3), Agenten-Wikis.
- Jede Formatänderung an der Facts-Wiki: kein `verified` (kommt später, wenn Thalamus daraus Vertrauen ableitet),
  kein `log.md` (die Git-Historie leistet das).
- Pull Requests für die Facts-Wiki; Checkboxen im Merge-Request.
- Eine Auswahl unter mehreren Werten desselben Fakts; ein Feld „Ja, aber mit diesem Wert“ (kleinste Lösung, falls
  eine Auswahl im Alltag oft fehlt).
- Ein dritter Zustand „komplett falsch“: ein falscher Fakt wird in der Zusammenfassung korrigiert (Home-Wiki,
  `spine wiki edit` oder das Feld in der App); ein Knopf „Falsch: aus der Zusammenfassung entfernen“ wäre ein
  späterer Zusatz.
- Eine Liste der entschiedenen Vorschläge in der App (die Markierungen und die Git-Historie sind der Überblick).
- Ablehnungsgründe in Prompts zurückführen.
- Eine Liste veralteter Seiten mit Links zu Chats (Idee für später).

## Anti-Ziele (wäre ein Fehlschlag, selbst wenn es technisch läuft)

- Spine ändert die Facts-Wiki ohne Ja eines Menschen.
- Eine Bestätigung im Chat zählt als Ja.
- Die Facts-Wiki wird an die Maschine angepasst (z. B. Tabellen zu Schlüssel-Wert-Listen umgebaut).
- Die Liste der Vorschläge wird so lang oder so verrauscht, dass niemand sie pflegt.
- Altes und neues Format oder alter und neuer Weg leben parallel.

## Rahmen

- **Ein Branch je Repo**, gleicher Name in `spine` und `thalamus`, beide werden zusammen installiert (in dieser
  Scheibe ändert sich nur Spine). `develop` bekommt bis zum Prüfpunkt nur Notfall-Fixes, die sofort in den Branch
  gemergt werden. Wir beide sind die einzigen Entwickler; `develop` ruhig zu halten liegt an uns.
- **Sauber einbauen:** Bestehendes wird, wo nötig, ersetzt; keine Kompatibilitätsschichten, kein Schalter.
- **Spines Architektur bleibt:** Ingest, Anreicherung und Sinks treffen sich nur in der SSOT; die App liest die SSOT
  nur und ändert Daten ausschließlich über die `spine`-CLI (als Job), wie die Freigabe-Seite.
- **Die Facts-Wiki liegt außerhalb des Branches** (echte Daten). Weil die Scheibe ihr Format nicht ändert, liest sie
  jeder Thalamus weiter, auch nach einem Verwerfen.
- **Zwei Leser:** Menschen lesen die Facts-Wiki in Forgejo/GitLab, Agenten über Thalamus. Was Spine wann auf wessen
  Ja geändert hat, steht in der Git-Historie (Forge, `facts_wiki_history`).
- **Standard `_`:** Was mit `_` beginnt, sind Interna von Spine und Thalamus: kein Mensch fasst sie an, kein Agent
  durchsucht sie. Diese Scheibe legt nichts dergleichen in der Facts-Wiki an.

## Ansätze (betrachtet)

Seiten der Facts-Wiki haben sehr unterschiedliche Formen: `garden/lavendel.md` ist eine Liste
`- **Blüte**: Juni-Juli`, `homelab/ports.md` eine Tabelle mit einer Zeile pro Dienst und sieben Spalten, Rezepte
sind Fließtext. Spines Fakten sind immer Thema + Schlüssel + Wert (+ `scope`, `status`, `origin`).

- **A) Starrer Abgleich ohne LLM** (Zeile `- **Schlüssel**: Wert` suchen, Wert tauschen): exakt und billig, aber nur
  für Listen; die Facts-Wiki müsste an die Maschine angepasst werden (Anti-Ziel).
- **B) Ein LLM-Aufruf pro Fakt:** kann jede Form, aber viele Aufrufe, und mehrere Fakten derselben Seite erzeugen
  einander widersprechende Vorschläge.
- **C) Ein LLM-Aufruf pro betroffener Seite — gewählt.** Spine ordnet die neuen Fakten Seiten zu, dann bekommt das LLM
  pro Seite die Seite und alle ihre Fakten und liefert einzelne Änderungen zurück. Kann jede Form, Kosten nach Seiten
  statt nach Fakten, Fakten einer Seite werden zusammen gesehen. Schwäche (LLM-Qualität, Zuordnung) fängt das Ja ab.

## Mit dem Menschen entschieden

- Fakten sind heilig: Ziel ist, dass ein missverstandener Chat keine echten Daten ändert, nicht ein Merge-Request.
- Bestätigung im Chat zählt nicht (Missverständnisse).
- Bestätigt wird auf einer eigenen Seite der Spine-App, Ja/Nein, mit Vorher/Nachher (betroffene Stelle ±5 Zeilen);
  das macht Spine unabhängig von der Forge.
- Fakten und Haken bleiben in den Chat-Dateien; den Haken setzt die App bei Ja. Menschen prüfen die Fakten in der App,
  nicht in den Chat-Dateien. Ein Link zum Chat bleibt nützlich.
- **Eine Wahrheit:** Entscheidungen stehen nur in der Chat-Datei des Home-Wikis, nicht zusätzlich in der SSOT (sonst
  drohen widersprüchliche Zustände). `[ ]` offen, `[x]` steht in der Facts-Wiki, `[-]` Nein. Die SSOT hält nur die
  offenen Vorschläge als Arbeitsliste.
- Meldet der Seitenaufruf „steht schon so drin“, setzt Spine `[x]` selbst (der Haken heißt „abgeglichen mit der
  Facts-Wiki“).
- Ansatz C, ein LLM-Aufruf pro Seite.
- Branch je Repo, sauber einbauen (siehe Rahmen).
- Getestet wird an der echten Facts-Wiki (der einmalige Probelauf vorab an einer Kopie). Wahrscheinlich wird die
  Scheibe am Ende übernommen, wenn Komplexität und Bedienung nicht ausufern.
- Ein Ja setzt `updated` nicht: `updated` bleibt die Prüfung der ganzen Seite durch den Menschen.
- KISS-Schnitte: kein `log.md`, (vorerst) kein `verified`, keine Pull Requests für die Facts-Wiki, keine Auswahl unter
  Alternativen (nur der neueste Wert, ältere als Info), keine Neuberechnung veralteter Vorschläge.
- Standard `_` für Interna (siehe Rahmen).

## Entwurf

### Überblick

```text
Chat → Anreicherung (harte Fakten, gibt es)
     → Sink "facts": Kandidaten filtern und zusammenfassen → Zuordnung zu Seiten (1 LLM-Aufruf je Lauf)
       → je betroffene Seite 1 LLM-Aufruf → Vorschläge (SSOT)
       "steht schon so drin" → [x] in der Chat-Datei
     → App "Unbestätigte Fakten": Ja / Nein  (als Job: spine facts confirm|reject)
       Ja:   Stelle noch da? → ersetzen, Commit, Push in die Facts-Wiki; [x] in der Chat-Datei des Home-Wikis
             Stelle weg?     → verfallen (Vorschlag gelöscht, Fakt bleibt [ ])
       Nein: [-] in der Chat-Datei des Home-Wikis
```

### 1. Ein neuer Sink `facts`

Der Abgleich ist ein Sink mit dem Provider `facts` (neu in `SINK_BUILDERS`). Er liest wie jeder Sink die Chats hinter
seinem Cursor, wartet auf eine aktuelle Anreicherung und bekommt Cursor, Fehlerliste und Laufprotokoll vom
Sink-Runner. Er schreibt nichts in die Facts-Wiki; er legt nur Vorschläge in der SSOT ab.

```toml
[wikis.facts]                       # die Verbindung, die Thalamus schon liest (gleiche Tabelle)
web_url    = "https://git.example/you/facts"
forge      = "forgejo"
token_file = ".facts-token"         # Spine braucht direktes Push-Recht auf den Branch

[sinks.facts]
provider = "facts"
wiki     = "facts"
repo     = "wikis/facts"            # Spines eigener Klon der Facts-Wiki
```

- Ein `facts`-Sink braucht `[enrich]` und ein Home-Wiki (für die Haken). Ohne beides ist es ein Konfigurationsfehler.
- `spine check` prüft für ihn Klon, `origin`, Token und dass der Token **direkt** auf den Branch pushen darf. Einen
  Pull-Request-Weg gibt es nicht.
- `spine wiki init --sink facts` klont wie bei einem Wiki-Sink.
- **Erster Lauf:** Der Cursor eines neuen `facts`-Sinks startet bei den Chats der letzten `backfill_days` Tage
  (Standard 30), damit der Start keine Flut erzeugt. Älteres holt ein ausdrücklicher Lauf mit `--since`.
  *Meine Wahl.*

### 2. Kandidaten

Aus der Anreicherung eines Chats zählen die harten Fakten mit `status = "confirmed"`, nicht leerem `scope` und
`origin` in `observed` oder `user`. (`recalled` verwirft Spine schon; was der Assistent vorschlägt, ist schon
`discussed`.)

**Nur offene Fakten** (`[ ]` in der Chat-Datei des Home-Wikis) werden Kandidaten; `[x]` und `[-]` sind entschieden.
Dafür liest der Sink nur die Chat-Dateien der Chats, die er in diesem Lauf verarbeitet (neue oder gewachsene Chats
hinter seinem Cursor), nie die ganze Wiki. Der `facts`-Sink läuft deshalb nach dem Home-Wiki, damit dessen
Chat-Dateien schon geschrieben sind. Das Neuschreiben einer Chat-Datei erhält `[-]` wie heute die Haken (gleiche
Logik wie `keep_ticks`).

**Derselbe Fakt mit wechselnden Werten** (über viele Chats: Port 3000, dann 3001, dann 3002): Kandidaten mit gleichem
normalisiertem Schlüssel und gleichem Scope werden zusammengefasst. Vorgeschlagen wird nur der Wert des neuesten
Chats; die älteren Werte stehen beim Vorschlag als Info („vorher in Chats: 3001, 28.11.“). Ja oder Nein markiert alle
Fakten der Gruppe. Ist der neueste Wert falsch: Nein; den richtigen Wert trägt der Mensch dann von Hand ein.

### 3. Zuordnung zu Seiten

Ein LLM-Aufruf je Lauf (sofern es Kandidaten gibt) bekommt den Seitenindex der Facts-Wiki — Pfad, Titel, `type`,
`description` und Überschriften jeder Seite außer `README.md`, `INDEX.md` und Pfaden mit `_` — und die Kandidaten
(Thema, Schlüssel, Wert, Scope, Datum). Er liefert pro Kandidat einen Seitenpfad oder „keine“. Kandidaten ohne Seite
fallen in dieser Scheibe weg und werden nur gezählt (`unrouted`). Mehr als `route_batch` Kandidaten werden auf
mehrere Aufrufe verteilt.

### 4. Ein Aufruf pro Seite

Für jede Seite mit Kandidaten bekommt das LLM den aktuellen Seitentext (aus Spines Klon, nach dem Pull) und ihre
Kandidaten mit Beleg, dazu die Fakten der noch offenen Vorschläge dieser Seite. Es liefert eine Liste von Änderungen;
jede nennt:

- die Fakten, die sie umsetzt (ein oder mehrere Kandidaten),
- `kind`: `change` (Wert weicht ab), `add` (neu auf der Seite) oder `same` (steht schon so da: kein Vorschlag, Spine
  setzt `[x]` an den Fakten),
- `old`: ein Textausschnitt, der genau einmal auf der Seite vorkommt (bei `add` die Zeile, hinter der eingefügt wird),
- `new`: der Ersatz (bei `add` die einzufügenden Zeilen),
- eine Begründung in einem Satz.

Die neuen Vorschläge ersetzen die bisher offenen Vorschläge dieser Seite (so gibt es nie zwei offene Vorschläge, die
sich widersprechen). Die Antwort wird geprüft: gültiges JSON, `old` kommt genau einmal vor, Änderungen einer Seite
überschneiden sich nicht, jeder Fakt kommt höchstens einmal vor. Eine ungültige Antwort bekommt eine Reparaturrunde
(wie bei Themenseiten); scheitert auch die, scheitert die Seite für diesen Lauf (`FACTS FAILED <seite>: <grund>`,
rc 2), ihre Kandidaten bleiben und der nächste Lauf versucht es wieder.

### 5. Offene Vorschläge in der SSOT (Arbeitsliste)

Neue Tabelle `fact_proposals`, nur für **offene** Vorschläge: Id, Sink, Seitenpfad, `kind`, `old`, `new`, Begründung,
die Fakten (Chat-Id, Chat-Datei, Thema, Schlüssel, Wert, Scope, Status, Origin, Chat-Datum), die älteren Werte als
Info. Kein Zustandsfeld, keine Tabelle entschiedener Fakten: Ist ein Vorschlag entschieden oder verfallen, wird er
gelöscht; die Entscheidung steht in der Chat-Datei (`[x]`, `[-]`) und, bei Ja, als Commit in der Facts-Wiki. Geht die
Arbeitsliste verloren, rechnet ein Lauf mit `--since` sie aus den offenen Fakten neu.

**Veraltet:** Ein Vorschlag wird nicht neu berechnet, wenn sich seine Seite ändert. Geprüft wird erst beim Ja: kommt
`old` nicht mehr genau einmal vor, hat jemand die Stelle inzwischen geändert; der Vorschlag verfällt (wird gelöscht),
nichts wird geschrieben, die Fakten bleiben `[ ]`. Die App zeigt einen solchen Vorschlag schon vorher als „Stelle
geändert“ an (beim Anzeigen gegen den aktuellen Seitentext geprüft, ohne zu schreiben). Damit dreht auch ein Vorschlag
aus einem älteren Chat keinen Wert zurück, den der Mensch inzwischen von Hand geändert hat. Ebenso beim Ja und beim
Nein: Sind die Fakten in ihren Chat-Dateien inzwischen von Hand markiert (`[x]` oder `[-]`), ist der Vorschlag schon
entschieden und wird nur gelöscht.

### 6. App-Seite „Unbestätigte Fakten“

Ein Eintrag in der Navigation mit der Zahl offener Vorschläge, neben „Freigaben“, gebaut wie die Freigabe-Seite
(liest die SSOT nur, entscheidet über Jobs). Gruppiert nach Seite der Facts-Wiki, neueste Chats zuerst; jeder
Vorschlag zeigt:

- den Fakt oder die Fakten, Datum und Link zur Seite des Chats in der App (das Home-Wiki hat nicht unbedingt eine
  Forge), `origin` als „gesehen“ oder „von dir gesagt“,
- ältere Werte desselben Fakts als Info,
- Vorher/Nachher als Diff der betroffenen Stelle mit ±5 Zeilen Kontext aus dem aktuellen Seitentext,
- die Begründung des LLM,
- **Ja** und **Nein** (Nein mit optionalem Grund).

Die Seite liest nur die Arbeitsliste in der SSOT und, für Vorher/Nachher, die betroffenen Seiten der Facts-Wiki; sie
durchsucht keine Chat-Dateien. Die App ist zweisprachig (Deutsch/Englisch) wie der Rest.

### 7. CLI

- `spine facts list [--sink NAME]`: offene Vorschläge.
- `spine facts show ID`: ein Vorschlag mit Diff.
- `spine facts confirm ID…`: Ja.
- `spine facts reject ID… [--reason TEXT]`: Nein.

### 8. Ja

In dieser Reihenfolge, pro Vorschlag:

1. Pull der Facts-Wiki (wie der Pull eines Wiki-Sinks: fetch, merge; ein Konflikt bricht ab und nennt ihn).
2. Sind die Fakten in ihren Chat-Dateien schon markiert, wird der Vorschlag nur gelöscht. `old` muss genau einmal
   vorkommen, sonst verfällt der Vorschlag und nichts wird geschrieben (die App sagt es).
3. `old` durch `new` ersetzen. Das Frontmatter bleibt unverändert (auch `updated`).
4. Ein Commit mit dem Autor wie bei Wiki-Commits; die Nachricht trägt alles, was sonst ein Log trüge:
   `spine: facts: homelab/ports.md: Grafana 3000 → 3001`, im Text bestätigt von `<author>` (ohne `author` in
   `spine.toml` ist `confirm` ein Fehler), Chat-Id und Datum.
5. Push auf den Branch. Wird er wegen eines konkurrierenden Commits abgelehnt, einmal neu pullen und ab Schritt 2
   wiederholen. Scheitert er dann noch (etwa fehlende Rechte), wird der lokale Commit verworfen, der Vorschlag bleibt
   offen, und der Fehler nennt den Grund.
6. Haken setzen: In der Chat-Datei jedes beteiligten Fakts im Home-Wiki wird `- [ ]` zu `- [x]`, committet sofort wie
   `spine wiki edit`; hat das Home-Wiki eine Forge, publiziert es wie sonst auch. Die anderen Wikis bekommen den Haken
   mit ihrem nächsten Lauf (Kopie aus dem Home-Wiki). Dann wird der Vorschlag gelöscht. Scheitert das Setzen des
   Hakens, wird der Vorschlag trotzdem gelöscht: Der Fakt bleibt `[ ]`, der nächste Lauf, der seinen Chat verarbeitet,
   findet ihn „steht schon so drin“ und setzt `[x]` selbst. Es gibt keine Liste ausstehender Haken.

Mehrere Ja auf dieselbe Seite in einem Job werden nacheinander angewendet, jedes prüft Schritt 2 neu.

### 9. Nein

In der Chat-Datei jedes beteiligten Fakts im Home-Wiki wird `- [ ]` zu `- [-]`, committet wie beim Ja; der Vorschlag
wird gelöscht. In die Facts-Wiki wird nichts geschrieben. Ein Nein heißt „nicht in die Facts-Wiki“ (falsch oder nicht
wert); ein falscher Fakt wird zusätzlich in der Zusammenfassung korrigiert (siehe Nicht-Ziele). Der optionale Grund
steht in der Commit-Nachricht. Forgejo und GitHub zeigen `[-]` als Text, nicht als Checkbox; Thalamus erkennt die
Zeile dann nicht mehr als Fakt.

### 10. Kosten und Protokoll

Pro Lauf höchstens ein Zuordnungsaufruf je `route_batch` Kandidaten und ein Aufruf je betroffener Seite (plus
Reparatur). Die Zeile des Sinks im Laufprotokoll: `facts: candidates=… routed=… unrouted=… pages=… proposals_new=…
same=… calls=… input_tokens=… output_tokens=…`.

### 11. Tests

- Einheiten: Kandidatenfilter (nur `[ ]`) und Zusammenfassen wechselnder Werte, Prüfung der LLM-Antwort (eindeutiges
  `old`, Überschneidung), Anwenden einer Änderung, Verfallen, `[-]` überlebt das Neuschreiben einer Chat-Datei.
- Mit einem Fake-LLM und lokalen Git-Repos (Facts-Wiki, Home-Wiki): Lauf → Vorschläge → `confirm` schreibt Seite,
  Commit-Nachricht und `[x]`; `reject` schreibt nur `[-]`; „steht schon so drin“ → `[x]` ohne Vorschlag; von Hand
  geänderte Stelle → verfällt; von Hand markierter Fakt → Vorschlag gelöscht.
- App: Seite rendert offene Vorschläge, Ja/Nein starten die Jobs.
- **Probelauf mit echten Daten** vor dem Alltag: über die letzten 30 Tage der echten Chats gegen eine Kopie der
  Facts-Wiki; Vorschläge zählen und stichprobenartig lesen (wie viele sind Rauschen?).

## Prüfpunkt

Nach einigen Wochen im Alltag: Diff gegen `develop` (Umfang, neue Begriffe, angefasste bestehende Teile), Vorschläge
pro Woche, Anteil Ja/Nein (aus den Commits), Anteil `unrouted`. Dann entscheiden: mergen, weiterbauen oder verwerfen.

Dabei auch entscheiden: **Pull Requests ganz entfernen?** Bewährt sich der Weg über die App, könnten Spines
Pull-Request-Weg für Wikis (`mode = "pr_only"`, Fallback) und Thalamus' `<wiki>_propose` wegfallen; Agenten würden
dann ihre Vorschläge in dieselbe Liste in Spine geben (passt zu den Korrekturnotizen, Prio 3). Das spart in beiden
Repos einen guten Teil der Forge-Schicht, betrifft aber Bestehendes und gehört nicht in diese Scheibe.

## Dem Bauer überlassen

Wortlaut der Prompts, JSON-Schema der Antworten, Namen von Tabellen und Feldern, `route_batch` und andere Grenzen,
das Layout der App-Seite im Stil der Freigabe-Seite, die Texte beider Sprachen, wie der Seitenindex gebaut wird, wie
Schlüssel normalisiert werden.
