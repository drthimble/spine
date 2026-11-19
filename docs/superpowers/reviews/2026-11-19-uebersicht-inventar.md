# Übersicht + Laufpanel: Inventar gegen „Eine Übersicht muss nachvollziehbar sein“

Stand: v2/develop 392c4ea (worktree open-features-questions-29a709), nur gelesen.
Quellen: `spine_app/web/templates/overview.html`, `spine_app/web/overview.py`,
`spine_app/queries/overview.py`, `spine_app/web/run_panel.py`, `spine_app/web/templates/_run.html`,
`spine_app/actions.py` (Progress, StepProgress), `spine_app/web/templates/base.html`,
`_sink_chips.html`, `_forms.html` (source_line), `_ui.html`, `spine_app/i18n/de.toml`;
Kern: `spine/sink/runner.py` (SyncSummary, Gate), `spine/sink/preconditions.py`,
`spine/enrich/runner.py` (EnrichSummary), `spine/cli.py`.

Regel (Eigentümer): jede Zahl sagt, WAS sie zählt; alles Zurückgehaltene/Gescheiterte/Offene
sagt WARUM; kein interner Jargon; zwei verschiedene Zählungen teilen sich kein Verb.

## Vorweg: die Verben heute (Kollisionen)

| Verb heute | Zählung 1 | Zählung 2 | Zählung 3 |
|---|---|---|---|
| „warten / wartet“ | `overview.awaiting_approval`: offene Freigaben (Summe über manuelle Ziele) | `overview.sink.waiting`: `n_deferred` eines Ziels (Vorbedingung fehlt) | `run.left`: `n_left` (über `--limit` hinaus, nicht zusammengefasst) |
| „offen“ | `overview.left`: `n_left` | `chips.manual_open`: offene Freigaben eines Ziels | `base.nav.approvals_open` (Titel der Badge) |
| „angereichert“ vs. „Zusammenfassungen“ | `overview.enriched`, `run.progress`: `n_enriched` | `run.sections.enrich` „Zusammenfassungen“ (gleiche Phase) | Einstellungen-Hilfe sagt „fasst … zusammen“ |
| „mit Meldungen“ vs. „mit Fehlern (rc N)“ | `overview.state.issues` (rc ≠ 0) | `run.state.failed` (rc ≠ 0) — derselbe Zustand, zwei Wörter | |

Vorschlag für eine eindeutige Verb-Zuordnung (in allen Zeilen unten verwendet):
- Freigabe ausstehend → **„Freigabe offen“** (nur dafür „offen“)
- `n_left` → **„noch nicht zusammengefasst – kommt beim nächsten Klick dran“**
- `n_deferred` → **„zurückgehalten“ + Grund** (nie „wartet“)
- `n_enriched` → **„zusammengefasst“** (nie „angereichert“)
- Fehler beim Zusammenfassen → **„nicht zusammengefasst (Fehler)“**; beim Übertragen → **„nicht übertragen (Fehler)“**

## Tabelle

Spalten: # | Schlüssel | DE-Text heute | was es zählt / bedeutet (Code) | Problem gegen die Regel | Vorschlag DE | fehlende Daten

### A. Seitenkopf der Übersicht

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 1 | `overview.title` | „Übersicht“ (h2 und `<title>` „Übersicht · Knowledge“) | Seitentitel | clear | – | – |
| 2 | (Filter `long_date`, `format.long_date`) | „{weekday}, {day}. {month}“, z. B. „Donnerstag, 19. November“ | Eyebrow über dem Titel: **heute** (`state.today()`); Bezugstag für „diese Woche“ | Datum ohne Bezug; man sieht nicht, dass „diese Woche“ (Zeile 12) daran hängt | „Heute, {weekday}, {day}. {month}“ (neuer Schlüssel `overview.today`) | – |
| 3 | `overview.update` | „Jetzt aktualisieren“ | Startet einen Auftrag mit einem Schritt: `run --enrich --limit <enrich_batch>` (ohne [enrich] `run`, ohne Ziel `ingest`) | Sagt nicht, dass pro Klick nur `enrich_batch` Chats zusammengefasst werden; der Knopf ist `disabled` (Lauf läuft oder [app] kaputt) **ohne Titel, warum** | Text bleibt; `title` je Zustand: „Liest die Quellen ein, fasst bis zu {batch} Chats zusammen und überträgt an die Ziele“; gesperrt: „Gesperrt, solange ein Lauf läuft“ / „Gesperrt, bis [app] repariert ist“ | `enrich_batch` liegt in `read_app_settings`, wird an die Vorlage nicht übergeben |
| 4 | `overview.command` | „im Terminal:“ + `<code>` (z. B. `spine run --enrich --limit 10`) | `cli_command(update_command(...))`; nur wenn [app] verwendbar | clear (Zielgruppe ist Entwickler) | – | – |
| 5 | `overview.command_title` (Tooltip) | „Dasselbe im Terminal, im Ordner der spine.toml“ | Tooltip auf dem Befehl | clear | – | – |
| 6 | `ui.copy` / `ui.copied` | „Kopieren“ / „Kopiert“ | Kopiert den Befehl | clear | – | – |

### B. Hinweise oben auf der Übersicht

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 7 | `ui.config.section_unusable` + Kernmeldung (`core_text`) + `ui.file_html` + `overview.app_unusable_html` | „Der Abschnitt [app] der spine.toml lässt sich nicht verwenden“ / Meldung / „Datei: …“ / „„Jetzt aktualisieren“ geht erst wieder, wenn er repariert ist: in den Einstellungen („Chats je Aktualisierung“ beim Sprachmodell) oder von Hand in der Datei.“ | [app]-Tabelle ungültig (`read_app_settings().error`) | clear (Grund + Abhilfe genannt) | – | – |
| 8 | `overview.home_missing` | „Das Home-Wiki fehlt oder hat keine Arbeitskopie. Die App legt es beim Start an; scheitert das, steht der Grund in logs/app.log.“ | [enrich] gesetzt und kein Wiki mit `home = true`, oder das Home-Wiki ohne Forge hat keine Arbeitskopie | Fast clear; „fehlt **oder** hat keine Arbeitskopie“ — der Leser erfährt nicht, welcher der beiden Fälle; und nicht, was das für die Zahlen heißt (Ziele halten Chats „home wiki“ zurück) | Zwei Texte: „Es ist kein Home-Wiki eingetragen.“ / „Das Home-Wiki „{name}“ hat keine Arbeitskopie.“ + „Solange halten andere Wikis und Zusammenfassungs-Ziele ihre Chats zurück. Die App legt es beim Start an; scheitert das, steht der Grund in logs/app.log.“ | `Overview.home_missing` ist nur bool; welcher Fall + Name fehlen |
| 9 | `overview.wiki_without_copy_html` | „Das Wiki „{name}“ hat noch keine Arbeitskopie. In den Einstellungen „Arbeitskopie anlegen“.“ | Erstes Wiki mit Forge ohne Arbeitskopie | Fast clear; Folge fehlt (der Lauf überträgt an dieses Wiki nichts); nur das **erste** solche Wiki wird genannt | „… Solange überträgt „Jetzt aktualisieren“ nichts an dieses Wiki.“; bei mehreren alle Namen | nur der erste Name (`next(...)`) |
| 10 | `ui.db.missing` + `ui.db.missing_here` | „Noch keine Daten eingelesen“ / „„Jetzt aktualisieren“ liest die Quellen ein und gibt sie an die Ziele weiter.“ | Keine Datenbankdatei am `db`-Pfad | clear | – | – |
| 11 | `ui.db.unreadable` + Fehler + `ui.file_html` | „Die Datenbank lässt sich nicht lesen“ / roher Fehlertext (`db_message`) / „Datei: …“ | DB-Fehler beim Lesen | Grund ist Rohtext (je nach Fehler englisch) | Kernmeldung über `core_text`, wenn codiert; sonst „Technischer Grund:“ davor | ggf. Code der DB-Meldung |

### C. Kacheln (stats)

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 12 | `overview.chats` | „Chats“ (Kachel-Titel) + Zahl (Link auf Chats) | `len(EventLog.document_overview())`: alle `document_id` mit Events in der SSOT, alle Quellen; gelöschte, deren Purge abbrach, zählen mit. Bei DB-Fehler „–“ | Zahl ok; „–“ ohne Grund (Grund steht aber im Hinweis darüber) | Titel „Chats in der Datenbank“; „–“: `title`=„Datenbank nicht lesbar“ | – |
| 13 | `overview.this_week` | „+{n} diese Woche“ | Chats, deren **letzte Nachricht** (`last_ts[:10]`) heute oder in den 6 Tagen davor liegt — also *aktive*, nicht *neue* Chats; Zeitstempel der Nachricht, nicht des Einlesens | „+“ suggeriert „neu dazugekommen“; „diese Woche“ suggeriert Kalenderwoche, ist aber gleitende 7 Tage; Substantiv fehlt; kein Plural | `[overview.this_week]` one: „{count} davon mit neuen Nachrichten in den letzten 7 Tagen“ / other: dito | – (oder, falls „neu eingelesen“ gemeint sein soll: Einlesezeitpunkt je Chat; `events` hat nur `ts` der Nachricht) |
| 14 | `overview.awaiting_approval` (one/other) | „{count} wartet auf Freigabe“ / „{count} warten auf Freigabe“ | `approvals_nav()` = `ApprovalsView.total` = **Summe** der offenen Freigaben über alle manuellen Ziele; ein Chat, der bei zwei Zielen offen ist, zählt doppelt. Auch „0 warten auf Freigabe“ wird gezeigt (Bedingung `is not none`). Ziele, deren Zahl nicht zählbar ist, fehlen still | Steht unter „Chats“, zählt aber Freigaben (nicht Chats); Verb „warten“ kollidiert mit Ziel-„wartet“ (`n_deferred`) und `run.left`; „0 warten“ ist Rauschen; nicht zählbare Ziele verschwinden ohne Hinweis | one: „{count} Freigabe offen“ / other: „{count} Freigaben offen“; bei 0 weglassen; bei nicht zählbarem Ziel: „+ {name}: nicht zählbar“ | Anzahl *verschiedener* Chats (falls man Chats zählen will); Liste nicht zählbarer Ziele für die Kachel |
| 15 | `overview.topics` | „Themen mit Seite“ + Zahl oder „–“ | Anzahl `_meta/pages/**/*.json` im Arbeitsordner des **ersten** Wikis mit `maintain_pages`; „–“ wenn kein solches Wiki oder Ordner fehlt | Welches Wiki? Was ist ein „Thema“? „–“ ohne Grund (zwei Gründe möglich); Zahl liest die lokale Arbeitskopie, nicht das veröffentlichte Wiki | Titel „Themenseiten im Wiki „{name}““; „–“ mit Unterzeile „kein Wiki pflegt Themenseiten“ bzw. „noch keine Themenseite angelegt“ | Name des Wikis und Grund für `None` (heute nur `int | None`) |

### D. Kachel „Letzter Lauf“

Welcher Lauf: der jüngste Eintrag der Tabelle `runs`, außer `backup`, `delete`-Vorschau und erfolgreichem `approve`/`reject` (`_shown`). Details (`details`) schreibt der Kern erst am Ende (`RunLog.finish`): ein laufender oder abgebrochener Lauf hat **keine** Zahlen.

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 16 | `overview.last_run` | „Letzter Lauf“ | Kachel-Titel | clear | – | – |
| 17 | (kein Schlüssel) `run.command` | roh: „run“, „ingest“, „sync“, „enrich“, „delete“, „wiki“, „approve“, „reject“, „import“ | `runs.command` des gezeigten Laufs, als große Zahl-Zeile | **Interner Jargon, englisch, unübersetzt**; „wiki“ ist z. B. die Bearbeitung einer Zusammenfassung oder „Arbeitskopie anlegen“ | Neue Schlüssel `overview.commands.*`: run → „Aktualisierung“, ingest → „Quellen eingelesen“, sync → „Übertragen“, enrich → „Zusammenfassen“, delete → „Löschen“, wiki → „Wiki-Änderung“, approve → „Freigabe“, reject → „Ablehnung“, import → „Import“ | für `wiki`: `details["wiki"]["action"]` ist da (init/edit/…) und könnte genauer benennen |
| 18 | (Filter `local_time`, `format.time`) | „19. November 2026, 09:41“ | `runs.started_at` in Ortszeit | Sagt nicht, dass es der **Start** ist; Ende/Dauer fehlt | „gestartet {time}“; bei beendetem Lauf zusätzlich „Dauer {min} min“ | `finished_at` ist da, wird nicht gezeigt |
| 19 | `run.state.running` | „läuft“ | Nur wenn `runs_now()`: der Lauf ist unbeendet, der laufende Auftrag der App führt gerade denselben Befehl aus und hat vorher begonnen | clear | – | – |
| 20 | `overview.state.unfinished` | „läuft oder abgebrochen“ | `finished_at is None` und nicht der Auftrag der App: läuft im Terminal **oder** wurde getötet (Absturz, Abbrechen, App beendet) | Lässt den Leser raten; ein abgebrochener Lauf bleibt so stehen, bis ein neuer Lauf kommt; keine Zahlen (Details fehlen) | „nicht beendet – läuft im Terminal oder wurde abgebrochen; Zahlen gibt es erst nach dem Ende“ | Lebenszeichen des Laufs (PID/Heartbeat in `runs`), um „läuft“ von „abgebrochen“ zu trennen |
| 21 | `overview.state.ok` | „ohne Fehler“ | `rc == 0` | Fast clear; aber „ohne Fehler“ steht auch neben „home: 2 wartet“ (Zurückhalten setzt kein rc) — gewollt, aber ohne Grundtext wirkt es widersprüchlich | „fertig, ohne Fehler“ | – |
| 22 | `overview.state.issues` | „mit Meldungen“ | `rc != 0` (meist 2): Fehler, Warnung, gescheiterte Zusammenfassung, gescheiterter Chat/Seite/Veröffentlichung, veraltete Bereiche; auch Absturz (rc 1) | Vage („Meldungen“ — welche?); dasselbe heißt im Laufpanel „fertig, mit Fehlern (rc N)“ (Zeile 52) | Aus den Zahlen ableiten: „fertig, mit Fehlern“ wenn `error`/failed/pages_failed/publish_error, sonst „fertig, mit Warnungen“; gleiches Wort im Laufpanel | – (alles in `details` vorhanden) |
| 23 | `overview.warnings` (one/other) | „{count} Warnung“ / „{count} Warnungen“ | `len(details["warnings"])`: nur die **laufweiten** Warnungen (Bereiche-Warnungen, veraltete Bereichs-Filter `stale_tags`, Home-Wiki-Warnung beim Zusammenfassen). **Nicht** die Warnungen der Ziele (`details["sinks"][name]["warnings"]`, z. B. warum zurückgehalten) und nicht die Doppel-Ziel-Warnung (nur gedruckt) | Zahl ohne Was und Warum: die Texte stehen nirgends auf der Seite (kein Tooltip, keine Liste); zählt anders als die „WARNING:“-Zeilen der Ausgabe | „{count} Warnung: {erste Warnung}“ bzw. aufklappbare Liste (`<details>`), Texte über `core_text` übersetzt | Warnungen sind teils codiert (`coded`), teils englischer Freitext (`stale_tags_warning`) — für DE müssten alle codiert sein |
| 24 | (kein Schlüssel) `run.error` | roh, `details["error"]` | Fehler, der den Befehl beendet hat | Englischer Rohtext, wenn nicht codiert; Template nutzt kein `core_text` | `core_text(run.error)`; Präfix „Abgebrochen mit Fehler:“ | Kernfehler durchgängig codieren |
| 25 | `overview.enriched` | „{n} angereichert“ | `details["enrich"]["n_enriched"]`: Chats, die in diesem Lauf zusammengefasst und gespeichert wurden (nur wenn der Lauf zusammengefasst hat) | **Kein Substantiv**; „angereichert“ ist interner Jargon (die App sagt sonst „Zusammenfassung“); kein Plural | `[overview.enriched]` one: „{count} Chat zusammengefasst“ / other: „{count} Chats zusammengefasst“ | – |
| 26 | `overview.left` | „{n} offen“ | `details["enrich"]["n_left"]`: Chats ohne aktuelle Zusammenfassung **jenseits** von `--limit` (Chats je Aktualisierung) | **Kein Substantiv, kein Warum**; „offen“ kollidiert mit offenen Freigaben (Chip „{n} offen“); dieselbe Menge ist (bei Zusammenfassungs-Zielen) die Ursache von „home: 2 wartet“ — der Leser kann die beiden Zahlen nicht verbinden | one: „{count} Chat noch nicht zusammengefasst – kommt beim nächsten Klick dran“ / other: „{count} Chats noch nicht zusammengefasst – kommen beim nächsten Klick dran“ | – |
| 27 | **fehlt** (kein Element) | – | `details["enrich"]["n_failed"]` / `failed[(id, reason)]`: Chats, deren Zusammenfassung scheiterte | Ein Fehler beim Zusammenfassen erscheint auf der Übersicht **gar nicht** (nur rc ≠ 0 → „mit Meldungen“) | `[overview.enrich_failed]` one: „{count} Chat nicht zusammengefasst (Fehler)“ / other: „{count} Chats nicht zusammengefasst (Fehler)“; `title` = „<Chat-Titel>: <Grund>“ je Zeile | Gründe sind da (`failed`), teils codiert, sonst englisch; Chat-Titel per `document_id` nachschlagen |
| 28 | **fehlt** (kein Element) | – | `details["ingest"]` (IngestSummary: `n_files`, `n_new`, `n_duplicate`, `n_rejected`, …) | Was das Einlesen gebracht hat, steht nirgends; „Jetzt aktualisieren“ zeigt keinen Effekt auf der Quellenseite | „{count} neue Nachrichten eingelesen“ (one/other); abgelehnte Dateien als Fehler mit Grund | `n_new` zählt Events, nicht Chats; Chats-Zahl fehlt im IngestSummary |
| 29 | (Sink-Zeile, Präfix) | „{name}:“ | Name des Ziels aus `details["sinks"]` (auch eines, das nicht mehr in der spine.toml steht) | Der Name ist frei vergeben („home“) — ohne Art bleibt offen, dass „home“ das Home-Wiki ist | „{name} ({provider_name}):“ bzw. „Home-Wiki {name}:“ | Provider/home-Flag des Ziels nach Name (aus der spine.toml, wie heute schon `forge`) |
| 30 | (kein Schlüssel) `sink.error` | „{name}: {roher Fehler}“ | `sinks[name]["error"]` (Ziel ließ sich nicht aufbauen/pullen) oder `finish_error` (Abschluss scheiterte / Korrekturdurchlauf konnte nicht listen) | Zwei verschiedene Ursachen ohne Unterscheidung; englischer Rohtext | „{name}: nicht übertragen – {Grund}“ bzw. „{name}: Abschluss gescheitert – {Grund}“ | Unterscheidung `error` vs. `finish_error` geht in `_sink_run_info` verloren; Codierung der Gründe |
| 31 | `overview.sink.publish_failed` | „Veröffentlichen gescheitert: {error}“ | `finish["publish_error"]` eines Wikis | Grund roh/englisch; Folge fehlt | „Veröffentlichen gescheitert: {error}. Der nächste Lauf versucht es erneut.“ | codierter Grund |
| 32 | `overview.sink.delivered` | „{n} übertragen“ | `max(0, n_conversations − n_deferred − n_excluded − n_unapproved − n_failed) + n_synced`: Chats, die dieses Ziel erhielt, plus die der Korrektur-Übertragung erneut gesendeten; ein Fehler der Korrektur zählt in `n_failed` mit (Zahl dann etwas zu klein) | **Kein Substantiv**; mischt neu Übertragene und erneut Gesendete; kein Plural | one: „{count} Chat übertragen“ / other: „{count} Chats übertragen“; optional „(davon {k} erneut, weil geändert)“ | `n_synced` ist getrennt vorhanden, wird verschmolzen |
| 33 | `overview.sink.waiting` | „{n} wartet“ (CSS `wait`) | `n_deferred`: Chats, die das Ziel zurückhält, weil eine Vorbedingung fehlt — `enrichment` (keine aktuelle Zusammenfassung; typ. die `n_left` + gescheiterten) und/oder `home wiki` (Home-Wiki hat noch keine Chat-Datei im aktuellen Stand). Kein Fehler; die Chats bleiben auf der Wiederholungsliste | **Der Auslöser der Beschwerde**: kein Substantiv, kein Warum, Verb „wartet“ kollidiert mit Freigaben und `run.left`; Singular-Verb auch bei n > 1 („2 wartet“ — grammatisch falsch) | Je Grund eine Zeile, one/other: `[overview.sink.held_enrichment]` „{count} Chat zurückgehalten – noch ohne aktuelle Zusammenfassung“ / „{count} Chats zurückgehalten – noch ohne aktuelle Zusammenfassung“; `[overview.sink.held_home]` „{count} Chat zurückgehalten – das Home-Wiki hat seine Datei noch nicht“ / „{count} Chats zurückgehalten – das Home-Wiki hat ihre Dateien noch nicht“; Zusatz bei enrichment: „kommt mit dem nächsten Klick“ | **SyncSummary hat nur `n_deferred`**. Der Grund steckt nur in `Counter waiting` (pro Vorbedingung) und wird nur als **englischer** Warntext in `sinks[name]["warnings"]` gespeichert — und **nur**, wenn das Ziel gar nichts übertragen hat (`n_items == 0 and not n_synced`). Nötig: `SyncSummary.n_waiting: dict[str, int]` (z. B. `{"enrichment": 2, "home wiki": 0}`) immer schreiben; ein Chat mit beiden Gründen zählt in beiden |
| 34 | `overview.sink.failed` (one/other) | „{count} Fehler“ / „{count} Fehler“ | `n_failed`: Chats, deren Übertragung (oder Korrektur-Übertragung) scheiterte; bleiben auf der Wiederholungsliste | Zählt Chats, sagt „Fehler“; kein Warum (Gründe stehen in `sinks[name]["failed"]`, nicht angezeigt) | one: „{count} Chat nicht übertragen (Fehler)“ / other: „{count} Chats nicht übertragen (Fehler)“; `title` = „<Chat>: <Grund>“; „der nächste Lauf versucht es erneut“ | Gründe vorhanden (`failed`), `_sink_run_info` liest sie nicht; Chat-Titel nachschlagen |
| 35 | `overview.sink.pushed` | „nach {branch} gepusht“ | `finish["pushed"]`: Wiki hat direkt in diesen Zweig gepusht | „gepusht“ = Git-Jargon (für den Eigentümer verständlich, für die Regel grenzwertig) | „im Zweig {branch} veröffentlicht“ | – |
| 36 | (Filter `pr_term`) `format.pull_request` / `format.merge_request` | „Pull-Request“ / „Merge-Request“ (Link) | `finish["pull_request"]`: Adresse des geöffneten **oder** aktualisierten PR | Nur ein Wort; ob geöffnet oder aktualisiert und dass dort Änderungen auf Zustimmung warten, fehlt | „als {pr_term} veröffentlicht – zum Zusammenführen öffnen“ | ob neu/aktualisiert: `finish` hat dafür keinen Schlüssel (nur Adresse) |
| 37 | `overview.sink.protected` | „(Zweig geschützt)“ | `finish["fallback"]`: Push auf geschützten Zweig wurde zum PR | Ursache/Wirkung nur angedeutet | „(der Zweig {branch} ist geschützt, deshalb als {pr_term})“ | Zweigname am Fallback (heute `publish_branch` nur aus der Konfiguration) |
| 38 | `overview.sink.pages_failed` (one/other) | „{count} Seite gescheitert“ / „{count} Seiten gescheitert“ | `finish["pages_failed"]` (sonst `len(page_failures)`): Themenseiten eines Wikis, deren Aktualisierung scheiterte | „Seite“ vs. Kachel „Themen mit Seite“ — Bezug unklar; Grund nur im Tooltip (Zeile 39) | one: „{count} Themenseite nicht aktualisiert (Fehler)“ / other: „{count} Themenseiten nicht aktualisiert (Fehler)“ | – |
| 39 | Tooltip (kein Schlüssel) | `title` = `page_failures` je Zeile „<topic>: <reason>“ | Rohliste aus `finish["page_failures"]` | Englischer Rohtext, Themen-ID statt Titel; nur per Hover (nicht auf Touch/Tastatur) | sichtbare Liste (`<details>`), übersetzte Gründe | Gründe codieren |
| 40 | `overview.sink.nothing_new` | „nichts Neues“ | Alle angezeigten Zahlen 0 und kein Fehler; **verschweigt** `n_excluded` (Bereichs-Filter) und `n_unapproved` (Freigabe fehlt) | Ein manuelles Ziel mit 5 nicht freigegebenen Chats zeigt „nichts Neues“ | „{name}: nichts zu übertragen“; bei `n_unapproved` > 0: „{count} Chats ohne Freigabe nicht übertragen“ (one/other) | Werte vorhanden, `_sink_run_info` liest `n_unapproved`/`n_excluded` nur zum Abziehen |
| 41 | `overview.no_run` + „–“ | „–“ / „noch keiner“ | Kein angezeigter Lauf in `runs` (oder DB vor dem Laufprotokoll) | „noch keiner“ ohne Substantiv | „Noch kein Lauf – „Jetzt aktualisieren“ startet den ersten.“ | – |

### E. Karte „Quellen“

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 42 | `overview.sources` | „Quellen“ | Karten-Titel: `[[knowledge]]`-Einträge | clear | – | – |
| 43 | (Filter `format_name`, `format.names.*`) | z. B. „claude.ai – offizieller Export“, „claude.ai – Konsole (mit Anhängen)“, sonst Formatname; „?“ ohne Format | Format des Eintrags, Link in die Einstellungen | „?“ ohne Wort; andere Formate erscheinen als rohe Kennung (z. B. „claude-code“) | „?“ → „unbekanntes Format“; fehlende Formatnamen in `format.names` ergänzen | – |
| 44 | `forms.source.missing` | „fehlt“ (roter Chip) | `os.path.exists(resolved)` falsch | Was fehlt? (Datei oder Ordner am Pfad); Folge (wird nicht eingelesen) fehlt | „Datei oder Ordner fehlt – wird nicht eingelesen“ | ob Datei oder Ordner erwartet: aus dem Format ableitbar |
| 45 | `forms.source.missing_title` (Tooltip) | „{path} fehlt“ | nur bei Quelle im Instanzordner (Pfad sonst unsichtbar) | clear | – | – |
| 46 | Pfadzeile + Tooltip | `{path}` / `title` = aufgelöster Pfad | Pfad wie in [[knowledge]] (nur außerhalb des Instanzordners) | clear | – | – |
| 47 | **fehlt** | – | Chats je Quelle | Die Karte zeigt keine Zahl; „Chats“ oben sagt nicht, aus welcher Quelle | optional „{count} Chats“ je Quelle (one/other) | `document_overview(source=…)` gibt es, Zuordnung Quelle↔Eintrag fehlt (Quelle = Format, nicht Eintrag) |
| 48 | `overview.none` | „Keine eingetragen“ | keine Quelle (praktisch nie: dann leitet `/` zu den Einstellungen) | clear | – | – |

### F. Karte „Ziele“

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 49 | `overview.sinks` | „Ziele“ | `[[sink]]`-Einträge | clear | – | – |
| 50 | Name + Provider-Chip (`PROVIDER_NAMES`, nicht übersetzt) | „{name}“ + „Wiki“/„Hindsight“/„Radar“ | Name (Link bei Wiki/Hindsight), Provider | Home-Wiki ist nicht als solches markiert („home“ ist nur ein Name) | Chip „Home-Wiki“ beim Wiki mit `home = true` | `SinkInfo` hat kein `home` |
| 51 | `chips.direct` / `pr_term` | „direkt nach {branch}“ / „Pull-Request“ | Veröffentlichungsart eines Wikis mit Forge (`mode`) | Verb fehlt („direkt nach main“ — was?) | „veröffentlicht direkt in {branch}“ / „veröffentlicht per {pr_term}“ | – |
| 52 | `chips.summaries` / `chips.whole_chats` | „Zusammenfassungen“ / „ganze Chats“ | Hindsight `content` | Verb fehlt, sonst klar | „erhält Zusammenfassungen“ / „erhält ganze Chats“ | – |
| 53 | `chips.manual` (+ Tooltip = Grund) | „nur freigegebene“ | `approval = "manual"`, Zahl nicht zählbar: `title` = rohe Meldung (Ziel nicht baubar / DB) | Grund nur im Tooltip, roh | „nur freigegebene – offene nicht zählbar“ + Grund sichtbar | – |
| 54 | `chips.manual_open` | „nur freigegebene · {n} offen“ | `approvals_open(name)`: offene Freigaben dieses Ziels; Link zur Freigabe-Seite | „offen“ teilt sich das Wort mit `overview.left` (n_left); kein Plural/Substantiv | `[chips.manual_open]` one: „nur freigegebene · {count} Freigabe offen“ / other: „… {count} Freigaben offen“ | – |
| 55 | `chips.all_chats` | „alle Chats“ | `approval = auto` und keine Bereiche | clear | – | – |
| 56 | `chips.areas` + `chips.untagged` | „Bereiche: {areas}“ „+ ohne Bereich“ | Bereichs-Filter `tags`, `include_untagged` | Fast clear; die durch den Filter ausgeschlossenen Chats (`n_excluded`) tauchen nirgends auf (gewollt) | „nur Bereiche: {areas}“ | – |
| 57 | `forms.with_author` | „mit Autor“ | `with_author`: die Chats nennen den obersten Autor | Unklar, was „mit Autor“ bewirkt | „nennt den Autor“ | – |
| 58 | Zielzeile + Tooltip | `{target}` / `title` = gleicher Text | Wiki: `web_url` sonst `repo`; Hindsight/Radar: „{base_url} · {bank}“ | Tooltip doppelt den Text (nützlich nur bei Abschneiden); „·“ trennt Adresse und Bank ohne Bezeichnung | Hindsight: „{base_url}, Bank {bank}“ | – |
| 59 | `overview.none` | „Keine eingetragen“ | keine Ziele | Folge fehlt („Jetzt aktualisieren“ liest dann nur ein) | „Keine eingetragen – „Jetzt aktualisieren“ liest nur ein.“ | – |

### G. Rahmen (base.html): Navigation, Badge

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 60 | `base.local` | „Knowledge“ / „lokal“ | Marke | clear | – | – |
| 61 | `base.nav.overview` / `chats` / `settings` | „Übersicht“ / „Chats“ / „Einstellungen“ | Navigation | clear | – | – |
| 62 | `base.nav.approvals` | „Freigaben“ | nur sichtbar, wenn ein Ziel `approval = "manual"` hat | clear | – | – |
| 63 | Badge + `base.nav.approvals_open` (Tooltip) | Zahl / `title` „offene Freigaben“ | dieselbe Summe wie Zeile 14 (pro Ziel, Chat doppelt möglich); nur bei > 0 | Zahl selbst ohne Substantiv (Tooltip rettet es halb); passt zu „Freigabe offen“ | `aria-label`/`title`: „{count} Freigaben offen“ (one/other) | – |
| 64 | `base.quit`, `base.language` | „Beenden“, „Sprache“ | | clear | – | – |
| 65 | Live-Region `#run-live` (`run_state`) | z. B. „läuft · 19. November 2026, 09:41“ | Screenreader-Ansage des Auftragszustands | erbt Probleme von Zeilen 70–73 | – | – |

### H. Laufpanel (nach / während „Jetzt aktualisieren“)

Hinweis: `run.progress` erscheint erst, **wenn der Schritt beendet ist** (`Step` mit `run` wird erst nach Ende angehängt); während des Laufs gibt es nur den Balken.

| # | Schlüssel | DE-Text heute | Was es zählt / bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 66 | Auftragstitel = `overview.update` | „Jetzt aktualisieren“ (h3) | Titel des Auftrags = Knopftext in der Sprache der Anfrage | Knopftext als Überschrift („Jetzt aktualisieren · fertig“) liest sich wie eine Aufforderung | „Aktualisierung“ (neuer Schlüssel `overview.job_title`) | – |
| 67 | `run.state.running` | „läuft“ | `job.state == "running"` | clear | – | – |
| 68 | `run.state.cancelled` | „abgebrochen“ | Nutzer hat „Abbrechen“ gedrückt (oder App beendet) | Fast clear; Folge fehlt | „abgebrochen – was bis dahin geschrieben wurde, bleibt“ | – |
| 69 | `run.state.failed` | „fertig, mit Fehlern (rc {rc})“ | `job.rc` ≠ 0 — auch bei bloßen Warnungen (rc 2) | „rc“ = Jargon; „Fehler“ auch bei Warnungen; anderes Wort als die Übersicht („mit Meldungen“) für denselben Lauf | wie Zeile 22: „fertig, mit Fehlern“ / „fertig, mit Warnungen“; rc nur im `title` („Rückgabewert {rc}“) | Unterscheidung Fehler/Warnung: aus `step.run.details` ableitbar |
| 70 | `run.state.done` | „fertig“ | rc 0 | clear | – | – |
| 71 | (`local_time` hinter dem Zustand) | „· 19. November 2026, 09:41“ | `job.started_at` | Start oder Ende? | „· gestartet {time}“ | – |
| 72 | `run.progress` | „{enriched} von {total} angereichert“ | `n_enriched` von `n_enriched + n_left + n_failed` (= Chats, die eine neue Zusammenfassung brauchten; **ohne** die schon aktuellen). Nur nach dem Ende des Schritts; nur für `run`-Schritte | Kein Substantiv; „angereichert“ Jargon; „von {total}“ — wovon? (nicht von allen Chats) | `[run.progress]` one/other auf total: „{enriched} von {total} Chats zusammengefasst, die eine neue Zusammenfassung brauchten“ | – |
| 73 | `run.progress_failed` | „{failed} gescheitert“ | Verschiedene Chats in `enrich.failed` | Kein Substantiv, kein Warum (Gründe nur in der Ausgabe) | `[run.progress_failed]` one: „{count} Chat nicht zusammengefasst (Fehler) – Grund in der Ausgabe“ / other: „{count} Chats …“; besser Gründe direkt listen | Gründe vorhanden (`failed`), teils codiert |
| 74 | `run.bar` (aria-label) | „Fortschritt“ | `<progress>` | clear | – | – |
| 75 | `run.sections.read` | „Quellen einlesen“ | vor dem ersten `---`-Abschnitt eines `run`/`ingest` | clear | – | – |
| 76 | `run.sections.enrich` | „Zusammenfassungen“ | Abschnitt `--- enrich ---` | Substantiv statt Tätigkeit; Wort uneinheitlich mit „angereichert“ | „Chats zusammenfassen“ | – |
| 77 | `run.sections.sync` | „Übertragen“ | `--- sync ---` (ein Ziel; bei mehreren folgen `sink:`-Abschnitte) | Ziel fehlt bei einem einzigen Ziel | „An die Ziele übertragen“ bzw. „An {name} übertragen“ | Name des einzigen Ziels (Kern druckt keinen `sink:`-Abschnitt bei einem Ziel) |
| 78 | `run.sections.sink` | „Übertragen nach {name}“ | `--- sink: <name> ---` | clear | – | – |
| 79 | `run.sections.archive` | „Rohdaten archivieren“ | `--- archive ---` | clear | – | – |
| 80 | `run.count` | „{done} von {total}“ | Letzte `[i/n]`-Zeile im Abschnitt. **Enrich:** i = Position unter **allen** Kandidaten (auch den schon aktuellen, die nichts drucken), n = alle Chats → springt, und bei `--limit` endet der Balken weit vor n („15 von 412“, obwohl nur 10 zusammengefasst werden). **Sync:** i von n = Chats, die das Ziel in diesem Lauf anfasst (inkl. zurückgehaltener). **Archive:** Dateien | Zahl ohne Substantiv; im Enrich-Abschnitt irreführend (Balken wird nie voll) | „{done} von {total} Chats“ / „{done} von {total} Dateien“ (je Abschnitt eigener Schlüssel) — für Enrich erst nach Kern-Änderung | Kern müsste den Zähler über die tatsächlich zu sendenden Chats (min(limit, veraltete)) führen |
| 81 | `run.output` | „Ausgabe“ (aufklappbar) | Letzte 200 Zeilen der Kern-Ausgabe, englisch (`new_events=… deferred=… unapproved=…`, `WARNING:`, `FAILED`) | Roh und englisch — als Protokoll okay, aber die einzige Stelle, an der heute Gründe stehen | „Ausgabe des Befehls (englisch)“; Gründe gehören in die Zeilen darüber | – |
| 82 | `ui.copy` | „Kopieren“ | kopiert die Ausgabe | clear | – | – |
| 83 | `run.cancel` / `run.cancel_title` | „Abbrechen“ / „Beendet den laufenden Befehl sofort“ | bricht den Auftrag ab | Folge fehlt | Titel: „Beendet den laufenden Befehl sofort; was bis dahin geschrieben ist, bleibt, der nächste Lauf macht dort weiter.“ | – |
| 84 | `run.left` (one/other) | „{count} Chat wartet noch auf den nächsten Klick auf „Jetzt aktualisieren“.“ / „{count} Chats warten noch …“ | `n_left` des Laufs (über `--limit` hinaus) | Was „warten“ sie? (auf ihre Zusammenfassung); Verb kollidiert mit Ziel-„wartet“ und Freigaben; Zusammenhang mit „home: N wartet“ fehlt | one: „{count} Chat ist noch nicht zusammengefasst. Der nächste Klick auf „Jetzt aktualisieren“ fasst bis zu {batch} weitere zusammen; bis dahin halten Ziele, die Zusammenfassungen brauchen, ihn zurück.“ / other entsprechend | `batch` ist in `Progress` nicht vorhanden |

### I. Warum ein Lauf nicht startete (Hinweis oben, `?error=`)

| # | Schlüssel | DE-Text heute | Was es bedeutet | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 85 | `run.errors.busy` | „Es läuft schon ein Lauf.“ | Runner beschäftigt | clear | – | – |
| 86 | `run.errors.held` | „Gerade läuft eine andere kurze Aktion, etwa eine Sicherung oder eine Vorschau; bitte gleich noch einmal versuchen.“ | Runner gehalten | clear | – | – |
| 87 | `run.errors.config` | „Der Lauf ist nicht gestartet: Die spine.toml lässt sich nicht verwenden.“ | Kernprüfung/[app] scheitert | Grund fehlt im Text, steht aber im Konfig-Hinweis derselben Seite | „… Der Grund steht darunter.“ | – |
| 88 | `run.errors.nosource` | „Der Lauf ist nicht gestartet: Die spine.toml hat noch keine Quelle.“ | keine [[knowledge]] | clear | – | – |
| 89 | `run.errors.log` | „Der Lauf ist nicht gestartet: Die Logdatei unter logs/ lässt sich nicht anlegen.“ | OSError beim Logfile | clear | – | – |

### J. Erklärungen im Laufpanel (`run.hints`, je Code einmal)

| # | Schlüssel | DE-Text heute | Auslöser | Problem | Vorschlag DE | Fehlende Daten |
|---|---|---|---|---|---|---|
| 90 | `run.hints.wiki_init` | „Die Arbeitskopie des Wikis fehlt noch: in den Einstellungen beim Wiki „Arbeitskopie anlegen“.“ | `wiki.no_working_copy`, `sink.home.no_working_copy`, `areas.sink.no_copy` | Welches Wiki? (Name fehlt) | „Die Arbeitskopie des Wikis „{name}“ fehlt noch …“ | Code-Parameter `name` an den Hinweis durchreichen |
| 91 | `run.hints.cut_off` | „Das Sprachmodell hat Antworten abgeschnitten, vermutlich denkt es erst. …“ | `enrich.answer_cut` | clear | – | – |
| 92 | `run.hints.thinking_off` / `raised` / `model_changed` / `held` / `not_written` / `direct` / `stuck` | (Texte siehe de.toml `[run.hints]`) | Notizen der Sprachmodell-Prüfung (nur „Prüfen“, nicht „Jetzt aktualisieren“) | clear für ihren Zweck (Einstellungen); `raised` nennt `max_output_tokens` (Konfig-Name, akzeptabel) | – | – |
| 93 | **fehlt** | – | Ziel hält Chats zurück (`n_deferred`), Zusammenfassen scheiterte, Chats ohne Freigabe | Es gibt **keinen** Hinweis, der das Zurückhalten erklärt — genau die Lücke hinter „home: 2 wartet“ | Neuer Hinweis (aus `n_waiting`): „Ziele, die Zusammenfassungen brauchen, übertragen einen Chat erst, wenn er zusammengefasst ist. Jeder Klick fasst bis zu {batch} Chats zusammen.“ | `n_waiting` je Vorbedingung (Zeile 33) |

## Zusatzlisten

### Tooltips / `title`-Attribute (Übersicht + Laufpanel)
- Zeile 5 `overview.command_title` — clear.
- Zeile 39 Seiten-Fehler: `page_failures` roh, englisch, nur per Hover.
- Zeile 45 `forms.source.missing_title` „{path} fehlt“ — clear.
- Zeile 46 Quellpfad → aufgelöster Pfad — clear.
- Zeile 53 Chip „nur freigegebene“ → rohe Meldung, warum nicht zählbar.
- Zeile 58 Zielzeile → derselbe Text (redundant).
- Zeile 63 Badge → „offene Freigaben“.
- Zeile 83 `run.cancel_title`.
- **Fehlt:** Knopf „Jetzt aktualisieren“ gesperrt ohne `title` (Zeile 3); „{n} wartet“ ohne Grund (Zeile 33); „{count} Warnungen“ ohne Texte (Zeile 23); „{count} Fehler“ ohne Gründe (Zeile 34); „–“ bei Themen (Zeile 15).

### Zustandswörter
- Übersicht: „läuft“ (Zeile 19), „läuft oder abgebrochen“ (20), „ohne Fehler“ (21), „mit Meldungen“ (22).
- Laufpanel: „läuft“ (67), „abgebrochen“ (68), „fertig, mit Fehlern (rc N)“ (69), „fertig“ (70).
- Derselbe Zustand rc ≠ 0 heißt einmal „mit Meldungen“, einmal „fertig, mit Fehlern (rc N)“; rc 0 einmal „ohne Fehler“, einmal „fertig“. Vorschlag: gemeinsame Schlüssel `run.state.*` mit „fertig, ohne Fehler“ / „fertig, mit Warnungen“ / „fertig, mit Fehlern“ / „abgebrochen“ / „läuft“ / „nicht beendet (läuft im Terminal oder abgebrochen)“.

### Hilfetext der Seite
- Die Übersicht hat **keinen** Hilfetext (kein `help`, kein „Mehr dazu“). Die Erklärung „Jeder Klick … tut das für so viele Chats, wie „Chats je Aktualisierung“ angibt; die übrigen warten auf den nächsten Klick“ steht nur in den Einstellungen (de.toml Z. 540, `processing…help`) — und benutzt dort ebenfalls „warten“. Vorschlag: kurzer Hilfetext unter „Letzter Lauf“ oder als „Mehr dazu“: was ein Klick tut, was „zurückgehalten“ heißt, wo Freigaben stehen.

### Zahlen ohne Substantiv (heute)
- Zeile 12 Chats-Zahl (Titel „Chats“ rettet es) — ok.
- Zeile 13 „+{n} diese Woche“.
- Zeile 15 „Themen mit Seite“-Zahl (Titel rettet halb, Wiki unklar).
- Zeile 25 „{n} angereichert“, Zeile 26 „{n} offen“.
- Zeile 32 „{n} übertragen“, Zeile 33 „{n} wartet“, Zeile 34 „{count} Fehler“ (zählt Chats).
- Zeile 54 „{n} offen“ im Chip.
- Zeile 63 Badge-Zahl.
- Zeile 72 „{enriched} von {total} angereichert“, Zeile 73 „{failed} gescheitert“, Zeile 80 „{done} von {total}“.

### Daten, die heute fehlen (Zusammenfassung)
1. **`SyncSummary`: Zurückhalte-Grund je Vorbedingung** (`n_waiting: {"enrichment": n, "home wiki": m}`), immer gespeichert — heute nur `n_deferred` plus englischer Warntext, und der nur, wenn das Ziel nichts übertragen hat.
2. Gründe der gescheiterten Chats je Ziel (`sinks[name]["failed"]`) und beim Zusammenfassen (`enrich.failed`) sind gespeichert, werden aber nicht gelesen; Texte teils englisch/uncodiert.
3. Laufweite Warnungen (`details["warnings"]`) werden nur gezählt; Ziel-Warnungen gar nicht; nicht alle codiert.
4. `enrich.n_failed` wird auf der Übersicht nicht gezeigt; `details["ingest"]` gar nicht.
5. `n_unapproved` / `n_excluded` werden nur abgezogen, nie gezeigt („nichts Neues“ trotz nicht freigegebener Chats).
6. `Overview.topics` ohne Wiki-Name und ohne Grund für „–“; `home_missing` ohne Fall/Name; `SinkInfo` ohne `home`.
7. `enrich_batch` nicht in Vorlage/`Progress` (für „bis zu {batch} beim nächsten Klick“).
8. Enrich-Fortschrittszähler des Kerns zählt alle Kandidaten statt der tatsächlich zu sendenden Chats.
9. Kein Lebenszeichen eines Laufs in `runs` (läuft vs. abgebrochen).
10. Freigaben-Summe zählt pro Ziel, nicht verschiedene Chats (falls „Chats“ gemeint).
