# Lokale App, Stufe B1 (Kern-Befehle für die App): Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Drei Kern-Befehle, die Stufe B der App braucht und die genauso auf der Kommandozeile
taugen. `spine run --enrich --limit N` reichert in Portionen an. `spine wiki init` legt die
Arbeitskopie einer Wiki als Klon ihrer Forge an. `spine check` prüft Konfiguration und
Erreichbarkeit, nur lesend.

**Architecture:** Alles im Kern `spine/`, nur Standardbibliothek. `run --limit` reicht den
vorhandenen `limit` des `EnrichRunner` durch. `wiki init` nutzt `auth_env` und `check_origin` aus
`spine/wiki/remote.py`; der Token gelangt nur über die Umgebung an git. `check` ist ein neues Modul
`spine/check.py` mit reinen Prüffunktionen. Es nutzt den Aufbau der Sinks aus `wiring`, den
schreibgeschützten Zugriff auf die SSOT aus Stufe A und neue Prüf-Haken an den Adaptern (`probe()`
am LLM-Client und am Hindsight-Sink).

**Tech Stack:** Python ≥ 3.11, Standardbibliothek, git als Programm, pytest.

**Spec:** `docs/superpowers/specs/2026-11-14-v2-lokale-app-architektur-design.md`, §6 Punkte 3, 4,
5 und §5.3 (Portionen), §5.5 (Arbeitskopien), §5.7 (Knopf „Prüfen“).

## Global Constraints

- `spine/` importiert nur die Standardbibliothek und `spine`; der Wächter-Test aus Stufe A gilt.
- Kein Geheimnis in Ausgabe, Meldung, Remote-URL oder `.git/config`. Meldungen nennen die Quelle
  (`token_file …`, `api_key_file …`), nie den Wert.
- `spine check` schreibt nichts:
  - nicht in die SSOT (nur `readonly=True`)
  - nicht in ein git-Repo (kein fetch, kein commit)
  - nichts über das Netz, nur GET-Anfragen
- Fehler laut: ein Flag, das nicht greift, ist ein Fehler (`--limit` ohne `--enrich`).
- Pre-v1: keine Migrations-Shims oder -Hinweise.
- `python3 -m pytest -q` bleibt grün; neue Befehle mit Hilfe-Text und in `docs/*.md` beschrieben.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Ein Klon scheitert mittendrin** (falscher Token, Forge nicht erreichbar): Danach liegt kein
   halber Ordner an der Stelle von `repo`, und ein zweiter Versuch geht. Test in Task 2.
2. **Der Token taucht nirgends auf:** weder in der Ausgabe noch in `.git/config`, `git remote -v`
   oder einer Fehlermeldung. Test in Task 2.
3. **Ein neues, leeres Forge-Projekt:** `wiki init` klont es, `HEAD` zeigt auf den konfigurierten
   Zweig, und `check_origin` nimmt die Kopie an. Test in Task 2.
4. **Ein Endpunkt, der die Verbindung annimmt und nie antwortet:** `spine check` endet in
   begrenzter Zeit mit `FAIL … timed out`. Test in Task 3.
5. **`spine check` auf einer echten SSOT:** Die Datei ist danach bytegleich, und eine fehlende
   Datei wird nicht angelegt. Test in Task 4.

---

### Task 1: `run --limit N`

**Files:**
- Modify: `spine/cli.py` (Parser von `run`, `_cmd_run`)
- Modify: `docs/enrichment.md` (Abschnitt zu `run --enrich`)
- Test: `tests/test_cli_enrich.py`

**Interfaces:**
- Produces: `spine run --enrich --limit N`. `N` ist eine ganze Zahl ≥ 1 und geht als `limit` an
  `_run_enrichment`. Das Laufprotokoll trägt wie bei `enrich --limit` unter `"enrich"` die Werte
  `n_enriched` und `n_left`.
- Fehler (rc 2, nichts eingelesen):
  - `run: --limit needs --enrich`
  - `run: --limit must be a positive integer`

- [ ] **Step 1: Tests schreiben** (Fixture mit zwei Chats und dem `FakeChatClient` wie in den
  vorhandenen `run --enrich`-Tests):
  - `test_run_limit_enriches_at_most_n_and_records_the_rest`: `run --enrich --limit 1` → das
    Laufprotokoll zeigt `enrich.n_enriched == 1`, `enrich.n_left == 1`; ein zweiter gleicher Lauf
    → `n_enriched == 1`, `n_left == 0`.
  - `test_run_limit_needs_enrich`: rc 2 mit der Meldung, nichts eingelesen (das Laufprotokoll
    hat einen Eintrag mit `error`).
  - `test_run_limit_must_be_positive`: `--limit 0` → rc 2 mit der Meldung.
- [ ] **Step 2: Scheitern sehen:** `python3 -m pytest -q tests/test_cli_enrich.py -k limit`
- [ ] **Step 3: Umsetzen.** Geprüft wird vor dem Einlesen, wie die übrigen Fehler von `_cmd_run`.
- [ ] **Step 4: Alles laufen lassen:** `python3 -m pytest -q`
- [ ] **Step 5: Doku und Commit**

```bash
git commit -m "feat(cli): run --enrich --limit N enriches in portions; the rest waits (n_left)"
```

---

### Task 2: `spine wiki init`

**Files:**
- Create: `spine/wiki/init.py`
- Modify: `spine/cli.py` (Unterbefehl `init` bei `wiki`, eigene Funktion `_cmd_wiki_init`)
- Modify: `docs/wiki.md` (Abschnitt „A forge“)
- Test: `tests/test_wiki_init.py` (neu), `tests/test_cli_wiki.py`

**Interfaces:**
- Produces: `spine.wiki.init.clone_url(web_url: str) -> str` (in Produktion `web_url` selbst; die
  Tests ersetzen es durch den Pfad eines lokalen Bare-Repos).
- Produces: `spine.wiki.init.init_wiki(repo: Path, web_url: str, branch: str, token: str | None) -> str`.
  Gibt `"cloned"` oder `"present"` zurück und wirft `WikiRepoError` mit einer Meldung ohne Token:
  - **`repo` existiert schon:** Ist es die Wurzel einer git-Arbeitskopie, deren origin
    `check_origin` annimmt, kommt `"present"` zurück, und nichts ändert sich. Sonst
    `WikiRepoError(f"wiki repo {repo} exists but is not a clone of {owner}/{name}")`.
  - **Sonst:** klonen in einen Ordner `.<name>.init-<zufall>` neben `repo`, mit
    `env=auth_env(token)`.
    - Hat der Klon keinen Commit (leeres Projekt): `git symbolic-ref HEAD refs/heads/<branch>`.
    - Hat er Commits, aber keinen Zweig `branch`: `WikiRepoError(f"the forge has no branch {branch!r}")`.
    - Sonst `git checkout <branch>`.
    - Danach `git config core.autocrlf false` und Umbenennen auf `repo`. Bei jedem Fehler wird
      der Temp-Ordner entfernt.
- Produces in der CLI: `spine wiki init [--sink NAME]` (ohne `--sink`: die eigene Wiki). Braucht
  kein `[enrich]` und kein `maintain_pages`.
  - Ohne Forge: rc 2,
    `wiki init: [[sink]] '<name>' has no forge; set up a wiki without a forge with git init`.
  - Der Token kommt über `read_token`, sein Fehler wird zu rc 2 mit `sink '<name>': …`.
  - Ausgabe: `wiki init: cloned <web_url> into <repo>` oder `wiki init: <repo> is already set up`.
  - Aufgezeichnet als `"wiki"` mit `{"action": "init", "sink": …, "result": "cloned"|"present"}`.

- [ ] **Step 1: Tests schreiben** (`tests/test_wiki_init.py`; lokales Bare-Repo unter
  `<tmp>/forge/owner/wiki.git`, `web_url = "https://forge.test/owner/wiki"`, `clone_url` per
  `monkeypatch` auf den Bare-Pfad; Helfer aus `tests/wiki_helpers.py`):
  - `test_init_clones_an_empty_project_onto_the_branch`: `"cloned"`;
    `git symbolic-ref HEAD == refs/heads/main`; `check_origin(repo, "owner/wiki")` wirft nicht;
    `git config core.autocrlf == false`.
  - `test_init_clones_a_project_with_commits`: Bare-Repo mit einem Commit auf `main` →
    Arbeitskopie hat ihn.
  - `test_init_refuses_a_missing_branch`: Commits nur auf `other` → `WikiRepoError` „the forge has
    no branch 'main'“, `repo` existiert nicht, kein `.wiki.init-*` daneben.
  - `test_failed_clone_leaves_nothing_behind`: `clone_url` zeigt ins Leere → `WikiRepoError`,
    weder `repo` noch Temp-Ordner existieren; ein zweiter Aufruf mit richtiger Quelle klont.
  - `test_present_clone_is_left_alone`: zweiter Aufruf → `"present"`, `HEAD` unverändert.
  - `test_foreign_folder_is_refused`: `repo` ist ein leerer Ordner oder ein Klon eines anderen
    Repos → `WikiRepoError` mit „is not a clone of owner/wiki“, Ordner unverändert.
  - `test_token_never_lands_in_config_or_messages`: Token `"sekret-123"` (Quelle mit Basic-Auth
    über `auth_env`; der lokale Klon ignoriert den Header). Danach enthalten weder
    `.git/config` noch `git remote -v` noch die Meldung einer erzwungenen Fehlschlags den Token.
  `tests/test_cli_wiki.py`:
  - `test_wiki_init_cli_clones_the_home_wiki`, `test_wiki_init_without_forge_is_refused`,
    `test_wiki_init_names_a_missing_token_file`.
- [ ] **Step 2: Scheitern sehen**
- [ ] **Step 3: `spine/wiki/init.py` und den Unterbefehl umsetzen**
- [ ] **Step 4: `python3 -m pytest -q`**
- [ ] **Step 5: Doku und Commit**

```bash
git commit -m "feat(wiki): spine wiki init clones a wiki's forge repository (token via the environment only)"
```

---

### Task 3: Prüf-Haken an den Adaptern

**Files:**
- Create: `spine/probe.py`
- Modify: `spine/enrich/llm.py` (`OpenAIChatClient.probe`, `FakeChatClient.probe`)
- Modify: `spine/sink/hindsight.py` (`HindsightSink.probe`)
- Modify: `docs/extending.md` (der optionale Haken `probe` für Sinks und LLM-Adapter)
- Test: `tests/test_enrich_llm.py`, `tests/test_sink_hindsight.py`

**Interfaces:**
- Produces: `PROBE_TIMEOUT` (Sekunden) aus `spine/probe.py` (siehe unten), in den Tests auf einen
  kleinen Wert gesetzt.
- Produces: `OpenAIChatClient.probe() -> str`:
  - `GET <base_url>/models` mit Bearer-Token, Timeout `PROBE_TIMEOUT`
  - 200 → `"reachable; model <model> listed"` oder `"reachable; model <model> not listed"`
    (Antwort im OpenAI-Format `{"data": [{"id": …}]}`)
  - 404 → `"reachable (no /models)"`
  - 401/403 → `ProbeError("the endpoint refused the key (HTTP <code>)")`
  - sonst oder Netzfehler/Timeout → `ProbeError(<Grund ohne Header>)`
- Produces: `HindsightSink.probe() -> str`:
  - `GET <base>/v1/default/banks/<bank>/documents?limit=1&offset=0`
  - 200 → `"bank reachable (<total> documents)"`
  - 404 mit „Bank not found“ → `"bank <bank> does not exist yet (the first delivery creates it)"`
  - 401/403 → `ProbeError("Hindsight refused the key (HTTP <code>)")`
  - sonst → `ProbeError`
- Produces: ein eigenes kleines Modul `spine/probe.py` mit `class ProbeError(Exception)` und
  `PROBE_TIMEOUT = 10.0`. Beide Adapter importieren von dort, `spine.check` ebenso. Nicht in
  `spine/sink/base.py`: Dann lüde die Anreicherung die Sinks, was `tests/test_imports.py`
  verbietet. Der Import-Graph-Test muss grün bleiben.

- [ ] **Step 1: Tests schreiben** (eingespielte Antworten über die vorhandenen Fakes für urllib;
  `PROBE_TIMEOUT` im Test auf 0,2 s gesetzt):
  - je Zweig oben ein Test
  - `test_probe_times_out_on_a_silent_endpoint`: ein Socket im Thread nimmt an und schweigt →
    `ProbeError` mit „timed out“ in unter 2 s
  - `test_probe_messages_hold_no_key`
- [ ] **Step 2–4:** Scheitern sehen, umsetzen, `python3 -m pytest -q`
- [ ] **Step 5: Commit** `feat: probe() on the LLM client and the Hindsight sink, read-only and bounded`

---

### Task 4: `spine check`

**Files:**
- Create: `spine/check.py`
- Modify: `spine/cli.py` (Befehl `check`)
- Modify: `README.md` (Befehlsliste), `docs/sinks.md` oder ein passender Abschnitt
- Test: `tests/test_check.py` (neu), `tests/test_cli.py`

**Interfaces:**
- Consumes: `wiring.sink_for(cfg, sink, None)` (baut den Sink, liest dabei Schlüssel und Token;
  Wiki: `_prepare_wiki_forge` mit `check_repo` und Forge), `wiring.llm_client`, `load_areas`,
  `load_prompt`, `EventLog(db, readonly=True)`, `check_origin`, `forge.branch_rights(branch)`,
  `probe()` aus Task 3.
- Produces:

```python
@dataclass(frozen=True)
class CheckResult:
    status: str      # "ok" | "warn" | "fail" | "skip"
    subject: str     # "db", "source claude-code ~/.claude/projects", "[enrich]", "sink 'main'"
    detail: str

def run_checks(cfg: Config, *, db: str, parts: frozenset[str] | None = None) -> list[CheckResult]: ...
```

`parts` ⊆ `{"db", "sources", "enrich"} ∪ {f"sink:{name}"}`; `None` heißt alle.

Prüfungen:
- **db:** Fehlt die Datei → `ok` „not created yet; the first run creates it“. Sonst
  schreibgeschützt öffnen und die Chats zählen → `ok` „N chats“. Ein `sqlite3.Error` → `fail`.
- **sources:** je `[[knowledge]]`, relativ zum aktuellen Verzeichnis wie bei `ingest`.
  Vorhanden → `ok` „N files“ (nach dem Suchmuster des Formats; ohne eines im Normalizer genügt
  „exists“). Fehlt → `fail` „missing“.
- **enrich:** Ohne `[enrich]` → `skip` „no [enrich] (non-LLM mode)“. Sonst nacheinander:
  - Bereichsdatei (`fail` mit der Meldung von `AreaListError`)
  - Prompt-Dateien
  - `wiring.llm_client` (Schlüsselquelle)
  - `probe()`
  Das erste Scheitern ergibt `fail`, sonst `ok` mit dem Text von `probe()`.
- **sink:** je `[[sink]]` über `sink_for`; dessen Fehler → `fail`.
  - **hindsight:** `probe()` (`ok`; `warn` bei fehlender Bank).
  - **radar:** `skip` „no reachability check for radar“.
  - **wiki ohne Forge:** `ok` „local repo“.
  - **wiki mit Forge:** `check_origin`, dann `forge.branch_rights(branch)` → `ok` „can push to
    <branch>“ bzw. „<branch> is protected: changes go as pull requests“. Fehlt das Repo, endet
    der Fehlertext von `sink_for` mit dem Hinweis `run spine wiki init`.
- Die CLI: `spine check [--db] [--sources] [--enrich] [--sink NAME]…`; ohne Flag alle.
  - Ausgabe je Ergebnis eine Zeile `f"{status:<4}  {subject}: {detail}"`, am Ende
    `all checks passed` oder `<n> problem(s)`.
  - rc 2 bei mindestens einem `fail`, sonst 0 (`warn` und `skip` zählen nicht).
  - Nicht im Laufprotokoll.

- [ ] **Step 1: Tests schreiben** (`tests/test_check.py`, mit Fakes für Forge, Hindsight und LLM
  aus den vorhandenen Helfern):
  - je Prüfung `ok` und `fail`
  - `parts` filtert
  - `test_check_never_writes_the_ssot`: eine echte SSOT ist danach bytegleich, eine fehlende
    entsteht nicht
  - `test_check_messages_hold_no_secret`: Schlüssel-/Token-Werte erscheinen in keinem
    `detail`
  - `tests/test_cli.py`: Ausgabeformat und rc

- [ ] **Step 2–4:** Scheitern sehen, umsetzen, `python3 -m pytest -q`
- [ ] **Step 5: Doku und Commit** `feat(cli): spine check — config and reachability, read-only`
