# Zusammenfassung lokal bearbeiten, bevor sie geteilt wird: Entwurf

Entwurf aus dem Gespräch mit dem Nutzer am 2026-11-16; Anstoß war die Frage eines Testers, ob man
eine Zusammenfassung vor „ok, teile die Zusammenfassung“ (`approval = "manual"`, `spine approve`)
noch lokal korrigieren kann. Vom Nutzer am 2026-11-16 freigegeben („Freigegeben“).

## 1. Absicht

Was einmal in einem git-Repo liegt, besonders in einem gepushten, bekommt man kaum wieder heraus.
Eine Zusammenfassung soll deshalb korrigiert werden können, **bevor** sie in irgendeiner Wiki in
einer Forge oder in einer Team-Bank landet. Das ist für die eigene Wiki kein Muss, nur ein Wunsch;
der größere Gewinn liegt woanders (Nutzer):

- **Die Heimat der Zusammenfassungen wird lokal.** Lokal hat man immer alle Chats. Die Frage „was
  lasse ich in meine my-wiki, damit es danach in andere Wikis darf?“ entfällt.
- **Die my-wiki ist keine Pflicht mehr.** Sie bleibt als Backup und als eigene Themensammlung
  sinnvoll, ist aber eine Wiki wie jede andere, mit eigener Freigabe.
- **Korrigiert wird an genau einer Stelle: lokal.** Das hält den Code einfach (Nutzer).

Die Hauptsorge des Nutzers ist das Frontend: Es braucht „Bearbeiten“ und „Speichern“. Das muss
klein bleiben (Textfeld, Knopf, kein JavaScript, keine neue Abhängigkeit).

Eine „Chat-Datei“ ist dabei immer nur die **Zusammenfassung** (Front Matter plus die gefüllte
Chat-Vorlage `spine/wiki/templates/chat.md`: Titel, Zusammenfassung, Entscheidungen,
Zustandsänderungen, Verworfen, Offene Fragen, Harte Fakten). Die Turns eines Chats stehen nie
darin, sie bleiben allein in der SSOT.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Eine lokale Heim-Wiki, die jede Zusammenfassung bekommt, sobald ihre Anreicherung aktuell ist,
  und von der alle anderen Wikis und jede Hindsight-Bank mit `content = "summary"` kopieren.
- In der App auf „Ansehen“ (Freigaben) den Text einer Zusammenfassung bearbeiten und speichern;
  dasselbe ohne App mit jedem Editor oder einem CLI-Befehl.
- Die ✎-Links in den Forge-Editor auf den Themenseiten entfallen; „Bearbeiten“ heißt überall
  lokal.
- Eine Korrektur erreicht auch die Themenseiten, ohne dass jemand `spine wiki regen` kennt: beim
  nächsten Lauf der Instanz, die die Seite pflegt (§5.5).

**Nicht-Ziele**
- Korrekturen in der Forge zurückholen. Eine Änderung in der Forge an einer Kopie überschreibt der
  nächste Lauf, wie heute schon bei jeder Wiki außer der Heim-Wiki (Nutzer: „nur lokal“).
- Eine Korrektur über das Wachsen eines Chats retten (§5.4). Kein Startwert für das LLM, keine
  Anzeige alter neben neuer Fassung (Nutzer: „unnötig komplex“).
- Topic-Labels, Bereiche oder den Titel im Front Matter in der App bearbeiten.
- Bestehende Wikis und Installationen. Keine Übergangshilfe im Code oder in der Doku, keine
  Sonderfälle für eine Heim-Wiki mit Forge (Nutzer: „Ignoriere bestehende Wikis oder
  Installationen“; Vorabversion).

**Anti-Ziele**
- Eine Frontend-Build-Kette, ein Markdown-Editor mit JavaScript oder eine neue Abhängigkeit.
- Ein zweiter Ort, an dem Korrekturen leben und der mit dem ersten abgeglichen werden muss.
- Etwas ist nur über die App bedienbar.
- Eine neue Tabelle oder Spalte in der SSOT-Datei.

## 3. Wie es heute ist (Stand `v2/develop`, 91d1daa)

- Die **Heim-Wiki** (`home = true`) rendert die Chat-Dateien aus der Anreicherung. Jede weitere
  Wiki und jede Hindsight-Bank mit `content = "summary"` kopiert sie aus der Arbeitskopie der
  Heim-Wiki. `spine approvals --show` und „Ansehen“ zeigen genau diese Kopie.
- Eine Chat-Datei wird einmal geschrieben und nur neu geschrieben, wenn sich der Chat ändert
  (`content_fingerprint`). Korrekturen überstehen damit `spine enrich --all`, eine neue
  `ENRICH_VERSION` und `sync --replay`. Wächst der Chat, ist die Korrektur weg.
- Am Ende jedes Laufs gleicht jede weitere Wiki ihre Kopien der Heim-Wiki an („Always like the
  home wiki“), ohne neue Freigabe. Eine Summary-Bank bekommt eine Korrektur ebenso.
- Hat die Heim-Wiki selbst `approval = "manual"`, entsteht ihre Chat-Datei erst nach der
  Freigabe; vorher gibt es nichts Bearbeitbares. Das ist die eigentliche Lücke.
- Die App richtet Wikis nur mit Forge ein. Eine lokale Wiki zeigt sie mit **lokal**, **Prüfen**
  und **Entfernen**, ohne **Ändern**.
- Der Kern kann schon alles, was eine lokale Heim-Wiki braucht: eine Wiki ohne Forge, ohne
  Seitenpflege (`maintain_pages = false`), mit `approval = "auto"`.

## 4. Ansätze

- **A (gewählt): Lokale Heim-Wiki.** Die Heim-Wiki wird ein git-Repo ohne Forge im Ordner der
  Instanz, nur mit Chat-Dateien. Der Kern bleibt fast unverändert, die Arbeit liegt in der App
  (Heim-Wiki anlegen, Textfeld zum Bearbeiten) und in einem kleinen CLI-Befehl. Haken: Die lokale
  git-Geschichte behält alte Fassungen. Sie liegt nur auf dem eigenen Rechner, wo die SSOT ohnehin
  die ganzen Chats hält.
- B: Korrekturen in einer eigenen Tabelle der SSOT-Datei (Anreicherung plus Korrektur). Lokal gäbe
  es kein git. Dafür müssten alle Kopien, die Summary-Banks und `approvals --show` aus einer neuen
  Darstellung lesen statt aus der Heim-Wiki, und Korrekturen bräuchten ein eigenes Backup (die
  Anreicherungen gehören nicht zu `spine export`). Deutlich mehr Umbau.
- C: Nichts bauen, nur erklären: die my-wiki als Heim-Wiki mit `approval = "auto"` in einem
  privaten Forge-Repo, dort korrigieren, dann fürs Team freigeben. Kein Code, aber der Text liegt
  vor der Korrektur schon in der Forge, und die my-wiki bleibt Pflicht.

Der Nutzer hat A gewählt.

## 5. Entwurf

### 5.1 Die lokale Heim-Wiki

Ein `[[sink]]` wie dieser:

```toml
[[sink]]
name           = "home"
provider       = "wiki"
repo           = "wikis/home"       # git init, keine Forge, kein origin
home           = true
maintain_pages = false              # nur Chat-Dateien: keine Seiten, kein LLM-Aufruf
# approval fehlt: "auto", sie bekommt jeden Chat mit aktueller Anreicherung
# tags fehlt: alle Bereiche, also deckt sie jede andere Wiki ab
```

- Sie bekommt jeden Chat, sobald seine Anreicherung aktuell ist. Jeder Lauf committet lokal, wie
  heute; gepusht wird nichts.
- Die my-wiki in der Forge wird eine weitere Wiki: Sie kopiert von der Heim-Wiki, hat ihre eigene
  `approval` und pflegt die Seiten (`maintain_pages = true`). Team-Wikis und Summary-Banks bleiben,
  wie sie sind. Wer auch vor der my-wiki korrigieren will, gibt ihr `approval = "manual"`; mit
  `"auto"` geht jede Zusammenfassung wie heute ungeprüft in deren Forge.
- Ohne jede Wiki in einer Forge ist die Heim-Wiki auch allein sinnvoll, etwa für eine Instanz, die
  nur eine Team-Bank mit Zusammenfassungen beliefert.

**Im Kern** ändert sich dafür (Rest bleibt):
- `spine wiki regen` und `relabel` ohne `--sink` meinen heute die Heim-Wiki, die künftig keine
  Seiten pflegt und sie ablehnt. Neu: ohne `--sink` die einzige Wiki mit `maintain_pages = true`;
  gibt es mehrere, verlangt der Befehl `--sink` und nennt sie. (Eigene Entscheidung.)

### 5.2 Bearbeiten: ein CLI-Befehl

`spine wiki edit <document_id> --file PATH` (`--file -` liest von stdin) ersetzt den **Rumpf** der
Chat-Datei des Chats in der Arbeitskopie der Heim-Wiki. Das Front Matter bleibt byte-gleich,
also auch `content_fingerprint`, `topics` und `author`.

- Die Datei wird wie heute gefunden (`chatfile`: die drei Namen) und atomar geschrieben. Ohne
  Datei (der Chat wartet noch auf seine Anreicherung), mit unlesbarem Front Matter oder bei einem
  unbekannten Chat endet der Befehl mit einer Meldung und rc 2 und schreibt nichts.
- Ein leerer Rumpf (nur Leerraum) wird abgelehnt, als Schutz gegen ein versehentlich geleertes
  Feld. (Eigene Entscheidung.)
- `--fingerprint FP` (optional): Der Befehl schreibt nur, wenn das Front Matter der Datei diesen
  `content_fingerprint` trägt, sonst rc 2 mit „der Chat hat sich geändert, seine Zusammenfassung
  wurde neu geschrieben; lade sie neu“. Die App gibt ihn immer mit (§5.3). So legt ein Formular,
  das offen blieb, während ein Lauf die Datei für einen gewachsenen Chat neu schrieb, keinen
  alten Text unter das neue Front Matter. Das ist ein seltener Randfall: Die Prüfung gehört nur
  hinein, solange sie so einfach bleibt wie ein Vergleich mit dem schon gelesenen Front Matter und
  ein verstecktes Feld; wird sie in der Umsetzung aufwendiger, entfällt sie (Nutzer).
- Der Befehl committet nicht; die Änderung geht wie jede Handänderung in den nächsten Commit eines
  Laufs. Er braucht weder `[enrich]` noch einen Pull.
- Ohne App und ohne Befehl geht dasselbe mit jedem Editor direkt in `wikis/home/chats/…`.

Weitergegeben wird die Korrektur über den bestehenden Mechanismus: Der Fingerprint bleibt gleich,
also übernimmt jede weitere Wiki den Text am Ende des nächsten Laufs, und eine Summary-Bank
bekommt ihn ebenso. Der Status in den Freigaben ändert sich durch eine Korrektur nicht (eine
Freigabe bindet den Inhalt des Chats, nicht einen Text). Damit gilt:

- **vor der Freigabe korrigieren:** korrigieren, freigeben, nächster Lauf liefert den korrigierten
  Text;
- **nach der Freigabe korrigieren:** geht wie heute ohne neue Freigabe an alle Ziele, die den Chat
  schon haben, als Chat-Datei bzw. Dokument der Bank, und die Themenseiten, die den Chat schon
  eingearbeitet haben, werden neu erzeugt (§5.5).

### 5.3 Bearbeiten in der App

Die Seite „Ansehen“ (`spine_app/web/templates/approval.html`) zeigt heute den Text, den das Ziel
bekäme, in einem `<pre>`. Für ein Ziel, das Zusammenfassungen bekommt (eine Wiki oder eine
Hindsight-Bank mit `content = "summary"`) und den Chat listet:

```text
┌ Das bekäme team-ada ───────────────────────────── [Kopieren] ┐
│ (Front Matter, nur lesend, wie heute im <pre>)               │
│ ┌──────────────────────────────────────────────────────────┐ │
│ │ # Caddy als Reverse-Proxy                                │ │
│ │ claude-chat · 2026-11-12                                 │ │
│ │ ## Zusammenfassung                                       │ │
│ │ …                                                        │ │
│ └──────────────────────────────────────────────────────────┘ │
│ [Speichern]  Gilt für jedes Ziel, das diesen Chat bekommt.   │
└──────────────────────────────────────────────────────────────┘
```

- Ein Textfeld mit dem Rumpf aus der Heim-Wiki, ein Knopf **Speichern**, ein Satz Hilfe: Die
  Korrektur gilt für jedes Ziel, das den Chat bekommt, und erreicht die, die ihn schon haben, mit
  dem nächsten Lauf.
- **Speichern** ruft `spine wiki edit <id> --fingerprint <fp> --file -` auf und gibt den Text auf
  stdin; die App schreibt keine Daten selbst. `<fp>` ist der `content_fingerprint`, den die Seite
  beim Laden gezeigt hat (verstecktes Feld). Der Aufruf läuft **synchron** in der Anfrage, als
  eigener kurzer Kindprozess mit Zeitlimit, nicht über den Runner der Läufe: Er dauert
  Millisekunden, und die Seite soll danach den gespeicherten Text oder die Meldung zeigen. Danach
  lädt die Seite neu und zeigt den gespeicherten Text. Eine Fehlermeldung des Kerns steht über dem
  Feld, der eingegebene Text bleibt im Feld erhalten. (Eigene Entscheidung.)
- Abgelehnt wie **Freigeben**, solange ein Lauf der App läuft (`locked`). Einen Lauf, der die Datei
  inzwischen neu geschrieben hat (auch im Terminal), fängt `--fingerprint` ab; ein Lauf, der genau
  im selben Augenblick schreibt, ist nicht abgesichert (KISS, in `docs/app.md` erwähnen).
- Für ein Ziel, das ganze Chats bekommt (Hindsight `content = "chat"`, Radar), und für einen
  Chat, den das Ziel nicht listet (wartet, Bereichsfilter), bleibt die Seite wie heute: `<pre>`,
  kein Feld.
- Der POST unterliegt dem bestehenden Schutz der App (Host, Origin, Cookie).

### 5.4 Wenn der Chat wächst

Wie heute: Die Heim-Wiki schreibt die Chat-Datei aus der neuen Anreicherung neu, die Korrektur ist
weg. Ein Ziel mit Freigabe fragt den Chat ohnehin wieder („geändert“); das ist der Moment, den
neuen Text anzusehen und nötigenfalls wieder zu korrigieren. Die alte Fassung steht in der lokalen
git-Geschichte. Nichts darüber hinaus (Nutzer).

### 5.5 Die Themenseiten: Korrekturen fließen ein, ✎-Links entfallen

**Eine korrigierte Quelle erzeugt die Seite neu.** Heute fließt eine korrigierte Chat-Datei nur ein,
wenn die Seite aus anderem Grund aus allen Chats neu erzeugt wird (`spine wiki regen`, eine
Aufteilung, eine entfernte, gewachsene oder verspätete Quelle). Ein neuer Chat wird nur
aufgefaltet; die korrigierte alte Datei liest das LLM dabei nicht. Wer nur die App kennt, sähe
seine Korrektur also zufällig oder nie auf der Seite.

- Die Seitendaten (`_meta/pages/<thema>.json`, `sources`: ref → Fingerabdruck) merken sich je Quelle
  künftig einen Fingerabdruck des **Rumpfs** der Chat-Datei statt des `content_fingerprint`
  (`spine/wiki/plan.py`, die Prüfung „changed chat“). Ein gewachsener Chat ändert den Rumpf
  ebenso, ein geänderter Rumpf ist also dasselbe wie heute „Quelle geändert“: Die Seite wird aus
  allen ihren Chats neu erzeugt. Das Front Matter zählt nicht mit, so löst etwa `relabel` oder eine
  `author`-Zeile nichts aus. (Ob der Grund im Protokoll weiter „changed chat“ heißt oder eigens
  „edited chat“, entscheidet die Umsetzung.)
- Neu erzeugt wird nur von der Instanz, die die Seiten der Wiki pflegt (`maintain_pages = true`),
  bei ihrem nächsten Lauf; alle anderen schreiben nur Chat-Dateien. Damit kann man rechnen:
  - **eigene my-wiki:** nach dem nächsten eigenen Lauf;
  - **Team-Wiki, die ein anderer Nutzer pflegt:** nach dem eigenen nächsten Lauf (er gleicht die Kopie an
    und pusht sie) und dem nächsten Lauf des Pflegers.
- Kosten: ein LLM-Durchgang über alle Chats jeder betroffenen Seite, nur wenn jemand korrigiert.
  **Einmalig** erzeugt der erste Lauf danach jede Seite neu, weil ihre Seitendaten noch den alten
  Fingerabdruck tragen (Vorabversion, keine Übergangslösung; im Gespräch genannt).

**Die ✎-Links entfallen.**
- Die Quellen auf einer Themenseite bekommen keinen `[✎](…/_edit/…)` mehr (`PageContext.edit_url`,
  `spine/wiki/pagefile.py`, und wo `spine/sink/wiki.py` und `spine/wiki/pages.py` ihn
  durchreichen). Jede Wiki mit Forge ist künftig eine Kopie, deren Korrektur der nächste Lauf
  überschreibt; der Link würde in die Irre führen. Die Seiten werden dafür ohnehin einmal neu
  erzeugt (oben).
- `review.md` behält seine Links: den Editor-Link für eine unlesbare Chat-Datei (das ist eine
  Reparatur, keine Korrektur: der Abgleich überspringt unlesbare Dateien) und die
  `history`-Links der Seiten. (Eigene Entscheidung.)
- Der GitLab-Zweig (`claude/add-gitlab-forge-4c2290`) lässt den Link „In GitLab/Forgejo
  bearbeiten“ auf der Chat-Seite der App weg (mit dessen Session abgesprochen, Nutzer).

### 5.6 Die App legt die Heim-Wiki immer an

- **Beim Start der App und direkt nach dem Speichern der Einstellungen zum Sprachmodell** prüft die
  App: Ist `[enrich]` eingerichtet und hat keine Wiki `home = true`, schreibt sie den `[[sink]]`
  aus §5.1 in `spine.toml` und legt die Arbeitskopie mit `spine wiki init --sink home` an
  (synchron, ein `git init` dauert Millisekunden). Ohne `[enrich]` noch nicht: Der Kern überspringt
  eine Wiki ohne Anreicherung mit rc 2, jeder Lauf einer Instanz ohne Sprachmodell scheiterte
  sonst. (Nutzer: „immer anlegen, wenn es beim Start noch keine gibt“; die Bedingung `[enrich]`
  und der Zeitpunkt nach dem Speichern sind eigene Entscheidung.) Ist der Name `home` belegt,
  zeigt die Übersicht eine Meldung und legt nichts an.
- Neu im Kern: `spine wiki init` an einer Wiki ohne Forge macht `git init` in `repo` statt eines
  Klons (heute lehnt es ab); ein Repo, das schon da ist, bleibt, wie es ist. Ohne `--sink` meint
  `init` weiter die Heim-Wiki.
- Eine Wiki, die über das Formular dazukommt, ist nie die Heim-Wiki: `save_wiki` setzt kein
  `home = true` mehr auf eine Forge-Wiki. Die Hindsight-Form bietet Zusammenfassungen an, sobald die
  Heim-Wiki da ist.
- In **Einstellungen › Wiki** steht die Heim-Wiki zuerst, als **lokal** mit einer Zeile „Heimat
  deiner Zusammenfassungen, bleibt auf diesem Rechner“, mit **Prüfen**, ohne **Ändern** und ohne
  **Entfernen**; die App legt sie beim nächsten Start ohnehin wieder an. (Eigene Entscheidung.)
- Die **Übersicht** zählt heute „Themen mit einer Seite in der Heim-Wiki“; die Heim-Wiki hat keine
  Seiten mehr. Neu: die Themenseiten der Wiki(s), die Seiten pflegen; bei genau einer wie bisher.
  (Wie bei mehreren genau zu zählen ist, bleibt der Umsetzung überlassen.)

## 6. Doku

- `docs/wiki.md`: die Heim-Wiki als lokale Wiki ohne Forge und ohne Seiten (Setting it up,
  Several wikis), „Edit links“ ohne ✎ auf Seiten, „When a page is written“ und „Correcting a
  page“ (eine korrigierte Quelle erzeugt die Seite neu), `spine wiki edit`, `wiki init` an einer
  Wiki ohne Forge, `regen`/`relabel` ohne `--sink`.
- `docs/app.md`: Bearbeiten auf „Ansehen“, die automatisch angelegte Heim-Wiki, Übersicht, Hilfe der
  Freigaben-Seite.
- `docs/sinks.md`, wo die Heim-Wiki als Quelle der Summary-Banks beschrieben ist.

## 7. Der Umsetzung überlassen

- Wie die App den Rumpf vom Front Matter trennt und wieder zusammensetzt (die Lesefunktion hinter
  `approvals --show` liefert heute den ganzen Text); Zeilenenden so erhalten, wie der Kern sie
  schreibt.
- Wo der neue CLI-Befehl im Code liegt (`spine/wiki/chatfile.py` hat das Finden und Schreiben).
- Das Zählen der Themen in der Übersicht bei mehreren seitenpflegenden Wikis.

## Umsetzung (Nachtrag)

Wo die Umsetzung vom Entwurf abweicht oder ihn genauer fasst:

- `Overview` statt `OverviewView`.
- Meldungen `?error=` stehen an der eben gespeicherten Karte (`error=home` an „Sprachmodell“).
- Die Kopfzeilen stehen im `<pre>`, der Rumpf im Textfeld; „Kopieren“ kopiert im Bearbeiten-Modus
  den Text des Feldes.
- `run_spine` macht aus CRLF LF.
- „Name `home` belegt“ steht nur im Log; die Übersicht zeigt den allgemeinen Hinweis.
- Eine Heim-Wiki mit Forge (von Hand) zählt nicht als fehlend.
- `wiki edit` liest UTF-8 (BOM erlaubt), auch von stdin, unabhängig vom Gebietsschema.
- Die Heim-Wiki bekommt eine lokale git-Identität (`spine` / `spine@localhost`), wenn git keine
  findet.
- Ohne `[enrich]` lässt sich die Heim-Wiki entfernen; mit `[enrich]` bleibt sie.
- Eine fehlende Arbeitskopie heißt bei jeder Wiki `(run spine wiki init)`.
