# Fakten aus Chats in die Facts-Wiki (erste Scheibe): Design, Stand 2026-12-01

**Status: freigegeben (2026-12-01), danach am selben Abend vereinfacht: harte Fakten raus aus den Chat-Dateien, ein
Eingangskorb in der SSOT statt Markierungen.** Gleiches Dokument in beiden Repos (`thalamus` und `spine`, je
`docs/superpowers/specs/`). Folgt auf `2026-12-01-wikis-zusammenfuehren-notizen.md` (dort Anlass, Recherche, Zielbild
und die ganze Feature-Liste); dies ist die erste Scheibe daraus. **Die Scheibe ist Spine-Arbeit; in Thalamus ändert
sich nur die Doku.**

## Absicht

Die Facts-Wiki (kuratiert, rund 70 Seiten: Homelab, Garten, Küche) leidet daran, dass niemand Zeit findet, zu
dokumentieren. In Chats entstehen die Fakten aber ohnehin, und Spine zieht sie schon heute als harte Fakten heraus.
Diese Scheibe schließt die Lücke: Spine sammelt die Fakten aus Chats in einem Eingangskorb, gleicht sie mit der
Facts-Wiki ab, schlägt Änderungen an bestehenden Seiten vor, und ein Mensch sagt in der Spine-App pro Vorschlag Ja oder
Nein. Ja schreibt die Änderung.

Die Scheibe ist zugleich der Test für die große Frage aus den Notizen: ist die Komplexität des Zielbilds dem Ziel
angemessen? Sie enthält dessen größtes technisches Risiko (trifft ein LLM Seite und Stelle?) und beantwortet, was
Code nicht beantworten kann: bestätigt im Alltag wirklich jemand?

**KISS gilt durchgehend:** Wo ein Wunsch die Komplexität hochtreibt, wird zuerst gefragt, ob Vorhandenes (Git, die
SSOT, die Freigabe-Seite) es schon leistet, und was sich dabei streichen lässt.

## Ziele

- Harte Fakten stehen nicht mehr in den Chat-Dateien; die Anreicherung zieht sie weiter heraus, Spine sammelt sie im
  Eingangskorb der SSOT.
- Spine schlägt aus dem Eingangskorb Änderungen an **bestehenden** Seiten der Facts-Wiki vor: geänderte Werte und neue
  Einträge auf einer passenden Seite.
- Eine App-Seite „Unbestätigte Fakten“ zeigt jeden Vorschlag mit Vorher/Nachher und Beleg; Ja oder Nein.
- Ja schreibt genau diese Änderung in die Facts-Wiki. Entschiedene, schon vorhandene und zu alte Fakten verlassen den
  Eingangskorb.
- Die Facts-Wiki behält ihre Form (Listen, Tabellen, Rezepte), die der Mensch gewählt hat.

## Nicht-Ziele (spätere Scheiben)

- Neue Facts-Seiten oder neue Bereiche vorschlagen (Prio 5 der Notizen).
- Mensch-Seite/KI-Seite/Endseite (Prio 4), Korrekturnotizen über Thalamus (Prio 3), Agenten-Wikis.
- Jede Formatänderung an der Facts-Wiki: kein `verified` (kommt später, wenn Thalamus daraus Vertrauen ableitet),
  kein `log.md` (die Git-Historie leistet das).
- Pull Requests für die Facts-Wiki; Checkboxen im Merge-Request.
- Eine Liste vergangener Entscheidungen (Ja steht in der Git-Historie der Facts-Wiki; Nein hinterlässt nichts).
- Ein Feld „Ja, aber mit diesem Wert“ (kleinste Lösung, falls es im Alltag oft fehlt).
- Ablehnungsgründe in Prompts zurückführen.

## Anti-Ziele (wäre ein Fehlschlag, selbst wenn es technisch läuft)

- Spine ändert die Facts-Wiki ohne Ja eines Menschen.
- Eine Bestätigung im Chat zählt als Ja.
- Die Facts-Wiki wird an die Maschine angepasst (z. B. Tabellen zu Schlüssel-Wert-Listen umgebaut).
- Die Liste der Vorschläge wird so lang oder so verrauscht, dass niemand sie pflegt.
- Altes und neues Format oder alter und neuer Weg leben parallel.

## Rahmen

- **Ein Branch je Repo**, gleicher Name in `spine` und `thalamus`. `develop` bekommt bis zum Prüfpunkt nur
  Notfall-Fixes, die sofort in den Branch gemergt werden. Wir beide sind die einzigen Entwickler; `develop` ruhig zu
  halten liegt an uns.
- **Sauber einbauen:** Bestehendes wird, wo nötig, ersetzt; keine Kompatibilitätsschichten, kein Schalter. Spine-Wikis
  werden neu erzeugt (`spine wiki rewrite`).
- **Spines Architektur bleibt:** Ingest, Anreicherung und Sinks treffen sich nur in der SSOT; die App liest die SSOT
  nur und ändert Daten ausschließlich über die `spine`-CLI (als Job), wie die Freigabe-Seite.
- **Die Facts-Wiki liegt außerhalb des Branches** (echte Daten). Weil die Scheibe ihr Format nicht ändert, liest sie
  jeder Thalamus weiter, auch nach einem Verwerfen.
- **Zwei Leser:** Menschen lesen die Facts-Wiki in Forgejo/GitLab, Agenten über Thalamus. Was Spine wann auf wessen
  Ja geändert hat, steht in der Git-Historie (Forge, `facts_wiki_history`). Agenten holen Fakten aus der Facts-Wiki,
  nicht aus Chat-Zusammenfassungen.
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
- **C) Ein LLM-Aufruf pro betroffener Seite — gewählt.** Spine ordnet die Fakten Seiten zu, dann bekommt das LLM pro
  Seite die Seite und alle ihre Fakten und liefert einzelne Änderungen zurück. Kann jede Form, Kosten nach Seiten statt
  nach Fakten, Fakten einer Seite werden zusammen gesehen. Schwäche (LLM-Qualität, Zuordnung) fängt das Ja ab.

**Wo Fakten und Entscheidungen stehen** (betrachtet): als Markierung `[x]`/`[-]` an der Faktzeile der Chat-Datei, in
einer Tabelle dauerhafter Entscheidungen, oder in einem Eingangskorb. Gewählt: **Eingangskorb, harte Fakten raus aus
den Chat-Dateien.** Ein Fakt im Chat war zu einem Zeitpunkt richtig; ob er noch aktuell ist, sagt er nicht, und damit
fehlt auch der Wert für Agenten, die ohnehin in die Facts-Wiki schauen sollen. Der Fakt steht meist auch im Text der
Zusammenfassung. Ohne Faktliste entfallen das Rendern, das Erhalten von Haken beim Neuschreiben und die Sätze darüber in
Prompts und Doku. Geht die SSOT verloren, sind die bestätigten Fakten weiter in der Facts-Wiki.

## Mit dem Menschen entschieden

- Fakten sind heilig: Ziel ist, dass ein missverstandener Chat keine echten Daten ändert, nicht ein Merge-Request.
- Bestätigung im Chat zählt nicht (Missverständnisse).
- Bestätigt wird auf einer eigenen Seite der Spine-App, Ja/Nein, mit Vorher/Nachher (betroffene Stelle ±5 Zeilen);
  das macht Spine unabhängig von der Forge. Ein Link zum Chat bleibt nützlich.
- Ansatz C, ein LLM-Aufruf pro Seite.
- Branch je Repo, sauber einbauen (siehe Rahmen).
- Getestet wird an der echten Facts-Wiki (der einmalige Probelauf vorab an einer Kopie). Wahrscheinlich wird die
  Scheibe am Ende übernommen, wenn Komplexität und Bedienung nicht ausufern.
- Ein Ja setzt `updated` nicht: `updated` bleibt die Prüfung der ganzen Seite durch den Menschen.
- KISS-Schnitte: kein `log.md`, (vorerst) kein `verified`, keine Pull Requests für die Facts-Wiki, keine Auswahl unter
  Alternativen, keine Neuberechnung veralteter Vorschläge.
- **Harte Fakten raus aus den Chat-Zusammenfassungen; ein Eingangskorb in der SSOT.** Entschiedene oder zu alte Fakten
  werden aus ihm gelöscht; offene entscheidet der Mensch mit Ja/Nein. **Setzt ein neuerer Chat einen Wert neu, wird
  der Wert im Eingangskorb überschrieben.**
- Standard `_` für Interna (siehe Rahmen).

## Entwurf

### Überblick

```text
Chat → Anreicherung (harte Fakten, gibt es; nicht mehr in der Chat-Datei)
     → Sink "facts": Kandidaten in den Eingangskorb (ein Eintrag je Schlüssel + Scope; neuerer Chat überschreibt)
       Lauf über den Korb: zu alte löschen → offene ohne Vorschlag Seiten zuordnen (1 LLM-Aufruf je Lauf)
         keine Seite → löschen
         je betroffene Seite 1 LLM-Aufruf → Vorschläge; "steht schon so drin" → löschen
     → App "Unbestätigte Fakten": Ja / Nein / Neu abgleichen  (als Job: spine facts confirm|reject|release)
       Ja:   Stelle noch da? → ersetzen, Commit, Push in die Facts-Wiki; Vorschlag und Fakten löschen
             Stelle weg?     → Vorschlag löschen, Fakten bleiben im Korb und werden neu zugeordnet
       Nein: Vorschlag und Fakten löschen
```

### 0. Harte Fakten raus aus den Chat-Dateien

Die Chat-Datei bekommt keine Liste harter Fakten mehr: der Platzhalter `$hard_facts` entfällt aus den Chat-Vorlagen
(eine eigene Vorlage, die ihn noch nennt, ist ein Vorlagenfehler mit klarer Meldung), ebenso `_hard_fact`,
`keep_ticks` und seine Helfer samt Aufruf im Wiki-Sink, die Sätze über harte Fakten und Haken in den Prompts der
Anreicherung (`enrich.md`, `merge.md`) und der Themenseiten (`page.md`), in `SCHEMA.md`, den Sprachpaketen und der
Doku. Die Anreicherung zieht harte Fakten unverändert heraus (`result["hard_facts"]`); nur der Facts-Sink nutzt sie.
Bestehende Chat-Dateien bekommen die neue Form mit `spine wiki rewrite`. In Thalamus ändert sich nur die Doku, die
Spines Faktzeilen beschreibt.

### 1. Ein neuer Sink `facts`

Der Abgleich ist ein Sink mit dem Provider `facts` (neu in `SINK_BUILDERS`). Er liest wie jeder Sink die Chats hinter
seinem Cursor, wartet auf eine aktuelle Anreicherung und bekommt Cursor, Fehlerliste und Laufprotokoll vom
Sink-Runner. Er liest nur Anreicherungen, keine Chat-Dateien, und schreibt nichts in die Facts-Wiki.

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

- Ein `facts`-Sink braucht `[enrich]`. Ohne ist es ein Konfigurationsfehler.
- `spine check` prüft für ihn Klon, `origin`, Token und dass der Token **direkt** auf den Branch pushen darf. Einen
  Pull-Request-Weg gibt es nicht.
- `spine wiki init --sink facts` klont wie bei einem Wiki-Sink.
- Vor jedem Lauf holt der Sink die Facts-Wiki wie `confirm` (§8, Schritt 1): fetch und nur vorspulen, anders als der
  Pull eines Wiki-Sinks (der Liegengebliebenes committet und Spines Seite nimmt). Scheitert das, wird der Sink
  übersprungen (rc 2); die anderen Sinks laufen.
- **Alter:** `max_chat_age_days` (Standard 30). Fakten aus Chats, deren `chat_date` älter ist, kommen nicht in den Korb,
  und Einträge im Korb, die älter werden, werden gelöscht (samt ihrem Vorschlag). So erzeugen weder der erste Lauf noch
  eine neue Anreicherung aller Chats eine Flut.

### 2. Der Eingangskorb

Aus der Anreicherung eines Chats kommen die harten Fakten mit `status = "confirmed"`, nicht leerem `scope` und `origin`
in `observed` oder `user` in den Korb. (`recalled` verwirft Spine schon; was der Assistent vorschlägt, ist schon
`discussed`.)

Ein Eintrag je normalisiertem Schlüssel (Thema + Schlüssel) und Scope. **Ein neuerer Chat überschreibt** Wert, Chat
und Datum des Eintrags; ein älterer (etwa eine neue Anreicherung eines alten Chats) ändert nichts. Gehört der
überschriebene Eintrag zu einem offenen Vorschlag, wird dieser Vorschlag gelöscht; seine Einträge werden im selben Lauf
neu zugeordnet.

Ein Eintrag ist **erledigt**, wenn er entschieden ist (Ja oder Nein), wenn die Facts-Wiki ihn schon so enthält
(`same`), wenn keine Seite passt (`unrouted`) oder wenn die Änderung des LLM für ihn ungültig blieb (`failed`, §4). Ein
erledigter Eintrag bleibt als Grabstein im Korb, ohne Vorschlag: Er wird nicht mehr zugeordnet (ein `unrouted` erst
wieder, wenn die Facts-Wiki eine neue Seite bekommt, §3), nicht gezählt und weder in der App noch von `spine facts`
gezeigt. Den Korb verlässt er, wenn er zu alt wird, gezählt **ab seiner Entscheidung** (`settled_from`: sein
Chat-Datum beim Erledigen), auch wenn Chats ihn seither wiederholen; der nächste Chat, der ihn nennt, legt ihn neu an. Kommt derselbe Chat wieder (er ist gewachsen, neu angereichert,
`--replay`) oder nennt ein späterer Chat denselben Wert, bleibt der Eintrag erledigt; ein Chat, der nicht älter ist,
gibt ihm nur Chat und Datum. So kommt ein abgelehnter Fakt nicht wieder, und es kostet keinen Aufruf. Erst ein anderer
Wert aus einem nicht älteren Chat öffnet den Eintrag wieder (wie oben: überschreiben). `spine delete` eines Chats
löscht seine Einträge, erledigt oder nicht, samt den Vorschlägen, zu denen sie gehören; deren übrige Einträge werden
neu zugeordnet.

### 3. Zuordnung zu Seiten

Jeder Lauf arbeitet über die offenen Einträge des Korbs ohne Vorschlag (neue, überschriebene, aus verfallenen
Vorschlägen, aus gescheiterten Seiten). Ein LLM-Aufruf (je `route_batch` Einträge) bekommt den Seitenindex der
Facts-Wiki — Pfad,
Titel, `type`, `description` und Überschriften jeder Seite außer `README.md`, `INDEX.md` und Pfaden mit `_` — und die
Einträge (Thema, Schlüssel, Wert, Scope, Datum). Er liefert pro Eintrag einen Seitenpfad oder „keine“. Einträge ohne
Seite werden erledigt (§2) und gezählt (`unrouted`). Vor der Zuordnung merkt sich der Sink die Seiten der Facts-Wiki
(`fact_pages`); ist eine Seite neu seit dem letzten Lauf, öffnet er alle `unrouted`-Einträge wieder (`reopened`), und
dieser Lauf ordnet sie neu zu.

### 4. Ein Aufruf pro Seite

Für jede Seite mit neu zugeordneten Einträgen bekommt das LLM den
aktuellen Seitentext (aus Spines Klon, nach dem Pull) und alle Einträge der Seite mit Beleg. Es liefert eine Liste von
Änderungen; jede nennt:

- die Einträge, die sie umsetzt (einer oder mehrere, z. B. Port und Bind-Adresse in derselben Tabellenzeile),
- `kind`: `change` (Wert weicht ab oder fehlt) oder `same` (steht schon so da: Einträge erledigt, §2),
- `old`: ein Textausschnitt, der genau einmal auf der Seite vorkommt (der Anker),
- `new`: sein vollständiger Ersatz,
- eine Begründung in einem Satz (höchstens 200 Zeichen verlangt, ohne Abwägung; Spine behält höchstens 300, am
  Satzende gekürzt mit „…“: im Probelauf dachte das LLM dort laut, über 800 Zeichen).

Neues kommt als `change` des Ankers: `old` sind die vorhandenen Zeilen, neben die es gehört (die Tabellenzeile, der
Listenpunkt davor), `new` dieselben Zeilen plus die neuen, in der richtigen Reihenfolge. Eine eigene Art „einfügen“
gibt es nicht mehr: Im Probelauf schrieb das LLM den Anker mit in die einzufügenden Zeilen, sodass er doppelt dastand;
als Ersatz steht er genau einmal da. Der Prompt verlangt außerdem: in Sprache, Stil und Format der Seite schreiben (ein deutscher Fakt auf einer englischen
Seite wird englisch; Schlüssel nur so weit übersetzt, wie die Seite es tut; Werte wie Versionen, Ports, Image-Namen
wörtlich), und die vorhandene Tabelle, Liste oder den passenden Abschnitt fortsetzen statt eine neue Überschrift oder
Tabelle anzulegen, auch wenn der passende Abschnitt weiter unten steht oder noch leer ist.

Die Antwort wird geprüft: gültiges JSON, `old` kommt genau einmal vor, Änderungen überschneiden sich nicht, jeder
Eintrag kommt genau einmal vor, jede Zahl im Wert eines Fakts steht in einer Zeile, die die Änderung ändert oder
hinzufügt (nicht nur in einer, die sie unverändert behält: im Probelauf stand 30010 nur in der behaltenen
Thalamus-Zeile, die neue Zeile hatte 30012). Ein `old`, das sich von der Seite nur in Leerzeichen/Tabs am Zeilenende unterscheidet
und so genau einmal vorkommt, gilt als der Text der Seite (der Vorschlag speichert den Seitentext; der Mensch sieht den
Diff gegen die Seite). Eine ungültige Antwort bekommt eine Reparaturrunde (wie bei Themenseiten); ist auch die
ungültig, bleiben die Edits, die für sich gültig sind, und werden Vorschläge (sie ersetzen die offenen Vorschläge der
Seite); jeder andere fällt weg (`FACTS DROPPED <seite>: <grund>`, kein Fehler), und seine Fakten ruhen (`failed`).
Bleibt kein gültiger Edit oder lässt sich die Seite nicht lesen, scheitert die Seite für diesen Lauf (`FACTS FAILED
<seite>: <grund>`, rc 2): ihre offenen Vorschläge bleiben, ihre neu zugeordneten Einträge ruhen (`failed`). Ein
ruhender Fakt kommt erst mit einem anderen Wert zurück; so wird eine Seite nicht bei jedem Lauf neu gerechnet. Eine
gescheiterte Anfrage (Server, Netz) oder eine abgeschnittene Antwort erledigt nichts: der nächste Lauf ordnet neu zu.

### 5. SSOT

Drei neue Tabellen:

- `fact_inbox`: ein Eintrag je (Sink, normalisierter Schlüssel, normalisierter Scope): Thema, Schlüssel, Art, Wert,
  Scope, Status, Origin, Chat-Id, Chat-Datum, Id des Vorschlags oder leer, und ob und warum er erledigt ist
  (`confirmed`, `rejected`, `same`, `unrouted`, `failed`; leer, solange er offen ist), dazu `settled_from`, das
  Chat-Datum beim Erledigen, ab dem er altert.
- `fact_pages`: je Sink die Seiten der Facts-Wiki beim letzten Lauf (§3).
- `fact_proposals`: Id, Sink, Seite, `kind`, `old`, `new`, Begründung, Zeit.

Jeder Fakt steht so an genau einer Stelle; erledigte bleiben als Grabsteine, bis sie zu alt werden (§2). Beide
Tabellen gehören zu Spines Sicherung; gehen sie verloren, sind
die bestätigten Fakten weiter in der Facts-Wiki.

**Veraltet:** Ein Vorschlag wird nicht neu berechnet, wenn sich seine Seite ändert. Geprüft wird erst beim Ja: kommt
`old` nicht mehr genau einmal vor, hat jemand die Stelle inzwischen geändert; der Vorschlag wird gelöscht, nichts
geschrieben, seine Einträge bleiben ohne Vorschlag im Korb und werden im nächsten Lauf gegen den neuen Seitentext
abgeglichen (oft „steht schon so drin“). Die App zeigt einen solchen Vorschlag schon vorher als „Stelle geändert“ an
(beim Anzeigen gegen den aktuellen Seitentext geprüft, ohne zu schreiben; ebenso eine Seite, die fehlt oder sich nicht
lesen lässt, was die App ins Log schreibt). Statt **Ja** bietet sie dann **Neu abgleichen** an: Das ist `release`,
das den Vorschlag löscht und seine Einträge ohne Vorschlag in den Korb zurücklegt, ohne zu pullen und ohne etwas in
die Facts-Wiki zu schreiben (auch nicht, wenn `origin` die alte Stelle inzwischen wieder hat: geschrieben wird nur eine
Änderung, die der Mensch gesehen hat); **Nein** erledigt sie (§9).

### 6. App-Seite „Unbestätigte Fakten“

Ein Eintrag in der Navigation mit der Zahl offener Vorschläge, neben „Freigaben“, gebaut wie die Freigabe-Seite
(liest die SSOT nur, entscheidet über Jobs). Gruppiert nach Seite der Facts-Wiki, neueste Chats zuerst; jeder
Vorschlag zeigt:

- den Fakt oder die Fakten, Datum und Link zur Seite des Chats in der App, `origin` als „gesehen“ oder „von dir
  gesagt“,
- Vorher/Nachher als Diff der betroffenen Stelle mit ±5 Zeilen Kontext aus dem aktuellen Seitentext,
- die Begründung des LLM,
- **Ja** und **Nein**; ist die Stelle geändert (§5), statt **Ja** ein **Neu abgleichen** (`release`).

Die Seite liest nur die SSOT und, für Vorher/Nachher, die betroffenen Seiten der Facts-Wiki. Die App ist zweisprachig
(Deutsch/Englisch) wie der Rest.

### 7. CLI

- `spine facts list --sink NAME`: offene Vorschläge.
- `spine facts show ID --sink NAME`: ein Vorschlag mit Diff.
- `spine facts confirm ID… --sink NAME`: Ja.
- `spine facts reject ID… --sink NAME`: Nein.
- `spine facts reject ID --fact N [--fact M…] --sink NAME`: Nein nur für diese Fakten (in der App: ✗ neben jedem Fakt,
  wenn ein Vorschlag mehrere trägt; es markiert nur, im Browser, ohne JavaScript; solange etwas markiert ist, ist Ja
  ausgegraut mit rotem Hinweis, und „Markierte ablehnen“ steht für Nein). Die Fakten sind erledigt wie bei Nein, der
  Vorschlag gelöscht, seine übrigen Fakten zurück in den Korb; der nächste Lauf schreibt für sie einen neuen Edit. Ja
  bleibt pro Vorschlag: nur ein gezeigter Edit wird geschrieben. Nach jeder Entscheidung kommt die Seite an der Datei
  wieder, an der entschieden wurde.
- `spine facts release ID… --sink NAME`: Neu abgleichen (§5): Vorschlag löschen, Einträge zurück in den Korb, nichts
  pullen oder schreiben, kein `author` nötig.

### 8. Ja

In dieser Reihenfolge, pro Vorschlag:

1. Pull der Facts-Wiki wie vor jedem Lauf des Sinks: fetch und nur vorspulen (fast-forward), nie committen oder
   mergen. Eine nicht committete Änderung einer Datei, die git verfolgt, oder ein Commit, den `origin` nicht hat,
   bricht ab und nennt sie; der Mensch committet, pusht oder verwirft sie selbst.
2. `old` muss genau einmal vorkommen, sonst wird der Vorschlag gelöscht, seine Einträge bleiben im Korb, nichts wird
   geschrieben (die App sagt es).
3. `old` durch `new` ersetzen. Das Frontmatter bleibt unverändert (auch `updated`).
4. Ein Commit mit dem Autor wie bei Wiki-Commits; die Nachricht trägt alles, was sonst ein Log trüge:
   `spine: facts: homelab/ports.md: Grafana port = 3001`, im Text bestätigt von `<author>` (ohne `author` in
   `spine.toml` ist `confirm` ein Fehler), Chat-Id und Datum je Fakt.
5. Push auf den Branch. Wird er wegen eines konkurrierenden Commits abgelehnt, einmal neu pullen und ab Schritt 2
   wiederholen. Scheitert er dann noch (etwa fehlende Rechte), wird der lokale Commit verworfen, der Vorschlag bleibt
   offen, und der Fehler nennt den Grund.
6. Vorschlag löschen; seine Einträge sind erledigt (`confirmed`, Grabsteine bis sie zu alt werden, §2).

Mehrere Ja auf dieselbe Seite in einem Job werden nacheinander angewendet, jedes prüft Schritt 2 neu.

### 9. Nein

Vorschlag löschen; seine Einträge sind erledigt (`rejected`, Grabsteine bis sie zu alt werden, §2): Derselbe Fakt
wird nicht wieder vorgeschlagen, erst ein anderer Wert aus einem nicht älteren Chat. In die Facts-Wiki wird nichts
geschrieben. Ein falscher Fakt wird bei Bedarf in
der Zusammenfassung korrigiert.

### 10. Kosten und Protokoll

Pro Lauf höchstens ein Zuordnungsaufruf je `route_batch` Einträge und ein Aufruf je betroffener Seite (plus
Reparatur). Die Zeile des Sinks im Laufprotokoll, wie bei jedem Sink mit `finish` eingeleitet: `finish: inbox=… new=…
expired=… reopened=… routed=… unrouted=… pages=… proposals=… same=… failed=… calls=… repairs=… input_tokens=…
output_tokens=…`, davor je gescheiterter Seite `FACTS FAILED <seite>: <grund>` und je verworfenem Edit `FACTS DROPPED
<seite>: <grund>`.

### 11. Tests

- Chat-Dateien ohne Faktliste; `$hard_facts` in einer eigenen Vorlage ist ein Vorlagenfehler; alte Chat-Dateien mit
  Faktliste werden beim Neuschreiben ohne sie geschrieben.
- Einheiten: Filter, Überschreiben durch einen neueren Chat (und nicht durch einen älteren), Altern, Prüfung der
  LLM-Antwort (eindeutiges `old`, Überschneidung), Anwenden einer Änderung, Verfallen.
- Mit einem Fake-LLM und lokalen Git-Repos: Lauf → Vorschläge → `confirm` schreibt Seite und Commit-Nachricht,
  löscht den Vorschlag und erledigt seine Einträge; `reject` ebenso, ohne die Facts-Wiki anzufassen; „steht schon so
  drin“ → Einträge erledigt; derselbe Chat noch einmal → kein neuer Vorschlag, kein Aufruf; von Hand geänderte Stelle
  → Vorschlag weg, Einträge bleiben.
- App: Seite rendert offene Vorschläge, Ja/Nein starten die Jobs.
- **Probelauf mit echten Daten** vor dem Alltag: über die letzten 30 Tage der echten Chats gegen eine Kopie der
  Facts-Wiki; Vorschläge zählen und stichprobenartig lesen (wie viele sind Rauschen?).

## Prüfpunkt

Nach einigen Wochen im Alltag: Diff gegen `develop` (Umfang, neue Begriffe, angefasste und entfernte bestehende Teile),
Vorschläge pro Woche, Anteil Ja/Nein, Anteil `unrouted`. Dann entscheiden: mergen, weiterbauen oder verwerfen.

Dabei auch entscheiden: **Pull Requests ganz entfernen?** Bewährt sich der Weg über die App, könnten Spines
Pull-Request-Weg für Wikis (`mode = "pr_only"`, Fallback) und Thalamus' `<wiki>_propose` wegfallen; Agenten würden
dann ihre Vorschläge in denselben Korb in Spine geben (passt zu den Korrekturnotizen, Prio 3). Das spart in beiden
Repos einen guten Teil der Forge-Schicht, betrifft aber Bestehendes und gehört nicht in diese Scheibe.

## Dem Bauer überlassen

Wortlaut der Prompts, JSON-Schema der Antworten, Namen von Tabellen und Feldern, `route_batch` und andere Grenzen,
das Layout der App-Seite im Stil der Freigabe-Seite, die Texte beider Sprachen, wie der Seitenindex gebaut wird, wie
Schlüssel normalisiert werden.
