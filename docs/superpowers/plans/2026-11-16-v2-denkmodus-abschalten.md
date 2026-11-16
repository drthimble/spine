# Denkmodus automatisch abschalten (Umsetzungsplan, Befund 32)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** „Prüfen“ beim Sprachmodell erkennt per Testfrage, ob das Modell erst denkt, findet einen
Weg, das abzuschalten, und die App trägt ihn in die `spine.toml` ein. Wirkt keiner, erhöht sie
`max_output_tokens`.

**Architecture:**
- **Kern:** Ein neues Modul `spine/enrich/thinking.py` hält die Liste der Wege (eine Datei), das
  Verschmelzen und die Testfrage. `spine check --enrich` ruft es nach der GET-Anfrage auf und gibt
  das Ergebnis als Zeile aus, dazu eine maschinenlesbare Zeile.
- **App:** Der Prüf-Job des Sprachmodells liest diese Zeile nach dem Schritt und schreibt die
  `spine.toml`. Das Speichern der Karte startet den Prüf-Job von selbst, wenn das Modell neu ist
  oder wechselt.

**Tech Stack:** Python ≥ 3.11 (Kern stdlib-only), Flask, tomlkit (nur App), pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-denkmodus-abschalten-design.md`

## Global Constraints

- Kern `spine/` bleibt stdlib-only und schreibt die `spine.toml` nie. Nur die App schreibt sie,
  über `spine_app/config_edit.edit_config`.
- Die App handelt über die CLI als Kindprozess. Die Testfragen schickt der Kern.
- Nie ein Schlüssel in einer Ausgabe, im Log, auf der Seite oder in der Datei der Wege. Die
  maschinenlesbare Zeile enthält nur Modell, Weg und Werte.
- `max_output_tokens` wird nie gesenkt und von selbst höchstens auf `16384` erhöht.
- `extra_body` wird tief verschmolzen: Ein Weg ergänzt vorhandene Tabellen, seine Blätter gewinnen,
  andere Schlüssel bleiben.
- Als „Weg wirkt nicht“ gilt nur HTTP 400 oder 422. Zeitüberschreitung, 429 und 5xx beenden das
  Prüfen als `fail`, und nichts wird geschrieben.
- Kern-Texte englisch, Oberfläche deutsch, Doku englisch.
- Pre-v1: Ausgaben dürfen sich ändern; Tests, die alte Ausgaben prüfen, werden angepasst.
- Tests: `python3 -m pytest -q` (Kern) und `uv run --extra app --with pytest python -m pytest -q`
  (App), beide grün, ohne Warnungen.
- Commits mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Ein Server lehnt einen Weg mit HTTP 400 ab:** Der nächste Weg folgt, kein `fail` (Task 2:
   `test_a_refused_way_is_skipped`).
2. **429, 5xx oder Zeitüberschreitung mitten in den Wegen:** `fail` mit Grund, keine
   maschinenlesbare Zeile, nichts geschrieben (Task 2: `test_a_server_error_ends_the_probe`;
   Task 3: `test_no_line_writes_nothing`).
3. **Von Hand gesetzte Schlüssel in `extra_body`:** Sie überleben das Eintragen eines Wegs und den
   Wechsel des Modells (Task 1: `test_merged_is_deep`, `test_strip_ways_keeps_other_keys`;
   Task 4: `test_model_change_strips_only_ways`).
4. **Das Modell wechselt zwischen Prüfen und Schreiben:** Nichts wird geschrieben (Task 3:
   `test_a_changed_model_is_not_written`).
5. **Der Text der Prüfung löst nicht den Hinweis zum Abschneiden aus.** Sie darf
   `raise [enrich] max_output_tokens` nicht enthalten, sonst zeigte das Panel „auf Prüfen drücken“
   nach dem Prüfen (Task 2: `test_check_texts_avoid_the_length_marker`).

---

### Task 1: Antwort mit Denk-Merkmalen und die Bausteine der Wege (Kern)

**Files:**
- Modify: `spine/enrich/llm.py` (`Completion`, `OpenAIChatClient._post`, `.complete`)
- Create: `spine/enrich/thinking.py`, `spine/enrich/thinking_off.json`
- Modify: `pyproject.toml` (package-data `"spine.enrich" = ["prompts/*.md", "thinking_off.json"]`)
- Modify: `spine/config.py` (`EnrichConfig.thinking_off: str | None = None`, erlaubter Schlüssel,
  verankert wie `prompt`)
- Test: `tests/test_enrich_llm.py`, `tests/test_enrich_thinking.py` (neu), `tests/test_config.py`

**Interfaces:**
- Produces in `llm.py`:
  - `Completion.thinking: bool = False`. Wahr, wenn eines gilt: `message.reasoning_content` oder
    `message.reasoning` ist ein nicht leerer Text,
    `usage.completion_tokens_details.reasoning_tokens` ist größer als 0, oder `content` beginnt
    (nach Leerraum) mit `<think>`.
  - `class EndpointError(RuntimeError)` mit `status: int`. `_post` wirft sie statt der bisherigen
    `RuntimeError`, mit unverändertem Text (`LLM endpoint: HTTP {code}: …`).
- Produces in `thinking.py`:
  - `@dataclass(frozen=True) class ThinkingWay: name: str; extra_body: dict`
  - `DEFAULT_WAYS = Path(__file__).with_name("thinking_off.json")`
  - `load_ways(path: Path | None) -> list[ThinkingWay]`: `None` lädt `DEFAULT_WAYS`. Format: eine
    JSON-Liste von `{"name": str, "extra_body": object}`. Eine unlesbare oder falsch geformte
    Datei wirft `ValueError` mit Pfad und Grund.
  - `merged(base: dict, piece: dict) -> dict`: tief, gibt eine neue Tabelle zurück, `base` bleibt
    unverändert.
  - `strip_ways(extra_body: dict, ways: list[ThinkingWay]) -> dict`: ohne jedes Blatt, das ein
    Weg mit genau diesem Wert setzt; leer gewordene Tabellen fallen weg.
  - `holds_way(extra_body: dict, ways: list[ThinkingWay]) -> str | None`: der Name des ersten
    Wegs, dessen Blätter alle mit gleichem Wert vorhanden sind.
  - `toml_inline(table: dict) -> str`: Inline-Tabelle für str, bool, int, float, verschachtelte
    Tabellen und Listen. Schlüssel nur aus `[A-Za-z0-9_-]` bleiben ohne Anführungszeichen.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_enrich_llm.py
@pytest.mark.parametrize("message, usage, expected", [
    ({"content": "OK"}, {}, False),
    ({"content": "OK", "reasoning_content": "hm"}, {}, True),
    ({"content": "OK", "reasoning": "hm"}, {}, True),
    ({"content": "OK"}, {"completion_tokens_details": {"reasoning_tokens": 12}}, True),
    ({"content": "  <think>x</think>OK"}, {}, True),
    ({"content": "OK", "reasoning_content": ""}, {"completion_tokens_details": {"reasoning_tokens": 0}}, False),
])
def test_completion_tells_thinking(message, usage, expected): ...

def test_an_http_error_is_an_endpoint_error_with_its_status(): ...   # status 400, message unchanged

# tests/test_enrich_thinking.py
def test_shipped_ways_load(): ...          # non-empty, first is chat_template_kwargs.enable_thinking
def test_a_bad_ways_file_names_path_and_reason(tmp_path): ...
def test_merged_is_deep():
    assert merged({"chat_template_kwargs": {"a": 1}, "top_k": 5},
                  {"chat_template_kwargs": {"enable_thinking": False}}) == \
        {"chat_template_kwargs": {"a": 1, "enable_thinking": False}, "top_k": 5}
def test_strip_ways_keeps_other_keys():
    ways = load_ways(None)
    assert strip_ways({"chat_template_kwargs": {"enable_thinking": False, "a": 1}, "top_k": 5},
                      ways) == {"chat_template_kwargs": {"a": 1}, "top_k": 5}
    assert strip_ways({"chat_template_kwargs": {"enable_thinking": True}}, ways) == \
        {"chat_template_kwargs": {"enable_thinking": True}}          # other value: not a way
def test_holds_way(): ...
def test_toml_inline():
    assert toml_inline({"chat_template_kwargs": {"enable_thinking": False}}) == \
        "{ chat_template_kwargs = { enable_thinking = false } }"
```

`tests/test_config.py`: `thinking_off` wird gelesen und verankert wie `prompt`; ein Wert, der
kein Text ist, ist ein `ConfigError`.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_enrich_llm.py tests/test_enrich_thinking.py tests/test_config.py -k "thinking or endpoint_error or merged or strip or holds or toml_inline or ways"`
Expected: FAIL (ImportError / AttributeError).

- [ ] **Step 3: Implement**

- **Wege prüfen:** Die erste Fassung von `thinking_off.json` steht in der Spec, Abschnitt
  „Kern: die Wege“. Prüfe jeden Weg gegen die aktuelle Doku des jeweiligen Servers, also vLLM,
  SGLang, LiteLLM, OpenAI und Ollama. Nenne die Quellen im Bericht. Ein Weg, der sich nicht
  belegen lässt, kommt nicht hinein.
- **Namen:** Der `name` eines Wegs ist der Pfad seines Blatts, etwa
  `chat_template_kwargs.enable_thinking` oder `reasoning_effort=none`.

- [ ] **Step 4: Run the tests, then the core suite**

Run: `python3 -m pytest -q` — Expected: grün.

- [ ] **Step 5: Commit** — `feat(core): thinking signals of an answer and the ways to turn thinking off`

### Task 2: Die Testfrage in `spine check --enrich` (Kern)

**Files:**
- Modify: `spine/enrich/thinking.py` (Testfrage), `spine/wiring.py` (`keyed_enrich`),
  `spine/check.py` (`CheckResult.data`, `_check_enrich`), `spine/cli.py` (`_cmd_check`),
  `spine/enrich/llm.py` (`LENGTH_ERROR`)
- Modify: `docs/enrichment.md` (Abschnitt „Thinking models“), `spine.toml.example`
  (`thinking_off`)
- Test: `tests/test_enrich_thinking.py`, `tests/test_check.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: Task 1 (`Completion.thinking`, `EndpointError`, `load_ways`, `merged`,
  `toml_inline`).
- Produces in `thinking.py`:
  - Konstanten `TEST_PROMPT = "Reply with the word OK only."`, `TEST_MAX_TOKENS = 64`,
    `TEST_TIMEOUT = 60.0`, `RAISE_TO = 16384`.
  - `THINKING_LINE = "thinking-setting: "`, mit dem Kommentar, dass die App diese Zeile liest.
  - `@dataclass(frozen=True) class ThinkingFinding: kind: str; way: str | None = None;
    extra_body: dict | None = None; max_output_tokens: int | None = None`.
    `kind` ist einer von `"direct"`, `"off"` (`way` und das ganze verschmolzene `extra_body`),
    `"raise"` (`max_output_tokens = RAISE_TO`) oder `"stuck"`.
  - `probe_thinking(enrich: EnrichConfig, ways: list[ThinkingWay], build: Callable[[EnrichConfig],
    ChatClient]) -> ThinkingFinding`. `build` ist ein Pflichtparameter: `check.py` übergibt
    `wiring.build_llm_client`. Ein Import von `wiring` in `thinking.py` gäbe einen Kreis.
    `enrich` trägt den gelesenen `api_key`. Jede Testfrage baut den Client aus
    `replace(enrich, extra_body=…, max_output_tokens=TEST_MAX_TOKENS, timeout=TEST_TIMEOUT)` und
    schickt `[{"role": "user", "content": TEST_PROMPT}]` ohne `response_format`.
  - Zuerst das konfigurierte `extra_body`, dann `merged(extra_body, way.extra_body)` für jeden
    Weg. „Direkt“ heißt `finish_reason == "stop"`, `content` nicht leer und `not thinking`.
  - Lehnt der Server das konfigurierte `extra_body` mit 400 oder 422 ab, wirft der Probe eine
    `ProbeError("the endpoint refused a test request (HTTP <code>)")`. Bei einem Weg geht es
    weiter mit dem nächsten. Jede andere `EndpointError`, eine Zeitüberschreitung oder ein
    Verbindungsfehler wird zu einer `ProbeError` mit dem Grund, ohne URL und ohne Schlüssel.
- Produces in `wiring.py`: `keyed_enrich(enrich) -> tuple[EnrichConfig | None, str | None]`, also
  `enrich` mit gelesenem `api_key` oder die Meldung, wie `llm_client` sie heute gibt. `llm_client`
  benutzt es.
- Produces in `check.py`: `CheckResult.data: dict | None = None`.
- **Was `_check_enrich` macht:** Auf ein GET-Ergebnis, das keine `Notice` ist, folgt
  `probe_thinking` mit `load_ways(<thinking_off oder None>)`. Danach ist die Zeile eine von diesen:
  - `ok`, `"<GET-Befund>; answers directly"`
  - `warn`, `"<GET-Befund>; thinks first; turn it off with [enrich] extra_body = <toml_inline(ganzes extra_body)>"`,
    mit `data = {"model": m, "way": name, "extra_body": <nur das Stück des Wegs>}`
  - `warn`, `"<GET-Befund>; thinks first and no known way turns it off; set [enrich] max_output_tokens = 16384"`,
    mit `data = {"model": m, "max_output_tokens": 16384}`
  - `warn`, `"<GET-Befund>; thinks first and no known way turns it off"` (Wert schon ≥ 16384, kein
    `data`)
  - `fail` mit dem Grund der `ProbeError`.

  Nach einer `Notice` bleibt es bei der `warn`-Zeile ohne Testfrage. Ist die Datei der Wege
  unlesbar, ist das `fail` mit dem Grund aus `load_ways`.
- Produces in `cli.py`: Nach einer Ergebniszeile mit `data` druckt `_cmd_check` eine Zeile
  `THINKING_LINE + json.dumps(data, ensure_ascii=False, separators=(",", ":"))`.
- **`LENGTH_ERROR`** lautet neu: `output cut off at max_output_tokens{limit}: run spine check
  --enrich (it finds what turns the model's thinking off, or says what is left), or raise
  [enrich] max_output_tokens`. Das Merkmal `raise [enrich] max_output_tokens` bleibt drin.

- [ ] **Step 1: Write the failing tests**

Ein Test-Builder baut `OpenAIChatClient` mit einem `transport`, der auf das gesendete Payload
reagiert. Mit `chat_template_kwargs.enable_thinking == False` kommt
`{"choices":[{"message":{"content":"OK"},"finish_reason":"stop"}]}`. Sonst antwortet er denkend
(`content` None, `finish_reason` `"length"`) oder wirft `EndpointError` mit gegebenem Status.

```python
def test_a_direct_model_needs_nothing(): ...                 # kind "direct", one request
def test_the_first_working_way_is_found():
    f = probe_thinking(cfg, load_ways(None), build)
    assert (f.kind, f.way) == ("off", "chat_template_kwargs.enable_thinking")
    assert f.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
def test_a_refused_way_is_skipped(): ...                      # way 1 -> 400, way 2 works -> "off", way 2
def test_a_server_error_ends_the_probe(): ...                 # way 1 -> 503 -> ProbeError, no finding
def test_a_refused_configured_body_is_an_error(): ...         # first request -> 400 -> ProbeError "refused a test request (HTTP 400)"
def test_nothing_works_recommends_16384(): ...                # max_output_tokens 8192 -> "raise", 16384
def test_nothing_works_with_16384_is_stuck(): ...             # max_output_tokens 16384 -> "stuck"
def test_hand_set_keys_stay_in_the_found_body(): ...          # extra_body {"top_k": 5} stays in f.extra_body
def test_the_key_never_reaches_a_message(): ...               # api_key "sekret-123" not in any ProbeError text
```

`tests/test_check.py`: Es gibt je einen Test für jede der fünf Zeilen oben, auch für `data`.
Dazu kommt `test_check_texts_avoid_the_length_marker`: Kein Text einer Prüfzeile enthält
`raise [enrich] max_output_tokens`. `tests/test_cli.py` prüft die Zeile `thinking-setting: {…}`
nach der Zeile des Ergebnisses. Die bestehenden Tests der `[enrich]`-Prüfung werden angepasst.

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest -q tests/test_enrich_thinking.py tests/test_check.py tests/test_cli.py -k "probe or way or thinking or enrich"`
Expected: FAIL.

- [ ] **Step 3: Implement** (die Interfaces oben)

- [ ] **Step 4: Run the core suite** — `python3 -m pytest -q`, grün.

- [ ] **Step 5: Docs**

- `docs/enrichment.md`, „Thinking models“: Die Testfrage von `spine check --enrich`, die fünf
  Zeilen, die Liste der Wege, `thinking_off` für eine eigene Liste und die Grenze 16384. Der Weg
  von Hand bleibt beschrieben.
- Ein Wechsel des Modells im Terminal: Die alte Zeile nimmt man selbst heraus.
- Ein bewusst eingeschaltetes Denken: Dann nicht auf Prüfen drücken.
- `spine.toml.example`: `thinking_off` auskommentiert mit einem Satz.

- [ ] **Step 6: Commit** — `feat(core): spine check --enrich asks a test question and finds the way to turn thinking off`

### Task 3: Der Prüf-Job trägt das Ergebnis ein (App)

**Files:**
- Modify: `spine_app/actions.py` (`Job.note`)
- Create: `spine_app/thinking.py`
- Modify: `spine_app/web/settings_routes.py` (Route `check` für `enrich`),
  `spine_app/web/routes.py` (`RUN_HINTS`)
- Test: `tests/test_app_thinking.py` (neu), `tests/test_app_actions.py`, `tests/test_app_web.py`

**Interfaces:**
- Consumes: Task 1 (`merged`), Task 2 (`THINKING_LINE`, Form von `data`).
- Produces in `actions.py`: `Job.note(line: str) -> None`. Eine Zeile der App selbst, zwischen
  zwei Schritten, in den Puffer und ans Ende der Log-Datei (`log_path`, angehängt).
- Produces in `spine_app/thinking.py`:
  - Die englischen Notiz-Zeilen sind Konstanten und Schlüssel für `RUN_HINTS`:
    - `NOTE_OFF = "spine-app: wrote [enrich] extra_body to spine.toml"`
    - `NOTE_RAISED = "spine-app: raised [enrich] max_output_tokens to 16384 in spine.toml"`
    - `NOTE_HELD = "spine-app: spine.toml holds it already"`
    - `NOTE_MODEL_CHANGED = "spine-app: not written, the model changed since the check"`
    - `NOTE_NOT_WRITTEN = "spine-app: spine.toml could not be written: "` (+ Grund)
  - `apply_thinking(config_path: Path, lines: list[str]) -> str | None`: die letzte Zeile mit
    `THINKING_LINE`. Ist das Modell noch das in `[enrich] model`, gilt:
    - Ein `extra_body`-Stück wird in das vorhandene `extra_body` verschmolzen.
    - Ein `max_output_tokens` wird nur dann eingetragen, wenn der eingetragene Wert kleiner ist.
    Geschrieben wird über `edit_config`. Die Rückgabe ist eine der Notiz-Zeilen, `None` ohne
    Zeile. Wirft nichts, auch nicht bei unlesbarem JSON: Das ist `None` mit einer Warnung im
    App-Log.
  - `check_enrich_plan(config_path: Path) -> Plan`: Schritt `("check", "--enrich")`. Danach ruft
    der Plan `apply_thinking(config_path, job.tail(<alle>))` und `job.note(<Notiz>)`, dann
    `None`.
- Die Route `check("enrich")` startet `runner.start(title, check_enrich_plan(config_path))`
  statt `start_command`.
- **`RUN_HINTS`, mit deutschen Hinweisen:**
  - `NOTE_OFF`: „Der Denkmodus ist abgeschaltet; die Einstellung steht in der spine.toml unter
    [enrich] extra_body.“
  - `NOTE_RAISED`: „Der Denkmodus lässt sich nicht abschalten; max_output_tokens steht jetzt auf
    16384.“
  - `"; answers directly"`: „Das Modell antwortet direkt; nichts zu ändern.“
  - `"no known way turns it off"`: „Das Modell denkt und lässt sich nicht abschalten; die Hilfe
    beim Sprachmodell nennt, was bleibt.“ Es steht nicht neben `NOTE_RAISED`.
  - `NOTE_MODEL_CHANGED`: „Nicht eingetragen: Das Modell wurde inzwischen geändert; noch einmal
    prüfen.“
  - Der Hinweis zum Abschneiden (`raise [enrich] max_output_tokens`) lautet neu: „Das
    Sprachmodell hat Antworten abgeschnitten, vermutlich denkt es erst. Beim Sprachmodell auf
    „Prüfen“ drücken: Das schaltet den Denkmodus ab oder erhöht die Ausgabegrenze.“

- [ ] **Step 1: Write the failing tests**

```python
LINE = 'thinking-setting: {"model":"m","way":"chat_template_kwargs.enable_thinking",' \
       '"extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}'
def test_the_way_is_merged_into_spine_toml(tmp_path): ...     # [enrich] extra_body = { top_k = 5 } keeps top_k, gains chat_template_kwargs; comments kept; returns NOTE_OFF
def test_a_raise_only_raises(tmp_path): ...                   # 8192 -> 16384 (NOTE_RAISED); 32768 stays (NOTE_HELD)
def test_held_already_writes_nothing(tmp_path): ...           # file bytes unchanged, NOTE_HELD
def test_a_changed_model_is_not_written(tmp_path): ...        # data model "m", spine.toml model "n" -> NOTE_MODEL_CHANGED, bytes unchanged
def test_no_line_writes_nothing(tmp_path): ...                # lines of a fail -> None, bytes unchanged
def test_the_plan_runs_check_then_notes(tmp_path): ...        # with tests/app_fake_spine.py printing LINE: job output ends with NOTE_OFF, spine.toml written
```

`tests/test_app_web.py`: `run_hints` für jede neue Notiz; die Prüfzeile mit `answers directly`
gibt nur ihren Hinweis, nicht den zum Abschneiden.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra app --with pytest python -m pytest -q tests/test_app_thinking.py tests/test_app_actions.py tests/test_app_web.py -k "thinking or note or hint"`
Expected: FAIL.

- [ ] **Step 3: Implement** (die Interfaces oben). Ob `tests/app_fake_spine.py` die Zeile
  ausgeben kann, prüfe vorher: Er braucht eventuell einen Schalter über eine Umgebungsvariable,
  wie es die Datei für andere Ausgaben schon tut.

- [ ] **Step 4: Run the app suite** — grün.

- [ ] **Step 5: Commit** — `feat(app): the language model's check writes the way to turn thinking off into spine.toml`

### Task 4: Von selbst beim Einrichten, Wechsel des Modells, Zeile Stand (App)

**Files:**
- Modify: `spine_app/web/settings_routes.py` (`save_enrich`, Bestätigungen),
  `spine_app/queries/settings.py` (`EnrichForm.thinking_off`),
  `spine_app/web/templates/settings.html` (`enrich_state`, Hilfe der Karte)
- Modify: `docs/app.md`, `docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md`
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: Task 1 (`load_ways`, `strip_ways`, `holds_way`), Task 3 (`check_enrich_plan`).
- **`save_enrich`:** In `change(doc)` merkt sich der Code, ob `[enrich]` neu ist oder ob sich
  `base_url` oder `model` ändern. Dann:
  - **Wechsel:** Aus `extra_body` kommen die Wege heraus, mit
    `strip_ways(<extra_body als dict>, load_ways(<thinking_off der Datei oder None>))`. Wird
    `extra_body` dabei leer, entfällt der Schlüssel.
  - **Nach dem Speichern, bei neuem oder gewechseltem Modell:** Die App startet
    `check_enrich_plan` und leitet mit der Bestätigung `checking` weiter: „Gespeichert. Das
    Sprachmodell wird jetzt geprüft.“ Ist der Runner `Busy`, kommt die Bestätigung `unchecked`:
    „Gespeichert. Das Prüfen läuft nicht von selbst, weil gerade ein Lauf läuft; drück später
    auf Prüfen.“
  - **Ohne Wechsel** bleibt es bei „Gespeichert.“
- `EnrichForm.thinking_off: bool`: `holds_way(extra_body, load_ways(...))` ist nicht `None`. Eine
  unlesbare Datei der Wege gibt `False`. Steht in `[enrich]` ein `thinking_off`, liest die App
  den Pfad relativ zum Ordner der `spine.toml`, wie der Kern ihn verankert.
- In der Zeile Stand der Karte steht dann „ · Denkmodus aus“ hinter dem Modell. Die Hilfe der
  Karte ersetzt den Absatz zum Abschneiden: Prüfen stellt den Denkmodus ab oder erhöht die
  Ausgabegrenze. Prüfen läuft von selbst, wenn man ein Modell einrichtet oder wechselt. Wer das
  Denken will, drückt nicht auf Prüfen. Ein neues Modell bekommt seine eigene Einstellung.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_new_model_starts_the_check(client, inst): ...         # first save -> a job "Prüfen: Sprachmodell" runs, note "checking"
def test_a_language_change_starts_no_check(client, inst): ...     # second save, only language -> no new job, "Gespeichert."
def test_a_busy_runner_says_unchecked(client, inst): ...          # running job -> note "unchecked"
def test_model_change_strips_only_ways(client, inst): ...         # extra_body {chat_template_kwargs={enable_thinking=false, a=1}, top_k=5} + model change -> {chat_template_kwargs={a=1}, top_k=5}
def test_same_model_keeps_the_way(client, inst): ...              # language-only save keeps enable_thinking=false
def test_state_line_says_denkmodus_aus(client, inst): ...         # extra_body with the way -> "Denkmodus aus" in the folded state
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --extra app --with pytest python -m pytest -q tests/test_app_settings_web.py -k "check or strips or way or denkmodus or unchecked"`
Expected: FAIL.

- [ ] **Step 3: Implement** (die Interfaces oben)

- [ ] **Step 4: Run both suites** — Kern und App grün.

- [ ] **Step 5: Docs, Befund, commit**

- `docs/app.md`, Karte Sprachmodell: Prüfen mit Testfrage, das Eintragen, von selbst beim
  Einrichten oder Wechseln, „Denkmodus aus“, und der neue Hinweis nach einem Lauf.
- Befundliste: Befund 32 auf **[behoben]**, mit einem Satz zur Lösung.

Commit: `feat(app): a new or changed language model is checked by itself; the card says when thinking is off`

## Nach den Tasks

Die echte Prüfung gegen deinen Endpunkt (ExampleLLM) geht nur mit deinem Schlüssel. Sie läuft
erst nach deinem OK, im Terminal mit `spine check --enrich --config <Instanz>` oder in der
aktualisierten App mit „Prüfen“. Der Schlüssel wird dabei nie ausgegeben.
