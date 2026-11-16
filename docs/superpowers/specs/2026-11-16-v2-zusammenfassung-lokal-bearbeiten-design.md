# Zusammenfassung lokal bearbeiten, bevor sie geteilt wird: Entwurf

Entwurf aus dem Gespräch mit dem Nutzer am 2026-11-16; Anstoß war die Frage eines Testers, ob man
eine Zusammenfassung vor „ok, teile die Zusammenfassung“ (`approval = "manual"`, `spine approve`)
noch lokal korrigieren kann.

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

**Nicht-Ziele**
- Korrekturen in der Forge zurückholen. Eine Änderung in der Forge an einer Kopie überschreibt der
  nächste Lauf, wie heute schon bei jeder Wiki außer der Heim-Wiki (Nutzer: „nur lokal“).
- Eine Korrektur über das Wachsen eines Chats retten (§5.4). Kein Startwert für das LLM, keine
  Anzeige alter neben neuer Fassung (Nutzer: „unnötig komplex“).
- Topic-Labels, Bereiche oder den Titel im Front Matter in der App bearbeiten.
- Eine Übergangshilfe für bestehende Instanzen im Code oder in der Doku (Vorabversion; der Nutzer
  stellt `home` von Hand um).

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
  alten Text unter das neue Front Matter. (Eigene Entscheidung, aus der Prüfung des Entwurfs.)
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
  schon haben, als Chat-Datei bzw. Dokument der Bank. **Die Themenseiten** einer Wiki, die den
  Chat schon eingearbeitet haben, behalten den alten Inhalt, bis `spine wiki regen <thema>` sie
  neu erzeugt; das ist heute genauso („Correcting a page“) und bleibt so. Die Hilfe beim Speichern
  sagt es in einem Halbsatz. (Eigene Entscheidung: Ziel des Vorhabens ist die Korrektur *vor* der
  Freigabe; danach gilt das heutige Verhalten.)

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

### 5.5 Die ✎-Links entfallen

- Die Quellen auf einer Themenseite bekommen keinen `[✎](…/_edit/…)` mehr (`PageContext.edit_url`,
  `spine/wiki/pagefile.py`, und wo `spine/sink/wiki.py` und `spine/wiki/pages.py` ihn
  durchreichen). Jede Wiki mit Forge ist künftig eine Kopie, deren Korrektur der nächste Lauf
  überschreibt; der Link würde in die Irre führen. Der erste Lauf danach schreibt jede Seite
  einmal neu, ohne LLM-Aufruf, wie heute beim Einschalten einer Forge.
- `review.md` behält seine Links: den Editor-Link für eine unlesbare Chat-Datei (das ist eine
  Reparatur, keine Korrektur: der Abgleich überspringt unlesbare Dateien) und die
  `history`-Links der Seiten. (Eigene Entscheidung.)
- **Abstimmung mit dem GitLab-Zweig** (`claude/add-gitlab-forge-4c2290`, noch nicht in
  `v2/develop`): Er ändert dieselben Stellen (`spine/wiki/init.py`, `forge.py` mit den
  Edit-/History-URLs; laut seinem Plan `docs/superpowers/plans/2026-11-16-v2-gitlab-app.md` in
  Task 1 auch `save_wiki`, `NO_LOCAL_EDIT`/`NO_LOCAL_INIT`, die Wiki-Karte in `settings.html` und
  `docs/app.md`). Task 2 dort verlinkt die Chat-Seite mit „In GitLab/Forgejo bearbeiten“; das
  widerspricht diesem Entwurf: Task 2 entfällt oder behält nur den Link **Verlauf** (lesen).
  **Reihenfolge:** Der GitLab-Zweig landet zuerst; dieses Vorhaben wird danach auf `v2/develop`
  geplant und gebaut. (Eigene Entscheidung.)

### 5.6 Die App richtet die Heim-Wiki ein

- **Sobald die erste Wiki oder die erste Hindsight-Bank mit `content = "summary"` eingerichtet
  wird und die Instanz noch gar keine Wiki hat**, schreibt die App den `[[sink]]` aus §5.1 mit in
  `spine.toml`. Kein eigenes Formular. Die neue Forge-Wiki ist dann eine weitere Wiki ohne `home`.
  (Eigene Entscheidung: der Zeitpunkt, und `home` als Name; ist der Name belegt, lehnt die App mit
  einer Meldung ab.)
- **Die Arbeitskopie** legt der vorhandene Knopf **Arbeitskopie anlegen** an, der künftig auch
  bei einer Wiki ohne Forge erscheint und dort `spine wiki init --sink home` startet, als Job wie
  heute; die Zeile der Wiki nennt ihn als nächsten Schritt. Neu im Kern: `spine wiki init` an
  einer Wiki ohne Forge macht `git init` in `repo` statt eines Klons (heute lehnt es ab); ein
  Repo, das schon da ist, bleibt, wie es ist. Ohne `--sink` meint `init` weiter die Heim-Wiki.
  Der Hinweis „Arbeitskopie fehlt“ der Übersicht gilt für jede Wiki ohne Arbeitskopie, mit oder
  ohne Forge. (Eigene Entscheidung: kein automatisch gestarteter Job, der bestehende Knopf reicht.)
- **Eine Instanz, die schon eine Wiki hat** (heute die Heim-Wiki, ausdrücklich oder als einzige),
  behält ihre Heim-Wiki: Die App setzt beim Hinzufügen einer zweiten Wiki wie heute `home = true`
  auf die vorhandene, und eine Summary-Bank kopiert von ihr. Die Heim-Wiki zieht nie über die App
  um (§5.7). `spine wiki edit` und das Feld funktionieren auch an einer Heim-Wiki mit Forge; die
  Korrektur geht dann mit dem nächsten Lauf in deren Forge. Keine Sperre, keine Warnung.
  (Eigene Entscheidung.)
- In **Einstellungen › Wiki** steht die Heim-Wiki zuerst, als **lokal** mit einer Zeile „Heimat
  deiner Zusammenfassungen, bleibt auf diesem Rechner“, mit **Prüfen**, ohne **Ändern**. Entfernen
  geht wie heute erst als letzte Wiki.
- Die Hindsight-Form sagt heute, Zusammenfassungen seien erst wählbar, wenn eine Wiki eingerichtet
  ist; künftig legt die Wahl die Heim-Wiki mit an.
- Die **Übersicht** zählt heute „Themen mit einer Seite in der Heim-Wiki“; die Heim-Wiki hat keine
  Seiten mehr. Neu: die Themenseiten der Wiki(s), die Seiten pflegen; bei genau einer wie bisher.
  (Wie bei mehreren genau zu zählen ist, bleibt der Umsetzung überlassen.)

### 5.7 Bestehende Instanzen

Keine Übergangshilfe im Code oder in der Doku. Der Nutzer legt die lokale Heim-Wiki von Hand an
und setzt `home` um (Vorabversion).

## 6. Doku

- `docs/wiki.md`: die Heim-Wiki als lokale Wiki ohne Forge und ohne Seiten (Setting it up,
  Several wikis), „Edit links“ ohne ✎ auf Seiten, `spine wiki edit`, `regen`/`relabel` ohne
  `--sink`.
- `docs/app.md`: Bearbeiten auf „Ansehen“, die automatisch angelegte Heim-Wiki, Übersicht, Hilfe der
  Freigaben-Seite.
- `docs/sinks.md`, wo die Heim-Wiki als Quelle der Summary-Banks beschrieben ist.

## 7. Der Umsetzung überlassen

- Wie die App den Rumpf vom Front Matter trennt und wieder zusammensetzt (die Lesefunktion hinter
  `approvals --show` liefert heute den ganzen Text); Zeilenenden so erhalten, wie der Kern sie
  schreibt.
- Wo der neue CLI-Befehl im Code liegt (`spine/wiki/chatfile.py` hat das Finden und Schreiben).
- Das Zählen der Themen in der Übersicht bei mehreren seitenpflegenden Wikis.
