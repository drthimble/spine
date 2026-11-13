# spine-Review, Stufe 2: Importkreis und Doppeltes um das LLM – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der Importgraph von spine wird kreisfrei, und was der Kreis verdoppelt hat, gibt es
danach je einmal: den LLM-Aufruf mit Reparatur-Runde und den Lader für Vorlagen und Prompts.

**Architecture:** `Branch`, `enumerate_branches` und `label_turn` ziehen in ein Kernmodul
`spine/branches.py`; danach lädt weder `spine.enrich` noch `spine/wiki` das Paket `spine.sink`, und
`spine/sink/__init__.py` importiert `WikiSink` oben wie jeden anderen Provider. Ein Test in einem
frischen Interpreter hält das fest. Auf dieser Grundlage ersetzt `ask_json` in `spine/enrich/llm.py`
die beiden `_ask` (Anreicherung, Wiki), mit einer gemeinsamen Zählung `LLMTally`; jeder Aufrufer
verpackt den neutralen `LLMCallError` in seinen eigenen Fehler. Zuletzt ersetzt `load_template` in
einem zweiten Kernmodul `spine/template.py` die vier Prüfschleifen der Lader und ihre vier
Fehlerklassen durch eine (`TemplateFileError`); die vier Lader bleiben als Einzeiler mit ihren
Platzhalterlisten.

**Tech Stack:** Python ≥ 3.11, nur Standardbibliothek, pytest.

**Spec:** `docs/superpowers/reviews/2026-11-13-spine-komplett-review.md`, §2 R1, R2, R6 und §8
Schritt 2 (dazu §3 „unbenutzte Re-Exporte in `spine/sink/__init__.py`“ und §4 „Reparatur-Mechanik
… (mit R2)“). Die Zeilenangaben dort beziehen sich auf 8fd3abb; Stufe 1 hat den Code seitdem
geändert, und dieser Plan setzt auf Stufe 1 auf. Wo sich Zeilen verschoben haben könnten (README,
`docs/architecture.md`, Tests, `spine/enrich/llm.py`), nennt er Funktionen und Sätze.

**Arbeitszweig:** der Session-Zweig `claude/spine-refactoring-9ab656` (abgezweigt von
`v2/develop` = 4b8152f), nach den Commits von Stufe 1 (b14d50e und die Fix-Welle danach). Zurück
nach `v2/develop` und nach forgejo erst mit OK des Nutzers.

**Vorab erprobt** (in Kopien, nicht im Worktree): Nach dem Umzug von R1 ändern fünf Module je eine
Importzeile (`spine/delete.py`, `spine/sink/runner.py`, `hindsight.py`, `radar.py`,
`spine/enrich/enricher.py`), dazu `render.py` und `spine/sink/__init__.py`, und auf dem Stand nach
Stufe 1 zwölf Testdateien 18 Importzeilen. Vorher lädt `import spine.enrich` neun Module von
`spine.sink`, und 17 Module unter `spine.enrich`/`spine.wiki` ziehen `spine.sink` nach. Ein
Prüfer hat Task 1 auf dem Stand nach Stufe 1 angewandt (1164 → 1168) und R2/R6 als Prototyp
(1170; alle Meldungen und rc unverändert). Die beiden Tests aus Task 2, Step 1 bestehen vor und
nach R2 und scheitern unter den Mutationen aus Step 8.

## Entscheidungen des Nutzers (2026-11-13)

- Der Nutzer will das ganze Review umgesetzt haben, wörtlich: „erst korrigieren, dann refactoren,
  stufenweise“. Dies ist Stufe 2 von 4 (Review §8).
- **`ingest` endet mit rc 2, wenn Dateien abgelehnt wurden** (Stufe 1, umgesetzt in b15d5a4).
- **`provider` wird Pflicht in jedem `[[sink]]`** (Stufe 3).
- **Claude-Code-Artefakte: nur dokumentieren** (Stufe 1: dokumentiert und per Test
  festgehalten, 0a3a334).
- **Alle vier Stufen laufen ohne Halt durch**; gemergt nach `v2/develop` oder gepusht wird nur mit
  OK des Nutzers.

## Weitere Festlegungen (von Claude; beim Lesen prüfen)

**R1, der Importkreis**

- **`spine/branches.py` ist ein Kernmodul** neben `schema.py` und `log.py`: `Branch`,
  `enumerate_branches` und `label_turn` (mit `_LABEL`), es importiert nur `spine.schema`.
  `spine/sink/branches.py` verschwindet (`git mv`, damit die Geschichte mitgeht), ohne
  Re-Export. `spine/sink/render.py` behält `render_branch` und `author_context`.
- **IDs und Texte bleiben gleich:** Der Umzug ist wörtlich. `fork_doc_id` ändert sich nicht (kein
  Replay), `label_turn` schreibt denselben Text (kein Erhöhen von `ENRICH_VERSION`). Ein Test hält
  eine `fork_doc_id` als Literal fest.
- **`spine/sink/__init__.py` importiert `WikiSink`, `PageRules` und `Rules` oben.** Die
  unbenutzten Re-Exporte (Review §3) kommen hier mit weg, weil R1 die Datei ohnehin umschreibt:
  `FakeSink`, `Sink`, `render_branch`, `SyncSummary`. `__all__` nennt, was Aufrufer aus dem Paket
  holen: `AUTHOR_PROVIDERS`, `SINK_BUILDERS`, `CursorStore`, `SinkDocument`, `SinkRunner`.
  `HindsightSink`, `RadarSink` und `WikiSink` bleiben importiert (die Registry braucht sie), stehen
  aber nicht in `__all__`. Folge: Wer ein Modul von `spine.sink` importiert, lädt auch
  `spine.sink.wiki` und `spine/wiki` (nur Standardbibliothek); `spine/delete.py` lädt `spine.sink`
  dagegen gar nicht mehr.
- **Was der Test des Importgraphen festhält** (`tests/test_imports.py`, ein Subprozess, etwa 1 s):
  jedes Modul von spine lässt sich in einem frischen Interpreter als erstes importieren; kein
  Modul unter `spine.enrich` oder `spine.wiki` lädt `spine.sink`; `spine.branches` lädt nur
  `spine.schema`. Bewusst nicht festgehalten: `spine.enrich.llm` → `spine.config` →
  `spine.wiki.forge`, während `spine/wiki` aus `spine.enrich` importiert. Auf Modulebene ist das
  kein Kreis (`forge.py` importiert nur die Standardbibliothek, `spine/wiki/__init__.py` nichts);
  es bleibt, wie es ist.
- **Die Importregeln entfallen ersatzlos:** die Docstring-Absätze in `spine/sink/wiki.py` und
  `spine/wiki/__init__.py`, der Satz im Docstring von `_build_wiki`, die falsche Begründung in
  `spine/wiki/synth.py` („written out here so the wiki does not import the enricher“: die Wiki
  importiert `spine.enrich.llm`, und das lädt über `spine/enrich/__init__.py` den Enricher). In
  `docs/architecture.md` ersetzt ein Satz über die Richtung der Importe und den Test den Satz
  über den verzögerten Import.
- **Tests mit Importen im Funktionsrumpf** (`from spine.sink.branches import …` in einem Test)
  bekommen den neuen Pfad an derselben Stelle; sie werden nicht nach oben gezogen.

**R2, der LLM-Aufruf**

- **`ask_json` steht in `spine/enrich/llm.py`**, der LLM-Naht, die Anreicherung und Wiki schon
  importieren; `llm.py` importiert nur `spine.config`, der Graph bleibt kreisfrei. Signatur:
  `ask_json(client, messages, response_format, validate, tally, *, what, repaired=None)`.
  Begründung je Parameter: `messages` wie `ChatClient.complete` (die Funktion hängt die
  Reparatur-Runde an eine neue Liste, die des Aufrufers bleibt); `validate` prüft die geparste
  Antwort, wirft `ValueError` bei einer ungültigen und gibt den Typ des Aufrufers zurück;
  `tally` zählt jede Anfrage und ihre Tokens; `what` nennt die Antwort in der Fehlermeldung
  (`result`, `page`, `split`, wie heute); `repaired` siehe unten.
- **Der neutrale Fehler heißt `LLMCallError(Exception)`**; seine Meldung ist der Grund, wörtlich
  wie heute. Der Enricher macht daraus `EnrichError(str(exc), calls=…, input_tokens=…,
  output_tokens=…)` aus seiner Zählung, die Wiki `PageError(str(exc))`, beide `from exc`.
- **Die Meldungen bleiben wörtlich:** `MAX_ATTEMPTS = 2`, `REPAIR`, `LENGTH_ERROR` (nennt
  `[enrich] max_output_tokens` auch für die Wiki, deren Client der von `[enrich]` ist) und
  `invalid <what> after 2 attempts: <Fehler> (repaired: …)` ziehen unverändert um.
- **Der Geltungsbereich von „(repaired: …)“ bleibt verschieden; das war im Review nicht
  erwähnt.** Der Enricher nennt jede Reparatur des Chats, auch die früherer Teile eines geteilten
  Chats (festgehalten von `test_a_failed_split_chat_names_every_repair_of_the_chat`), und meldet
  sie in `EnrichOutcome.repair_errors`. Die Wiki nennt nur die Reparatur des laufenden Aufrufs:
  Ihre Zählung läuft über den ganzen Lauf, eine Liste je Zählung brächte die Reparaturen früherer
  Seiten in die Meldung einer späteren. Deshalb trägt `LLMTally` keine Liste; `ask_json` nimmt
  `repaired: list[str] | None` (None: eine neue Liste je Aufruf). Der Enricher gibt eine Liste je
  Chat mit.
- **Eine Zählung `LLMTally`** (Name aus der Wiki übernommen) mit `calls`, `repairs`,
  `input_tokens: int | None`, `output_tokens: int | None`: Tokens bleiben `None`, bis eine
  Antwort Zahlen nennt, danach zählt `None` als 0. **Warum es den Unterschied None/0 gibt:** Die
  Anreicherung speichert die Tokens je Chat (`enrichments.input_tokens`, „NULL if the endpoint
  reports none“) und druckt sie je Chat (`in=None`); die Wiki meldet nur Summen des Laufs
  (`page_input_tokens`), in denen „unbekannt“ als 0 zählt. Die Zählung hat damit eine Bedeutung;
  die 0 entsteht an der einen Stelle, an der die Wiki meldet (`WikiSink.finish`, `… or 0`).
  Festgehalten von `test_failed_chat_is_reported_the_others_continue_and_a_rerun_retries`
  (`test_enrich_runner.py`, `in=None`, NULL im Store),
  `test_sync_writes_chat_files_index_mapping_review_and_commits` (`test_sink_wiki.py`, 0 ohne
  Aufruf) und einem neuen Test mit Aufrufen ohne Zahlen.
- **`strict_object(properties)`** in `llm.py` ersetzt `schema._object` und `synth._object`
  (gleiche Ausgabe; `response_format` steht unter `ENRICH_VERSION` und ändert sich nicht).
- **Felder bleiben:** `EnrichOutcome`, `EnrichError` (mit `calls`) und `LLMTally.repairs`
  bleiben, wie sie sind; ob sie gemeldet oder gestrichen werden, entscheidet Stufe 4.
- **Tests:** Die Mechanik (Reparatur-Runde, Abschneiden, Fehler des Clients, Zäune, Zahl zu lang,
  zu tief verschachtelt, Zählung) wird ein Testsatz für `ask_json` in `tests/test_enrich_llm.py`.
  Bei den Aufrufern bleiben die Tests, die das Verpacken und ihre Prüfer belegen.

**R6, die Lader**

- **`spine/template.py` ist ein Kernmodul** (Prompts der Anreicherung und der Wiki, Vorlagen der
  Wiki; keiner der beiden Bereiche ist die richtige Heimat). Es importiert nichts von spine.
- **Eine Fehlerklasse `TemplateFileError(ValueError)`**; `PromptError`, `PromptFileError`,
  `ChatTemplateError` und `PageTemplateError` entfallen ohne Alias. `spine.enrich` exportiert
  `PromptError` nicht mehr.
- **Die vier Lader bleiben als Einzeiler** (`load_prompt`, `load_wiki_prompt`,
  `load_chat_template`, `load_page_template`, Signaturen unverändert): Jeder kennt seine
  Platzhalter, die Aufrufer (CLI, `Enricher`, `PageWriter`, `Splitter`, `WikiSink`) ändern sich
  nicht.
- **Die Meldungen bleiben byte-gleich.** Sie unterscheiden sich je Lader (das sagt das Review
  nicht): der Hinweis nach „use“, die Reihenfolge der erlaubten Platzhalter (Prompts alphabetisch,
  Vorlagen in der Reihenfolge der ausgelieferten Datei) und ein Grund in Klammern nur bei den
  Prompts. Deshalb sind `allowed`, `required`, `hint` und `why` Parameter, mit Reihenfolge
  (Sequenzen, keine Mengen).
- **Die Tabelle in `cli._prepare_wiki`** verliert die Spalte mit der Fehlerklasse:
  `(what, path, shipped, load, attr)` und ein `except TemplateFileError`; `_enrich_setup` fängt
  ebenfalls `TemplateFileError`. Meldungen und rc bleiben.

## Nicht in dieser Stufe

- Alles aus Stufe 1 (F1–F7, Doku-Umbau, Migrationsreste), Stufe 3 (`provider` Pflicht, R3, R4,
  R5) und Stufe 4 (R7, R8, der Rest von §3 und §4). Insbesondere: `LLMTally.repairs` melden oder
  streichen, `EnrichOutcome.calls`, der Monkeypatch-Haken auf `ENRICH_VERSION`, gemeinsame
  Test-Helfer.
- `spine.config` → `spine.wiki.forge` (siehe oben).
- Die verzögerten `from spine.sink.base import FakeSink` in Testfunktionen: Sie schaden nicht und
  gehören zu den Test-Helfern (Stufe 4).
- Pläne, Specs und Reviews unter `docs/superpowers/` nennen `spine.sink.branches` und die
  Importregel (etwa `specs/2026-09-17-claude-code-harness-filter-design.md`); sie sind Geschichte
  und bleiben.

## Global Constraints

- Der Kern bleibt ohne Zusatzpakete (Python ≥ 3.11); Tests mit pytest.
- `events` bleibt unverändert, keine neue Tabelle.
- Event-IDs, `fork_doc_id`, der Text von `label_turn`, `response_format` und `ENRICH_VERSION` (= 3)
  bleiben gleich: kein Erhöhen der Version, kein Replay.
- Prompts und Vorlagen bleiben Dateien; `MAX_ATTEMPTS`, `REPAIR`, `LENGTH_ERROR` sind Mechanik und
  bleiben im Code (Review §7).
- Keine Migrations-Shims, keine Re-Export-Shims, keine Migrationshinweise im Repo.
- Laut scheitern: rc 2 mit einer einzeiligen Meldung, nie ein Traceback. `api_key` und Token
  werden nie ausgegeben.
- Festgenagelte Meldungstexte bleiben wörtlich (LLM-Fehler, Lader, CLI).
- KISS/YAGNI/DRY werden abgewogen, nicht maximiert.
- Code, Kommentare und die englischen Docs auf Englisch; jede Aufgabe aktualisiert die Docs und
  Docstrings, die sie betrifft.
- Vor dem Verschieben oder Löschen alle Aufrufer suchen, Tests eingeschlossen (`grep -rn`).
- Ein neuer Test, der eine Eigenschaft festhält, wird einmal scheitern gesehen (vor der Änderung
  oder per Mutation, die danach zurückgenommen wird).
- Jede Aufgabe endet mit `python3 -m pytest -q` grün und einem Commit `refactor(…): …` mit der
  Schlusszeile `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Nie `git add -A` oder `git add .`: Im Ordner der Pläne liegen ungetrackte Pläne anderer Stufen.
  Nur die genannten Pfade stagen (`git mv` hat Umbenennungen schon gestaged).

## Review Focus

1. **Ein Prozess importiert ein Modul von `spine/wiki` oder `spine.sink.wiki` als erstes** (ein
   Testmodul, ein Werkzeug, `python -m spine`). Erwartung: Es lädt ohne „partially initialized
   module“, auch nachdem der verzögerte Import weg ist. → `test_every_module_imports_first` in
   Task 1.
2. **Der Umzug ändert eine `fork_doc_id` oder den Text eines Turns.** Erwartung: Sinks bekommen
   dieselben Dokument-IDs, gespeicherte Anreicherungen bleiben aktuell. →
   `test_a_fork_doc_id_is_pinned` und der verschobene `test_label_turn_names_the_role` in Task 1.
3. **Eine Seite scheitert, nachdem im selben Lauf eine frühere Seite repariert wurde.**
   Erwartung: „(repaired: …)“ nennt nur die Reparatur dieser Seite. →
   `test_a_page_failure_names_only_its_own_repairs` in Task 2.
4. **Der Endpunkt meldet keine Token-Zahlen.** Erwartung: Die Anreicherung speichert NULL und
   druckt `in=None`, die Wiki meldet `page_input_tokens=0`. →
   `test_tally_keeps_none_until_a_reply_reports_usage` und
   `test_page_tokens_are_zero_when_the_endpoint_reports_no_usage` in Task 2.
5. **Einer Vorlage fehlen zwei Pflicht-Platzhalter.** Erwartung: Die Meldung nennt immer den
   ersten in der festen Reihenfolge des Laders, nie je nach Hash-Seed einen anderen. →
   `test_missing_placeholders_are_reported_in_the_given_order` in Task 3 (Mutation:
   `for name in sorted(required)` lässt ihn scheitern).

## Dateien

| Datei | Aufgabe |
|---|---|
| `spine/branches.py` (neu, aus `spine/sink/branches.py`) | `Branch`, `enumerate_branches`, `label_turn` (Task 1) |
| `spine/sink/__init__.py`, `render.py`, `runner.py`, `hindsight.py`, `radar.py`, `spine/delete.py` | Importe, Registry ohne verzögerten Import (Task 1) |
| `spine/enrich/llm.py` | `ask_json`, `LLMCallError`, `LLMTally`, `strict_object` (Task 2) |
| `spine/enrich/enricher.py` | Importe (Task 1), `_ask` über `ask_json` (Task 2), `load_prompt` (Task 3) |
| `spine/wiki/synth.py` | Kommentar (Task 1), `_ask` über `ask_json` (Task 2), `load_wiki_prompt` (Task 3) |
| `spine/enrich/schema.py`, `spine/wiki/pages.py`, `spine/sink/wiki.py` | `strict_object`, `LLMTally`, `or 0` (Task 2; `sink/wiki.py` auch Docstring in Task 1) |
| `spine/template.py` (neu) | `load_template`, `TemplateFileError` (Task 3) |
| `spine/wiki/chatfile.py`, `spine/wiki/pagefile.py`, `spine/enrich/__init__.py`, `spine/cli.py` | Lader, Fehlerklasse (Task 3) |
| `tests/test_imports.py` (neu) | Importgraph (Task 1, erweitert in Task 3) |
| `README.md`, `docs/architecture.md` | Docs (Tasks 1–3); `docs/extending.md` (Task 1), `docs/wiki.md` (Task 2) |

Mehrere Tasks fassen dieselben Dateien an: `enricher.py`, `synth.py`, `README.md` und
`docs/architecture.md` (alle drei), `tests/test_enrich_enricher.py` (alle drei),
`tests/test_wiki_synth.py` (2 und 3), `tests/test_imports.py` (1 und 3). Die Tasks laufen streng
nacheinander.

---

### Task 1: Kernmodul `spine/branches.py`, Importgraph ohne Kreis (R1)

**Files:**
- Move: `spine/sink/branches.py` → `spine/branches.py` (`git mv`), dazu `_LABEL` und `label_turn`
  aus `spine/sink/render.py`
- Modify: `spine/sink/render.py`, `spine/sink/__init__.py`, `spine/sink/runner.py`,
  `spine/sink/hindsight.py`, `spine/sink/radar.py`, `spine/delete.py`, `spine/enrich/enricher.py`
  (eine Importzeile), `spine/sink/wiki.py` (Docstring), `spine/wiki/__init__.py` (Docstring),
  `spine/wiki/synth.py` (Kommentar)
- Move: `tests/test_sink_branches.py` → `tests/test_branches.py` (`git mv`)
- Create: `tests/test_imports.py`
- Modify (Importe): `tests/test_cli.py`, `test_cli_approvals.py`, `test_enrich_enricher.py`,
  `test_ingest_chatgpt.py`, `test_ingest_claude_chat.py`, `test_ingest_claude_code.py`,
  `test_normalizer_claude_code.py`, `test_sink_hindsight.py`, `test_sink_radar.py`,
  `test_sink_render.py`, `test_sink_runner.py` (mit `test_sink_branches.py` zwölf Dateien, 18
  Zeilen)
- Docs: `README.md`, `docs/architecture.md`, `docs/extending.md`

**Interfaces:**
- Consumes: `spine.schema.Event`.
- Produces:
  - `spine.branches`: `Branch(fork_doc_id: str, turns: list[Event])` (frozen dataclass, wie
    bisher), `enumerate_branches(events: list[Event]) -> list[Branch]`,
    `label_turn(event: Event) -> str`. Modulkopf `# spine/branches.py` und ein Docstring: die
    Zweige eines Chats (Wurzel→Blatt, wachstumsstabile `fork_doc_id`) und ein Turn als Text des
    Transkripts; gelesen von den Sinks, der Anreicherung (unter `ENRICH_VERSION`) und
    `spine delete`.
  - `spine.sink.__all__ == ["AUTHOR_PROVIDERS", "SINK_BUILDERS", "CursorStore", "SinkDocument",
    "SinkRunner"]`; `SINK_BUILDERS["wiki"]` baut `WikiSink` ohne verzögerten Import.
  - `tests/test_imports.py`: die Fixture `loaded` (Modulname → sortierte Liste der geladenen
    `spine.*`-Module oder ein String mit dem Fehler); Task 3 hängt dort einen Test an.

- [ ] **Step 1: Die Ausgangszahl notieren, bevor irgendetwas geändert wird**

Run: `python3 -m pytest -q`
Expected: PASS, `N passed`. N ist die Zahl nach Stufe 1 und ihrer Fix-Welle (1164 bei b14d50e,
dazu die Tests der Fix-Welle); alle Zielzahlen dieses Plans rechnen von N aus.

- [ ] **Step 2: Eine `fork_doc_id` als Literal festhalten** (noch in `tests/test_sink_branches.py`,
  mit dessen `_linear`/`_ev`)

```python
def test_a_fork_doc_id_is_pinned():
    evs = _linear("Q1", "A1")
    fork = _ev("A1-fork", evs[0].id, role="assistant")
    assert [b.fork_doc_id for b in enumerate_branches(evs + [fork])] == [
        DOC, "perplexity:abc#b76a51d67bd9f97d"]
```

Run: `python3 -m pytest tests/test_sink_branches.py -q`
Expected: PASS (der Wert von heute). Mutation: in `enumerate_branches` `[:16]` → `[:15]`
→ FAIL; zurücknehmen.

- [ ] **Step 3: Den Test des Importgraphen schreiben** (`tests/test_imports.py`). Die Probe läuft
  in einem Subprozess und vergisst vor jedem Modul alles von spine:

```python
"""The import graph of spine has no cycle: the core modules import none of the packages, the
enrichment and the wiki never load the sinks, and every module can be imported first."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# In one fresh interpreter: for every module of spine, forget all of spine, import that module
# first, and note the spine modules it loaded (or why it failed).
_PROBE = """
import importlib, json, pkgutil, sys
import spine
loaded = {}
def broken(name):          # a package whose walk raised: report it, do not stop
    loaded[name] = f"{type(sys.exc_info()[1]).__name__}: {sys.exc_info()[1]}"
names = sorted(m.name for m in pkgutil.walk_packages(spine.__path__, "spine.", onerror=broken))
for name in names:
    for key in [k for k in sys.modules if k == "spine" or k.startswith("spine.")]:
        del sys.modules[key]
    try:
        importlib.import_module(name)
    except Exception as exc:
        loaded[name] = f"{type(exc).__name__}: {exc}"
    else:
        loaded[name] = sorted(k for k in sys.modules if k.startswith("spine."))
print(json.dumps(loaded))
"""


@pytest.fixture(scope="module")
def loaded() -> dict:
    out = subprocess.run([sys.executable, "-c", _PROBE], cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_every_module_imports_first(loaded):
    assert {name: why for name, why in loaded.items() if isinstance(why, str)} == {}


def test_the_enrichment_and_the_wiki_never_load_the_sinks(loaded):
    sinks = {name: [m for m in mods if m == "spine.sink" or m.startswith("spine.sink.")]
             for name, mods in loaded.items()
             if name.startswith(("spine.enrich", "spine.wiki")) and isinstance(mods, list)}
    assert {name: mods for name, mods in sinks.items() if mods} == {}


def test_branches_is_a_core_module(loaded):
    assert loaded["spine.branches"] == ["spine.branches", "spine.schema"]
```

- [ ] **Step 4: Run it to verify it fails**

Run: `python3 -m pytest tests/test_imports.py -q`
Expected: 2 FAIL: `test_the_enrichment_and_the_wiki_never_load_the_sinks` (17 Module unter
`spine.enrich`/`spine.wiki` laden `spine.sink`; `spine.enrich` allein neun davon) und
`test_branches_is_a_core_module`
(`KeyError: 'spine.branches'`). `test_every_module_imports_first` besteht schon heute (dank des
verzögerten Imports).

- [ ] **Step 5: Umziehen.** `git mv spine/sink/branches.py spine/branches.py`; `_LABEL` und
  `label_turn` (Text und Docstring wörtlich) aus `render.py` dorthin; `render.py` importiert
  `from spine.branches import Branch, label_turn` und verliert sein nun ungenutztes
  `from spine.schema import Event`. Jeder Importeur nimmt `spine.branches`
  (`grep -rn "spine.sink.branches\|import label_turn" spine tests`); im Enricher eine Zeile
  `from spine.branches import Branch, enumerate_branches, label_turn`. Importe im Rumpf einer
  Testfunktion bleiben, wo sie sind; nur der Pfad ändert sich (z. B. `test_sink_runner.py` in
  vier Tests, `test_cli.py`, `test_cli_approvals.py`, `test_normalizer_claude_code.py`).
  `git mv tests/test_sink_branches.py tests/test_branches.py`, Kopfkommentar anpassen;
  `test_label_turn_names_the_role` zieht aus `tests/test_sink_render.py` dorthin und nutzt das
  vorhandene `_ev(content, prev_id, role="user")` (es nimmt auch `role=None`; kein zweites `_ev`).

- [ ] **Step 6: `spine/sink/__init__.py` umschreiben:** `WikiSink`, `PageRules`, `Rules` oben
  importieren; im Docstring von `_build_wiki` den Satz „Imported here, not at the top: …“
  streichen; die Re-Exporte und `__all__` wie unter **Interfaces**.

- [ ] **Step 7: Die Importregeln streichen:** den letzten Absatz des Docstrings von
  `spine/sink/wiki.py` („spine.sink does not import this module …“), in
  `spine/wiki/__init__.py` alles ab „From spine.enrich this package imports submodules only“, in
  `spine/wiki/synth.py` den zweizeiligen Kommentar über `REPAIR` („The same text as the
  enrichment's repair round … does not import the enricher.“).

- [ ] **Step 8: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_imports.py tests/test_branches.py tests/test_sink_render.py tests/test_sink_runner.py tests/test_enrich_enricher.py -q`
Expected: PASS

- [ ] **Step 9: Mutation für den Import-Test:** in `spine/branches.py` unter
  `from spine.schema import Event` die Zeile `import spine.sink` einfügen.

Run: `python3 -m pytest tests/test_imports.py -q`
Expected: FAIL in `test_every_module_imports_first` („ImportError: cannot import name 'Branch'
from partially initialized module 'spine.branches'“, 14 Module) und in
`test_branches_is_a_core_module`. Zeile wieder entfernen.

- [ ] **Step 10: Docs**
  - `README.md`, Tabelle „Components“: eine Zeile `spine/branches.py` nach `spine/log.py`
    (`Branch` + `enumerate_branches`: a chat's tree as root→leaf branches with a growth-stable
    `fork_doc_id`; `label_turn`: one turn as the transcript shows it, read by the sinks and the
    enrichment alike, under `ENRICH_VERSION`). In der Zeile `spine/sink/` wird aus
    „`cursor.py`/`branches.py` = generic helpers“ „`cursor.py` = the sync cursor“, und
    „(the wiki builder imports `wiki.py` lazily)“ entfällt.
  - `docs/architecture.md`: den Satz „`spine/sink/__init__.py` imports `sink/wiki.py` lazily,
    inside the wiki builder: …“ ersetzen durch: The modules import without a cycle: `schema.py`,
    `log.py` and `branches.py` import none of `enrich/`, `wiki/` and `sink/`, and `enrich/` and
    `wiki/` never load `sink/` (`tests/test_imports.py`). (Genau diese drei nennen: `config.py`
    importiert `wiki/forge.py`, `delete.py` `enrich/store.py`.) Im Abschnitt
    „Branches & the fork-doc-id“ sagen, dass `enumerate_branches` und `label_turn` in
    `spine/branches.py` liegen; in Schritt 3 der Anreicherung „its turns labelled as the sink
    renders them“ → „its turns labelled by `label_turn`, as the sinks render them“.
  - `docs/extending.md`, Registry-Beispiel: den Kommentar „# imports spine.sink.wiki inside, to
    avoid an import cycle“ streichen; im Satz „The generic engine (`SinkRunner`, `cursor`,
    `branches`, `render`) …“ sagen, dass `branches` jetzt `spine/branches.py` ist.

- [ ] **Step 11: Nachsuchen**

Run: `grep -rn "spine.sink.branches\|sink.render import.*label_turn\|lazily\|submodules only" spine tests README.md docs/*.md`
Expected: keine Ausgabe.

- [ ] **Step 12: Run the whole suite**

Run: `python3 -m pytest -q`
Expected: PASS, `N+4 passed`

- [ ] **Step 13: Commit**

```bash
git add spine tests README.md docs/architecture.md docs/extending.md
git status --short     # nothing staged outside these paths, no untracked plan
git commit -m "refactor(spine): branches as a core module, an import graph without a cycle

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Ein LLM-Aufruf mit Reparatur-Runde (R2)

**Files:**
- Modify: `spine/enrich/llm.py`, `spine/enrich/enricher.py`, `spine/enrich/schema.py`,
  `spine/wiki/synth.py`, `spine/wiki/pages.py`, `spine/sink/wiki.py`
- Test: `tests/test_enrich_llm.py`, `tests/test_enrich_enricher.py`, `tests/test_wiki_synth.py`,
  `tests/test_wiki_split.py`, `tests/test_wiki_pages.py`, `tests/test_sink_wiki.py`
- Docs: `README.md`, `docs/architecture.md`

**Interfaces:**
- Consumes: Task 1 (kein Kreis: `spine/wiki` und `spine.enrich.schema` dürfen aus
  `spine.enrich.llm` importieren); `ChatClient`, `Completion` (`llm.py`).
- Produces (in `spine/enrich/llm.py`):
  - `MAX_ATTEMPTS = 2`, `REPAIR`, `LENGTH_ERROR` (Texte wörtlich aus dem Enricher), privat
    `_FENCE` und `_parse_reply(content: str) -> object` (wörtlich `_parse`).
  - `class LLMCallError(Exception)`: der Aufruf scheiterte, die Ausgabe wurde abgeschnitten oder
    die Antwort blieb nach der Reparatur-Runde ungültig; die Meldung ist der Grund.
  - `@dataclass class LLMTally`: `calls: int = 0`, `repairs: int = 0`,
    `input_tokens: int | None = None`, `output_tokens: int | None = None`;
    `count(reply: Completion) -> None` addiert wie heute `_Tally.count` (None bleibt None, bis eine
    Zahl kommt; danach zählt None als 0).
  - `strict_object(properties: dict) -> dict` (wörtlich `_object`).
  - `ask_json(client: ChatClient, messages: list[dict], response_format: dict,
    validate: Callable[[object], T], tally: LLMTally, *, what: str,
    repaired: list[str] | None = None) -> T`. Ablauf wörtlich wie `synth._ask` heute, mit
    `repaired` statt der lokalen Liste (None → eine neue) und `LLMCallError` statt `PageError`.
    Die Liste `messages` des Aufrufers bleibt unverändert.
- Produces (bei den Aufrufern):
  - `Enricher.enrich` legt je Chat `LLMTally()` und eine Liste `repaired` an;
    `Enricher._ask(self, tally: LLMTally, repaired: list[str], system: str, user: str) -> dict`
    ruft `ask_json(…, what="result", repaired=repaired)` und macht aus `LLMCallError`
    `EnrichError(str(exc), calls=tally.calls, input_tokens=tally.input_tokens,
    output_tokens=tally.output_tokens) from exc`. `EnrichOutcome.repair_errors = tuple(repaired)`.
    `EnrichOutcome`, `EnrichError` (mit `calls`) und `LLMTally.repairs` bleiben in Feldern und
    Bedeutung, wie sie sind; ob sie gemeldet oder gestrichen werden, entscheidet Stufe 4.
    `_Tally`, `_add`, `_parse`, `_FENCE`, `MAX_ATTEMPTS`, `REPAIR`, `LENGTH_ERROR` verlassen
    `enricher.py`.
  - `synth._ask` behält seine Signatur (`client, system, user, response_format, tally, validate,
    what`), ruft `ask_json` ohne `repaired` und macht aus `LLMCallError`
    `PageError(str(exc)) from exc`. `LLMTally`, `_object`, `_parse`, `_FENCE` und die Konstanten
    verlassen `synth.py`.
  - `PagesReport.tally: LLMTally` aus `spine.enrich.llm`; `spine/enrich/schema.py` nutzt
    `strict_object`.
  - `WikiSink.finish`, Details: `"page_input_tokens": tally.input_tokens or 0`,
    `"page_output_tokens": tally.output_tokens or 0`.

- [ ] **Step 1: Die zwei Eigenschaften festhalten, die das Zusammenlegen brechen könnte**
  (bestehen heute)

```python
# tests/test_wiki_synth.py
def test_a_page_failure_names_only_its_own_repairs():
    chats = [_chat("2026/c1", "2026-01-01", "x" * 40), _chat("2026/c2", "2026-02-01", "x" * 40)]
    bad = json.dumps(_page("2026/c2", "2026/zzz"))
    error = "state[0].sources: '2026/zzz' is not a source of this page"
    message, _, tally = _fold_error(["not json", json.dumps(_page("2026/c1")), bad, bad], chats,
                                    batch_tokens=20)
    assert message == f"invalid page after 2 attempts: {error} (repaired: {error})"
    assert (tally.calls, tally.repairs) == (4, 2)

# tests/test_sink_wiki.py (wie test_sync_writes_pages_index_year_lists_schema_files_and_commits;
# die Datei importiert aus spine.enrich.llm bisher nur FakeChatClient: Completion dazunehmen)
def test_page_tokens_are_zero_when_the_endpoint_reports_no_usage(wiki):
    ...  # FakeChatClient([Completion(page_reply(topic, ref), "stop", None, None)]), rules=PROMOTE
    details = wiki.runner.sync().finish_details
    assert (details["page_calls"], details["page_input_tokens"],
            details["page_output_tokens"]) == (1, 0, 0)
```

Run: `python3 -m pytest tests/test_wiki_synth.py tests/test_sink_wiki.py -q -k "own_repairs or no_usage"`
Expected: PASS

- [ ] **Step 2: Den Testsatz für `ask_json` schreiben** (`tests/test_enrich_llm.py`, Abschnitt
  `# --- ask_json: one call with a repair round ---`; `REPAIR` und `LENGTH_ERROR` als Literale im
  Test, wie bisher). Hilfen: `MESSAGES = [system, user]`, ein Prüfer `_needs_ok(data)`, der ein
  dict mit `"ok"` verlangt (sonst `ValueError("no ok")`), und `_ask(replies, repaired=None)`, das
  `(Ergebnis oder LLMCallError, client, tally)` liefert. Die Namen `_ok` (eine Antwort des
  Endpunkts) und `USER` gibt es in der Datei schon; nicht überschreiben.

```python
def test_ask_json_returns_what_validate_returns(): ...
    # 1 call with MESSAGES and the response_format; tally (1, 0)
def test_an_invalid_answer_gets_one_repair_round(): ...
    # ["not json", '{"ok": 1}']: 2nd call = MESSAGES + assistant "not json" + user REPAIR.format(
    # error="Expecting value: line 1 column 1 (char 0)"); tally (2, 1); repaired == [that error];
    # MESSAGES still has 2 entries
def test_an_answer_invalid_twice_names_the_last_error_and_the_repairs(): ...
    # str(err) == "invalid thing after 2 attempts: no ok (repaired: Expecting value: line 1 column 1 (char 0))"
def test_repairs_already_in_the_list_are_named_too(): ...
    # repaired=["earlier"] -> "(repaired: earlier | Expecting value: …)"; the list grows by one
def test_a_cut_off_answer_fails_without_a_repair(): ...
    # Completion(..., "length", 100, 8192): str(err) == LENGTH_ERROR; 1 call; tokens (100, 8192)
def test_a_failed_request_is_not_repeated(): ...
    # RuntimeError("LLM endpoint: HTTP 400: x") -> same text, err.__cause__ is it; TimeoutError() -> "TimeoutError";
    # 1 call, tokens (None, None)
@pytest.mark.parametrize("reply", [...])     # json-fence, bare-fence, whitespace-around-fence, no-fence
def test_fenced_json_is_accepted(reply): ...
def test_only_one_fence_is_removed(): ...
@pytest.mark.parametrize("reply", [HUGE_INT, DEEP])   # from test_enrich_enricher.py
def test_unparsable_json_counts_as_invalid(reply): ...
def test_tally_keeps_none_until_a_reply_reports_usage():
    tally = LLMTally()
    tally.count(Completion("", "stop", None, None))
    assert (tally.input_tokens, tally.output_tokens) == (None, None)
    tally.count(Completion("", "stop", None, 7))
    tally.count(Completion("", "stop", 50, None))
    assert (tally.input_tokens, tally.output_tokens) == (50, 7)
def test_strict_object_requires_every_key_and_no_other():
    assert strict_object({"a": {"type": "string"}}) == {
        "type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
        "additionalProperties": False}
```

- [ ] **Step 3: Run it to verify it fails**

Run: `python3 -m pytest tests/test_enrich_llm.py -q`
Expected: FAIL (`ImportError: cannot import name 'ask_json'`)

- [ ] **Step 4: Implement** `LLMCallError`, `LLMTally`, `strict_object`, `ask_json` und die
  Konstanten in `spine/enrich/llm.py` (Docstrings: was jedes ist; bei `ask_json` die Regel zu
  `repaired`). Der Modul-Docstring („The LLM seam of the enrichment: …“) sagt danach, dass die
  Wiki die Naht mitbenutzt und dass hier auch der JSON-Aufruf mit Reparatur-Runde (`ask_json`)
  liegt.

- [ ] **Step 5: Die Aufrufer umstellen** wie unter **Interfaces**: `enricher.py`, `schema.py`,
  `synth.py`, `pages.py`, `sink/wiki.py`. Keine ungenutzten Importe zurücklassen (`re`, `field`,
  `Completion` im Enricher; `Completion` in `synth.py`). Im Modul-Docstring von `synth.py` stimmt
  „the message layout, the repair round and the response schemas are mechanics and stay here“
  nicht mehr: Die Reparatur-Runde liegt in `spine.enrich.llm.ask_json`.

- [ ] **Step 6: Die doppelten Tests der Mechanik streichen, Importe nachziehen**
  - `tests/test_enrich_enricher.py`: streichen `test_invalid_json_is_repaired_once`,
    `test_too_long_integer_counts_as_invalid`, `test_too_deeply_nested_reply_counts_as_invalid`
    (`HUGE_INT`/`DEEP` ziehen nach `test_enrich_llm.py`), `test_fenced_json_is_accepted`,
    `test_only_one_fence_is_removed`, `test_usage_of_some_calls_is_summed_with_none_as_zero`.
    Bleiben (sie belegen das Verpacken und den Prüfer): `test_two_invalid_replies_raise_with_the_tokens_spent`,
    `test_unknown_area_counts_as_invalid`, `test_finish_reason_length_fails_without_retry`,
    `test_client_error_fails_without_retry`, `test_usage_none_everywhere_gives_none_tokens` und
    die Tests geteilter Chats. `MAX_ATTEMPTS` kommt aus `spine.enrich.llm`.
  - `tests/test_wiki_synth.py`: streichen `test_one_repair_can_save_the_batch`; die übrigen
    Reparatur- und Fehlertests bleiben. `LLMTally` kommt in `test_wiki_synth.py`,
    `test_wiki_split.py` und `test_wiki_pages.py` aus `spine.enrich.llm`.

- [ ] **Step 7: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_enrich_llm.py tests/test_enrich_enricher.py tests/test_enrich_runner.py tests/test_enrich_schema.py tests/test_wiki_synth.py tests/test_wiki_split.py tests/test_wiki_pages.py tests/test_sink_wiki.py tests/test_imports.py -q`
Expected: PASS

- [ ] **Step 8: Mutationen für die Tests aus Step 1**
  - In `synth._ask` eine Liste auf Modulebene als `repaired` übergeben →
    `test_a_page_failure_names_only_its_own_repairs` FAIL (die Meldung nennt auch
    „Expecting value …“). Zurücknehmen.
  - In `WikiSink.finish` `or 0` weglassen → `test_page_tokens_are_zero_when_the_endpoint_reports_no_usage`
    FAIL (`None`). Zurücknehmen.

- [ ] **Step 9: Docs**
  - `README.md`, Zeile `spine/enrich/`: `llm.py` nennt zusätzlich `ask_json` (one JSON call with
    one repair round, shared by the enrichment and the wiki's page and split calls) und
    `LLMTally`; Zeile `spine/wiki/`: `synth.py` „… through `enrich.llm.ask_json`“.
  - `docs/architecture.md`: in Schritt 3 der Anreicherung nach „gets exactly one repair round
    with the error“ den Ort nennen (`enrich/llm.py` `ask_json`; the wiki's page and split calls use
    the same round); im Absatz „`wiki/synth.py` makes the LLM calls …“ ebenso.
  - `docs/wiki.md`, Liste der Details: `page_input_tokens`/`page_output_tokens` zählen 0, wenn der
    Endpunkt keine Zahlen meldet.

- [ ] **Step 10: Run the whole suite**

Run: `python3 -m pytest -q`
Expected: PASS, etwa `N+11 passed` (15 neu in `test_enrich_llm.py`, 2 aus Step 1, 10 gestrichen)

- [ ] **Step 11: Commit**

```bash
git add spine tests README.md docs/architecture.md docs/wiki.md
git status --short     # nothing staged outside these paths, no untracked plan
git commit -m "refactor(llm): one JSON call with a repair round for enrichment and wiki

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Ein Lader für Vorlagen und Prompts (R6)

**Files:**
- Create: `spine/template.py`, `tests/test_template.py`
- Modify: `spine/enrich/enricher.py`, `spine/enrich/__init__.py`, `spine/wiki/synth.py`,
  `spine/wiki/chatfile.py`, `spine/wiki/pagefile.py`, `spine/cli.py`
- Test: `tests/test_imports.py`, `tests/test_enrich_enricher.py`, `tests/test_wiki_synth.py`,
  `tests/test_wiki_chatfile.py`, `tests/test_wiki_pagefile.py`
- Docs: `README.md`, `docs/architecture.md`

**Interfaces:**
- Consumes: Task 1 (`tests/test_imports.py`, Fixture `loaded`).
- Produces (in `spine/template.py`):
  - `class TemplateFileError(ValueError)`: ein Vorlagen- oder Prompt-Datei mit falschen
    Platzhaltern (nicht bei einer unlesbaren Datei).
  - `load_template(path, *, allowed: Sequence[str], required: Sequence[str] = (), hint: str,
    why: Mapping[str, str] | None = None) -> str`: liest UTF-8, prüft in dieser Reihenfolge und
    wirft `TemplateFileError` mit genau diesen Texten:
    1. `Template.is_valid()` falsch → `f"{path}: invalid placeholder (use {hint}; $$ for a literal $)"`;
    2. Bezeichner außerhalb `allowed` → `f"{path}: unknown placeholder(s): {names}; allowed: {erlaubt}"`
       (`names`: die unbekannten als `$name`, sortiert, mit `, `; `erlaubt`: `allowed` als
       `$name` in der gegebenen Reihenfolge);
    3. der erste Name aus `required` (gegebene Reihenfolge), der nicht vorkommt →
       `f"{path}: ${name} is missing"`, mit `f" ({why[name]})"`, wenn `why` ihn nennt.
    Gibt den Text zurück, wie er in der Datei steht. `OSError` und `UnicodeDecodeError` gehen
    unverändert durch.
- Produces (die Lader, Signaturen unverändert, je ein `return load_template(…)`):
  - `load_prompt`: `allowed=("areas", "language", "topics")`, `hint="$language, $areas, $topics"`,
    `required=[name for name in _REQUIRED_WHY if name in required]`, `why=_REQUIRED_WHY`.
  - `load_wiki_prompt`: `allowed=("language",)`, `hint="$language"`,
    `required=("language",) if "language" in required else ()`,
    `why={"language": "the model must know the language of the page"}`.
  - `load_chat_template`: `allowed=_PLACEHOLDERS`, `required=("summary",)`,
    `hint="$summary, $title, …"`.
  - `load_page_template`: `allowed=_PLACEHOLDERS`, `required=_REQUIRED`,
    `hint="$overview, $state, …"`.
  - `PromptError`, `PromptFileError`, `ChatTemplateError`, `PageTemplateError` gibt es nicht mehr;
    `spine.enrich` exportiert `PromptError` nicht mehr. Die Docstrings der Lader nennen
    `TemplateFileError`.
  - `cli._prepare_wiki`: Zeilen `(what, path, shipped, load, attr)`, `except TemplateFileError`;
    `cli._enrich_setup`: `except TemplateFileError`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_template.py
def test_returns_the_text_as_written(tmp_path): ...
    # "${a} costs $$5 {x}" with allowed=("a",) comes back unchanged
@pytest.mark.parametrize("text", ["$a costs $5", "$a, then a lone $", "${a", "$a and ${ a }"])
def test_an_invalid_placeholder_names_the_hint(tmp_path, text): ...
    # == f"{p}: invalid placeholder (use $a, …; $$ for a literal $)"
def test_unknown_placeholders_are_sorted_the_allowed_listed_in_order(tmp_path): ...
    # allowed=("b", "a"), "$a $zed $Y" -> f"{p}: unknown placeholder(s): $Y, $zed; allowed: $b, $a"
def test_missing_placeholders_are_reported_in_the_given_order(tmp_path): ...
    # "none" with required=("topics", "areas") -> f"{p}: $topics is missing";
    # "$topics; $$areas" with why={"areas": "see the list"} -> f"{p}: $areas is missing (see the list)"
def test_placeholders_not_required_may_be_left_out(tmp_path): ...
def test_an_unreadable_file_raises_as_is(tmp_path): ...      # FileNotFoundError, UnicodeDecodeError (latin-1)
def test_template_file_error_is_a_value_error(): ...

# tests/test_imports.py
def test_template_is_a_core_module(loaded):
    assert loaded["spine.template"] == ["spine.template"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest tests/test_template.py tests/test_imports.py -q`
Expected: FAIL (`ModuleNotFoundError: No module named 'spine.template'`; `KeyError: 'spine.template'`)

- [ ] **Step 3: Implement** `spine/template.py`.

- [ ] **Step 4: Die vier Lader, `spine/enrich/__init__.py` und die CLI umstellen** wie unter
  **Interfaces**. In `enricher.py` wird `_PLACEHOLDERS` das Tupel `("areas", "language", "topics")`,
  in `synth.py` `("language",)`.

- [ ] **Step 5: Tests nachziehen.** Die vier Fehlerklassen werden in
  `tests/test_enrich_enricher.py`, `test_wiki_synth.py`, `test_wiki_chatfile.py`,
  `test_wiki_pagefile.py` zu `TemplateFileError` (aus `spine.template`). Was jetzt
  `test_template.py` prüft, fällt im Enricher weg: `test_language_is_optional_and_braced_form_works`,
  `test_unreadable_prompt_file_raises_as_is` und drei der vier Fälle von
  `test_invalid_placeholder_is_an_error` (bleibt: `dollar-digit`, er hält den Hinweis fest).
  In `test_wiki_synth.py::test_page_prompt_placeholders` fällt die Zeile `assert
  issubclass(PromptFileError, ValueError)` weg (das prüft jetzt
  `test_template_file_error_is_a_value_error`). Die übrigen Tests der Lader halten ihre
  Meldungen fest und bleiben.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python3 -m pytest tests/test_template.py tests/test_imports.py tests/test_enrich_enricher.py tests/test_wiki_synth.py tests/test_wiki_split.py tests/test_wiki_chatfile.py tests/test_wiki_pagefile.py tests/test_cli_enrich.py -q`
Expected: PASS. Dazu `python3 -m pytest tests/test_cli.py -q -k "template or prompt"`: PASS
(die Meldungen der CLI sind unverändert).
Mutation: in `load_template` `for name in sorted(required)` →
`test_missing_placeholders_are_reported_in_the_given_order` FAIL (`$areas` statt `$topics`);
zurücknehmen.

- [ ] **Step 7: Nachsuchen**

Run: `grep -rn "PromptError\|PromptFileError\|ChatTemplateError\|PageTemplateError" spine tests README.md docs/*.md`
Expected: keine Ausgabe.

- [ ] **Step 8: Docs**
  - `README.md`, Tabelle „Components“: eine Zeile `spine/template.py` nach `spine/branches.py`
    (`load_template` + `TemplateFileError`: reads a template or prompt file (UTF-8) and checks its
    `string.Template` placeholders; the enrichment's prompts and the wiki's prompts and templates
    load through it).
  - `docs/architecture.md`: in den Satz über die Kernmodule aus Task 1 `template.py`
    aufnehmen.

- [ ] **Step 9: Run the whole suite**

Run: `python3 -m pytest -q`
Expected: PASS, etwa `N+17 passed` (11 neu, 5 gestrichen)

- [ ] **Step 10: Commit**

```bash
git add spine tests README.md docs/architecture.md
git status --short     # nothing staged outside these paths, no untracked plan
git commit -m "refactor(spine): one loader for template and prompt files

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
