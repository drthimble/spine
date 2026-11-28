# Komplexitäts-Review der V2 (2026-11-24)

**Stand:** `v2/develop` 6ee9a08. Rund 31 000 Zeilen Code (ohne Tests, mit Templates, i18n und Installern), rund
57 000 Zeilen Tests.

**Anlass:** Wunsch des Nutzers: „Bitte einmal das Projekt nach Komplexitäten reviewn und Vorschläge machen, wenn es
sich irgendwo nennenswert vereinfachen lässt, grob priorisiert danach, wieviel es im Code vereinfacht gegenüber
wieviel Funktionalität verloren gehen würde.“

**Vorgehen:** vier Prüfer (Opus) parallel und nur lesend, je ein Bereich: Kern und Datenwege (SSOT, Ingest,
Normalizer, Export, Archiv, Löschen, Sicherung), Sinks/Anreicherung/Config/Verdrahtung, Wiki, App (samt
Installern). Was in [2026-11-18-v2-gesamtreview.md](2026-11-18-v2-gesamtreview.md), Abschnitt 6, schon entschieden
ist, war den Prüfern mitgegeben und taucht hier nicht wieder auf (Cursor nach Anbieter und Bank, V1-Schutz,
ältere Formate, die zwei Wege „wie die Heim-Wiki“, Manifest, htmx, Mehrsprachigkeit, Sicherung aus drei Teilen).
Die stärksten Befunde sind im Code nachgeprüft. Zeilen sind grob gemessen (wc, grep, AST-Spannen) und stehen als
**Code / Tests**; die Testzahlen sind auf ±20 % genau. Nichts im Repo wurde dabei geändert.

## Gesamtbild

- **Der Kern ist schlank:** `schema.py`, `log.py`, der Kern von `ingest.py`, `export.py`, `delete.py`,
  `branches.py`, `fsio.py`, `errtext.py`, `request.py`, `secret.py`, `runlog.py` und `normalizer/base.py` bieten
  nichts Nennenswertes zum Vereinfachen.
- **Die Masse steckt an drei Stellen:** Härtung über die eigene Linie hinaus (Sicherung und Wiederherstellung,
  Launcher), einige Komfortfunktionen (automatisches Aufteilen von Themenseiten, Denkmodus-Erkennung,
  Rechteprüfung über die Forge-API) und doppelte Mechanismen.
- **Die Ersparnis liegt vor allem in den Tests:** Auf jede gestrichene Zeile Code kommen meist zwei Testzeilen.
- **Größenordnung:** Stufe 1 spart rund 700 Zeilen Code und 1 400 Testzeilen ohne nennenswerten Funktionsverlust;
  Stufe 2 noch einmal rund 1 400 Zeilen Code und 3 000 Testzeilen. Zusammen etwa 7 % des Codes und 8 % der Tests.

## Stufe 1: viel weniger Code, wenig Verlust

**K1. Wiederherstellung nicht gegen böswillige Zips härten.** (~110 / ~330, dazu rund 25 Katalogzeilen)
- Wo: `backup_zip.py:180-311` (`open_backup`, `_checked_stamp`, `_first_unsafe`, `first_unsafe_name`,
  `is_git_name`, `MAX_UNPACKED`, `_COMPRESSIONS`), `backup_config.py:119-175` und `344-357`,
  `backup_wiki.py:180-216`.
- Heute: Der Docstring sagt „A backup may come from anyone's hand“. Die Wiederherstellung lehnt deshalb Zip-Bomben,
  verschlüsselte Einträge, andere Kompressionen, Symlink-Einträge, `.git` in jeder Schreibweise (bis `GIT~1`),
  Namen, die sich nur in Groß-/Kleinschreibung unterscheiden, falsche Zähler im Stempel und Config-Einträge ab,
  die die `spine.toml` nicht nennt.
- Einfacher: dem Zip vertrauen (Linie des Nutzers: eine wiederhergestellte Sicherung ist vertrauenswürdig, gehärtet
  wird gegen Versehen, nicht gegen Angreifer). Es bleiben: Name relativ, kein `..`, nicht
  absolut; ein minimaler Stempel (Format und Teile); die Prüfung der Config mit `config_from_text`. Die
  Wiederherstellung liest ohnehin mit `z.read()` und entpackt nie, Symlink-Einträge sind also wirkungslos.
- Verlust: Schutz gegen ein absichtlich präpariertes Backup. Die Symlink-Sperre **beim Sichern** bleibt (sie
  schützt die Invariante „kein Link in der Wiki wird gefolgt“).

**K2. Wiederherstellen ohne Abbruch- und Wettlauf-Maschinerie, dazu eine einfachere Wiederherstellungsseite.**
(~290 / ~620)
- Wo (Kern): `backup.py:41-74` (`in_steps`, `RESTORE_STEP_PAGES`), `162-265` (`restore_database` mit
  Inode-Verfolgung, `copy_removed`, Rollback), `268-291`, `375-394`; `cli.py:417-553` (`_sigterm_interrupts`,
  `too_late`, `_record_partial`); `backup_run.py:241-274`; `backup_wiki.py:110-127`;
  `spine_app/instance.py:259-286`.
- Wo (App): `web/settings/data.py:188-211` (`repreview`), `291-301`, `320-344`, `369-377` (Fingerabdruck); der
  `beside_job`-Zweig von `Runner.hold`; `app.js:97-130`; die Häkchen in `restore.html`.
- Heute: SIGTERM bricht an jeder Stelle ab, die Kopie wird seitenweise abbrechbar gemacht, ein Tausch wird
  zurückgerollt, ein abgeschossenes Wiederherstellen beim App-Start aufgeräumt, ein Teil-Lauf mit rc 130
  festgehalten. In der App löst jedes Häkchen eine neue Vorschau aus, und ein Fingerabdruck schützt vor einem
  Upload aus einem zweiten Tab.
- Einfacher: Backup nach tmp kopieren, Löschliste nachziehen, aktuelle DB nach `.before-restore` **kopieren**,
  `os.replace`, Nebendateien weg. Nicht abbrechbar (die App blendet „Abbrechen“ dafür aus); jeder Teil wirft
  einfach. In der App: hochladen, Vorschau aller Teile im Zip, „Jetzt wiederherstellen“ oder „Abbrechen“. Die
  Häkchen beim **Sichern** bleiben (nur die Config als Vorlage für andere).
- Verlust: Eine laufende Wiederherstellung (Sekunden) lässt sich nicht mehr abbrechen; ein SIGKILL hinterlässt
  eine `.restore-tmp`, die die nächste überschreibt; kein genauer Teil-Laufeintrag; Teile aus einem vollen Backup
  wählt man nur noch mit `spine restore --only`.

**K3. `--quit` über HTTP statt per Signal an die PID, `winjob.py` streichen.** (~145 / ~345)
- Wo: `launcher.py:192-245` (`stop_running`, `_pid_of`), die PID in `app.json`, `winjob.py` (112),
  `actions.py:35,46,197-199,385-402`; Tests `test_app_winjob.py`, `app_fake_kernel32.py`, Teile von
  `test_app_actions.py` und `test_app_launcher.py`.
- Heute: `--quit` beweist den Server per HMAC, liest die PID und schickt SIGTERM, unter Windows also
  `TerminateProcess` ohne Aufräumen. Nur deshalb gibt es einen Job Object über ctypes, der das verwaiste Kind
  beendet. Laut eigenem Docstring ist er nur mit einem Ersatz für kernel32 getestet, nie auf echtem Windows.
- Einfacher: `--quit` nutzt, was es schon gibt: `find_running` (der Beweis), `GET /start?key=…` für das Cookie,
  dann `POST /quit` mit `cancel=1` und Origin, dann auf `app.lock` warten. Das Beenden ist auf beiden OS sauber,
  und `Runner.shutdown` beendet das Kind. `_stop_on_signals` bleibt für Abmelden und SIGHUP.
- Verlust: Beendet man die App unter Windows im Task-Manager (oder stürzt sie ab), läuft ein gerade laufender
  Kindprozess zu Ende, wie ein Lauf im Terminal. Der Update-Weg des Installers ist nicht betroffen.

**K4. `[core.*]` aus `en.toml` streichen.** (~207 Katalogzeilen)
- Wo: `spine_app/i18n/en.toml:885-1092`, `tests/test_app_i18n.py:148-160`, `web/language.py:90-100`.
- Heute: `en.toml` hält für alle 141 Codes aus `messages.py` einen Text. 97 sind byteweise gleich, die anderen 44
  unterscheiden sich nur in den Anführungszeichen (`{name!r}` gegen `'{name}'`). Jede Änderung einer Kernmeldung
  muss zweimal gemacht werden.
- Einfacher: Im Englischen zeigt die App `message.text` (Ortspräfix weiter abgeschnitten). Der Test „jeder Code hat
  einen Text“ gilt nur noch für `de`.
- Verlust: keiner; im Englischen erscheinen Namen in repr-Anführungszeichen.

**K5. Ein Leser für die Lauf-Details.** (~90 / ~100)
- Wo: `actions.py:571-669` (`Progress`, `update_progress`, `_enrich_summary`, `_count`, `_failures`) und
  `queries/overview.py:310-459` (`_run_info`, `_count`, `_failures`, `_dict`); `run_panel.job_outcome` spiegelt
  `run_outcome`.
- Heute: zwei Parser desselben `details`-JSON, beide mit `isinstance`-Prüfungen gegen „von Hand bearbeitete
  Zeilen“, obwohl nur der Kern sie schreibt.
- Einfacher: Das Lauf-Panel baut seine Zahlen aus dem `RunInfo` von `queries.overview`. `.get()` bleibt für
  Schlüssel, die ältere Läufe nicht haben.
- Verlust: Eine kaputte `runs`-Zeile führt zu einem 500 statt „fehlt“.

**K6. Ausnahme statt Fehler-Tupel in der Verdrahtung.** (~70 / kaum)
- Wo: `wiring.py` (41 Stellen mit Tupel oder Fehlerprüfung), `cli.py` (31 Mal `if error is not None:`),
  `approval_view.py`, `check.py`.
- Heute: rund 15 Funktionen geben `(wert, fehler)` oder 4-Tupel wie `resolved, built, gate, error` zurück, jede
  Schicht prüft und reicht weiter (`_resolve` → `prepared_sink_for` → `gate_for` → `runner_for`).
- Einfacher: eine `SinkSetupError(CodedError)`, an der Quelle geworfen und einmal je Sink oder Befehl gefangen
  (dort gedruckt und ins Run-Log geschrieben).
- Verlust: keiner; Risiko ist ein vergessener `except`, der einen Traceback zeigt.

## Stufe 2: deutlich weniger, aber mit spürbarem Verlust (zu entscheiden)

**K7. Kein automatisches Aufteilen von Themenseiten durch das LLM.** (~330 / ~730)
- Wo: `synth.py:243-353` (`Splitter`, `_split_format`, `_validate_split`), `pages.py:193-224` und `326-400`,
  `plan.py:191-238` (`oversize_tokens`, `split_due`), `chatfile.py:310-362` (`split_labels`,
  `keep_split_labels`), `sink/wiki.py:206` und `492-528`, die Split-Felder in `pagefile`, der Abschnitt „Split“ in
  `report`, die Schlüssel `split_prompt`, `split_tokens`, `split_excerpt_chars`, `prompts/split.md`.
- Heute: Ein LLM-Aufruf gruppiert die Chats einer großen Seite in Unterthemen, und Spine schreibt die
  `topics`-Zeile der Chat-Dateien um. Deshalb muss jedes spätere Neuschreiben, Relabel und Kopieren die
  Split-Labels mitnehmen (`keep_split_labels`, eine Heuristik von 40 Zeilen).
- Einfacher: `review.md` meldet zu große Seiten („Large pages“); Unterthemen entstehen nur aus tieferen Labels
  (Beförderung) und über `topics.toml`.
- Verlust: Eine Seite, deren Chats alle dasselbe Label tragen, lässt sich nicht von Hand teilen (Aliase verschieben
  ganze Labels, nicht einzelne Chats) und wächst, bis `max_output_tokens` sie in jedem Lauf scheitern lässt.
  Abhilfe: ein Prompt, der Seiten knapp hält, oder Chats von Hand umlabeln. Die App nutzt das Aufteilen nicht.

**K8. Denkmodus-Erkennung ohne Schreiben in die `spine.toml`.** (~600 / ~1 000)
- Wo: `spine/enrich/thinking.py` (305) und `thinking_off.json`, `check.py:172-238`, die Ausgabe `THINKING_LINE`
  in `cli.py`, `spine_app/thinking.py` (184), `config_edit.py:125-157` (`lay_over`, `keep_only`, nur hierfür),
  `settings/processing.py:157` und `280-300` (`_strip_ways`), `queries/settings.py:415-440`, die `NOTE_*`-Hinweise
  in `run_panel.py`, der Schlüssel `thinking_off`.
- Heute: Eine Liste von „Ways“ (Stücke für `extra_body`) wird mit Testfragen durchprobiert; der passende wird mit
  Kommentaren in die `spine.toml` geschrieben und beim Modellwechsel wieder herausgenommen.
- Einfacher: eine Testfrage, die „denkt zuerst“ meldet (`Completion.thinking` gibt es schon); die passenden
  `extra_body`-Einstellungen als Tabelle in `docs/enrichment.md`, in der App als Hinweis mit „Kopieren“.
- Verlust: die Ein-Klick-Einrichtung für neue Nutzer mit lokalen oder denkenden Modellen. Das ist ein echter Verlust,
  gerade für den ersten Prototyp. Der Nutzer selbst schaltet den Denkmodus im LiteLLM-Router ab.

**K9. Forge-API nur für Pull Requests und Links.** (~280 / ~600)
- Wo: `forge.py` (`repository`, `has_branch`, `branches`, `branch_rights`, `_member_can_push`,
  `_GITLAB_DEVELOPER`, je Forge), `check.py:276-381` (`_check_forge_ahead`, `_cannot_push`), `init.py`
  (`missing_branch_message`), `publish.py:139-150`.
- Heute: `spine check` und der Rückfall beim Push fragen die Forge, wer wohin pushen darf; das ist je Forge
  nachgebaut, mit GitLab-Rollennummern.
- Einfacher: `spine check` und `init` prüfen mit `git ls-remote` und dem Token (Anmeldung, Repo, Branch).
  Geschützte Branches sind eine Einstellung (`mode = "pr_only"`), oder jeder abgewiesene Push, der weder
  „hinten“ noch eine Anmeldefrage ist, fällt auf einen PR zurück.
- Verlust: `spine check` sagt „Token darf nicht pushen“ oder „Branch ist geschützt“ nicht mehr vor dem ersten Lauf
  voraus. Auf gitlab.com braucht ein Developer-Token dann `pr_only` oder den Rückfall.

**K10. Archiv ohne Versionen.** (~110 / ~250)
- Wo: `archive.py:54-61` und `95-215` (Regeln 3–5 mit 80 Zeilen Docstring, `_versions`, `_dated_name`,
  `_relation`, `_read_full`, `_BrokenVersion`, `_same_folder`).
- Heute: Eine Quelle wird mit jeder archivierten Version verglichen (gestreamt durch xz), abweichende werden als
  datierte Versionen behalten; kaputte Versionen und andere Schreibweisen des Archivordners werden behandelt.
- Einfacher: Ist die Archivdatei mindestens so neu wie die Quelle, überspringen, sonst die Hauptdatei
  überschreiben. Nur ein Archiv gleich oder unter der Wurzel wird abgelehnt (`resolve()`).
- Verlust: ältere Fassungen einer Claude-Code-Session, die umgeschrieben statt ergänzt wurde (selten; ihre Events
  stehen ohnehin in der append-only SSOT), und die Meldung „kaputte Version“.

**K11. `async_sources` streichen, oder nur die Reihenfolge „async zuletzt“.** (~60 / ~330)
- Wo: `config.py:493-513`, `runner.py:201` und `236-238`, `hindsight.py:93-137` (die Prüfung offener Operationen
  vor dem Löschen gibt es nur wegen async), drei Codes in drei Dateien.
- Dafür: Der offene Punkt „async verdeckt Extraktionsfehler“ fiele mit weg.
- Verlust: Große Claude-Code-Sessions (bis 1,37 MB in der lokalen `spine.db`) könnten synchron in ein Timeout
  laufen. Vorher gegen die Hindsight auf dem Mini messen.

## Stufe 3: klein, ohne nennenswerten Verlust (zum Mitnehmen)

| # | Vorschlag | Code / Tests | Verlust |
|---|---|---|---|
| K12 | `spine wiki relabel` streichen, sobald 0a („Alles neu zusammenfassen“) kommt: dann folgt eine Chat-Datei ihrer Zusammenfassung, Labels inklusive | ~75 / ~440 | ein reines Label-Auffrischen, das den Rumpf unberührt lässt |
| K13 | `chat_template`/`page_template` beim geplanten Template-System gleich weglassen; ein eigenes Sprachpaket kann dasselbe | ~35 / ~120 | auf eine einzelne Datei zeigen, ohne ein Paket anzulegen |
| K14 | `$contents` und die Anker je Forge (`anchors.py`, das `slug` durch `PageSetup`, `PageContext`, `validate_page`, 74 Verweise) streichen; die Forge reicht dann nicht mehr bis ins Rendern | ~90 / ~120 | die Inhaltszeile auf Themenseiten |
| K15 | „Eigene Seiten“ unter `pages/` streichen: `pages/` gehört ganz Spine, eigene Seiten in `notes/` (über `see_also` verlinkt); Konflikte in `pages/` gehen immer an Spine | ~60 / ~150 | eine erzeugte Seite am selben Pfad durch eine eigene ersetzen |
| K16 | Die nachgebaute git-Pathspec-Logik (`repo.py:218-292`) durch `git ls-files -- <spec>` ersetzen | ~55 / ~40 | keiner |
| K17 | Ein Job ist ein Befehl: `Runner.start(title, argv, after=None)` statt `Plan` mit Schritten; jeder Aufrufer hat genau einen Schritt | ~40 / ~60 | keiner |
| K18 | `requires`/`uses` je Anreicherungsteil auf ein Attribut `enrichment = "required" \| "used"` reduzieren; die Anreicherung ist alles oder nichts, der Zweig in `wiring.py:473` ist unerreichbar. Dazu `render`/`render_chat` zu einem Hook zusammenlegen | ~40 / ~20, ~40 Doku | keiner |
| K19 | Eine Regel „jede (Anbieter, Bank) nur einmal“ in `load_config` statt zwei Spezialcodes und der Laufzeitwarnung `seen_targets` | ~25 / ~40 | keiner (ein zweiter Sink auf demselben Cursor funktioniert ohnehin nie) |
| K20 | Die LLM-Provider-Registry mit einem Eintrag und den Schlüssel `[enrich] provider` streichen; andere Anbieter laufen über LiteLLM. `ChatClient` bleibt als Test-Naht | ~20 / ~15, ~60 Doku | ein ungenutzter Erweiterungspunkt |
| K21 | Eine schreibende Verbindung legt alle Tabellen an; die Leser verlieren ihre Rückfälle für fehlende Tabellen (7 Dateien). Das Schema bleibt gleich, nur der Zeitpunkt des Anlegens ändert sich | ~45 / ~30 | keiner für Dateien dieser Version |
| K22 | Doppelte Rückgabeadresse von Lauf-Panel und Sprachumschalter (`run_panel.py:74-87`, `226-273`) zu einem `here()` zusammenlegen | ~35 / wenig | keiner |
| K23 | Rückgängigmachen der Config-Wiederherstellung (`backup_config.py:178-241`): `spine.toml` zuletzt schreiben und bei Fehlern nennen, was geschrieben ist; die `.before-restore`-Kopien bleiben | ~40 / ~47 | ein halb wiederhergestellter Ordner nach einem Plattenfehler |
| K24 | Kleinkram: `--strict`/`--error-log` bei ingest (die App nutzt sie nicht); `[app] port` und `summary_versions` als Konstanten; `_refuse_taken` (der Kern lehnt doppelte Namen schon ab); `suggested_name` mit Umlaut-Slugs; die Zwei-Runden-Erzeugung des Geheimnisses (`app.lock` vorher nehmen); die Sonderfälle in `config_files` | zusammen ~170 / ~250 | Bequemlichkeiten, die niemand nutzt |

## Nicht vereinfachen

- `approval = "manual"` (rund 600 Zeilen in Kern und App): die Datenschutz-Schranke für Team-Sinks.
- Das Aufteilen großer Chats beim Anreichern: 12 von 736 Chats der lokalen `spine.db` brauchen es.
- Die Themenseiten als Ganzes (rund 2 700 / 4 300): Sie machen die Wiki erst aus.
- Die Zuordnungsregeln der Themen und `mapping.toml`, der Fold/Rebuild-Plan, die Konfliktlösung in Spines eigenen
  Dateien, der Push-Retry.
- Die 14 Schwellwerte der Wiki: tabellengetrieben eingelesen, und Stellschrauben gehören in die Config.
- Die `Forge`-Protokollklasse (die Tests implementieren sie), die beiden Installer, die Sicherheitswächter der App,
  die selbsterklärende Übersicht, die Wiederherstellung nach `--only`, das Nachziehen der Löschliste.
- Die handgeschriebenen Config-Prüfungen: flach und lesbar; eine Schema-Bibliothek tauschte Zeilen gegen eine
  Abhängigkeit.
- App-Tests: Dass sie exaktes HTML festnageln, stimmt überwiegend nicht; `tests/app_html.py` parst die Seiten und
  sucht über `data-*`-Hooks und sichtbaren Text.
- Docstrings (rund 20 % im Kern, rund die Hälfte in der App): Stil, kein Mechanismus.

## Empfehlung

Mit K1–K4 anfangen: Sie widersprechen ohnehin der Linie „gegen Versehen härten, nicht gegen Angreifer“, und K3
entfernt nebenbei Code, der auf Windows nie gelaufen ist. K5 und K6 passen zu jedem späteren Umbau in App bzw.
Verdrahtung. Aus Stufe 2 bringen K7 (Aufteilen) und K9 (Forge-Rechte) am meisten im Verhältnis zum Verlust; K8
hängt davon ab, ob andere Nutzer denkende Modelle nutzen werden. K12 und K13 gehören zu 0a bzw. zum Template-System.

## Entscheidungen (2026-11-24)

- **Stufe 1 (K1–K3, K5, K6) wird umgesetzt**, sobald die Arbeit eines anderen Agenten fertig und gemergt ist.
- **K4 entfällt:** Ein Katalog ist Daten, keine Komplexität. Dazu ist `en.toml` die Vorlage für weitere Sprachen. Ohne die `[core.*]`-Einträge stünden die Codes
  nur noch in `CODES` in `spine/messages.py`, also in Python und mit `{name!r}`. Wer eine Sprache anlegt, müsste
  sie dort heraussuchen. Die doppelte Pflege einer Kernmeldung ist dagegen harmlos: Ein abweichender Wortlaut
  zwischen App und CLI ist kein Fehler.
- **K12 behalten (Nutzer, 2026-11-24):** `spine wiki relabel` bleibt neben dem neuen `spine wiki rewrite`.
  Es ist der sichere Weg, nur die Themen-Zeile aufzufrischen, ohne den Text anzufassen.
- **Stufe 1 umgesetzt (2026-11-24):** Commits `39c0055`..`6e17c94` auf `claude/v2-komplexitaets-review`.
  - Bilanz: Python in `spine`, `spine_app` und `tools` +670/−1225; Kataloge +23/−35; Tests
    +417/−1562; Doku +41/−39.
  - Suite: 3929 bestanden, 2 übersprungen.
  - Rundgang auf einer V2-Kopie der lokalen SSOT (736 Chats): Sicherung und Wiederherstellung über
    CLI und App, Ereignisse unverändert, kein „Abbrechen“ und `spine-app --quit` über HTTP.
  - Abweichungen vom Review:
    - Die alte SSOT wird beiseitegeschoben statt kopiert. Eine alte WAL neben der neuen Datei
      würde sonst angewandt.
    - „restore stopped after …“ samt Laufeintrag bleibt.
    - Die Wiederherstellung ignoriert Ctrl-C, SIGTERM und SIGHUP. Beendet man die App während
      einer Wiederherstellung, wartet sie, bis sie fertig ist.
    - K6 fängt `SinkSetupError` einmal je Befehl statt an jeder Aufrufstelle.
- **Stufe 2 und 3:** Jeder Punkt wird einzeln besprochen.
- **Fazit des Nutzers:** Einen großen Wurf zur Vereinfachung gibt es nicht. Das ist ein gutes Zeichen.
- 2026-11-24: Kein Umbau der Anreicherung (Einordnen/Zusammenfassen); K18 bleibt gültig. Home-Wiki in der Regel lokal, ohne neue Regel; `areas` heißt `tags`. Siehe `specs/2026-11-24-v2-proxy-kompatibilitaet-design.md` §5.10.
