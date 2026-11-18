# V2: offene Punkte aus dem Gesamtreview (Kurzdesign)

Stand: 2026-11-18, Basis `v2/develop` ee792b8. Quelle: `reviews/2026-11-18-v2-gesamtreview.md`, Abschnitt 6
„Entscheidungen“, Punkte 1, 5, 10, 11, 12. Mit dem Owner besprochen und freigegeben am 2026-11-18.

## Absicht

Nach dem Refactoring und der Mehrsprachigkeit die entschiedenen Aufräumpunkte erledigen: weniger Oberfläche in der
CLI, laut scheitern statt still ersetzen, Doku, die zum Code passt, kein toter Ordner `spike/`.

**Nicht-Ziele:** Template-System (W12), V1-SSOT nach V2, ChatGPT-Exportprüfung, htmx-Ersatz, `docs/superpowers`
umbauen (Historie, bleibt). SSOT-Schema unberührt.

## Entscheidungen

### Punkt 5 (W9): „wie die Heim-Wiki“ bleibt wie es ist

Geprüft und verworfen. Der Owner bestätigt: Handkorrekturen der Heim-Wiki sollen weiter in die anderen Wikis wandern
(Kopieren statt Rendern, Spec 2026-11-10 §5.5.5), und das Warten auf die Datei der Heim-Wiki ist nötig. Damit bleiben
die eigentlichen Unterschiede bestehen; vereinheitlichen ließe sich nur der Abgleich am Laufende
(`WikiSink._sync_from_home` gegen den Korrekturlauf `SinkRunner._sync_delivered`).

Ansätze:
- **A: Kopien über den Korrekturlauf des Runners** (`delivered`/`outdated` an der Kopie). Gewinn: Fehler je Chat statt
  ein gescheitertes `finish`; Gate auch beim Abgleich. Kosten: etwa so viel neuer wie entfallender Code, eine
  Verhaltensänderung (u. a. `wiki regen`/`relabel` gleichen nicht mehr ab) in fein abgestimmter Logik.
- **B: beide über `finish`.** Die Bank hat kein `finish`; schlechtere Fehlerbehandlung für beide.
- **C: beide Wege, nur den Vergleich teilen.** Kaum Gewinn.

Gewählt: **keiner** – bleibt. Der Fehlerfall, den A besser behandelt, kommt praktisch nicht vor (`_sync_from_home`
überspringt unlesbare Dateien; es scheitert nur an Schreibfehlern oder dem Symlink-Schutz). Im Review vermerkt.

### Punkt 1 (A13): Override-Flags von `sync`/`run` streichen

Weg: `--provider --bank --base-url --api-key --timeout --tags --include-untagged`, „sync ohne `[[sink]]`“,
`SinkFlags`/`sink_flags`, `_SINK_OVERRIDE_FLAGS`/`_SINK_BOOL_FLAGS`/`_flag_given`, der Flags-Pfad in
`select_named_sinks`/`_resolve`, `has_flags` in `resolve_routing` mit dem Code `config.routing_without_tags_flag`
(CODES und beide Kataloge), das optionale `SinkConfig.provider`. Bleiben: `--sink`, `--replay`.
Begründung gegen „für einen künftigen Zeitplan behalten“: ein Zeitplan ruft konfigurierte Sinks (`run`,
`sync --sink`); Werte für regelmäßige Läufe gehören in `spine.toml`.
Ohne `[[sink]]` scheitern `sync`/`run` laut (bestehende Meldung, ohne Hinweis auf Flags).

### Punkt 10: leerer Wiki-Name scheitert laut

Der Kern lehnt einen leeren `[[sink]] name` schon ab. Still zu „wiki“ wird er im Wiki-Formular der App
(`_WikiInput.of`: `… or DEFAULT_WIKI`) und als Vorgabewert `Publisher(name="wiki")`. Beides fällt weg: das Formular
lehnt einen leeren Namen ab wie bei der Bank (`bad_name`); `Publisher` verlangt den Namen. Der Vorschlag „wiki“ im
Formular der ersten Wiki bleibt (ein vorausgefülltes Feld, kein Ersatzwert).

### Punkt 11: Doku einmal überblicken

README, `docs/*.md` (nicht `docs/superpowers/`), `spine.toml.example`, `areas.txt.example`. Erst richtig (Flags weg,
Mehrsprachigkeit, englische URLs, Funde D1–D22 aus Abschnitt 5 des Reviews), dann schlanker: README kurz (was, Schnellstart,
Links), `spine.toml.example` als Schlüssel-Referenz ohne LAN-IP und persönliche Pfade, Wiederholungen streichen.
`wiki.md`/`app.md` nur teilen, wo es das Lesen erleichtert. Größenziel des Reviews (~130 KB) ist Vorschlag, kein Muss.

### Punkt 12: `spike/` löschen

Vorher die eine Tatsache (Hindsight ersetzt ein Dokument mit gleicher `document_id`, geprüft in Phase 0) nach
`docs/architecture.md`; Verweise in README, `spine/sink/hindsight.py`, `docs/extending.md`, `pyproject.toml` anpassen.

## Randbedingungen

TDD; volle Suite grün (`uv run --extra app --with pytest pytest -q -x -p no:cacheprovider`); keine Kompat-Shims oder
Migrationshinweise; CLI-Ausgabe, die die App liest, byte-gleich; neue UI-Texte in `en.toml` und `de.toml`.

## Dem Bauenden überlassen

Reihenfolge der Testumstellung; welche Doku-Abschnitte zusammengelegt werden; ob `wiki.md`/`app.md` geteilt werden.
