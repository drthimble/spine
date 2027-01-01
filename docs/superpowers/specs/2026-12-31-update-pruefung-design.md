# Dr.Thimble prüft auf neue Versionen und aktualisiert sich

Status: **freigegeben (2026-12-31).**

## Wozu

Wer Dr.Thimble mit dem Zip installiert hat, erfährt heute nicht, dass es eine neue Version gibt, und
muss sie von Hand holen. Künftig sagt Spine Bescheid und aktualisiert auf einen Klick alle drei Apps.
Geht dabei etwas schief, stellt es den alten Stand wieder her.

**Ziele**
- Ein Hinweis in Spine, sobald ein neues Zip veröffentlicht ist.
- Ein Klick aktualisiert Spine, Thalamus und Colliculus zusammen.
- Vor jedem Update eine Sicherung samt Installer der alten Version; scheitert das Update, geht es damit
  von selbst zurück.

**Nicht-Ziele:** stille Updates, Updates einzelner Apps, Nightly-Kanal, Zurückgehen nach
einem geglückten Update per Knopf, Signaturen, allgemeine Backup-Befehle für Thalamus und Colliculus (eigenes ToDo).

**Darf nicht passieren:** ein Update ohne vollständige Sicherung; ein gescheitertes Update, das die
letzte gute Sicherung überschreibt; ein Fehler, von dem niemand erfährt.

## Bauweisen

| Frage | Gewählt | Verworfen |
|---|---|---|
| Was wird verglichen? | **Der Build des ganzen Zips** | Versionen je App: ob sie zusammenpassen, prüft nur der Bau des Zips |
| Wer prüft? | **Nur Spine** | Jede App: drei Anfragen, drei Hinweise |
| Wer installiert? | **Der Installer des neuen Zips** | Eigener Weg in Spine: dieselbe Arbeit doppelt gepflegt |
| Schutz vor einem Fehlschlag? | **Versuchen, sonst zurücksetzen** (Entscheidung des Nutzers) | Probeinstallation vorab: mehr Aufwand bei jedem Update, und das Zurücksetzen bräuchte es trotzdem |
| Was wird gesichert? | **Feste Liste je App** (Entscheidung des Nutzers) | Ganzer Ordner: Gigabytes an Rohdaten. Ordner mit Ausschlüssen: trägt alten Schrott ewig mit |
| Wie viele Sicherungen? | **Nur die letzte**, mit Installer (Entscheidung des Nutzers) | Mehrere: Platz ohne Nutzen |

## Prüfen

- Anlass ist das Öffnen der Übersicht, wenn die letzte Prüfung älter als 24 Stunden ist. Kein Timer.
  Die Karte lädt für sich; die Seite wartet nie auf GitHub.
- Nach einem Fehlschlag frühestens nach einer Stunde wieder. **Jetzt prüfen** geht immer.
- Eine Anfrage an `api.github.com/repos/drthimble/drthimble/releases/latest`, Timeout 10 Sekunden, ohne
  Nutzerdaten und ohne Version im User-Agent. Vorabversionen liefert die Adresse nicht.
- Neu ist ein Release, dessen Build als Text größer ist als der Build von Spine. Tag und Dateiname
  müssen genau die erwartete Form haben (`build-<build>`, `DrThimble-<build>.zip`), sonst gilt die
  Antwort als Fehler.
- Zeitpunkt und Ergebnis stehen in `updates/check.json`. Verglichen wird bei jeder Anzeige neu, der
  Hinweis verschwindet nach dem Update also von selbst.
- Ohne Build (PyPI, Quellcode, Container) gibt es weder Prüfung noch Karte.
- **Entwickler-Builds** (`develop`, Feature-Branches) ebenso: Ein Release kann später gebaut sein und
  trotzdem weniger enthalten; ein „Update“ wäre dann ein Rückschritt, auch für die Daten. Jedes Zip, das
  nicht mit vorgegebener Nummer (`--build`) für ein Release gebaut wird, trägt deshalb `.dev` am Build.
- Schalter **Nach neuen Versionen suchen** auf **Daten & Instanz**, Standard an
  (`[app] update_check = false` schaltet ab). README und Installationsanleitung nennen die Anfrage.

## Was man sieht

Auf der Übersicht steht unter allen anderen Karten eine eigene in voller Breite (Entscheidung des Nutzers),
aber nur, wenn es etwas zu sagen gibt. Nicht in **Begleit-Apps**: Die gibt es nur, wenn Thalamus oder
Colliculus eingeschaltet ist.

```
┌ Neue Version von Dr.Thimble ───────────────────────────────┐
│ 27a14p20, installiert ist 26l30o11                         │
│ (erster Absatz aus dem Text des Releases)                  │
│                                                            │
│ [ Dr.Thimble aktualisieren ]   Alle Änderungen ↗           │
│ Beendet kurz alle drei Apps. Deine Daten werden gesichert. │
└────────────────────────────────────────────────────────────┘
```

- Oben neben dem Datum führt ein Link **Neue Version ↓** zur Karte, damit man sie nicht übersieht.
- „Jetzt aktualisieren“ heißt auf der Übersicht schon der Knopf für die Chats, daher der andere Name.
- **Daten & Instanz**, eigene Karte **Neue Versionen**: Build, letzte Prüfung, **Jetzt prüfen**, der Schalter und der
  Ort der letzten Sicherung. Ein Fehler der Prüfung steht nur hier, nie auf der Übersicht.
- Der Text des Releases erscheint als reiner Text, nie als HTML.
- Während einer Verarbeitung ist der Knopf gesperrt und nennt den Grund. Es wird nichts abgebrochen.
- Der Knopf gilt nur für Spines Standardinstanz, denn der Installer startet immer diese. Andere
  Instanzen (`--config`) zeigen Hinweis und Link.

## Die Update-Seite (Wunsch des Nutzers, 2027-01-01)

Der Knopf auf der Übersicht startet noch nichts, er öffnet eine eigene Seite. Sie bleibt während des
ganzen Updates offen und braucht Spine nach dem Laden nicht mehr:

- was neu ist (Text des Releases, Link zu allen Änderungen in einem neuen Tab);
- was passieren wird, in vier kurzen Schritten, und dass die Seite offen bleiben soll;
- was zu tun ist, wenn das Update ganz scheitert: der Befehl zurück zum Kopieren. Er steht schon vorher
  fest, denn die Pfade sind bekannt; er gilt, sobald die Sicherung fertig ist;
- der Knopf **Update starten**. Danach zeigt dieselbe Seite den Fortschritt.

**`RESTORE.html` ist dieselbe Seite:** Spine speichert die Update-Seite beim Start des Updates als Datei in
den Ordner der Sicherung (eine Vorlage, keine zweite Seite zu pflegen). Scheitert auch das Zurücksetzen und
läuft Spine danach nicht, öffnet der Helfer sie im Browser.

**Lieber vorher prüfen als hinterher behandeln:** Bevor etwas beendet wird, prüft Spine, ob git da ist und
ein uv in passender Version (wie der Installer, ab 0.13). Fehlt etwas, sagt es die Seite, und das Update
beginnt nicht. Seltene Sonderfälle kommen in die Doku, nicht in den Code.

Auf der Übersicht steht ein Ergebnis, das einen Befehl verlangt (gescheitert, unterbrochen), ganz oben.

## Aktualisieren

### 1. Vorbereiten, während alles noch läuft

Spine lässt ab jetzt keine neue Verarbeitung zu (`Runner.hold`), bis es sich beendet oder das Vorbereiten
scheitert, und zeigt die Schritte auf einer Seite. Jeder Fehler hier bricht ab, ohne dass etwas verändert wurde.

1. Zip nach `updates/` laden und mit der SHA-256-Summe aus der Antwort von GitHub vergleichen. Ohne
   Summe kein Update.
2. In einen neuen Ordner entpacken; Einträge, die aus ihm hinausführen, lehnen das Zip ab.
3. Die Listen der drei Apps holen und prüfen, ob der Platz für die Sicherung reicht. Das geschieht vor dem
   Laden, damit das Billige zuerst scheitert.

**Der Installer der alten Version liegt schon da:** Jeder Installer legt nach einer geglückten Installation
seinen eigenen Ordner (Wheels, Versionslisten, Skripte, Icons, gut 2 MB) als `updates/installer/` in Spines
Instanz ab, auch beim Start von Hand. Fehlt er, zeigt die Karte statt des Knopfs den Link zum Download.
Gestartet vom Shortcut aus findet er ein uv von Homebrew nicht über den PATH und lüde ein zweites. Er
sucht deshalb auch in den Ordnern von Homebrew.

**Gemischte Builds:** Tragen die drei Apps nicht alle den Build des abgelegten Installers, gibt es kein
Update auf Knopfdruck. Das Zurücksetzen stellte sonst etwas anderes her als vorher.

### 2. Austauschen durch einen Helfer

Spine kann sich nicht selbst ersetzen. Ein kleines Programm, nur Standardbibliothek, wird nach `updates/`
kopiert und losgelöst gestartet, wie heute die Begleit-Apps. Es läuft mit dem Python, das uv verwaltet
(`sys._base_executable`), nicht mit dem aus Spines Umgebung: Unter Windows wäre die sonst gesperrt.

1. Spine beenden, dann Thalamus und Colliculus. Beendet sich eine App nicht, bricht der Helfer ab und
   startet Spine wieder, das seine Begleit-Apps nach ihren Schaltern mitstartet.
2. Sichern (Abschnitt „Sicherung“). Scheitert das, bricht er ebenso ab.
3. Den Installer des neuen Zips ausführen. Er installiert und startet Spine.
4. Bis zu 60 Sekunden warten, bis Spine antwortet, und prüfen, ob alle drei Apps den neuen Build tragen.
5. Hat 3 oder 4 nicht geklappt: **zurücksetzen.**
6. Ergebnis nach `updates/state.json` schreiben.

**Zurücksetzen** geht immer denselben Weg, egal wo es hakte:

1. Alle Apps beenden, die noch laufen.
2. Die gesicherten Daten zurücklegen. Was dort liegt, wird erst beiseitegeschoben und nach Erfolg gelöscht.
   Seit der Sicherung waren die Apps aus; verloren gehen kann nur, was jemand in den höchstens 60 Sekunden
   von Schritt 4 im neuen Spine geändert hat.
3. Den alten Installer aus der Sicherung ausführen. Er startet das alte Spine.

Der alte Installer läuft in jedem Fall, denn ob die alte App noch da ist, hängt davon ab, wo uv
scheiterte. Versuch vom 31.12. mit uv 0.14.0: Bei fehlendem Netz oder unpassenden Versionen blieb die
alte App erhalten, bei einem Fehler am Ende der Installation war sie entfernt. Danach ließ sie sich ohne Netz aus uvs Cache wieder installieren; nur wenn der
Cache geleert wurde, braucht der alte Installer Netz.

Alle Ausgaben stehen in `logs/update.log`. Eine Zeitgrenze für den Installer gibt es nicht: Ihn mitten in
der Arbeit zu beenden, wäre schlimmer als zu warten.

### 3. Ergebnis

- **Erfolg:** Der Installer öffnet Spine in einem neuen Tab. Dort steht einmal „Aktualisiert auf …“.
- **Zurückgesetzt:** Das alte Spine öffnet sich. Die Karte sagt, dass das Update nicht geklappt hat und der
  alte Stand wieder da ist, und zeigt das Ende des Protokolls. **Noch einmal versuchen** beginnt von vorn.
- **Auch das Zurücksetzen scheitert:** Der alte Tab ist noch offen. Seine Seite fragt weiter nach und zeigt
  nach zehn Minuten ohne Antwort, wo Protokoll und Sicherung liegen und welcher Befehl den alten Installer
  startet. Sie enthält das von Anfang an, braucht dafür also kein Spine. Bis das geklärt ist, gibt es
  kein neues Update, das die Sicherung ersetzen könnte.
- **Unterbrochen** (Stromausfall): Steht in `state.json` „läuft“, der Helfer aber nicht mehr, gilt dasselbe
  wie bei einem gescheiterten Zurücksetzen. Ist noch nichts verändert, genügt die Meldung.

Thalamus und Colliculus kommen wie nach jeder Installation nur zurück, wenn ihr Schalter in Spine an
ist. Ist einer aus, sagt die Karte das vor dem Klick.

## Sicherung

| App | Gesichert | Nicht gesichert |
|---|---|---|
| Spine | Datenbank, `spine.toml`, `tags.txt`, eigene Prompts und Sprachpakete, `secrets/`, `wikis/` mit Git-Historie | Rohdaten (`archive/`, `knowledge/`), `logs/`, `updates/`, Zwischendateien |
| Thalamus | `thalamus.db`, `thalamus.toml`, `secrets/` | `data/` (Kopien der Wikis, Suchindex, Aufrufprotokoll), `logs/` |
| Colliculus | `colliculus.db`, `colliculus.toml`, `secrets/`, `taste/` | `logs/` |

- **Jede App kennt ihre Liste selbst.** `spine-app`, `thal app` und `colli app` bekommen `--backup-list`:
  JSON mit Build, Datenbanken und übrigen Pfaden. Am Build prüft der Helfer auch, ob die neue App läuft. Der Aufruf legt nie etwas an. Eine
  App ohne Instanz wird übersprungen, eine unlesbare Antwort bricht das Update ab.
- **Nichts wird vergessen:** Ein Test je App legt eine volle Instanz an und schlägt fehl, wenn darin
  etwas liegt, das weder als „sichern“ noch als „weglassen“ eingetragen ist.
- **Spines Pfade kommen aus der Konfiguration.** Datenbank und Home-Wiki werden auch gesichert, wenn sie
  außerhalb des Ordners liegen. Für Prompts und Sprachpakete gilt die Auswahl von `spine backup`
  (`config_files`); was sie auslässt, steht im Protokoll.
- **Datenbanken** kopiert SQLites Backup-Funktion, danach prüft `PRAGMA quick_check` die Kopie.
- **Ort:** `updates/backup/` in Spines Instanz, mit einem Ordner je App, dem alten Installer und einer Datei
  `RESTORE.txt` (Builds, Datum, Schritte zurück). Nur für das eigene Konto lesbar, da Schlüssel enthalten
  sind. `spine backup` bleibt, wie es ist, und enthält weiterhin nie Schlüssel.
- **Immer nur die letzte gute:** Kopiert wird nach `updates/backup-new/`. Erst nach einem erfolgreichen
  Update ersetzt es `updates/backup/`. Nach dem Zurücksetzen wird es gelöscht, der nächste Versuch sichert frisch.

**Später zurück**, nach einem geglückten Update, geht es mit dem einen Befehl aus `RESTORE.txt`. Er nimmt
denselben Weg wie das Zurücksetzen. Was nach dem Update dazukam, fehlt danach, bis Spine es aus den
Quellen neu liest.

Die Sicherung hilft gegen ein missglücktes Update, nicht gegen einen Plattendefekt. Die Doku sagt das.

## Sicherheit

- Adresse und Repository stehen fest im Code. Weiterleitungen nur über https.
- Knopf, Schalter und **Jetzt prüfen** sind geschützt wie jede andere Aktion der App.
- Die Summe erkennt kaputte Downloads, nicht ein übernommenes GitHub-Konto: Sie kommt von derselben
  Stelle. Heute verlässt sich der Download von Hand auf dasselbe. Eine Signatur wäre ein eigener Schritt.

## Was sich wo ändert

| Repo | Änderung |
|---|---|
| spine | Prüfung, Karte, Seite, Helfer, Sicherung, `[app] update_check`, `updates` in `PRIVATE`, Doku |
| thalamus, colliculus | `--backup-list` mit Test, Doku |
| drthimble | `.dev` an Entwickler-Builds; Installer legen sich in `updates/installer/` ab (bisher fassen sie die Instanz nie an), Vertrag (`docs/contract.md`), README (Update, Netzwerk), Tests |

## Reihenfolge

1. **Prüfung und Hinweis.** Nur Spine; der Link zum Download bleibt später der Ersatz für den Knopf.
2. **Update und Sicherung.** Alle vier Repos.

Gebaut wird nacheinander, veröffentlicht nur zusammen: Die erste Version damit muss jeder noch von Hand
installieren, und so ist es nur einmal.

## Tests

- Prüfung gegen einen nachgestellten Server: neu, gleich, älter, kaputte Antwort, kein Netz, 24 Stunden,
  eine Stunde, abgeschaltet, ohne Build.
- Zip: falsche Summe, fehlende Summe, Eintrag außerhalb des Ordners.
- Helfer mit nachgestelltem Installer und Fehlern in jedem Schritt. Danach immer: alter Stand
  von Programmen und Daten wieder da, Ergebnis geschrieben, Spine läuft.
- Scheitert auch das Zurücksetzen: Sicherung unangetastet, kein neues Update möglich.
- Echter Durchlauf von einem Zip zum nächsten auf Wegwerfkonten: Windows auf GitHub wie
  `test_install_windows_run.py`, macOS vor dem Release einmal von Hand.

## Festlegungen des Entwurfs

Vom Entwurf gewählt, vom Nutzer noch nicht ausdrücklich entschieden:

- Die Prüfung ist ab Werk an.
- Beendet sich Thalamus oder Colliculus nicht, bricht das Update ab. Der Installer von Hand macht in dem
  Fall weiter; hier hinge die Sicherung daran.
- Wer von Hand installiert, bekommt keine Sicherung. Die Doku weist darauf hin.
- Ob das Update noch in das Release mit Colliculus kommt oder in das danach, entscheidet der Nutzer.
