# Zusammenfassung lokal bearbeiten — Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eine Zusammenfassung lässt sich lokal (App, CLI, Editor) korrigieren, bevor sie in eine Wiki in einer Forge oder eine Team-Bank geht; die Heim-Wiki ist dafür ein lokales git-Repo ohne Forge und ohne Seiten, das die App immer anlegt.

**Architecture:** Der Kern bekommt `spine wiki edit` (ersetzt den Rumpf einer Chat-Datei der Heim-Wiki), `spine wiki init` für Wikis ohne Forge (`git init`), Seiten, die sich bei einer korrigierten Quelle neu erzeugen (Fingerabdruck des Rumpfs statt des Chats), keine ✎-Links mehr auf Seiten, und eine Lesefunktion für den bearbeitbaren Rumpf. Die App zeigt auf „Ansehen“ ein Textfeld mit „Speichern“ (synchroner CLI-Aufruf) und legt die Heim-Wiki beim Start und nach dem Speichern des Sprachmodells an.

**Tech Stack:** Python 3 (Kern nur Standardbibliothek), Flask + Jinja (App, kein JavaScript), git, pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-zusammenfassung-lokal-bearbeiten-design.md`

## Global Constraints

- Kern nur Standardbibliothek; keine neue Abhängigkeit, kein JavaScript, keine Frontend-Build-Kette.
- Keine neue Tabelle oder Spalte in der SSOT-Datei.
- Die App schreibt keine Daten selbst: Chat-Dateien und Repos schreibt nur die CLI (`spine …` als Kindprozess); `spine.toml` schreibt die App wie bisher über `config_edit.edit_config`.
- Keine Übergangshilfe und keine Sonderfälle für bestehende Wikis oder Installationen, auch nicht in Doku oder Kommentaren (Vorabversion).
- Korrigiert wird nur lokal; nichts holt Änderungen aus der Forge zurück.
- Name und Ort der Heim-Wiki: `[[sink]] name = "home"`, `provider = "wiki"`, `repo = "wikis/home"`, `home = true`, `maintain_pages = false`; kein `approval`, kein `tags`, keine Forge.
- Texte der App deutsch, knapp; Meldungen des Kerns englisch wie bisher.
- Jede Task aktualisiert die Doku, die ihr Verhalten beschreibt (`docs/wiki.md`, `docs/app.md`, `docs/sinks.md`).
- Tests: `python -m pytest -q` muss am Ende jeder Task grün sein.

## Review Focus

1. Das Textfeld schickt CRLF (Browser): eine Datei mit LF bleibt LF, eine mit CRLF bleibt CRLF; das Front Matter bleibt byte-gleich → Test in Task 1.
2. Umlaute und andere Nicht-ASCII-Zeichen kommen über stdin unverändert in die Datei (auch unter Windows: `PYTHONUTF8=1`, `encoding="utf-8"`) → Tests in Task 1 und Task 6.
3. Ein Chat, der gewachsen ist, dessen Heim-Datei aber noch vom alten Stand ist: `wiki edit` lehnt ab statt eine veraltete Datei zu ändern → Test in Task 1.
4. Unterschiede nur in Zeilenenden oder Leerraum am Rand des Rumpfs (eine Kopie, CRLF in einer Forge) lösen keine Neuerzeugung einer Seite aus; geänderte `topics`/`author`-Zeilen auch nicht → Test in Task 3.
5. Ein schon vorhandener Sink namens `home` (etwa eine Hindsight-Bank) oder eine unlesbare `spine.toml` beim Start: kein Absturz, nichts überschrieben, eine Meldung → Test in Task 7.

---

### Task 1: `spine wiki edit` — den Rumpf einer Chat-Datei der Heim-Wiki ersetzen

**Files:**
- Modify: `spine/wiki/chatfile.py` (neue Funktion neben `chat_file_body`)
- Modify: `spine/cli.py` (`_cmd_wiki_edit`, Parser bei `wiki_command` ~Zeile 1028–1060; `edit` ohne `--sink`)
- Modify: `docs/wiki.md` (neuer Abschnitt „Correcting a summary: `spine wiki edit`“ unter „The repo“; Hinweis bei „Correcting a page“)
- Test: `tests/test_wiki_chatfile.py`, `tests/test_cli_wiki.py`

**Interfaces:**
- Produces: `chatfile.replace_body(text: str, body: str) -> str` — `text` mit allem nach der schließenden `---`-Zeile ersetzt durch `body`: Zeilenenden von `body` auf LF gebracht, am Rand getrimmt, dann in die Zeilenenden der öffnenden `---`-Zeile (`\r\n` oder `\n`) gesetzt; zwischen `---` und Rumpf eine Leerzeile wie im Template (wie `render_chat_file` es schreibt — nachsehen und gleich halten); endet mit genau einem Zeilenende. Front Matter byte-gleich. `FrontMatterError` ohne Front Matter, `ValueError("empty body")` bei leerem Rumpf (nur Leerraum).
- Produces: CLI `spine wiki edit <document_id> [--fingerprint FP] --file PATH|-` (rc 0/2). Ausgabe bei Erfolg: `wiki edit: <path> written` bzw. `wiki edit: <path> unchanged`. Aufgezeichnet als `args._run_details["wiki"] = {"action": "edit", "sink": <home>, "document_id": …, "result": "written"|"unchanged"}`.

- [ ] **Step 1: Tests für `replace_body` schreiben** (`tests/test_wiki_chatfile.py`)

```python
def test_replace_body_keeps_front_matter_and_lf():
    text = "---\nchat_id: \"c:1\"\n---\n\n# Alt\n\nalter Text\n"
    new = replace_body(text, "# Neu\r\n\r\nÄnderung über ein Textfeld\r\n")
    assert new == "---\nchat_id: \"c:1\"\n---\n\n# Neu\n\nÄnderung über ein Textfeld\n"

def test_replace_body_keeps_crlf_file_crlf():
    text = "---\r\nchat_id: \"c:1\"\r\n---\r\n\r\n# Alt\r\n"
    assert replace_body(text, "# Neu\nzwei") == "---\r\nchat_id: \"c:1\"\r\n---\r\n\r\n# Neu\r\nzwei\r\n"

def test_replace_body_refuses_empty_and_missing_front_matter():
    with pytest.raises(ValueError):
        replace_body("---\nchat_id: \"c:1\"\n---\n\nx\n", " \r\n ")
    with pytest.raises(FrontMatterError):
        replace_body("# kein Front Matter\n", "x")
```
(Die Leerzeile nach `---` an `render_chat_file` anpassen, falls die Vorlage anders beginnt.)

- [ ] **Step 2: Tests laufen lassen** — `python -m pytest -q tests/test_wiki_chatfile.py -k replace_body` → FAIL (ImportError).

- [ ] **Step 3: `replace_body` implementieren** mit `_front_matter` / `front_matter_end`.

- [ ] **Step 4: CLI-Tests schreiben** (`tests/test_cli_wiki.py`, mit den vorhandenen Helfern für eine Instanz mit Heim-Wiki und angereichertem, ausgeliefertem Chat; `--file` auf eine tmp-Datei, stdin über `monkeypatch.setattr(sys, "stdin", io.StringIO(...))` bzw. wie die Datei schon stdin testet):
  - `test_wiki_edit_replaces_body`: rc 0, Datei der Heim-Wiki hat neuen Rumpf mit Umlauten, Front Matter byte-gleich, kein neuer Commit (`git rev-list --count HEAD` unverändert).
  - `test_wiki_edit_from_stdin`: `--file -` liest stdin.
  - `test_wiki_edit_unchanged`: gleicher Rumpf → rc 0, „unchanged“, Datei nicht neu geschrieben (mtime/Inhalt).
  - `test_wiki_edit_fingerprint_mismatch`: `--fingerprint deadbeef` → rc 2, Ausgabe enthält `the chat changed`, Datei unverändert.
  - `test_wiki_edit_older_state`: Chat bekommt ein neues Event nach dem Lauf (Heim-Datei vom alten Stand) → rc 2, Ausgabe enthält `older state of the chat`, Datei unverändert.
  - `test_wiki_edit_no_file_yet` (Chat ohne Lauf) → rc 2 `no chat file in the home wiki yet`; `test_wiki_edit_unknown_chat` → rc 2; `test_wiki_edit_empty_body` → rc 2 `empty body`.
  - `test_wiki_edit_has_no_sink_flag`: `spine wiki edit X --sink team --file f` → argparse-Fehler (rc 2).

- [ ] **Step 5: Tests laufen lassen** → FAIL.

- [ ] **Step 6: `_cmd_wiki_edit(args) -> int` implementieren.** Ablauf: Heim-Wiki `config.home_wiki(cfg)` (keine → `wiki: no home wiki in spine.toml`, rc 2); SSOT lesen (wie andere Befehle `_resolve_db(args)`, `EventLog`); unbekannter/gelöschter Chat → Meldung wie `approval_view.chat_error`; Events des Chats → `chatfile.home_chat_file(Path(home.repo), id, events)`; dessen Grund bei `None` als `wiki edit: <id>: <reason>`; `--fingerprint` ungleich `read_front_matter(text)["content_fingerprint"]` → `wiki edit: <id>: the chat changed since; its summary was written anew, reload it`; Rumpf aus `--file` (UTF-8; `-` = `sys.stdin.read()`); `replace_body`; gleich → „unchanged“, sonst `repo.write_file` (atomar) auf den Pfad aus `find_chat_file`. Kein Pull, kein Commit, kein `[enrich]` nötig. `repo` relativ zur Config wie überall auflösen (siehe wie `_cmd_wiki_init` `sink_cfg.repo` benutzt).

- [ ] **Step 7: Tests laufen lassen** → PASS; dann `python -m pytest -q` → PASS.

- [ ] **Step 8: Doku** `docs/wiki.md`: `spine wiki edit` (was es tut, rc 2-Fälle, kein Commit, nur Heim-Wiki); im Abschnitt „A chat file is written once …“ den Satz zum Korrigieren auf „in the home wiki (`spine wiki edit` or any editor)“.

- [ ] **Step 9: Commit** — `git commit -m "feat(wiki): spine wiki edit replaces a summary's body in the home wiki"`

---

### Task 2: `wiki init` für Wikis ohne Forge; `regen`/`relabel` wählen die seitenpflegende Wiki

**Files:**
- Modify: `spine/wiki/init.py` (neue Funktion), `spine/cli.py` (`_cmd_wiki_init`, `_cmd_wiki`), `spine/wiring.py` (`wiki_sink` bzw. neue Funktion)
- Modify: `docs/wiki.md` (`spine wiki init`, „`spine wiki regen` and `spine wiki relabel`“, „Several wikis“ Punkt zu regen/relabel)
- Test: `tests/test_wiki_init.py`, `tests/test_cli_wiki.py`

**Interfaces:**
- Produces: `init.init_local_wiki(repo: Path) -> str` — fehlt `repo`: Elternordner anlegen, `git init --quiet` mit `core.autocrlf false` (wie der Klon), `"created"`; ist `repo` die Spitze eines git-Arbeitsbaums (`check_repo`): `"present"`; sonst `WikiRepoError(f"wiki repo {repo} exists but is not a git repository")`.
- Produces: `wiring.page_wiki(cfg: Config | None, name: str | None) -> tuple[SinkConfig | None, str | None]` — mit `name` wie `wiki_sink`; ohne: die einzige Wiki mit `maintains_pages`; keine → `"wiki: no wiki maintains pages (maintain_pages = false on every wiki)"`; mehrere → `"wiki: several wikis maintain pages (a, b); name one with --sink"`.
- `_cmd_wiki_init` an einer Wiki ohne Forge: `init_local_wiki`, Ausgabe `wiki init: created a git repository in <repo>` bzw. `… is already set up`; Record `result` `"created"`/`"present"`. Ohne `--sink` weiter die Heim-Wiki.

- [ ] **Step 1: Tests schreiben** — `test_init_local_wiki_creates_repo` (danach `git rev-parse --show-toplevel` == repo, `core.autocrlf` false), `test_init_local_wiki_present`, `test_init_local_wiki_refuses_plain_folder`; CLI: `test_wiki_init_local` (Heim-Wiki ohne Forge, Repo fehlt → rc 0, Repo da), `test_regen_defaults_to_page_wiki` (Heim ohne Seiten + eine Wiki mit Seiten → regen ohne `--sink` nimmt die zweite), `test_regen_several_page_wikis_needs_sink` (rc 2, Meldung nennt beide), `test_relabel_no_page_wiki` (rc 2).
- [ ] **Step 2: Tests laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren** (`init_local_wiki`, `page_wiki`; `_cmd_wiki` nimmt `page_wiki` statt `wiki_sink`; die Prüfung `maintains_pages` in `_cmd_wiki` bleibt für ein ausdrückliches `--sink`). Die bisherige Ablehnung „has no forge; set up a wiki without a forge with git init“ entfällt.
- [ ] **Step 4: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS (bestehende Tests, die die alte Ablehnung oder den alten Standard erwarten, an das neue Verhalten anpassen).
- [ ] **Step 5: Doku** wie oben.
- [ ] **Step 6: Commit** — `feat(wiki): wiki init sets up a wiki without a forge; regen and relabel default to the wiki that maintains pages`

---

### Task 3: Eine korrigierte Quelle erzeugt ihre Seite neu

**Files:**
- Modify: `spine/wiki/topics.py` (`ChatRecord`), `spine/wiki/chatfile.py` (`scan_chats`, neue Funktion), `spine/wiki/pages.py:262`, `spine/wiki/plan.py:109,127`
- Modify: `tests/wiki_helpers.py` (`record(..., body_fp=...)`), betroffene Tests in `tests/test_wiki_plan.py`, `tests/test_wiki_pages.py`
- Modify: `docs/wiki.md` („When a page is written“: „a source changed (its text, an edit included, or the chat grew)“; „Correcting a page“: ein `sync` der seitenpflegenden Instanz nimmt die Korrektur auf, `regen` braucht es dafür nicht mehr; die einmalige Neuerzeugung nicht erwähnen — Vorabversion)
- Test: `tests/test_wiki_chatfile.py`, `tests/test_wiki_plan.py`, `tests/test_wiki_pages.py`, `tests/test_sink_wiki_home.py`

**Interfaces:**
- Produces: `chatfile.body_fingerprint(text: str) -> str` = `hashlib.sha256(chat_file_body(text).encode("utf-8")).hexdigest()` (also LF-normalisiert, am Rand getrimmt; Front Matter zählt nicht).
- Produces: `ChatRecord.body_fp: str = ""` (neues Feld nach `content_fp`), von `scan_chats` gefüllt.
- `PageData.sources` speichert künftig `ref → body_fp`; `plan_page` vergleicht `want[ref].body_fp`. Grund bleibt `"changed chat"`; Docstring von `plan_page` und `ChatRecord` nachziehen. `content_fp` bleibt für den Abgleich der Kopien (`spine/sink/wiki.py:428`) unverändert.

- [ ] **Step 1: Tests schreiben**
  - `test_body_fingerprint_ignores_front_matter_and_line_ends`: gleicher Rumpf mit anderem `topics`/`author` und CRLF → gleicher Wert; ein geändertes Wort → anderer Wert.
  - `test_scan_chats_sets_body_fp`.
  - `test_plan_rebuilds_on_changed_body` (`tests/test_wiki_plan.py`): Seitendaten mit `sources={ref: "alt"}`, Record mit `body_fp="neu"` → `Action(..., "rebuild", "changed chat", ...)`; gleiches `body_fp` → `keep`.
  - Ende-zu-Ende (`tests/test_wiki_pages.py` oder `tests/test_sink_wiki_home.py`, mit dem vorhandenen Fake-LLM): Lauf → Seite; Rumpf einer Quelle mit `replace_body` geändert; nächster Lauf ohne Chat-Änderung → genau diese Seite neu erzeugt (`pages_rebuilt=1`), das Fake-LLM sah den neuen Text; dritter Lauf → keine LLM-Anfrage.
  - `test_copy_sync_does_not_rebuild_pages`: in einer weiteren Wiki mit Seitenpflege ändert der Abgleich nur `topics`/`author` → keine Neuerzeugung.
- [ ] **Step 2: Tests laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren.**
- [ ] **Step 4: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS (Tests, die `content_fp` als Seitenquelle setzen, auf `body_fp` umstellen; ein Test darf nur dann geändert werden, wenn er die alte Speicherung prüft, nicht um ein neues Fehlverhalten zu verdecken).
- [ ] **Step 5: Doku** wie oben.
- [ ] **Step 6: Commit** — `feat(wiki): a page is rebuilt when a source's summary text changed`

---

### Task 4: Keine ✎-Links auf den Seiten

**Files:**
- Modify: `spine/wiki/pagefile.py` (`PageContext.edit_url` und die Ausgabe ~Zeile 284 entfernen), `spine/wiki/pages.py` (Parameter `edit_url` entfernen), `spine/sink/wiki.py:356` (nicht mehr durchreichen)
- Unverändert: `spine/wiki/publish.py` `links` und `spine/wiki/report.py` (review.md behält ✎ für unlesbare Chat-Dateien und `history`)
- Modify: `docs/wiki.md` („Edit links“: nur noch review.md; Seiten verlinken ihre Quellen ohne ✎; korrigiert wird in der Heim-Wiki), `docs/app.md` falls dort erwähnt
- Test: `tests/test_wiki_pagefile.py`, `tests/test_sink_wiki_remote.py`, `tests/test_wiki_forge*.py`, `tests/wiki_helpers.py`

**Interfaces:**
- Produces: `PageContext` ohne `edit_url`; `pages.run`/Konstruktor ohne `edit_url`. Eine gerenderte Seite enthält kein `_edit/` und kein `[✎]`.

- [ ] **Step 1: Tests anpassen/schreiben**: `test_page_has_no_edit_links` (Wiki mit Forge, gerenderte Seite enthält weder `[✎]` noch `/_edit/` noch `/-/edit/`); `test_review_keeps_edit_link_for_unreadable_chat` (bestehenden Test behalten bzw. sicherstellen). Tests, die ✎ auf Seiten erwarten, auf das Gegenteil umstellen.
- [ ] **Step 2: Tests laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren** (Parameter entfernen, nicht nur ignorieren).
- [ ] **Step 4: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS.
- [ ] **Step 5: Doku** wie oben.
- [ ] **Step 6: Commit** — `feat(wiki): pages no longer link the forge's editor`

---

### Task 5: Lesefunktion für den bearbeitbaren Rumpf

**Files:**
- Modify: `spine/approval_view.py`
- Test: `tests/test_approval_view.py`

**Interfaces:**
- Consumes: `chatfile.home_chat_file`, `chatfile.chat_file_body`, `chatfile.read_front_matter`, `config.home_wiki`, `config.is_summary_sink`.
- Produces: `@dataclass(frozen=True) class Editable: body: str; fingerprint: str` und `approval_view.editable(cfg: Config, name: str, db: str | Path, document_id: str, *, readonly: bool = False) -> Editable | None` — `None`, wenn der manuelle Sink `name` keine Zusammenfassungen bekommt (weder `provider == "wiki"` noch `is_summary_sink`), der Chat unbekannt/gelöscht ist oder die Heim-Wiki keine aktuelle Datei hat (`home_chat_file` gibt `None`); sonst `body = chat_file_body(text)` (LF, getrimmt, ein `\n` am Ende) und `fingerprint = read_front_matter(text)["content_fingerprint"]`. Fehler wie bei `preview` (`ApprovalError` für einen Namen ohne manuellen Sink).

- [ ] **Step 1: Tests schreiben**: Wiki-Sink → `Editable` mit Rumpf aus der Heim-Datei (nach einer Bearbeitung der Heim-Datei der neue Text) und deren Fingerprint; Summary-Bank → ebenso; Hindsight `content = "chat"` → `None`; Radar → `None`; Chat ohne Heim-Datei → `None`; Chat, dessen Heim-Datei vom alten Stand ist → `None`.
- [ ] **Step 2: Tests laufen lassen** → FAIL.
- [ ] **Step 3: Implementieren** (die Events des Chats wie `_texts` sie holt; SSOT read-only wie `preview`).
- [ ] **Step 4: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS.
- [ ] **Step 5: Commit** — `feat(approvals): read the editable summary of a chat`

---

### Task 6: App — Bearbeiten und Speichern auf „Ansehen“

**Files:**
- Modify: `spine_app/actions.py` (synchroner Aufruf), `spine_app/queries/approvals.py` (`ChatView.editable`), `spine_app/web/approvals_routes.py` (neue Route), `spine_app/web/templates/approval.html`, ggf. `spine_app/web/static/*.css` (Textfeld-Breite, nur falls nötig)
- Modify: `docs/app.md` (Abschnitt „Approvals“: Bearbeiten, gesperrt während eines Laufs, Randfall gleichzeitiger Terminal-Lauf; Hilfe-Satz der Freigaben-Seite)
- Test: `tests/test_app_actions.py` (mit `tests/app_fake_spine.py`), `tests/test_app_approvals.py`

**Interfaces:**
- Consumes: `approval_view.editable` / `Editable` (Task 5); CLI `spine wiki edit <id> --fingerprint FP --file -` (Task 1).
- Produces: `actions.run_spine(config_path: Path, argv: Sequence[str], *, stdin: str = "", timeout: float = 60, command: Sequence[str] = SPINE) -> tuple[int, str]` — `subprocess.run([*command, *argv, "--config", str(config_path.resolve())], cwd=config_path.resolve().parent, env=dict(os.environ, PYTHONUTF8="1"), input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)` → `(rc, stdout + stderr)`; `TimeoutExpired` → `(2, "spine did not answer within <timeout> s")`; `OSError` → `(2, f"cannot start {command[0]}: …")`. Unter Windows `creationflags=CREATE_NO_WINDOW` wie im Runner.
- Produces: `ChatView.editable: Editable | None = None` (gesetzt in `read_chat`, nur wenn der Chat gelistet ist: `chat is not None`).
- Produces: Route `POST /approvals/edit` (Endpoint `approvals.edit`), Felder `sink`, `id`, `fingerprint`, `body`.

- [ ] **Step 1: Tests für `run_spine` schreiben** (`tests/test_app_actions.py`, Fake-Spine als `command`): gibt rc und Ausgabe zurück; stdin mit Umlauten kommt an (Fake-Szenario, das stdin ausgibt — dem Fake eine Option `"echo_stdin": true` hinzufügen und im Docstring nennen); Zeitlimit → rc 2 mit Meldung; fehlendes Programm → rc 2.
- [ ] **Step 2: Tests für die Seite und die Route schreiben** (`tests/test_app_approvals.py`, mit den vorhandenen Instanz-Fixtures; die Route ruft `run_spine` — im Test per `monkeypatch` auf eine Fälschung, die argv und stdin festhält, umbiegen, plus ein Ende-zu-Ende-Test mit dem echten Kern, wenn die Fixtures eine Heim-Wiki mit Datei hergeben):
  - Chat-Seite eines Wiki-Sinks mit gelistetem Chat zeigt `<textarea name="body">` mit dem Rumpf, ein verstecktes `fingerprint`, Knopf „Speichern“ und den Satz „Gilt für jedes Ziel, das diesen Chat bekommt“; das Front Matter steht weiter im `<pre>`.
  - Hindsight `content = "chat"`, Radar, nicht gelisteter Chat → kein `<textarea>`.
  - POST mit gültigen Feldern → `run_spine` mit `("wiki", "edit", id, "--fingerprint", fp, "--file", "-")` und `stdin=body`; Antwort 303 auf die Chat-Seite mit `saved=1`; die Seite sagt „Gespeichert. Ziele, die den Chat schon haben, bekommen den Text mit dem nächsten Lauf.“
  - rc 2 → Status 422, die Ausgabe des Kerns über dem Feld, das Feld enthält den eingegebenen Text.
  - Während ein Job läuft → 422 mit dem bestehenden Busy-Text, `run_spine` nicht aufgerufen; der Knopf ist auf der Seite `disabled`.
  - Ein `id`, den der Sink nicht listet (`decidable`) → 303 auf die Freigaben mit `error=stale`, `run_spine` nicht aufgerufen.
  - POST ohne Origin der App → 403 (bestehender Schutz, ein Test genügt).
- [ ] **Step 3: Tests laufen lassen** → FAIL.
- [ ] **Step 4: Implementieren.** Route: Busy-Prüfung über `runner.current()`; `decidable(config_path, name)` wie `decide`; `run_spine(instance.config_path, …)`; Fehlerseite rendert `approval.html` mit `read_chat(...)`, `edit_error=<Ausgabe>` und `typed=<body>`. Textfeld ohne JavaScript, `rows` großzügig (etwa 24), `spellcheck` an.
- [ ] **Step 5: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS.
- [ ] **Step 6: Doku** `docs/app.md` wie oben; die Hilfe oben auf der Freigaben-Seite (`approvals.html`) sagt: Korrigieren geht auf „Ansehen“, vor oder nach der Freigabe.
- [ ] **Step 7: Commit** — `feat(app): edit a summary on the approval page`

---

### Task 7: App — die Heim-Wiki immer anlegen

**Files:**
- Create: `spine_app/home_wiki.py`
- Modify: `spine_app/launcher.py` (`serve`, vor `create_app`), `spine_app/web/settings_routes.py` (`save_enrich`, `save_wiki` ~Zeile 466–470, `remove_wiki`, Modul-Docstring, Hilfetexte `NO_HOME_REMOVAL` u. a.), `spine_app/web/templates/settings.html` (Wiki-Karte: Zeile der Heim-Wiki, Hilfe „Mehrere Wikis“ ~359, Hindsight-Hilfe ~429), `spine_app/queries/overview.py` (Themen zählen, Hinweis), `spine_app/web/templates/overview.html`
- Modify: `docs/app.md` („Starting“, „The overview“, „The settings“ Wiki/Hindsight), `docs/wiki.md` („Setting it up“ und „Several wikis“: die Heim-Wiki ist lokal, ohne Forge und Seiten; eine Forge-Wiki ist eine weitere Wiki), `docs/sinks.md` (Summary-Bank liest aus der lokalen Heim-Wiki)
- Test: neu `tests/test_app_home_wiki.py`; `tests/test_app_settings_web.py`, `tests/test_app_overview.py`, `tests/test_app_launcher.py`

**Interfaces:**
- Consumes: `actions.run_spine` (Task 6); `spine wiki init --sink home` für eine Wiki ohne Forge (Task 2); `config_edit.edit_config`, `append_table`, `tables`; `queries.overview.load_checked`.
- Produces: `home_wiki.HOME_SINK = {"name": "home", "provider": "wiki", "repo": "wikis/home", "home": True, "maintain_pages": False}` und `home_wiki.ensure_home_wiki(config_path: Path, *, command: Sequence[str] = SPINE) -> str | None` — `None` heißt: nichts zu tun oder angelegt. Ablauf: `load_checked` scheitert → `None` (die Einstellungen zeigen den Fehler); `cfg.enrich is None` → `None`; keine Wiki mit `home is True` → einen Sink `home` gibt es schon → Meldung `„Die eigene Wiki lässt sich nicht anlegen: ein Ziel heißt schon „home“.“`, sonst `HOME_SINK` anhängen (`ConfigRejected`/`OSError` → Meldung); danach die Heim-Wiki (`home_wiki(cfg)` neu geladen) ohne Forge und ohne Arbeitskopie (`not os.path.lexists(<repo relativ zur Config>)`) → `run_spine(config_path, ("wiki", "init", "--sink", <name>), command=command)`, rc ≠ 0 → deren Ausgabe als Meldung.
- Produces: `OverviewView.home_missing: bool` — `[enrich]` gesetzt und (keine Wiki mit `home = true` oder deren Arbeitskopie fehlt). `OverviewView.topics` zählt die Seitendaten der ersten Wiki in `spine.toml`-Reihenfolge mit `maintain_pages` (statt der Heim-Wiki); `wiki_without_copy` gilt für jede Wiki mit Forge ohne Arbeitskopie (die erste solche benennen).

- [ ] **Step 1: Tests schreiben** (`tests/test_app_home_wiki.py`):
  - ohne `[enrich]` → nichts geschrieben, `None`.
  - mit `[enrich]`, ohne Wiki → `spine.toml` hat genau `HOME_SINK` (Kommentare der Datei bleiben), `wikis/home` ist ein git-Repo (echter Kern über `run_spine`), `None`.
  - zweiter Aufruf → nichts geändert (Datei byte-gleich).
  - Heim-Wiki eingetragen, Repo fehlt → nur `init` läuft.
  - vorhandene Forge-Wiki ohne `home` → `HOME_SINK` kommt dazu, die Konfiguration lädt (`load_config` ok), die Forge-Wiki ist eine weitere Wiki.
  - ein Hindsight-Sink heißt `home` → Meldung, Datei byte-gleich.
  - unlesbare `spine.toml` → `None`, Datei byte-gleich.
- [ ] **Step 2: Tests für Einbindung und Formulare schreiben**:
  - `tests/test_app_launcher.py`: `serve` ruft `ensure_home_wiki` vor dem Bereitmelden (per `monkeypatch` festhalten); eine Meldung wird geloggt, der Start geht weiter.
  - `tests/test_app_settings_web.py`: nach `POST /settings/enrich` (neues `[enrich]`) gibt es die Heim-Wiki; Meldung von `ensure_home_wiki` → steht an der Karte „Sprachmodell“, gespeichert ist trotzdem; eine neue Forge-Wiki über das Formular bekommt kein `home` und setzt keins auf eine andere; Entfernen der Heim-Wiki wird abgelehnt (422, Meldung); die Zeile der Heim-Wiki zeigt „Heimat deiner Zusammenfassungen, bleibt auf diesem Rechner“ und keinen Knopf „Entfernen“; die Hindsight-Hilfe nennt keine Bedingung „wenn eine Wiki eingerichtet ist“ mehr.
  - `tests/test_app_overview.py`: `topics` zählt die seitenpflegende Wiki; `home_missing` und sein Hinweis („Die eigene Wiki fehlt oder hat keine Arbeitskopie. Die App legt sie beim Start an; scheitert das, steht der Grund in logs/app.log.“); `wiki_without_copy` für eine weitere Forge-Wiki.
- [ ] **Step 3: Tests laufen lassen** → FAIL.
- [ ] **Step 4: Implementieren.** `serve`: vor `create_app` `message = ensure_home_wiki(instance.config_path)`; Meldung → `log.warning`. `save_enrich`: nach erfolgreichem Speichern (vor dem Prüf-Job) `ensure_home_wiki`; eine Meldung als `error`/Hinweis an `saved("enrich", …)` hängen — einen neuen Code in der bestehenden Fehlerliste der Einstellungen, kein Text aus der Adresse. `save_wiki`: die Zeile `wikis[0]["home"] = True` und ihr Kommentar fallen weg. `remove_wiki`: eine Wiki mit `home = true` wird immer abgelehnt (`NO_HOME_REMOVAL` umformulieren: die eigene Wiki bleibt; die App legt sie sonst beim nächsten Start wieder an).
- [ ] **Step 5: Tests laufen lassen** → PASS; `python -m pytest -q` → PASS.
- [ ] **Step 6: Doku** wie oben (Beispiel-`spine.toml` in `docs/wiki.md` „Several wikis“ auf eine lokale Heim-Wiki plus Forge-Wikis umstellen).
- [ ] **Step 7: Commit** — `feat(app): the app always sets up a local home wiki`

---

### Task 8: Abschluss

- [ ] **Step 1:** `python -m pytest -q` → alles grün; `git grep -n "_edit/" spine/wiki/pagefile.py spine/wiki/pages.py` → nichts.
- [ ] **Step 2:** Ende-zu-Ende von Hand gegen eine tmp-Instanz (Fake-LLM wie in den Tests oder echte Kopie, falls vorhanden): App-Start legt `wikis/home` an; `spine run` schreibt Chat-Dateien nur dorthin; eine Team-Wiki mit `approval = "manual"` (lokales Bare-Repo als Forge-Ersatz wie in den Tests) bekommt nichts vor der Freigabe; Rumpf über `spine wiki edit` ändern, freigeben, Lauf → die Team-Wiki hat den korrigierten Text; erneut korrigieren, Lauf → Kopie folgt, Seite neu erzeugt.
- [ ] **Step 3:** `docs/superpowers/specs/…-design.md` bleibt wie freigegeben; Abweichungen in der Umsetzung als kurzer Nachtrag am Ende der Spec („Umsetzung: …“).
