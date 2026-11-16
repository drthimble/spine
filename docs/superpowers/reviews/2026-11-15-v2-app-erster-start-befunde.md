# Lokale App: erster Start wie ein neuer Nutzer (Befunde, 2026-11-15)

Durchgang mit dem Nutzer: Zip mit `tools/build_app_zip.py` gebaut, `sh install.sh` im Terminal,
Instanz `~/Library/Application Support/spine/` mit einer Kopie von `~/m1-gate/m3.db` (734 Chats,
348 angereichert) als `spine.db`. Eingerichtet über die Oberfläche: Quellen `claude-chat` (leer)
und `claude-code` (`~/.claude/projects`, 1344 Dateien), Bereiche (Liste aus `m1-gate`),
Sprachmodell (LiteLLM, ExampleLLM), eigene Wiki auf Forgejo. Dann „Prüfen“, „Arbeitskopie anlegen“,
„Jetzt aktualisieren“ mit Abbrechen und Anhalten.

Markierung: **[behoben]** = auf diesem Zweig umgesetzt und reviewt (siehe Plan
`docs/superpowers/plans/2026-11-15-v2-app-erster-start-nachbesserungen.md`), **[offen]** =
Grundlage für den nächsten Plan, **[Frage]** = braucht eine Entscheidung des Nutzers.

## Offen (Stand 2026-11-16 abends; Einzelheiten unten bei der Nummer)

Zuletzt angefasst, als nächstes dran:
- **37, zweiter Teil [offen]:** deutsche Hinweise zu den Warnungen eines Laufs, etwa „100 Chats
  haben noch keine Zusammenfassung; jeder Lauf schafft eine Portion“, „1 Chat ist für die Bank
  freigegeben, aber nicht in der Heimat-Wiki: dort zuerst freigeben“ (Balken und eingeklappte
  Ausgabe sind erledigt).
- **33 [offen]:** Claude-Code-Chats mit ihrem ursprünglichen Titel (`customTitle`), überall
  derselbe angezeigte Titel.
- **34 [offen]:** „Prüfen“ einer Hindsight-Bank zeigt eine rohe Systemmeldung (DNS-Fehler).
- **35 [Frage]:** Soll ein abhängiges Ziel bei einer Heimat-Wiki mit „Freigabe: durch mich“
  zusätzlich deren Freigabe verlangen?
- **38 [offen], klein:** Bei schmalem Fenster ragt die Seitenleiste über den Rand.

Ältere, offen oder mit Frage:
- **1 [Frage]:** Wiki auf neuem Zweig in einem Repo mit anderem Inhalt erlauben?
- **5 [offen]:** Umbenennen einer Wiki hinterlässt verwaiste Token-Dateien und den alten `repo`.
- **8 [Frage]:** `max_output_tokens` und „Denkmodus aus“ ins Formular? Seit Befund 32 stellt
  „Prüfen“ beides selbst ein; vermutlich erledigt, Bestätigung des Nutzers fehlt.
- **9 [offen]:** Der Zähler des Kerns `[i/n]` zählt auch still übersprungene Chats mit.
- **16 [offen]:** Hilfe zu claude-chat verweist auf Dateien, die das Zip nicht enthält.
- **18 [offen]:** `[[knowledge]]`-Einträge ohne Leerzeile dazwischen (Kosmetik).
- **19 [Frage]:** Ein Name für die Nutzer: „Knowledge“ oder „Spine“?
- **20 [Frage]:** `README.txt` im Zip auf Deutsch, und dass `install.sh` die App selbst startet?

Dazu die Liste „Noch nicht ausprobiert“ am Ende.

## Was gut lief

- `install.sh` in etwa einer Sekunde (uv und ein uv-Python waren schon da), Ausgabe klar; die
  Verknüpfung startet die App und öffnet den Browser.
- Die Startlogik leitet ohne Quelle auf die Einstellungen; „Prüfen“ der Quellen und des
  Sprachmodells lief sofort grün.
- Geheimnisse landen als 0600-Dateien unter `secrets/`, die Seite zeigt nur „Token gesetzt“.
- Live-Ausgabe, „Abbrechen“ („cancelled“) und „Anhalten“ („hält nach dieser Portion an“)
  funktionieren.

## Wiki einrichten (größter Stolperstein)

1. **Bestehendes Repo mit neuem Zweig.** Der Nutzer nahm sein Test-Repo `testing-pipeline`
   (Zweige `main`, `team`, `spine/wiki`) mit dem neuen Zweig `testinstall`. `spine wiki init`:
   `the forge has no branch 'testinstall'` (rc 2). Der Kern legt einen neuen Zweig nur in einem
   leeren Repo an. Die Meldung nannte weder die vorhandenen Zweige noch einen Ausweg.
   - Meldung **[behoben]**: nennt die Zweige und die drei Auswege.
   - **[Frage]** Soll eine Wiki auf einem neuen Zweig (Orphan) in einem Repo mit anderem Inhalt
     erlaubt sein? Heute nein (Hilfe verlangt ein leeres Repo).
2. **Token ohne Zugriff aufs Repo.** Neues leeres Repo `test_pipeline_install`; das gespeicherte
   Token sah aber nur `testing-pipeline` (Forgejo: auf ein Repo beschränktes Token bzw. anderes
   Konto). „Arbeitskopie anlegen“: rohe git-Meldung `remote: Forbidden … returned error: 403`.
   Erst ein zweites Token (Karl, Lesen/Schreiben auf das neue Repo) ging. **[behoben]**: Die
   Klon-Meldung sagt, dass die Forge das Token für dieses Repo ablehnt, und was es braucht.
3. **„Prüfen“ vor der Arbeitskopie hilft nicht.** Ohne Arbeitskopie meldet `spine check --sink`
   nur `wiki repo … does not exist (run spine wiki init)`; der Nutzer prüfte dreimal, bevor er
   „Arbeitskopie anlegen“ fand, und die Forge (Repo sichtbar? Token darf schreiben? Zweig?)
   wurde nie gefragt. **[behoben]**: Prüfen fragt die Forge auch ohne Arbeitskopie; beide
   Fehler oben hätten sich vorab gezeigt. In der App ein deutscher Hinweis auf den Knopf.
4. **Falsches „can push“.** Forgejo antwortet 404 sowohl für „kein solcher Zweig“ als auch für
   „Repo für dieses Token unsichtbar“; `branch_rights` las 404 immer als „Zweig noch nicht da,
   darf pushen“. **[behoben]**: Bei 404 fragt der Kern das Repo nach.
5. **Umbenennen hinterlässt Reste.** `wiki` → `testing-pipeline` → `testpipelineinstall`:
   `repo = "wikis/wiki"` bleibt (Name und Ordner laufen auseinander), `secrets/wiki-wiki-token`
   und `secrets/wiki-testing-pipeline-token` liegen verwaist herum. So dokumentiert, aber für
   einen neuen Nutzer verwirrend. **[offen]** (Aufräumen alter Geheimnis-Dateien beim Umbenennen,
   solange keine Arbeitskopie existiert auch `repo` mitziehen?)
6. **Feld „Name“ mehrdeutig.** Der Nutzer glich es dem Repo-Namen an. **[behoben]**: Hilfe sagt,
   dass es der Name des Ziels in Spine ist.
7. „Arbeitskopie anlegen“ und „Prüfen“ sehen gleich aus, obwohl ohne Arbeitskopie nur das eine
   weiterführt. **[behoben]**: Ohne Arbeitskopie ist „Arbeitskopie anlegen“ der Hauptknopf.

## Sprachmodell

8. **Drei von vier Chats scheitern mit `output cut off (finish_reason=length)`.** ExampleLLM denkt
   standardmäßig; die Vorgabe `max_output_tokens = 8192` reicht dann nicht. In `m3.toml` standen
   `max_output_tokens = 16384` und `extra_body = { chat_template_kwargs = { enable_thinking =
   false } }`. Das Formular kann beides nicht setzen (nur von Hand); mit beiden Werten von Hand
   lief die Portion sauber (24 von 25 angereichert, der eine an einem ungültigen Themenpfad;
   Ø 8 s je Chat statt 20 s).
   - Meldung **[behoben]**: nennt den aktuellen Wert und den Denkmodus; in der App ein deutscher
     Hinweis, wo man es einstellt.
   - **[Frage]** Gehören `max_output_tokens` und „Denkmodus aus“ ins Formular (etwa als
     „Erweitert“), oder bessere Vorgaben, oder bleibt das Handarbeit? (Gedächtnis: Stellgrößen in
     Konfiguration, nicht zwingend in der Oberfläche.)
9. Fortschritt `[1/835]` zählt alle Chats, auch die aktuellen, die still übersprungen werden; das
   liest sich wie „835 zu tun“. **[offen]** (die App zeigt „x von y angereichert“ schon richtig).

## Laufausgabe

10. **Kein Kopier-Knopf; Markieren unmöglich.** Die Box wird jede Sekunde ersetzt, eine Markierung
    geht verloren. **[behoben]**: Kopier-Knopf an jeder Ausgabe und am Terminal-Befehl; solange
    in der Box etwas markiert ist, pausiert die Aktualisierung.
11. **Knöpfe wandern.** Während die Ausgabe wächst, rutschen „Anhalten“/„Abbrechen“ nach unten;
    ein Klick nach dem Hinsehen traf die Ausgabe statt des Knopfs. **[behoben]**: Die Box hat
    während eines Laufs eine feste Höhe.
12. „Letzter Lauf: run · läuft oder abgebrochen“, während die App selbst den Lauf ausführt.
    **[behoben]**: dann „läuft“.

## Einstellungen allgemein

13. Speichern ohne sichtbare Bestätigung (Bereiche, Quelle, Sprachmodell): nur der Sprung an den
    Abschnitt. **[behoben]**: „Gespeichert.“ am Abschnitt.
14. Textfeld der Bereiche ohne zugänglichen Namen. **[behoben]**
15. Hilfe zu claude-code: „Die App liest nur, solange sie offen ist“ – gemeint ist: nur bei
    „Jetzt aktualisieren“, es gibt keinen automatischen Lauf. **[behoben]** (Text).
16. Hilfe zu claude-chat verweist auf `tools/claude_chat_export.js` „aus dem Repository“ und
    `docs/claude-chat-import.md`: beides hat ein neuer Nutzer nicht (das Zip enthält nur Wheel,
    Skripte, `README.txt`). **[offen]** (Skript mit ausliefern, etwa als Seite mit Kopier-Knopf
    und Schritt-für-Schritt auf Deutsch.)
17. Die erzeugte `spine.toml` verweist auf `spine.toml.example`, die ein neuer Nutzer nicht hat.
    **[behoben]** (Kommentar nennt die Einstellungen der App).
18. `[[knowledge]]`-Einträge ohne Leerzeile dazwischen (tomlkit). Kosmetik, **[offen]**.

## Installation, Name, Freigaben

19. **Zwei Namen:** Seitenleiste und Fenstertitel „Knowledge · lokal“, Verknüpfung, Installer und
    Zip „Spine“. **[Frage]** Welcher Name soll es für die Nutzer sein?
20. `README.txt` im Zip ist englisch, die App deutsch; sie sagt nicht, dass `install.sh` die App
    am Ende selbst startet. **[Frage]** (Doku-Sprache englisch ist Projektregel; README.txt ist
    reine Nutzer-Anleitung.)
21. **Chats freigeben geht nur im Terminal, und die Ziele zeigen nicht, was sie tun.** Der Nutzer
    suchte in der App, wie man Chats freigibt, und ob eine Wiki direkt nach `main` schreibt oder
    über Pull-Requests, ob alle Chats hineinkommen oder nur freigegebene. Freigaben (`approval =
    "manual"`) gelten für jedes Ziel, Wiki wie Hindsight, und gehen nur per `spine approvals` /
    `spine approve` / `spine reject`; `mode`, `approval` und `tags` einer Wiki sind in der App weder
    sichtbar noch einstellbar. **[behoben]** im zweiten Plan
    `docs/superpowers/plans/2026-11-15-v2-app-ziele-und-freigaben.md` (zieht einen Teil von
    Stufe E vor; Entwurf, vom Nutzer zu bestätigen).

## Lauf und Übersicht

22. Ein einziger gescheiterter Themenpfad (`PAGE FAILED …`) macht den ganzen Lauf zu rc 2:
    Laufbereich „fertig, mit Fehlern (rc 2)“, Übersicht „mit Meldungen“, ohne zu sagen, was. Die
    Übersicht liest `finish` nicht (Push/Pull-Request, `publish_error`, `page_failures`). **[behoben]**
    (E3 im zweiten Plan).
23. Ergebnis der Probe in der Übersicht: 835 Chats, 77 Themen mit Seite, letzter Lauf „24
    angereichert, 462 offen“, `testpipelineinstall: 372 übertragen · 463 wartet`; Wiki nach `main`
    gepusht.
24. Nach einem Neustart der App ist der Laufbereich leer (der letzte Job lebt nur im Speicher);
    die Übersicht zeigt den letzten Lauf trotzdem. In Ordnung so.

## Lebenszyklus (alles wie dokumentiert)

- Doppelstart (`spine-app` bei laufender App): `spine-app is already running: …` in 0,25 s.
- `spine-app --quit`: `spine-app stopped` (rc 0), `app.json` weg, Log `stopped`; ein zweites
  `--quit`: `spine-app is not running` (rc 0).
- Zwei gleichzeitige Starts (`--no-browser`): ein Server, der zweite gibt ab.
- „Beenden“ in der Oberfläche: Seite „Die App ist beendet.“, Prozess weg, `app.json` weg.
- „Abbrechen“ während eines Laufs: `cancelled`; „Anhalten“: „hält nach dieser Portion an“, die
  Portion endete regulär, keine weitere startete.

## Nach der Nacht (2026-11-16): neue App im Browser nachgeprüft

Zip neu gebaut, `sh install.sh` als **Update bei laufender App**: `spine-app stopped`, neu
installiert, neu gestartet, die Instanz blieb unberührt. Dann im Browser-Pane:

- Übersicht: „Kopieren“ am Terminal-Befehl; „Letzter Lauf“ nennt „nach main gepusht · 1 Seite
  gescheitert“ (rot); „Ziele“ zeigt `testpipelineinstall` mit „wiki · direkt nach main · alle Chats“.
- Einstellungen eingeklappt: Quellen offen (claude-chat hat 0 Dateien), sonst eine Zeile Stand je
  Karte („Bereiche 6“, „Sprachmodell ExampleLLM“, „Autor kein Autor“, „Wiki testpipelineinstall
  (Arbeitskopie vorhanden) · direkt nach main“, „Hindsight keine“). Das Wiki-Formular hat
  Veröffentlichen, Seitenpflege, Freigabe, mit Autor, Bereiche; „Wiki hinzufügen“ ist da.
- Eine Wegwerf-Bank `probe-freigabe` (`base_url` auf einen toten Port, „Freigabe: durch mich“)
  angelegt: „Gespeichert.“, Navigation „Freigaben 372“, die Seite listet 372 offene Chats mit
  Filter und „Ansehen“; die Vorschau zeigt genau das Dokument, mit „Kopieren“, „Freigeben“,
  „Ablehnen“. Nichts freigegeben oder abgelehnt, die Bank danach entfernt (spine.toml wie vorher).
- „Prüfen“ der Quellen: Laufbereich mit fester Höhe, „Kopieren“ legt genau die Ausgabe in die
  Zwischenablage.

Neue Befunde dabei:

25. **Titel von Claude-Code-Chats sind unbrauchbar.** Auf der Freigabe-Seite beginnen sie mit
    `<system-reminder> You are operating in a git worktree…` bzw. `<system-reminder> Linked
    sessions now…`: Der Titel kommt aus der ersten Nutzernachricht, und die beginnt bei Claude Code
    mit eingefügten Systemhinweisen. Nach diesem Titel kann niemand entscheiden, was er freigibt.
    **[behoben]** (Kern): Die Freigaben zeigen den Titel aus der Anreicherung, wo es eine gibt;
    sonst lässt der Titel führende `<system-reminder>`-Blöcke aus.
26. **`context: None` in der Hindsight-Vorschau.** Für einen Chat ohne Titel zeigt die Vorschau
    als Kontext wörtlich „None“ (Darstellung von `None` statt eines leeren oder sinnvollen
    Kontexts). Richtigstellung: Anders als zuerst notiert bekommt die Bank in diesem Fall nicht
    „None“, sondern keinen Kontext; `HindsightSink` lässt einen leeren Kontext aus dem Eintrag
    weg. Nur die Vorschau zeigt „None“. **[behoben]** (Kern, `spine/approval_view.py`): Die
    Vorschau zeigt dann `context: (none)`, wie die Zeile `tags` ohne Bereich.
27. Im Kopf der Chat-Seite der Freigaben überdeckt der Knopf „Freigeben“ das Merkmal „neu“
    (Layout). **[behoben]**: Der Kopf bricht um wie die Zeile eines Ziels; die Knöpfe mit dem
    Hinweis rücken als Gruppe rechtsbündig unter die Angaben zum Chat, statt diese auf null Breite
    zu drücken.
28. **Quellen: Das Auswahlfeld „Format“ bietet nur claude-chat an** (vom Nutzer gemeldet beim
    neuen ersten Start, 2026-11-16). Ursache, Regression aus 1586fcf (einklappbare Karten):
    `settings.html:116` setzt für die Zeile Stand der Karte die Template-Variable `formats` neu
    (die Formate der vorhandenen Quellen) und verdeckt damit `formats=sorted(NORMALIZERS)` der
    Route. Ohne Quelle bleibt nur die Ersatz-Option „claude-chat“, mit Quellen nur deren Formate.
    **[behoben]**: Variable in `source_formats` umbenannt; ein Test prüft, dass das Formular
    ohne Quelle und mit einer claude-chat-Quelle alle Formate des Kerns anbietet.
29. **Die Meldung zu einem ungültigen Namen wirkt seltsam** (vom Nutzer gemeldet beim neuen
    ersten Start, 2026-11-16). Eine Wiki namens `my_test_wiki` wurde abgelehnt mit: „Der Name darf
    nur aus Kleinbuchstaben, Ziffern und „-“ bestehen, beginnt nicht mit „-“ und hat höchstens 40
    Zeichen; er steckt im Namen der Geheimnis-Datei.“ Dass der Unterstrich nicht geht, ist in
    Ordnung; die Meldung aber mischt den Satzbau und nennt ein inneres Detail (die
    Geheimnis-Datei) statt eines Auswegs. **[behoben]**: Wiki- und Hindsight-Formular sagen die
    Regel in einem Satz („Der Name darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten,
    nicht mit einem Bindestrich beginnen und höchstens 40 Zeichen lang sein.“) und schlagen einen
    gültigen Namen vor, der aus der Eingabe gebildet ist (hier „Zum Beispiel: „my-test-wiki“.“).
30. **Das Token ging bei der Ablehnung still verloren** (vom Nutzer gemeldet, 2026-11-16). Die
    Wiki zeigte „Token nicht gesetzt“, obwohl er eines eingegeben hatte; seine Instanz hat weder
    eine Token-Datei noch ein `token_file`. Ursache: Er tippte das Token in das Formular, das den
    Namen `my_test_wiki` ablehnte (Befund 29). Ein abgelehntes Formular füllt ein Geheimnis mit
    Absicht nie wieder ein; beim zweiten Speichern war das Feld also leer, und „leer gelassen
    bleibt ein gesetztes Token, wie es ist“ hieß hier: keines. Die Anzeige stimmte, das stille
    Leeren war der Fehler. **[behoben]**: Jede Ablehnung des Wiki-, des Hindsight- und des
    Sprachmodell-Formulars, auch die des Kerns, sagt, wenn ein Geheimnis eingegeben war: „Das
    eingegebene Token ist nicht gespeichert; gib es beim nächsten Speichern noch einmal ein.“
    (beim Schlüssel: „Der eingegebene Schlüssel ist nicht gespeichert; gib ihn …“). Das Geheimnis
    selbst kommt weiterhin nie auf die Seite.
31. **Die Heimat-Wiki lässt sich auf „nur freigegebene“ stellen** (vom Nutzer gemeldet). Seine
    Sorge: Die anderen Wikis bauen auf ihren Zusammenfassungen auf. Der Kern erlaubt das mit
    Absicht (`docs/wiki.md`, „Waiting for the home wiki“). Weitere Wikis und Zusammenfassungs-Banken
    listen zur Freigabe nur Chats, die die Heimat-Wiki schon hat. Daraus wird eine Freigabe in zwei
    Stufen; ein Chat ohne Freigabe zu Hause fehlt bei den anderen kommentarlos, ein zu Hause
    abgelehnter wartet dort für immer. Ein Bereichsfilter zu Hause bleibt verständlich, denn der
    Kern hält die Bereiche der anderen innerhalb. **[Entscheidung]** des Nutzers: „Dann einfach so
    lassen.“ Keine Änderung.
32. **Abgeschnittene Antworten: Mit der Meldung kann ein Nutzer wenig anfangen** (vom Nutzer
    gemeldet). Sie lautet: „Das Sprachmodell hat Antworten abgeschnitten. In der spine.toml unter
    [enrich] max_output_tokens erhöhen oder den Denkmodus über extra_body abschalten (von Hand,
    siehe Hilfe beim Sprachmodell).“ Eine frische Instanz hat beides nicht. Der Kern liest nur
    `content` (`reasoning_content` und die Reasoning-Tokens in `usage` nicht), und „Prüfen“ beim
    Sprachmodell ist nur eine GET-Anfrage. **[behoben]**: „Prüfen“ stellt eine Testfrage und trägt
    den wirkenden Weg der Liste in `extra_body` ein (sonst ein höheres `max_output_tokens`); es
    läuft von selbst beim Einrichten oder Wechseln des Modells, und die Karte zeigt „Denkmodus aus“.
    Entscheidung des Nutzers: „Prüfen“ schickt eine winzige Testfrage. Denkt das Modell, probiert
    die App die bekannten Wege der Reihe nach; die Liste liegt in einer Datei, nicht im Code. Der
    erste, der wirkt, landet in `[enrich] extra_body`. Wirkt keiner, wird `max_output_tokens`
    erhöht, und die App sagt das. Danach entschieden: nur beim Prüfen, nicht nach einem Lauf. Das
    Prüfen läuft einmal von selbst, wenn man ein Modell einrichtet; nach einem abgeschnittenen Lauf
    zeigt der Hinweis auf „Prüfen“.
    Entwurf: `docs/superpowers/specs/2026-11-16-v2-denkmodus-abschalten-design.md`.
33. **Claude-Code-Chats sollen ihre ursprünglichen Titel tragen** (vom Nutzer gemeldet; die ersten
    vier Einträge der Freigaben begannen mit `<system-reminder> …`, der Stand ohne Befund 25). Die
    Verläufe enthalten Einträge `type: "custom-title"` mit `customTitle`, bei ihm in 113 Dateien,
    praktisch stabil (z. B. „V2 M1: Umsetzungsplan Anreicherung schreiben“). Der Normalizer
    ignoriert sie. **[offen]**. Vorschlag: Der Normalizer übernimmt den letzten `customTitle` der
    Sitzung als `meta["title"]` ihres ersten Ereignisses. `meta` steckt nicht im Hash der
    Ereignisse, die Kennungen bleiben also. Schon eingelesene Chats bekommen den Titel erst nach
    neuem Einlesen. Zu entscheiden: welcher Titel gewinnt, der aus Claude Code oder der aus der
    Anreicherung. Sein Plan muss überall denselben gezeigten Titel ergeben: in den Freigaben, in
    der Ausgabe von `spine approve` (heute druckt `cli._chat_title` den eigenen Titel des Chats,
    die Freigaben zeigen den der Anreicherung) und in der Doku.
34. **Prüfen einer Hindsight-Bank zeigt eine rohe Systemmeldung** (vom Nutzer gemeldet):
    `fail  sink 'test-install': [Errno 8] nodename nor servname provided, or not known`. Ursache:
    `base_url = "http://hindsight:8888"`. „hindsight“ ist der Rechnername im Docker-Netz des Mini
    und von diesem Rechner aus nicht auflösbar. Die Meldung sagt das nicht. **[offen]**: Der Kern
    sagt bei einem Namen, den das DNS nicht kennt, etwa „the host 'hindsight' cannot be found
    (DNS); check the address and whether this computer can reach it“. Dazu kommt ein deutscher
    Hinweis der App (unter Windows heißt der Fehler `getaddrinfo failed`).
35. **Die Freigaben einer Zusammenfassungs-Bank zeigen Chats, die in der Heimat-Wiki nicht
    freigegeben sind** (vom Nutzer gemeldet). Nur lesend nachgesehen:
    - Die Heimat-Wiki `my-test-wiki` hat „Freigabe: durch mich“. Ihre Arbeitskopie stammt aus dem
      Repo der Nacht und enthält schon 372 Chat-Dateien (Commit „spine: 372 new …“), geschrieben
      von der vorigen Instanz.
    - Ein abhängiges Ziel wartet nur darauf, dass die Heimat-Wiki die Datei des Chats im aktuellen
      Stand hat, nicht auf ihre Freigabe. So gelten Dateien als freigegeben, die eine andere
      Instanz geschrieben hat oder die vor dem Umschalten auf „nur freigegebene“ entstanden sind.
      Heute listet `test-install` drei „neu“, die in der Wiki ebenfalls „neu“ sind.

    **[Frage]**: Soll ein abhängiges Ziel bei einer Heimat-Wiki mit „Freigabe: durch mich“
    zusätzlich deren Freigabe verlangen? Das passt zu Befund 31, der Freigabe in zwei Stufen.
36. **Freigaben-Seite: Karten einklappbar wie in den Einstellungen** (Wunsch des Nutzers).
    **[behoben]**: Jede Karte klappt ein wie in den Einstellungen. Offen ist sie, solange ihr Ziel
    offene Chats hat oder sich nicht bauen lässt. Mit Filter oder „auch entschiedene zeigen“ ist
    jede offen. Eingeklappt zeigt ihr Kopf Name, Art und „N offen“.
37. **Die Warnungen eines Laufs sagen einem Nutzer nichts** (vom Nutzer gemeldet). Beispiel:
    `WARNING: 100 conversation(s) wait for a current enrichment and none were pushed — run spine
    enrich …` und `WARNING: 1 conversation(s) wait for the home wiki …`, dazu `rc=2`. Englisch im
    Terminal ist in Ordnung, aber damit anfangen kann man nichts. Wunsch des Nutzers: Auf Dauer ist
    die Ausgabe anfangs verborgen oder eingeklappt, stattdessen läuft eine Art Fortschrittsbalken.
    Dazu kommen verständliche deutsche Hinweise zu solchen Warnungen, etwa „100 Chats haben noch
    keine Zusammenfassung; jeder Lauf schafft eine Portion“ und „1 Chat ist für die Bank
    freigegeben, aber nicht in der Heimat-Wiki: dort zuerst freigeben“. **[teilweise behoben]**
    (Plan `docs/superpowers/plans/2026-11-16-v2-lauf-fortschritt.md`): Während eines Laufs zeigt
    ein Balken, wie weit der laufende Schritt ist (Abschnitt und „i von n“ aus den Zeilen des
    Kerns). Die Ausgabe ist unter „Ausgabe“ eingeklappt; offen nach Fehlern, Abbruch oder einem
    beendeten „Prüfen“ (dessen Ausgabe ist das Ergebnis).
    **[offen]**: die deutschen Hinweise zu den Warnungen.
38. **Schmales Fenster: Die Seitenleiste ragt über den Rand** (beim Prüfen von Befund 37 im
    Browser-Pane gesehen, etwa 360 px breit): Die Seite scrollt waagerecht, „Beenden“ ist
    angeschnitten. Lag schon vorher so, nicht durch Befund 37. **[offen]**, klein.

## Noch nicht ausprobiert

- Upload über „Datei hinzufügen“ (Export `~/Downloads/claude-export.json`).
- Hindsight-Ziel gegen eine echte Bank (nur Wegwerf-Bank, mit OK des Nutzers).
- Freigeben/Ablehnen als Job in der echten App (Ablehnen veröffentlicht bei einer Wiki sofort).
- Safari und Firefox (geprüft nur im Chromium des Browser-Panes), Windows.
- „Kopieren“ bei eingeklappter Ausgabe im eigenen Browser: Im Browser-Pane verweigert der
  Browser den direkten Weg, der Ersatzweg meldete „Kopiert“ erst beim zweiten Klick.
- „Prüfen“ beim Sprachmodell gegen ExampleLLM (Denkmodus abschalten, Befund 32): vom Nutzer noch
  nicht bestätigt.
