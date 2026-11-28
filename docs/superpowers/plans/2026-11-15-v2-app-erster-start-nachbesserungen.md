# Lokale App: Nachbesserungen nach dem ersten Start (Umsetzungsplan)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Was beim ersten Start wie ein neuer Nutzer hakte (Befunde:
`docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md`), soweit es klar und klein
ist: verständliche Fehlermeldungen (Kern englisch, Oberfläche deutsch), „Prüfen“ der Wiki schon
vor der Arbeitskopie, ein Kopier-Knopf an der Laufausgabe, eine Bestätigung beim Speichern und
einige Texte. Größeres (Freigaben in der App, Export-Skript ausliefern, Formularfelder für
`max_output_tokens`, Name der App) bleibt in der Befundliste.

**Auftrag des Nutzers (2026-11-15 abends):** „Etwas verständlichere Fehlermeldungen wären ein
Anfang, wobei englisch ok ist. Alles im Code und Backend english, reines Frontend deutsch.“
„Die Terminalboxen brauchen ein Copy-Knopf. Durch die regelmäßigen Aktualisierungen ist markieren
und kopieren schwer.“

**Tech Stack:** Python ≥ 3.11 (Kern stdlib-only), Flask, Jinja2, htmx 2.0.4, pytest.

## Global Constraints

- Kern `spine/` bleibt stdlib-only. Kern-Meldungen englisch; Texte der Oberfläche deutsch.
- Nie ein Token oder Schlüssel in einer Meldung, im Log oder auf der Seite (die vorhandenen
  Regeln: `_excerpt` blendet das Token aus, Meldungen nennen nur die Quelle eines Geheimnisses).
- Kein neues JavaScript-Paket; eigenes JS als eine kleine statische Datei, ohne Inline-Skript.
- Pre-v1: Meldungen dürfen sich ändern; Tests, die alte Meldungen prüfen, werden angepasst.
- Tests: `uv run --extra app --with pytest python -m pytest -q` und `python3 -m pytest -q` grün.
- Doku englisch (`docs/app.md`, `docs/wiki.md`, `docs/enrichment.md`) nachziehen, wo sich
  Verhalten oder Meldungen ändern.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Task 1: `spine wiki init`: verständliche Fehler (Kern)

Dateien: `spine/wiki/init.py`, ggf. `spine/cli.py` (Aufrufer), Tests `tests/test_wiki_init*.py`,
`docs/wiki.md`.

- Zweig fehlt in einem Repo mit Commits: Meldung nennt die Zweige des Klons (aus
  `refs/remotes/origin/*`, ohne `HEAD`, sortiert, höchstens etwa 10, dann „…“) und die Auswege:
  `the repository has commits but no branch 'testinstall' (its branches: main, team); set branch
  to one of them, create 'testinstall' in the forge, or use an empty repository`.
- Klon scheitert, weil die Forge ablehnt (`remote.auth_refused`: 401/403, „Authentication
  failed“, „could not read Username“): `the forge refused access to <owner/repo>: the token needs
  read and write access to this repository (check the token in <source>)`; ohne Token: `… (no
  token configured: set token_env or token_file)`. Git's eigene Meldung bleibt kurz dahinter
  (`git: <letzte Zeile>`), damit nichts verloren geht.
- Klon scheitert mit „not found“ (git: `Repository not found` / `repository '…' not found`):
  `the forge shows no repository <owner/repo>: it does not exist, or the token cannot see it`.
- Die Quelle des Tokens (`token_file …`/`token_env …`) kennt der Aufrufer in `cli.py`; sie geht
  als Argument an `init_wiki` (Vorbild: `Publisher._hinted`).

## Task 2: Forge-Prüfung auch ohne Arbeitskopie; 404 richtig lesen (Kern)

Dateien: `spine/wiki/forge.py`, `spine/check.py`, ggf. `spine/wiki/publish.py`, Tests
`tests/test_wiki_forge*.py`, `tests/test_check*.py`, `docs/wiki.md`/`README`-Abschnitt zu
`spine check`.

- `ForgejoForge.repository()`: GET `/repos/<owner>/<repo>` → `(empty: bool, can_push: bool)`
  aus `empty` und `permissions.push`; 404 → `ForgeError` „the forge shows no repository
  <owner/repo> to this token (HTTP 404: it does not exist, or the token has no access)“ (ohne
  Token: „… without a token (HTTP 404: …; set token_env or token_file)“); andere Status wie
  `_check`. `ForgejoForge.branches()`: GET `/repos/…/branches?limit=50` → Namen.
  Beides im `Forge`-Protokoll.
- `branch_rights`: Bei 404 erst `repository()` fragen (wirft, wenn das Repo unsichtbar ist);
  sonst wie bisher `(False, True)` (Zweig noch nicht da). Aufrufer in `publish.py` fängt
  `ForgeError` schon ab.
- `spine check --sink <wiki>` bei Forge-Wiki ohne Arbeitskopie (`not os.path.lexists(repo)`):
  statt nur „does not exist“ die Forge fragen (Token lesen wie `_prepare_wiki_forge`, Forge
  bauen): Repo sichtbar? Token darf schreiben (`can_push`, nur mit Token)? Repo leer oder Zweig
  vorhanden (sonst die Zweige nennen wie Task 1)? Jeder Fehler ist ein `fail` mit seiner
  Meldung; ist die Forge bereit, bleibt es `fail` (ohne Arbeitskopie scheitert `spine run`), mit
  `wiki repo <repo> does not exist (run spine wiki init); the forge is ready: <owner/repo>
  <empty|has branch 'x'>, the token can push`.
- `mode = "pr_only"`: Schreibrecht auf den Zweig ist nicht nötig, aber Repo sichtbar und
  Zweig/leer gelten weiter.

## Task 3: Abgeschnittene Antwort des Sprachmodells (Kern)

Dateien: `spine/enrich/llm.py`, Aufrufer, `tests/helpers.py` (`LENGTH_ERROR`), betroffene Tests,
`docs/enrichment.md`.

- Meldung nennt den eingestellten Wert und den Denkmodus: `output cut off at max_output_tokens
  (8192): raise [enrich] max_output_tokens, or turn off the model's thinking through [enrich]
  extra_body (a thinking model spends its output on reasoning first)`. Der Wert kommt vom
  Client/der Konfiguration; wo er fehlt, ohne Zahl.
- `docs/enrichment.md`: Absatz zu Modellen mit Denkmodus mit dem Beispiel
  `extra_body = { chat_template_kwargs = { enable_thinking = false } }` (vLLM/Qwen-Stil, beim
  eigenen Endpunkt nachsehen).

## Task 4: Laufausgabe: Kopieren, Markieren, feste Knöpfe, Hinweise (App)

Dateien: `spine_app/web/static/app.js` (neu), `spine_app/web/static/app.css`,
`spine_app/web/templates/base.html`, `_run.html`, `overview.html`, `spine_app/web/routes.py`,
Tests `tests/test_app_*`, `docs/app.md`.

- Knopf „Kopieren“ im Kopf jeder Laufausgabe (`_run.html`) und neben „im Terminal: …“; kopiert
  den Text (`navigator.clipboard.writeText`, Rückfall `document.execCommand("copy")`), zeigt kurz
  „Kopiert“. Delegierter Klick-Handler auf `document`, damit er den htmx-Austausch übersteht.
- Solange eine Markierung in `#run` liegt, bricht `htmx:beforeRequest` die Abfrage ab (die
  nächste folgt nach einer Sekunde); so bleibt Markieren und Kopieren möglich.
- Während eines Laufs hat die Ausgabe eine feste Höhe (`height` statt nur `max-height`), damit
  „Anhalten“/„Abbrechen“ nicht wandern.
- Deutsche Hinweise unter der Ausgabe für bekannte Kernmeldungen (Tabelle in `routes.py`, Treffer
  per Teilstring in den Zeilen): `(run spine wiki init)` → „Die Arbeitskopie der Wiki fehlt noch:
  in den Einstellungen bei der Wiki „Arbeitskopie anlegen“.“; `raise [enrich] max_output_tokens`
  → „Das Sprachmodell hat Antworten abgeschnitten. In der spine.toml unter [enrich]
  max_output_tokens erhöhen oder den Denkmodus über extra_body abschalten (von Hand, siehe
  Hilfe beim Sprachmodell).“ Jeder Hinweis höchstens einmal.
- Übersicht „Letzter Lauf“: Ist der Lauf unfertig und führt die App gerade einen Job aus, steht
  „läuft“ statt „läuft oder abgebrochen“.

## Task 5: Einstellungen: Bestätigung, Wiki-Karte, Texte (App)

Dateien: `spine_app/web/settings_routes.py`, `templates/settings.html`, `spine_app/instance.py`
(`MINIMAL_CONFIG`), Tests, `docs/app.md`.

- Nach erfolgreichem Speichern (`saved(section)`) leitet die Seite mit `?saved=<section>` um und
  zeigt am Abschnitt „Gespeichert.“ (nur bekannte Abschnittsnamen; Upload: „Datei
  hochgeladen.“, Entfernen: „Entfernt.“).
- Wiki ohne Arbeitskopie: „Arbeitskopie anlegen“ ist `btn primary`, darunter ein Satz „Als
  Nächstes: „Arbeitskopie anlegen“ klont das Repository; erst dann schreibt „Jetzt
  aktualisieren“ in diese Wiki.“
- Feld „Name“ der Wiki (und der Bank): Hilfe „der Name des Ziels in Spine (frei wählbar, etwa
  wiki), nicht der Name des Repositorys“.
- Hilfe claude-code: „Spine liest die Verläufe nur bei „Jetzt aktualisieren“ (es gibt keinen
  Lauf im Hintergrund): Wer seltener als alle `cleanupPeriodDays` Tage aktualisiert, verliert
  Chats.“
- Textfeld der Bereiche: `aria-label`.
- `MINIMAL_CONFIG`: Kommentar ohne `spine.toml.example`, etwa „created by spine-app; its
  settings page edits this file and keeps your comments“.

## Task 6: Abschluss

- Beide Suites grün; Zip neu bauen, `install.sh` als Update über die laufende Installation
  (prüft dabei `--quit` und das Update), im Browser nachsehen.
- Befundliste: umgesetzte Punkte von „[Plan]“ auf „[behoben]“.
