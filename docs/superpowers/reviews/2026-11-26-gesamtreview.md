# Gesamtreview Spine, Thalamus, Dr.Thimble (2026-11-26)

**Anlass:** „Zeit für Reviews.“ Jedes Projekt für sich (toter Code, Sinn und Abdeckung der Tests, Komplexität)
und alle im Zusammenspiel (Frontend, Schnittstellen, Optimierung). Umgesetzt ist, was keine Funktion kostet;
alles, was ein Feature in Frage stellt, steht unten zum Besprechen.

**Vorgehen:** sieben Prüfer (Opus) parallel und nur lesend: Spine-Kern, Spine-Wiki, Spine-App, Spine-Tests (mit
36 Mutationen in einer Kopie), Thalamus, Schnittstellen samt Dr.Thimble, Frontend beider Apps (mit gerenderten
Seiten und Screenshots). Umgesetzt in Paketen je Repo; nach jedem Paket ein unabhängiger Prüfer, dessen Befunde
behoben und nachgeprüft wurden. Was die Reviews vom 18.11. und 24.11. entschieden haben, war den Prüfern
mitgegeben und taucht hier nicht wieder auf. Die Einzelbefunde mit Belegen (englisch) liegen nur im Scratchpad
der Sitzung; was davon zählt, steht hier.

**Zweige (nichts gepusht, nichts gemergt):**

| Repo | Zweig | Basis | Commits |
|---|---|---|---|
| Spine | `claude/knowledge-projects-review-979d17` | `v2/develop` 5a1ee12 (+ Merge von 1edb6ce) | 46 (+1 Merge) |
| Thalamus | `claude/review-2026-11-26` | `v2/develop` 3117694 | 29 |
| Dr.Thimble | `claude/review-2026-11-26` | `main` 25b7f67 | 7 |

**Tests:** alle drei Suiten auf dem Endstand grün: Spine 4328 (vorher 4312; 20 doppelte oder tautologische entfernt,
neue für jeden Fix und für die Lücken) in 214 statt 340 Sekunden; Thalamus 1575 (vorher 1533); Dr.Thimble 154 und 2
übersprungene (pwsh fehlt). Ein echtes Zip aus den Review-Zweigen (`DrThimble-26k26x38`: beide Wheels `2.0.0rc2`,
beide Constraints-Dateien) ist gebaut; ein Zip von früher in der Nacht wurde testweise installiert und bekam genau
die gelockten Versionen.

**Umfang:** Spine-Code +549/−421 Zeilen (die Fixes bringen Codes, Kataloge und Prüfungen mit, das Aufräumen nimmt
etwa so viel wieder weg), Spine-Tests +6024/−5776 (davon rund 5800 die verschobene Einstellungs-Testdatei);
Thalamus-Code +366/−198, -Tests +320/−111.

## Gesamtbild

- **Kein toter Code in nennenswertem Umfang.** Die AST-Suche über alle drei Repos (samt Templates, JS, Katalogen
  und den jeweils anderen Repos) fand im Spine-Kern und in der Wiki nichts, in der App eine Konstante und eine
  Template-Variable, in Thalamus eine Funktion nur für Tests und ein paar kopierte CSS-Regeln.
- **Die Tests sind gut.** Keine Mocks, 97–98 % Zeilenabdeckung, Mutationen in Löschen, Sink-Runner, Ingest und
  Log wurden alle gefangen. Die eine echte Lücke lag in der Wiederherstellung (jetzt geschlossen).
- **Die wichtigsten Funde lagen an den Schnittstellen:** Dinge, die jede Seite für sich richtig macht und die erst
  zusammen schiefgehen (Branch-Regel, `tag` gegen `tags`, Links mit Klammern, die Rechteprüfung bei
  `fetch_result`).
- **Die Frontends sind ein Design**, Thalamus hatte nur Drift und Einzelfälle. Jetzt angeglichen.

## Umgesetzt

### Fehler (mit Test, der vorher fehlschlug)

- **Thalamus, Rechte:** `fetch_result` lieferte ein Ergebnis noch bis zu einer Stunde, nachdem dem Nutzer das
  Leserecht auf die Quelle entzogen war; auch Warnzeilen von `memory_search_all` nannten die Quelle weiter (z. B.
  einen Entwurfstitel). Jetzt prüft `fetch_result` die aktuellen Rechte vor und nach dem Warten, filtert Treffer
  und Warnungen gesperrter Quellen, ein Job gehört dem Token (Hash), nicht nur Nutzer und Token-Name, und die
  Jobliste zeigt nur noch erlaubte Tools.
- **Schnittstelle, Branch-Namen:** Thalamus verwarf eine ganze Wiki still, wenn ihr Branch Zeichen enthielt, die
  Spine erlaubt (`release+1`, `feat@x`, `über`). Thalamus nutzt jetzt Spines Regel (gits Regeln).
  **Merkbar:** `a..b` oder `x.lock` lehnt nun auch Thalamus ab.
- **Schnittstelle, Tags:** Themenseiten schrieben `tag: "x"`, Thalamus liest nur `tags`; in Thalamus' Suche zählte
  keine Themenseite als getaggt. Jetzt `tags: ["x"]`.
- **Schnittstelle, Links:** Spine schreibt `\[`/`\]` in Linktexte; Thalamus fand solche Links nicht und warnte
  „nicht verlinkt“. Regex angepasst.
- **Schnittstelle, Steuerzeichen:** DEL und C1-Zeichen in einem Chat-Titel machten Thalamus' YAML-Leser die ganze
  Front Matter unlesbar. Spine maskiert sie jetzt.
- **Spine, Wiederherstellung:** `spine restore` brach nach erfolgreicher Wiederherstellung mit einem Traceback ab,
  wenn der Stempel keine `files`-Zähler hatte (Rest von K1). Der Laufeintrag zählt jetzt, was wiederhergestellt
  wurde. **Merkbar:** die Zahlen im Laufeintrag heißen „geänderte Dateien“ statt „Dateien im Zip“; angezeigt
  werden sie nirgends.
- **Spine, Übersetzung:** Ein TOML-Syntaxfehler stand auf der Einstellungsseite englisch und mit doppeltem Pfad;
  die Gründe „noch nicht im Home-Wiki“/„noch nicht zusammengefasst“ kamen in der Vorschau und in der Übersicht
  englisch an. Jetzt kodiert und übersetzt.
- **Spine, laut scheitern:** Ein Wiki mit `maintain_pages = false` nahm `page_template`, `page_prompt`,
  `split_prompt`, die fünf Seiten-Schwellen, `review_limit` und `recent_limit` an und ignorierte sie. Jetzt ein
  Config-Fehler. **Merkbar:** eine handgeschriebene Config mit solchen Schlüsseln lädt nicht mehr; die App
  schreibt sie nie.
- **Thalamus, Log-Seite:** eine kaputte Zeitangabe in einer Log-Zeile hätte die Seite mit 500 abstürzen lassen.

### Aufräumen ohne Funktionsverlust

- **Spine-App:** `summary_edit.py` aufgelöst (ein Aufrufer, drei Rückrufe), je ein Helfer für „Schlüssel in
  `secrets/<datei>`“ (war dreimal da), „Vorschau mit Rückfrage“ (zweimal), „URL mit `@` ausblenden“ (sechsmal);
  `ensure_running` in `start` aufgegangen; tote Konstante und Template-Variable; die Namen der Restore-Reste
  kommen aus dem Kern statt als Literale.
- **Spine-Kern:** ein `post_json` für Hindsight und Radar, ein `iter_checks`, der Ingest nimmt nicht mehr den
  Timeout eines bestimmten Fetchers, `EventLog.read` und Rückgabewerte, die nur Tests lasen, entfernt.
- **Thalamus:** `tool_owners` (nur Tests), der V1-Hinweis „'type' is gone“, ein zweiter Leser des Aufruf-Logs (die
  Seite las die Datei zweimal), doppelte Tests.
- **Dr.Thimble:** ein Test, der nur Konstanten wiederholte; das Python-Pin „3.14“ nicht mehr als Literal in drei
  Testdateien (die echte Prüfung in `build_zip.py` bleibt).
- **Tests Spine:** die Wiederherstellung ist jetzt auch mit einer WAL getestet, die der Checkpoint nicht leeren
  kann, mit verwaisten Nebendateien, einem Fehler vor dem Beiseiteschieben und einem Wiki-Ordner, den eine
  ignorierte Datei hält (vorher überlebten 4 von 10 Mutationen dort); Fakten-Übernahme bei von Hand geänderten
  Zeilen; drei Ingest-Tests, die selbstlöschende Formate auf die committeten Fixtures richteten, gehen über eine
  Kopie; 20 doppelte oder tautologische Tests entfernt (die „print as before“-Kopien des Katalogs, doppelte
  Config-Fehler, Log- und Hash-Tests), Hilfsfunktionen und Fakes einmal statt bis zu viermal, „Review Focus
  N“-Marken weg, `test_app_settings_web.py` (5866 Zeilen) nach den vier Einstellungsseiten geteilt. Ein geteilter
  Jinja-Cache für die Testsitzung: die Suite läuft in rund 210 statt 340 Sekunden.

### Zusammenspiel und Design

- **Name:** Spine sagt überall „Thalamus“ statt „knowledge-proxy“, auch in `SCHEMA.md` und `wiki-schema.toml`,
  die es in jede Wiki schreibt (**merkbar:** ein Commit je Wiki beim nächsten Lauf).
- **Verträge dokumentiert:** Thalamus' README nennt, worauf Spine und Dr.Thimble sich verlassen; Dr.Thimbles README
  ergänzt den gemeinsamen bin-Ordner, das gui-script und Spines Start von Thalamus.
- **Installer:** nennen Spines Knöpfe englisch mit deutschem Namen in Klammern („Quit (Beenden)“).
- **Thalamus-Frontend wie Spine:** Zeiten wie in Spine („26. November 2026, 21:03“) statt vier Formaten, erste
  Tabellenspalte bricht nicht mehr um, Knöpfe einer Zeile gleich groß, Nutzerfilter wie Spines Filter (mit
  „Kein Filter“, der dem Live-Filter folgt), Seitenhilfe mit Abstand, Felder eines Modellformulars auf einer
  Linie, Code in Feldhilfen als Code, ein Verb je Handlung („Ändern“, „… hinzufügen“, „Entfernen“ für
  Config-Einträge), Prüf-Panel mit Live-Region und den Klick-Schutzen aus Spine, Tab-Titel nennen den Tab, leere
  Listen sagen es in einer Zeile, Gruppenspalte „Schreibt“ nennt die Quellen wie „Liest“.
- **Spine-Frontend:** „Aufnehmen“/„Entfernen“ in den Tag-Hinweisen waren nicht als Knöpfe erkennbar (gleiche
  Farbe wie der Hinweis); „Dateien hinzufügen“. Die zwei geteilten CSS-Regeln sind in beiden Apps byteweise gleich.
- **Thalamus unter `thalamus app`:** `[clients.*]` aus der Datei wird jetzt auf der Server-Karte genannt, mit dem
  Hinweis, dass nur `thalamus serve` sie liest (vorher still übergangen).

### Auf deinen Wunsch (in der Nacht entschieden)

- **Gepinnte Installationen (IP10):** Spine committet jetzt seine `uv.lock`. `build_zip.py` prüft beide Locks
  (fehlend oder veraltet → kein Zip), exportiert sie als `spine-constraints.txt`/`thalamus-constraints.txt` ins
  Zip, und beide Installer übergeben sie mit `-c`. Durchgespielt: echtes Zip gebaut, in einen Pfad mit
  Leerzeichen installiert, genau die gelockten Versionen, auch beim Update mit `--force`. Abhängigkeiten
  aktualisiert man bewusst mit `uv lock --upgrade` im jeweiligen Repo. **Offen:** `install.ps1` ist nur gelesen,
  nicht unter Windows gelaufen (wie bisher).
- **Ein Cursor je Hindsight-Server (SC1, Weg A):** Seit es `[hindsight.<name>]`-Verbindungen gibt, teilten zwei
  Sinks mit gleichem Banknamen auf verschiedenen Servern einen Cursor: Mit einem `manual`- oder
  Zusammenfassungs-Sink wurde die Config fälschlich abgelehnt, zwei automatische Chat-Sinks lieferten an den
  zweiten nie. Jetzt heißt der Cursor eines Hindsight-Sinks `<verbindung>/<bank>`; Hindsight selbst bekommt
  weiter den reinen Banknamen. Die Prüfung „eigene Bank“ (manual, summary) und die Warnung beim Sync gehen nach
  Server-Adresse und Bank (Schreibweise normalisiert: `HTTP://Mini:80/` = `http://mini`), damit auch zwei
  Verbindungen auf denselben Server erkannt werden; die Warnung nennt jetzt, ob zwei Sinks einen Cursor teilen
  (der zweite bekommt nichts) oder in dieselbe Bank doppelt liefern. **Merkbar:** Meldungstexte „gleiche Bank
  wie …“ statt „gleicher Anbieter und Bank“. Keine Umbenennung von Cursorn nötig (du setzt neu auf).
  K19 ist damit nicht erledigt: der Cursor und die Bank-Prüfung haben jetzt bewusst verschiedene Schlüssel.
- **Versionen:** Spine und Thalamus `2.0.0rc2` (beide samt `uv.lock`).
- **Merge:** die zwei neuen Commits von Spines `v2/develop` (Beispiel-Tags, Platzhalter) sind im Zweig.

**Beim Neuaufsetzen beachten:** eine Facts-Wiki braucht ggf. Korrekturen (dein Hinweis); jede Spine-Wiki bekommt
beim ersten Lauf den neuen `SCHEMA.md`/`wiki-schema.toml` und `tags` auf den Themenseiten; ein Zip baut nur mit
committeten, aktuellen `uv.lock` in beiden Repos.

## Zum Besprechen

Meine Empfehlung steht jeweils dabei.

### Mit Fehlerwirkung

1. **Eine Bank in der App umbenennen kostet jetzt einen vollen Neuversand (Folge von SC1).** Die App benennt beim
   Umbenennen einer Bank die gleichnamige Verbindung mit um; da der Cursor jetzt nach der Verbindung heißt,
   schickt der nächste Lauf jeden Chat neu, und Hindsight extrahiert jeden noch einmal (Zeit, Tokens). Vorher
   kostete eine Umbenennung nichts. Heute steht ein Hinweis am Namensfeld (nicht bei `manual`, die sich nicht
   umbenennen lassen) und in `docs/app.md`, samt dem Weg von Hand (nur den Sink umbenennen, `hindsight = "<alt>"`
   lassen). *Empfehlung:* Die App lässt die Verbindung beim Umbenennen stehen; dann heißt sie anders als der Sink,
   aber nichts wird neu geschickt. Thalamus nimmt den Namen seiner Quelle aus dem Sink, nicht aus der Verbindung
   (`include.py:_banks`, geprüft); dort ändert sich dadurch nichts.
2. **Thalamus durchsucht Spines Verwaltungsdateien als kuratierte Seiten (SW6).** Mit der Vorgabe
   `ignore = ["_*.md", "**/_*.md"]` sind `_meta/review.md` (Spines To-do-Liste) und `SCHEMA.md` einer Spine-Wiki
   durchsuchbar, Vertrauen „curated“, es sei denn, man trägt sie von Hand aus. *Empfehlung:* Thalamus wendet für
   eine Wiki mit `managed_by = "spine"` das `ignore` aus ihrer `wiki-schema.toml` auch auf die Suche an; dafür
   kommt `notes/**` dort heraus (es steht nur drin, damit der Validator die eigenen Seiten überspringt, und muss
   durchsuchbar bleiben).

### Format und Verhalten an der Schnittstelle

3. **Chat-Dateien zeigen in Thalamus kein Datum und keine Fakten (SW7).** Thalamus liest `updated` aus der Front
   Matter und Fakten als `- **Key**: Value`; Chat-Dateien haben `chat_date` und Fakten als Checkbox-Zeilen. Kein
   Fehler. *Empfehlung:* Thalamus nimmt für `type: chat` `chat_date` als `updated` (keine Änderung an den Wikis);
   Fakten so lassen.
4. **Ein Update lässt einen von Hand gestarteten Thalamus gestoppt (IP13).** Der Installer beendet Thalamus und
   startet nur Spine neu. Ist `[app] thalamus` an, startet Spine ihn mit; sonst verlieren Agenten den Zugang, und
   nichts sagt es. *Empfehlung:* eine Zeile am Ende („Thalamus wurde beendet, starte ihn mit `thalamus app`“).
5. **Dr.Thimble prüft beim Bauen die Nahtstellen, die nur es sieht (IP11).** (a) Die gebauten Wheels müssen
   `spine`, `spine-app` (gui) und `thalamus` sowie das Extra `app` haben, worauf die Installer bauen; (b) Thalamus'
   Kopie von `spine.toml.example` in den Testdaten muss Spines Datei gleichen (sie war schon zweimal veraltet).
   *Empfehlung:* (a) ja, ~25 Zeilen; (b) ja, wenn es dich nicht stört, dass der Build eine Thalamus-Testdatei
   kennt.
6. **Kopierter Code zwischen Spine und Thalamus (IP12).** Instanz-Lock, Geheimnis, Launcher, i18n-Lader,
   web_url-Regeln, htmx und das CSS sind kopiert und als Kopie markiert (~350 Zeilen). Ein geteiltes Paket wäre
   eine dritte Distribution für den Container. *Empfehlung:* kein Paket; eine kleine Tabelle gemeinsamer
   Testvektoren (Namen, web_urls, Branches) in beiden Suiten, weil das die Regeln sind, deren Drift über die
   Schnittstelle wirkt (die Branch-Regel war schon gedriftet).
7. **Gemeinsames Basis-CSS (FE-B1).** Der Drift im CSS (ein Fix landet nur in einer Kopie) ist der zweite Fall
   davon. *Empfehlung:* `app.css` beider Apps in ein byteweise gleiches `base.css` und ein kleines eigenes
   `app.css` teilen; `build_zip.py` baut kein Zip, wenn die geteilten Dateien abweichen (~20 Zeilen, kein Paket,
   der Container bleibt unabhängig). Danach erst die ungenutzten CSS-Regeln in Thalamus entfernen (FE10/TH4): mit
   `base.css` gehören sie dazu, ohne fallen sie weg.

### Frontend

8. **Zwei Muster für „Eintrag ändern“ (FE-B2).** Spine klappt Formulare auf (`details`, mehrere offen, kein
   Neuladen), Thalamus lädt die Seite mit einem offenen Formular (`?open=…`). Beides gut, fühlt sich aber wie zwei
   Produkte an. *Empfehlung:* so lassen und die Regel in beiden Style-Kommentaren festhalten (Spine: eine Datei
   mit Einstellungen; Thalamus: Listen von Einträgen).
9. **„Quellen“ und „Zugänge“ heißen in beiden Apps Verschiedenes (FE-B3).** Was Spine „Ziele“ (Sinks) nennt, sind
   in Thalamus „Quellen“; Spines Karte „Agent-Zugang“ gegen Thalamus' Seite „Zugänge“ (nur Tokens).
   *Empfehlung:* ein Satz in Thalamus' Quellen-Hilfe („Spine schreibt diese Wikis und Banken, hier lesen Agenten
   sie“) und Thalamus' Seite „Tokens“ nennen.
10. **Nutzer löschen ohne Rückfrage (FE-B4).** Ein Klick löscht einen Nutzer samt Tokens. *Empfehlung:* eine
    Bestätigungsseite wie Spines „Endgültig löschen“, nur für Nutzer und Gruppen.
11. **Wortlaut, der übrig blieb:** Absenden eines neuen Eintrags heißt in Thalamus „Anlegen“ (Nutzer), „Token
    erzeugen“, „Hinzufügen“ (Quellen), in Spine „Speichern“; der Hinweis-Chip im Tab heißt in Spine „Hier fehlt
    noch etwas“, in Thalamus „Braucht Aufmerksamkeit“ (er markiert dort auch Fehler, Spines Text passte nicht).
    *Empfehlung:* „Token erzeugen“ behalten (zeigt das Geheimnis einmal), sonst „Speichern“; für den Chip in
    beiden „Braucht Aufmerksamkeit“.
12. **Feldhilfen der Thalamus-Modelle sind englisch, auch auf deutschen Seiten (FE8).** Sie kommen aus den
    pydantic-Beschreibungen. *Empfehlung:* so lassen und einmal sagen („Feldhilfe aus dem Modell, englisch“);
    Übersetzungen nur, wenn Nutzer danach fragen.
13. **Kleinkram:** Thalamus ohne `.ico`-Favicon (Spine hat eins) – *Empfehlung:* eins bauen wie Spines;
    „Beenden“ zeigt in Thalamus immer einen Tooltip, in Spine nur eingeklappt – *Empfehlung:* Spine übernimmt den
    Satz; Dunkelmodus (FE-B5) – Wunschliste.

### Thalamus

14. **Nutzer-Flag `admin` ohne Wirkung (TH12).** Gespeichert, bearbeitbar, angezeigt, aber nichts liest es; die
    Spec hält es für eine spätere Container-Oberfläche mit Anmeldung. *Empfehlung:* entfernen und mit der
    Anmeldung wiederbringen (pre-v1, YAGNI) – oder bewusst behalten.
15. **Nutzertabelle ohne Schreibrechte (TH13).** Gruppen zeigen „Schreibt“, Nutzer nicht. *Empfehlung:* Spalte
    ergänzen, wie bei Gruppen.
16. **V1-Namen `.git/kp-synced` und Git-Benutzer `kp` (TH14).** *Empfehlung:* Marker in `thalamus-synced`
    umbenennen (kostet bei einem übernommenen Klon nur die Zeit des letzten Syncs bis zum nächsten Pull); den
    Git-Benutzer lassen, solange nicht geprüft ist, dass Forgejo und GitLab ihn ignorieren.
17. **Das alte knowledge-proxy-Logo (TH3).** `icon/proxy_logo.py` und zwei SVGs (317 Zeilen) bleiben laut Spec als
    Alternative. *Frage:* noch gewollt?

### Spine

18. **Templates mit `StrictUndefined` (SA11).** Ein vertippter Template-Variablenname rendert leer statt zu
    scheitern. Umstellen ist kein Einzeiler (105 von 204 Tests in drei Dateien scheitern am Makro-Idiom
    `caller`). *Empfehlung:* lassen.
19. **`messages.say(out=…)`** wird nach dem Aufräumen nur noch von Tests genutzt (3 Stellen). *Empfehlung:* mit
    dem nächsten Anfassen streichen.
20. **Altes `~/Applications/Spine.app` (IP14).** Ein Dr.Thimble-Test hält fest, dass der Installer es in Ruhe lässt;
    Nutzer haben damit zwei Verknüpfungen. *Empfehlung:* Test behalten (Regel „fremde Dateien nie löschen“),
    den Nutzern sagen, dass sie `Spine.app` von Hand löschen können.

### Stand der offenen K-Punkte vom 24.11.

- **K17 (ein Job = ein Befehl) ist hinfällig:** „Alles neu zusammenfassen“ hat bis zu drei Schritte, Restore und
  Modellprüfung arbeiten nach ihrem Schritt weiter. `Plan` hat seinen Grund.
- **K19 bleibt offen, mit neuem Grund:** Cursor (`<verbindung>/<bank>`) und Bank-Prüfung (Server und Bank) haben
  nach SC1 bewusst verschiedene Schlüssel; eine Regel „jede Bank nur einmal“ würde zwei automatische Sinks auf
  einer Bank, die heute nur eine Warnung bekommen, zum Fehler machen.
- **K20:** dazu kommt der Zweig `probe is None` in `check.py`, den nur Test-Clients erreichen.
- K7–K11, K13–K16, K18, K21, K23, K24 sind unverändert.

### Nicht gemacht, bewusst

- `tests/app_html.py` (eigener CSS-Selektor, 380 Zeilen) bleibt: eine Testabhängigkeit wie beautifulsoup wäre
  das Gegenteil deiner Linie.
- Die echten Git-Tests (Remote, Publish, ~90 s) bleiben: die Mutationen zeigten, dass sie tragen.

## Entscheidungen (Besprechung 2026-11-27)

Leitlinien des Nutzers: KISS, möglichst viel standardisieren, wenig JavaScript, jeder sichtbare Text im Katalog.
Alles Folgende ist umgesetzt, geprüft und liegt auf denselben Review-Zweigen (nichts gepusht).

**Zum Besprechen, Punkt für Punkt**
1. **Umbenennen verboten,** für alle Ziele (Banken und Wikis). Der Name ist die Identität: Cursor, Freigaben und
   Thalamus' Quellenname (aus dem Sink) hängen daran. Mitverschieben der Verbindung, Hinweis und die
   `manual`-Sonderregel sind weg; ein bestehendes Ziel zeigt seinen Namen nur lesbar.
2. **Unterstrich-Konvention:** Ein Pfadteil, der mit `_` beginnt, ist Infrastruktur und nie Inhalt. Thalamus'
   Vorgabe `ignore = ["**/_*", "**/_*/**"]`. `SCHEMA.md` bleibt durchsuchbar: Agenten brauchen das Schema zum
   Suchen und, in agentischen Wikis, zum Schreiben.
3. **Ein Fakten-Format (3b):** Chat-Dateien haben `updated` (Datum der letzten Nachricht), Fakten-Zeilen
   ``- [ ] **<thema> <schlüssel>**: `<wert>` (…)``; Thalamus liest Fakten mit oder ohne Checkbox. Ein `*` im
   Schlüssel wird als `&#42;` geschrieben.
4. **Update und Thalamus:** nichts tun. Ist der Schalter aus, startet der Nutzer Thalamus selbst.
5. **Prüfungen beim Build:** Dr.Thimble baut kein Zip, wenn den Wheels `spine`, `spine-app` (gui), `thalamus` oder
   das Extra `app` fehlen, wenn `[wikis.*]`/`[hindsight.*]` auf beiden Seiten verschiedene Schlüssel kennen oder
   Spines Sinks `hindsight`/`bank` verlieren (verglichen wird das Schema im Code, nicht eine Config), und wenn
   `base.css` oder `htmx.min.js` nicht byteweise gleich sind. Die Kopie von Spines Beispiel-Config in Thalamus'
   Testdaten ist durch eine eigene kleine Vertragsdatei ersetzt.
6. **Kopierter Code:** nichts tun; ein drittes Paket nur bei großem Grund.
7. **CSS:** `base.css` byteweise gleich in beiden Apps, je App eine eigene `app.css`. Dazu **Dunkelmodus** über
   `prefers-color-scheme`, jede Farbe ein Token (Test), Kontrast überall ≥ 4,5:1.
8. **Formular-Muster:** Config-Einträge klappen auf (`<details>`, wie Spines Ziele); große Listeneinträge bekommen
   eine eigene Seite (Thalamus: Nutzer und Gruppen unter `/users/user/<name>`, `/users/group/<name>`). Die
   `?open=`-Maschinerie ist weg, kein neues JavaScript.
9. **Namen:** „Quellen“ darf sich wiederholen, aus Sicht jeder App stimmt es; ein Erklärsatz in Thalamus' Hilfe.
   „Zugänge“ bleibt (später auch OAuth). Spines Übersichtskarte heißt **„Begleit-Apps“ / „Companion apps“**, die
   Zeile: „**Thalamus**: MCP-Server für das Gedächtnis deiner Agenten“.
10. **Bestätigungsseiten:** Löschen eines Nutzers (nennt seine Tokens) und einer Gruppe (nennt je Mitglied, was es
    verliert) geht immer über eine Bestätigung; Tokens und Config-Einträge bleiben ein Klick.
11. **Wortlaut:** „Speichern“ überall, außer „Token erzeugen“; der Chip heißt in beiden Apps „Braucht
    Aufmerksamkeit“.
12. **Feldhilfen** der Thalamus-Modelle stehen im Katalog (de + en), nicht mehr im Modell.
13. **Favicon** `.ico` auch für Thalamus; **Tooltip an „Beenden“** in beiden Apps; **Dunkelmodus** siehe 7.
14. `admin` bleibt (zeigt, was kommt). 15. Spalte „Schreibt“ bei Nutzern. 16. Marker `.git/thalamus-synced`,
    Git-Benutzer `thalamus` (Forgejo und GitLab ignorieren ihn bei Token-Anmeldung, laut Quellcode bzw. Doku).
17. **Icons:** je App nur das aktuelle Logo als Datei; die Generatoren erzeugen Mint (Vorgabe) und Violett
    (`violet`), byteweise wie die alten Dateien. Spines HD-Logo ist gelöscht.
18. StrictUndefined: bleibt. 19. `say(out=…)`: weg. 20. Der Test zum alten `Spine.app`: weg.

**K-Punkte vom 24.11.**
- **Umgesetzt:** K13 (`chat_template`/`page_template` weg, ein eigenes Sprachpaket kann dasselbe), K15 (`pages/`
  gehört Spine, eigene Seiten in `notes/`), K16 (`git ls-files` statt nachgebauter Pathspecs), K18
  (`enrichment = "required" | "used"`, ein `render_chat`-Hook), K20 (kein `[enrich] provider`; Ollama und
  llama.cpp direkt als `base_url`, ohne LiteLLM), K21 (wer schreibt, legt alle Tabellen an; nur noch ein zentraler
  Rückfall für alte Dateien beim Lesen; Schemaänderungen an Nebentabellen später per Migrationsskript), K23
  (`spine.toml` zuletzt schreiben, kein Rückgängigmachen), K24 nur das Geheimnis (unter `app.lock` einmal erzeugt).
- **Bleibt:** K7 (automatisches Aufteilen läuft bei jedem Lauf mit Seitenpflege und wird gebraucht), K8
  (Denkmodus-Probleme sind häufig), K9 (**gemerkt**: GitLab ist für einige neu, Token-Rechte sind schwierig genug),
  K10 (ein zuverlässiges Archiv), K11 (async als Option, gerade für lokale Modelle), K14 (Inhaltsverzeichnisse),
  K24b (`--strict`/`--error-log` werden genutzt), `suggested_name`, `config_files`, `_refuse_taken`.
- K17 hinfällig, K19 bleibt (Cursor und Bank-Prüfung haben bewusst verschiedene Schlüssel).

**Dokumentation (auf Wunsch, 2026-11-27):** je README mit Logo, Produktname, was es ist, wie es zu den anderen
passt, kürzeste Installation und Bedienung, Karte der Doku. Spine bekam `docs/install.md`; Thalamus' README
schrumpfte von 728 auf rund 75 Zeilen, der Rest steht in `docs/` (Architektur, Installation, Konfiguration, App,
Clients, Werkzeuge, Betrieb); Dr.Thimbles README zählt die Build-Prüfungen in ihrer Reihenfolge auf. Offen als
Vorschlag: `docs/app.md` (Sichern/Wiederherstellen als eigene Datei) und `docs/wiki.md` (Nutzung, Referenz der
geschriebenen Dateien, Forges) zu teilen.

**Vorfall:** Eine Test-Instanz von Spine mit `[app] thalamus = true` hat ihre Config dem echten, laufenden Thalamus
des Nutzers übergeben (11:34). Sofort zurückgenommen, Thalamus lud neu und entfernte die Test-Quellen (11:35), keine
Reste. Seitdem gilt für jede Test-Instanz `[app] thalamus = false`, und die echten Instanzen bleiben unberührt.
