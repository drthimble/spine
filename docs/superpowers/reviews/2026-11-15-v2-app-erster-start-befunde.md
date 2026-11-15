# Lokale App: erster Start wie ein neuer Nutzer (Befunde, 2026-11-15)

Durchgang mit dem Nutzer: Zip mit `tools/build_app_zip.py` gebaut, `sh install.sh` im Terminal,
Instanz `~/Library/Application Support/spine/` mit einer Kopie von `~/m1-gate/m3.db` (734 Chats,
348 angereichert) als `spine.db`. Eingerichtet über die Oberfläche: Quellen `claude-chat` (leer)
und `claude-code` (`~/.claude/projects`, 1344 Dateien), Bereiche (Liste aus `m1-gate`),
Sprachmodell (LiteLLM, ExampleLLM), eigene Wiki auf Forgejo. Dann „Prüfen“, „Arbeitskopie anlegen“,
„Jetzt aktualisieren“ mit Abbrechen und Anhalten.

Markierung: **[Plan]** = auf diesem Zweig geplant (nach Umsetzung „behoben“) (siehe Plan
`docs/superpowers/plans/2026-11-15-v2-app-erster-start-nachbesserungen.md`), **[offen]** =
Grundlage für den nächsten Plan, **[Frage]** = braucht eine Entscheidung des Nutzers.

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
   - Meldung **[Plan]**: nennt die Zweige und die drei Auswege.
   - **[Frage]** Soll eine Wiki auf einem neuen Zweig (Orphan) in einem Repo mit anderem Inhalt
     erlaubt sein? Heute nein (Hilfe verlangt ein leeres Repo).
2. **Token ohne Zugriff aufs Repo.** Neues leeres Repo `test_pipeline_install`; das gespeicherte
   Token sah aber nur `testing-pipeline` (Forgejo: auf ein Repo beschränktes Token bzw. anderes
   Konto). „Arbeitskopie anlegen“: rohe git-Meldung `remote: Forbidden … returned error: 403`.
   Erst ein zweites Token (Karl, Lesen/Schreiben auf das neue Repo) ging. **[Plan]**: Die
   Klon-Meldung sagt, dass die Forge das Token für dieses Repo ablehnt, und was es braucht.
3. **„Prüfen“ vor der Arbeitskopie hilft nicht.** Ohne Arbeitskopie meldet `spine check --sink`
   nur `wiki repo … does not exist (run spine wiki init)`; der Nutzer prüfte dreimal, bevor er
   „Arbeitskopie anlegen“ fand, und die Forge (Repo sichtbar? Token darf schreiben? Zweig?)
   wurde nie gefragt. **[Plan]**: Prüfen fragt die Forge auch ohne Arbeitskopie; beide
   Fehler oben hätten sich vorab gezeigt. In der App ein deutscher Hinweis auf den Knopf.
4. **Falsches „can push“.** Forgejo antwortet 404 sowohl für „kein solcher Zweig“ als auch für
   „Repo für dieses Token unsichtbar“; `branch_rights` las 404 immer als „Zweig noch nicht da,
   darf pushen“. **[Plan]**: Bei 404 fragt der Kern das Repo nach.
5. **Umbenennen hinterlässt Reste.** `wiki` → `testing-pipeline` → `testpipelineinstall`:
   `repo = "wikis/wiki"` bleibt (Name und Ordner laufen auseinander), `secrets/wiki-wiki-token`
   und `secrets/wiki-testing-pipeline-token` liegen verwaist herum. So dokumentiert, aber für
   einen neuen Nutzer verwirrend. **[offen]** (Aufräumen alter Geheimnis-Dateien beim Umbenennen,
   solange keine Arbeitskopie existiert auch `repo` mitziehen?)
6. **Feld „Name“ mehrdeutig.** Der Nutzer glich es dem Repo-Namen an. **[Plan]**: Hilfe sagt,
   dass es der Name des Ziels in Spine ist.
7. „Arbeitskopie anlegen“ und „Prüfen“ sehen gleich aus, obwohl ohne Arbeitskopie nur das eine
   weiterführt. **[Plan]**: Ohne Arbeitskopie ist „Arbeitskopie anlegen“ der Hauptknopf.

## Sprachmodell

8. **Drei von vier Chats scheitern mit `output cut off (finish_reason=length)`.** ExampleLLM denkt
   standardmäßig; die Vorgabe `max_output_tokens = 8192` reicht dann nicht. In `m3.toml` standen
   `max_output_tokens = 16384` und `extra_body = { chat_template_kwargs = { enable_thinking =
   false } }`. Das Formular kann beides nicht setzen (nur von Hand); mit beiden Werten von Hand
   lief die Portion sauber (24 von 25 angereichert, der eine an einem ungültigen Themenpfad;
   Ø 8 s je Chat statt 20 s).
   - Meldung **[Plan]**: nennt den aktuellen Wert und den Denkmodus; in der App ein deutscher
     Hinweis, wo man es einstellt.
   - **[Frage]** Gehören `max_output_tokens` und „Denkmodus aus“ ins Formular (etwa als
     „Erweitert“), oder bessere Vorgaben, oder bleibt das Handarbeit? (Gedächtnis: Stellgrößen in
     Konfiguration, nicht zwingend in der Oberfläche.)
9. Fortschritt `[1/835]` zählt alle Chats, auch die aktuellen, die still übersprungen werden; das
   liest sich wie „835 zu tun“. **[offen]** (die App zeigt „x von y angereichert“ schon richtig).

## Laufausgabe

10. **Kein Kopier-Knopf; Markieren unmöglich.** Die Box wird jede Sekunde ersetzt, eine Markierung
    geht verloren. **[Plan]**: Kopier-Knopf an jeder Ausgabe und am Terminal-Befehl; solange
    in der Box etwas markiert ist, pausiert die Aktualisierung.
11. **Knöpfe wandern.** Während die Ausgabe wächst, rutschen „Anhalten“/„Abbrechen“ nach unten;
    ein Klick nach dem Hinsehen traf die Ausgabe statt des Knopfs. **[Plan]**: Die Box hat
    während eines Laufs eine feste Höhe.
12. „Letzter Lauf: run · läuft oder abgebrochen“, während die App selbst den Lauf ausführt.
    **[Plan]**: dann „läuft“.

## Einstellungen allgemein

13. Speichern ohne sichtbare Bestätigung (Bereiche, Quelle, Sprachmodell): nur der Sprung an den
    Abschnitt. **[Plan]**: „Gespeichert.“ am Abschnitt.
14. Textfeld der Bereiche ohne zugänglichen Namen. **[Plan]**
15. Hilfe zu claude-code: „Die App liest nur, solange sie offen ist“ – gemeint ist: nur bei
    „Jetzt aktualisieren“, es gibt keinen automatischen Lauf. **[Plan]** (Text).
16. Hilfe zu claude-chat verweist auf `tools/claude_chat_export.js` „aus dem Repository“ und
    `docs/claude-chat-import.md`: beides hat ein neuer Nutzer nicht (das Zip enthält nur Wheel,
    Skripte, `README.txt`). **[offen]** (Skript mit ausliefern, etwa als Seite mit Kopier-Knopf
    und Schritt-für-Schritt auf Deutsch.)
17. Die erzeugte `spine.toml` verweist auf `spine.toml.example`, die ein neuer Nutzer nicht hat.
    **[Plan]** (Kommentar nennt die Einstellungen der App).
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
    sichtbar noch einstellbar. **[Plan]** im zweiten Plan
    `docs/superpowers/plans/2026-11-15-v2-app-ziele-und-freigaben.md` (zieht einen Teil von
    Stufe E vor; Entwurf, vom Nutzer zu bestätigen).

## Lauf und Übersicht

22. Ein einziger gescheiterter Themenpfad (`PAGE FAILED …`) macht den ganzen Lauf zu rc 2:
    Laufbereich „fertig, mit Fehlern (rc 2)“, Übersicht „mit Meldungen“, ohne zu sagen, was. Die
    Übersicht liest `finish` nicht (Push/Pull-Request, `publish_error`, `page_failures`). **[Plan]**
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

## Noch nicht ausprobiert

- Upload über „Datei hinzufügen“ (Export `~/Downloads/claude-export.json`).
- Hindsight-Ziel (nur gegen eine Wegwerf-Bank, mit OK des Nutzers).
- Update über `install.sh` bei laufender App (folgt mit dem neuen Zip nach den Nachbesserungen).
