# Lauf-Fortschritt (Befund 37, erster Teil) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While a job runs, the run panel shows a progress bar for the running step's section
(from the counter lines the core already prints), and the raw output sits folded under
"Ausgabe".

**Architecture:** The Runner's `_emit` feeds every line into a small pure tracker
(`next_progress`) that keeps the step's last section line and the last `[i/n]` counter after it
on the Job (`Job.step_progress`, reset when a step starts). `routes.run_context` turns that into a
German bar (`run_bar`), `_run.html` renders a native `<progress>` and wraps the output in
`<details class="run-out">`; `app.js` keeps that open across the one-second htmx poll.

**Tech Stack:** Python 3.12, Flask/Jinja2, htmx, plain JS; pytest.

**Spec:** `docs/superpowers/specs/2026-11-16-v2-lauf-fortschritt-design.md`

## Global Constraints

- No change under `spine/` (the core stays as it is, stdlib-only).
- UI text German, code/comments/docs English. Comment style of the repo: full sentences that say
  why, as in the surrounding code.
- Labels exactly: `enrich` → „Zusammenfassungen“, `sync` → „Übertragen“, `sink: <name>` →
  „Übertragen nach <name>“, any other section as it is; before the first section of a step whose
  argv starts with `run` or `ingest`: „Quellen einlesen“; else no label. With a counter the text is
  „<label>: <i> von <n>“.
- The bar shows only while the job runs. The output is folded while running and after a clean
  end; open after an end with rc ≠ 0 or a cancel.
- Section line: the whole line matches `--- <text> ---`; it sets the section and clears the
  counter. Counter line: starts with `[<digits>/<digits>] `; a counter with n = 0 counts as none.
- Never print or read secrets (`api_key`, tokens); the tests use the fake spine only.

## Review Focus

- A section with more chats than the job's buffer (BUFFER_LINES = 2000): the bar must still name
  the section, since tracking happens per line, not from the tail. → Task 1 test
  `test_progress_survives_lines_the_buffer_dropped`.
- The ingest's lines `  [<source>] <path>: …` and the fake's `argv [...]` line look like counters
  but are not. → Task 1 test `test_next_progress_ignores_lines_that_only_look_like_counters`.
- A new step (the next portion) starts the bar afresh, not with the last portion's 25/25. → Task 1
  test `test_a_new_step_starts_its_progress_afresh`.
- A user who opened "Ausgabe" must not see it snap shut every second. No JS test harness exists:
  checked by hand in the browser at the end (controller), not by a task test.
- "Kopieren" still copies the output while it is folded (Clipboard API on `textContent`): checked
  by hand at the end, as above.

---

### Task 1: Track the running step's section and counter

**Files:**
- Modify: `spine_app/actions.py` (new `StepProgress`, `next_progress`; `Job.__init__`;
  `Runner._run_steps` where `job.step_argv = argv` is set; `_emit`)
- Test: `tests/test_app_actions.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class StepProgress: section: str | None = None; done: int | None = None; total: int | None = None`
  - `def next_progress(progress: StepProgress, line: str) -> StepProgress` (pure)
  - `Job.step_progress: StepProgress` — `StepProgress()` at job start and whenever a step starts
    (set under the runner's lock together with `job.step_argv = argv`); `_emit` replaces it with
    `next_progress(job.step_progress, line)` under `job._lock`, for every line (the app's own
    lines, `$ spine …`, `rc=…`, notes never match, so no filtering needed).

- [ ] **Step 1: Write the failing tests** in `tests/test_app_actions.py`

```python
def test_next_progress_follows_sections_and_counters():
    p = StepProgress()
    p = next_progress(p, "--- enrich ---")
    assert p == StepProgress("enrich", None, None)
    p = next_progress(p, "[12/100] doc-a -> enriched parts=1 repairs=0 in=1 out=1 s=0")
    assert p == StepProgress("enrich", 12, 100)
    p = next_progress(p, "[13/100] doc-b -> FAILED: HTTP 500")
    assert p == StepProgress("enrich", 13, 100)
    p = next_progress(p, "total=100 enriched=99 skipped=0 failed=1 left=0")
    assert p == StepProgress("enrich", 13, 100)          # other lines change nothing
    p = next_progress(p, "--- sink: my_wiki ---")
    assert p == StepProgress("sink: my_wiki", None, None)  # a section clears the counter
    p = next_progress(p, "[1/200] doc-a -> 3 items")
    assert p == StepProgress("sink: my_wiki", 1, 200)


def test_next_progress_ignores_lines_that_only_look_like_counters():
    p = StepProgress("sync", 3, 7)
    for line in ("  [claude-code] /x/y.jsonl: new=1 skipped=0",
                 'argv ["run", "--config", "/x/spine.toml"]',
                 "[0/0] doc-a -> 0 items",
                 "  --- not a section ---",
                 "--- ---"):
        assert next_progress(p, line) == p
```

Plus, with the module's existing `make_runner` fixture and the fake spine:

- `test_a_job_tracks_its_running_step`: scenario `[{"lines": ["--- sync ---", "[2/5] a -> 1 items"], "wait_for": "go"}]`, plan `one_step(("run",))`; once `"waiting"` is in the tail, `job.step_progress == StepProgress("sync", 2, 5)`.
- `test_a_new_step_starts_its_progress_afresh`: scenario `[{"lines": ["--- enrich ---", "[25/25] a -> enriched x"]}, {"wait_for": "go"}]`, a plan of two `("run",)` steps (`lambda job: None if len(job.steps) >= 2 else ["run"]`); once the second step's `"waiting"` is in the tail (`len(job.steps) == 1`), `job.step_progress == StepProgress()`.
- `test_progress_survives_lines_the_buffer_dropped`: scenario `[{"lines": ["--- sink: wiki ---", "[1/3] a -> 1 items"], "repeat": BUFFER_LINES + 100, "wait_for": "go"}]`; once waiting, neither line is in `job.tail(BUFFER_LINES)` and `job.step_progress == StepProgress("sink: wiki", 1, 3)`.

Each waiting test touches `go` and waits for the job's end before it returns.

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m pytest tests/test_app_actions.py -k "progress" -q`
Expected: FAIL (ImportError of `StepProgress` / `next_progress`).

- [ ] **Step 3: Implement** `StepProgress`, `next_progress` and the Job wiring in `spine_app/actions.py`

Two compiled regexes: section `^--- (.+?) ---$` with a non-blank text, counter `^\[(\d+)/(\d+)\] `.
The docstring names where the core prints these lines (`spine/cli.py`: `_cmd_run`, `_cmd_sync`,
`_enrich_progress`) and that a changed form only costs the number, never an error.

- [ ] **Step 4: Run the module's tests**

Run: `python -m pytest tests/test_app_actions.py -q`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add spine_app/actions.py tests/test_app_actions.py
git commit -m "feat(app): a job tracks its running step's section and counter (finding 37)"
```

---

### Task 2: The bar and the folded output in the run panel

**Files:**
- Modify: `spine_app/web/routes.py` (`run_bar`, `run_context`), `spine_app/web/templates/_run.html`,
  `spine_app/web/static/app.js`, `spine_app/web/static/app.css`, `docs/app.md` (section
  "Jetzt aktualisieren", the paragraph "While it runs, the page shows its output live …"),
  `docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md` (finding 37)
- Test: `tests/test_app_web.py`

**Interfaces:**
- Consumes: `Job.step_progress: StepProgress` (Task 1), `Job.step_argv`, `Job.state`, `Job.rc`.
- Produces:
  - `def run_bar(job: Job) -> dict | None` in `routes.py`: None unless `job.state == "running"`;
    else `{"done": int | None, "total": int | None, "text": str | None}` per the Global
    Constraints' labels (`done`/`total` both set or both None).
  - `run_context(...)` gains the key `bar` (None for no job as well).
  - `_run.html`: under the `run-progress` line, `{% if bar %}<div class="run-bar">…</div>{% endif %}`
    with `<progress max="{{ bar.total }}" value="{{ bar.done }}">` when `bar.total`, else a
    `<progress>` without `value` (indeterminate), and `bar.text` in a `<span>` when set; the
    `<progress>` carries `aria-label="Fortschritt"`. The `.out` box goes inside
    `<details class="run-out"{% if open %} open{% endif %}><summary>Ausgabe</summary>…</details>`,
    open when the job is not running and (`job.state == "cancelled"` or `job.rc`). Hints stay
    outside the details. `id="run-out"` stays on the `<pre>` ("Kopieren" copies it).
  - `app.js`: remembers whether the user opened or closed `#run details.run-out` (a `toggle`
    listener on the document in the capture phase, since `toggle` does not bubble) and puts that
    state on the new panel after each htmx swap (`htmx:afterSettle` on the document). The page's
    own default holds until the user toggles once; a page load starts afresh.

- [ ] **Step 1: Write the failing tests** in `tests/test_app_web.py` (fixtures `runner`, `inst`,
  `run_client`, helpers `_scenario`, `_wait_until`, `one_step`, as the existing run tests use them)

```python
@pytest.mark.parametrize("argv, lines, bar", [
    (("run", "--enrich", "--limit", "25"), ["--- enrich ---", "[12/100] a -> enriched x"],
     {"done": 12, "total": 100, "text": "Zusammenfassungen: 12 von 100"}),
    (("run",), ["--- sync ---", "[3/7] a -> 2 items"],
     {"done": 3, "total": 7, "text": "Übertragen: 3 von 7"}),
    (("run",), ["--- sync ---", "--- sink: my_wiki ---", "[1/200] a -> 1 items"],
     {"done": 1, "total": 200, "text": "Übertragen nach my_wiki: 1 von 200"}),
    (("run",), ["--- sink: wiki ---", "[5/5] a -> 1 items", "--- sink: bank ---"],
     {"done": None, "total": None, "text": "Übertragen nach bank"}),
    (("run",), ["  [claude-code] /x.jsonl: new=1"],
     {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("ingest",), [], {"done": None, "total": None, "text": "Quellen einlesen"}),
    (("check", "--enrich"), ["[enrich] ok"], {"done": None, "total": None, "text": None}),
    (("run",), ["--- wiki pages ---"], {"done": None, "total": None, "text": "wiki pages"}),
])
def test_the_bar_names_the_running_section(runner, inst, argv, lines, bar):
    ...  # scenario {"lines": lines, "wait_for": "go"}; job = runner.start("t", one_step(argv));
         # once waiting: assert run_context(job)["bar"] == bar; then touch go, wait for the end
         # and assert run_context(job)["bar"] is None
```

- `test_the_panel_shows_a_bar_with_its_count`: GET `/run` while a `("run",)` step waits after
  `["--- sync ---", "[3/7] a -> 2 items"]`: the part contains
  `<progress aria-label="Fortschritt" max="7" value="3">` and `Übertragen: 3 von 7`; a step that
  printed no counter: the part's `run-bar` div holds `<progress` but no `value=`.
- `test_the_output_is_folded_while_running`: the part (GET `/run`) of a waiting job contains
  `<details class="run-out">` (no ` open`) with `<summary>Ausgabe</summary>`, and the output
  lines are still inside it.
- `test_the_output_of_an_ended_job_is_open_only_after_a_failure` (parametrize `rc`, `open`):
  scenario `{"lines": ["x"], "rc": rc}` run to its end with `one_step(("run",))`; the part of
  GET `/run` (rendered once more after the end, beside its HX-Redirect): rc 0 → it contains
  `<details class="run-out">` and not `<details class="run-out" open>`; rc 2 →
  `<details class="run-out" open>`.
- `test_the_output_of_a_cancelled_job_is_open`: a waiting job, `runner.cancel()`, wait; the part
  of GET `/run` contains `<details class="run-out" open>`.

Adjust existing tests that matched the old markup only if they fail for the markup alone (say in
the report which and why).

- [ ] **Step 2: Run them to verify they fail**

Run: `python -m pytest tests/test_app_web.py -k "bar or folded or ended_job or cancelled_job" -q`
Expected: FAIL (KeyError `bar`, missing markup).

- [ ] **Step 3: Implement** `run_bar` and the `run_context` key in `routes.py`; the markup in
  `_run.html` (update its leading comment); the `app.js` listeners (update its header comment);
  CSS in `app.css`: `.run-bar` as a flex row (`gap:10px`, `padding:0 16px 10px`, text 12px
  `var(--muted)`), its `progress` growing (`flex:1`), the `details.run-out > summary` a small
  muted clickable row with the same top border as `.out` (`var(--line2)`), in the style of
  `details.fold`.

- [ ] **Step 4: Run the app tests**

Run: `python -m pytest tests/test_app_web.py tests/test_app_actions.py tests/test_app_approvals.py tests/test_app_settings_web.py -q`
Expected: all pass.

- [ ] **Step 5: Docs**

`docs/app.md`, the paragraph "While it runs, the page shows its output live …": the bar
(section and „i von n“ from the core's own lines, starting afresh with each section and portion;
„Quellen einlesen“ before the first section; a bar without a number where the core counts
nothing), and the output folded under **Ausgabe** (open after an error or a cancel; it stays
open across the refresh once opened). Finding 37 in the findings list: mark the first part
**[teilweise behoben]** — bar and folded output done, German hints for the warnings still open.

- [ ] **Step 6: Commit**

```bash
git add spine_app/web tests/test_app_web.py docs/app.md docs/superpowers/reviews/2026-11-15-v2-app-erster-start-befunde.md
git commit -m "feat(app): a progress bar in the run panel, the output folded (finding 37)"
```
