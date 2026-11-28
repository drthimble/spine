# Hermes Official Session Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Spine reads Hermes' official session export as format `hermes`; the old reader keeps working as `hermes-legacy`.

**Architecture:** A new normalizer module `spine/normalizer/hermes.py` for the flat official format; the current module moves to `spine/normalizer/hermes_legacy.py` and imports the shared pieces (denylist, id check) from the new one. Both emit source `hermes`, document id from the session id and key `<session_id>:<message id>`, so both formats give the same documents. The app offers `hermes` among the main formats and `hermes-legacy` among the older ones.

**Tech Stack:** Python 3, pytest, Jinja templates + TOML i18n catalogs (spine_app).

**Spec:** `docs/superpowers/specs/2026-11-23-v2-hermes-offizieller-export-design.md` (read it first; section numbers below refer to it).

## Global Constraints

- Work in the worktree `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/hermes-session-import-v2-b4d230` (branch from `v2/develop`). Never edit the main checkout.
- Full suite: `uv run --extra app --with pytest pytest -q` (without `--with pytest` the app tests are silently skipped).
- Pre-v1: no migration shim, no alias for `format = "hermes"`, no migration notes in code or docs.
- SSOT schema unchanged. `meta` keys exactly: `session_id`, `surface`, `model`, `title`, `message_id`, `finish_reason`, `source_file`.
- Both normalizers: `source = "hermes"`, `files_glob = "session_export*.jsonl"`, `consume = True`.
- Format keys: `hermes` (new), `hermes-legacy` (old). Module/class: `hermes.py`/`HermesNormalizer`, `hermes_legacy.py`/`HermesLegacyNormalizer`.
- App names: `FORMAT_NAMES["hermes"] = "Hermes"`, `FORMAT_NAMES["hermes-legacy"] = None`; catalogs `format.names.hermes-legacy` = de `"Hermes – altes Format"`, en `"Hermes – old format"`.
- `MAIN_FORMATS = ("claude-chat-export", "claude-chat", "claude-code", "hermes")`, `OLDER_FORMATS = ("chatgpt", "perplexity", "hermes-legacy")`.
- Fixtures are synthetic. The real exports under the main checkout's `knowledge/hermes/` are never copied into the repo; they may be read to model the fixtures' structure.
- Code comments/docstrings in English, in the style of the surrounding modules.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Epoch-float `timestamp` must become an ISO UTC `ts` with `ts_source == "original"`, never the ingest time (Task 2 test `test_epoch_timestamp_becomes_iso`).
2. A replay whose original is missing from the file (`[PRIOR CONTEXT …]` is the first occurrence of its uid) keeps only the original text, without the compaction summary (Task 2 test `test_prior_context_without_original_is_unwrapped`).
3. The same session exported again later with more messages adds only the new turns to the log (Task 3 test `test_reexport_adds_only_new_turns`).
4. A legacy-format file dropped into a `hermes` folder is skipped (counted in `n_skipped`, existing ingest behaviour for an unrecognized file in a folder) and stays on disk; a file holding only cron sessions is rejected (`no events parsed`) and stays (Task 3 tests `test_legacy_file_in_hermes_folder_is_skipped_and_kept`, `test_only_cron_file_is_rejected_and_kept`).
5. A `user`/`assistant` message with `content` `None` or a non-string (e.g. image-only) is dropped, not a crash, and needs no `message_uid` (Task 2, part of `linear.jsonl` and `test_dropped_messages_need_no_uid`).

---

### Task 1: The old reader becomes `hermes-legacy`

**Files:**
- Move: `spine/normalizer/hermes.py` → `spine/normalizer/hermes_legacy.py` (`git mv`)
- Move: `tests/fixtures/hermes/` → `tests/fixtures/hermes_legacy/` (`git mv`)
- Move: `tests/test_normalizer_hermes.py` → `tests/test_normalizer_hermes_legacy.py`, `tests/test_ingest_hermes.py` → `tests/test_ingest_hermes_legacy.py` (`git mv`)
- Modify: `spine/normalizer/__init__.py`, `spine_app/queries/settings.py:32-40`, `tests/test_config_messages.py`, `tests/test_backup_config.py`, `tests/test_app_overview.py`, `spine_app/i18n/de.toml` + `en.toml` (`[format.names]`, `settings.sources.more_older_html`), `spine_app/web/templates/_settings_sources.html:91`, `tests/helpers.py:27-35`, `tests/test_ingest.py:341-360`, `tests/test_app_settings_web.py:325-340,591-601`, `tests/test_normalizer_claude_code.py:472` (comment only)

**Interfaces:**
- Produces: `spine.normalizer.hermes_legacy.HermesLegacyNormalizer` (same behavior as today's `HermesNormalizer`), registered as `NORMALIZERS["hermes-legacy"]`. No `NORMALIZERS["hermes"]` after this task.

- [ ] **Step 1: Move the files** with `git mv` as listed. In the two moved test files, change imports to `from spine.normalizer.hermes_legacy import HermesLegacyNormalizer`, `FIX` to `fixtures/hermes_legacy`, registry asserts to `NORMALIZERS["hermes-legacy"]` with `.source == "hermes"`. Document ids stay `compute_document_id("hermes", …)`.
- [ ] **Step 2: Rename in the module**: class `HermesLegacyNormalizer`; `_UNKNOWN_SHAPE` says `the hermes-legacy normalizer`; `SOURCE` stays `"hermes"`. Registry key `"hermes-legacy"`, `__all__` updated.
- [ ] **Step 3: Rename the format everywhere it is a format key**: `FORMAT_NAMES` (`"hermes-legacy": None`), `OLDER_FORMATS`, catalog names (Global Constraints), `more_older_html` placeholder `{hermes}` → `{hermes_legacy}` in both catalogs and the template (`hermes_legacy="hermes-legacy"|format_name`), `FOUR_EVENT_FILES["hermes-legacy"]` (path under `hermes_legacy/`), `_GLOB_NAMES` / parametrize lists / consume set in `test_ingest.py`, the expected option list and the `fmt` parametrizations in `test_app_settings_web.py` (`("hermes-legacy", "Hermes – altes Format")`, folder `knowledge/hermes-legacy`). `spine/config.py:682` rejects a format not in `NORMALIZERS`, so the spine.toml snippets with `format = "hermes"` in `tests/test_config_messages.py:53,60,212-213`, `tests/test_backup_config.py:301`, `tests/test_app_overview.py:490` switch to `format = "hermes-legacy"` (they only need some valid format). The async-sources message in `tests/test_config.py:250-264` lists sources, not formats, and stays.
- [ ] **Step 4: Run the full suite**

Run: `uv run --extra app --with pytest pytest -q`
Expected: all pass.

- [ ] **Step 5: Commit** `refactor(normalizer): the old Hermes reader becomes hermes-legacy`

---

### Task 2: The new `hermes` normalizer

**Files:**
- Create: `spine/normalizer/hermes.py`, `tests/test_normalizer_hermes.py`
- Create fixtures: `tests/fixtures/hermes/linear.jsonl`, `compaction.jsonl`, `runtime.jsonl`, `session_export_multi.jsonl`
- Modify: `spine/normalizer/base.py` (add `epoch_iso`), `spine/normalizer/chatgpt.py` (use it, drop `_iso`), `spine/normalizer/hermes_legacy.py` (import shared pieces), `spine/normalizer/__init__.py`, `spine_app/queries/settings.py` (`FORMAT_NAMES["hermes"] = "Hermes"`, `MAIN_FORMATS`), `tests/test_app_settings_web.py` (expected option list: `("hermes", "Hermes")` after `claude-code`)

**Interfaces:**
- Consumes: `first_json_line`, `json_lines`, `source_file`, `ts_fields` from `spine.normalizer.base`; `compute_document_id`, `NormalizationError`, `RawEvent` from `spine.schema`.
- Produces:
  - `spine.normalizer.base.epoch_iso(value) -> str | None`: ISO-8601 UTC for an int/float (not bool), else None.
  - `spine.normalizer.hermes.INJECTED_USER_PREFIXES: tuple[str, ...]` (today's six prefixes + `"[ASYNC DELEGATION COMPLETE"`), `spine.normalizer.hermes.has_id(value) -> bool` (today's `_has_id`), both imported by `hermes_legacy.py` instead of its own copies.
  - `spine.normalizer.hermes.HermesNormalizer` with `source`, `files_glob`, `consume`, `detect(path, text) -> bool`, `parse(path, text) -> Iterator[RawEvent]`; registered as `NORMALIZERS["hermes"]`.

**Fixtures** (spec §2, §6): model them on the real exports (read, never copy, the main checkout's `knowledge/hermes/*.jsonl`): every session line carries the real export's full set of top-level fields with invented values (`id`, `source`, `title`, `model`, `parent_session_id`, `started_at`, `system_prompt`, `timings`, …, `messages`); every message carries all 27 message fields (`id`, `session_id`, `role`, `content`, `tool_call_id`, `tool_calls`, `tool_name`, `effect_disposition`, `timestamp`, `token_count`, `finish_reason`, `reasoning`, `reasoning_content`, `reasoning_details`, `codex_reasoning_items`, `codex_message_items`, `platform_message_id`, `observed`, `active`, `compacted`, `api_content`, `display_kind`, `display_metadata`, `message_uid`, `absorbed_message_uids`, `tool_call_uids`, `tool_call_uid`). Timestamps are epoch floats.
- `linear.jsonl`: one session: `session_meta` (content null), user, assistant with text + `reasoning`, assistant with empty content and `tool_calls`, `tool`, assistant with text, a user message with `content: null` and no `message_uid`.
- `compaction.jsonl`: one session: originals with `active=0, compacted=1`; an in-flight pair with `active=0, compacted=0`; then replays with the same `message_uid`, new higher `id`, later timestamp — one replay's content is `"[PRIOR CONTEXT — for reference only; not a new message]\n<original text>\n\n[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]\n\n[CONTEXT COMPACTION — REFERENCE ONLY] summary…"`; then new `active=1` turns. A second session holds only such a `[PRIOR CONTEXT …]` replay (its original absent) plus one user turn.
- `runtime.jsonl`: a session with `source: "cron"` (a user turn starting `[IMPORTANT: You are running as a scheduled cron job` and a normal-looking assistant answer), then one session (`source: "telegram"`): a `steer` user message in exactly the shape of spec §5.4.5 with a two-line user text; a `steer`-like text whose second line is not `Gateway message origin…` (unknown shape); `failed_turn`, `hidden` (empty content, `display_metadata: {"interrupted": true}`), `internal_notification` with `[IMPORTANT: Background process …` and one with `[ASYNC DELEGATION COMPLETE — …`; an assistant `"Operation interrupted: waiting for model response (1.1s elapsed)."` with `display_metadata: {"interrupted": true}`; a user attachment turn `"[The user sent a text document: 'x.py'. …]\n\n[Content of x.py]:\n…"`; normal user/assistant turns around them.
- `session_export_multi.jsonl`: the two sessions of `tests/fixtures/hermes_legacy/session_export_multi.jsonl` (same session ids, message ids, roles, texts, titles, models, sources) in the new flat shape, timestamps as epoch floats of the same instants — four kept turns.

- [ ] **Step 1: Write the failing tests** in `tests/test_normalizer_hermes.py`:
  - `test_registered_in_registry`: `NORMALIZERS["hermes"]` is a `HermesNormalizer`, `.source == "hermes"`, `.files_glob == "session_export*.jsonl"`, `.consume is True`; `NORMALIZERS["hermes-legacy"].source == "hermes"`.
  - `test_detect`: True for each of the four new fixtures; False for `hermes_legacy/session_export_multi.jsonl`, for the Claude Code line used in the legacy test, for `'[{"mapping": {}}]'`, for markdown. `test_legacy_detect_rejects_new_format`: `HermesLegacyNormalizer().detect` False for `hermes/linear.jsonl`.
  - `test_linear_keeps_visible_turns`: roles `["user", "assistant", "assistant"]`, contents equal the fixture's three texts (stripped); no event content equals the reasoning text.
  - `test_epoch_timestamp_becomes_iso`: `epoch_iso(1794217096.0) == "2026-11-09T09:38:16+00:00"`, `epoch_iso(True) is None`, `epoch_iso("x") is None`; the first event of `linear.jsonl` has `ts == epoch_iso(<its timestamp>)` and `ts_source == "original"`.
  - `test_meta_keys`: `set(ev.meta) == {"session_id", "surface", "model", "title", "message_id", "finish_reason", "source_file"}`, `surface` equals the session's `source`, `source_file == "linear.jsonl"`.
  - `test_keys_and_chain`: `key == f"{sid}:{id}"`, `document_id == compute_document_id("hermes", sid)`, first `parent_key is None`, each next `parent_key` is the previous `key`.
  - `test_compaction_keeps_each_uid_once`: the first session's events have distinct uids' texts exactly once, in ascending original `id` order, keys use the original (lower) ids, timestamps the original ones; no content contains `"[PRIOR CONTEXT"` or `"CONTEXT COMPACTION"`.
  - `test_prior_context_without_original_is_unwrapped`: the second session's replay event content == the original text only.
  - `test_steer_is_unwrapped`: the steer event content == the two-line user text; the unknown-shape steer event content == its full raw text (stripped).
  - `test_runtime_messages_dropped`: no event for `failed_turn`, `hidden`, `internal_notification` (both), the interrupted assistant message; the attachment turn is kept verbatim.
  - `test_cron_sessions_dropped`: no event of `runtime.jsonl` has the cron session's `document_id`; the telegram session's events are all there.
  - `test_dropped_messages_need_no_uid`: a session whose `tool` message and `content: null` user message lack `message_uid` parses without error.
  - `test_same_documents_and_keys_as_legacy`: `[(e.document_id, e.key, e.role, e.content) for e in new multi]` equals the same list for the legacy multi fixture.
  - `test_rejects` (parametrized, each an inline text, `pytest.raises(NormalizationError, match=...)`): a non-JSON line → `"lines that are not JSON objects: 1 (first: line 2)"`; session without string `id` → `"sessions without an id: 1"`; `messages` not a list → `"sessions without a messages list: 1"`; a message that is not an object → `"messages that are not JSON objects: 1"`; kept message with `id` `true` → `"messages without an id: 1"`; kept message without `message_uid` → `"messages without a message_uid: 1"`. Each message also names the normalizer (`"the hermes normalizer"`).
- [ ] **Step 2: Run** `uv run --extra app --with pytest pytest tests/test_normalizer_hermes.py -q` — Expected: FAIL (module not found).
- [ ] **Step 3: Implement** `epoch_iso` in `base.py` (ChatGPT's `_iso` body, excluding bool; `chatgpt.py` calls it), the shared `INJECTED_USER_PREFIXES`/`has_id` in `hermes.py` (legacy imports them), and `HermesNormalizer` per spec §5.2–§5.5. Whole-file check (§5.3) before any event, same order and wording style as legacy, plus the `message_uid` check last. Selection (§5.4): skip a session with `source == "cron"` entirely (§5.4.0; after the whole-file check); sort messages by `id`; skip a uid already seen (check the uid before filtering, so a dropped first occurrence still claims its uid); keep only `user`/`assistant` string content non-empty after strip; drop `display_kind` in `{"failed_turn", "hidden", "internal_notification"}`, assistant with truthy `display_metadata.get("interrupted")`, user text starting with `INJECTED_USER_PREFIXES`; unwrap steer (§5.4.5) and prior-context (§5.4.6), dropping the message if the unwrapped text is empty. Register `NORMALIZERS["hermes"]`; add `FORMAT_NAMES`/`MAIN_FORMATS` entries and update the expected option list in `test_app_settings_web.py`.
- [ ] **Step 4: Run** the full suite `uv run --extra app --with pytest pytest -q` — Expected: all pass (legacy tests unchanged and green).
- [ ] **Step 5: Commit** `feat(normalizer): read Hermes' official session export as format hermes`

---

### Task 3: Ingest, app texts and docs for `hermes`

**Files:**
- Create: `tests/test_ingest_hermes.py`
- Modify: `tests/helpers.py` (`FOUR_EVENT_FILES["hermes"]` = `fixtures/hermes/session_export_multi.jsonl`, comment), `tests/test_ingest.py` (consume set gains `"hermes"`; `"hermes"` in `_GLOB_NAMES`/parametrize next to `"hermes-legacy"` if those lists cover consuming formats), `tests/test_app_settings_web.py` (`fmt` parametrization of instance folders gains `"hermes"`), `spine_app/i18n/de.toml` + `en.toml` (help text: a sentence for `hermes` in the main-formats help — follow the pattern of `more_export_html`; `more_older_html` names `hermes-legacy` as `session_export*.jsonl` of the old format), `spine_app/web/templates/_settings_sources.html`, `docs/sources.md`, `docs/app.md:381`, `docs/extending.md:46,85`

**Interfaces:**
- Consumes: `NORMALIZERS["hermes"]`, fixtures from Task 2; `ingest_path`, `EventLog`, helpers `copy_to`, `ingest_copy`, `NOW` as used in `tests/test_ingest.py`.

- [ ] **Step 1: Write the failing tests** in `tests/test_ingest_hermes.py`:
  - `test_multi_session_ingests_four_events_and_removes_file`: copy `session_export_multi.jsonl` into a folder, `ingest_path(folder, source="hermes", …)` → `(n_files, n_new, n_removed) == (1, 4, 1)`.
  - `test_reexport_adds_only_new_turns`: ingest `compaction.jsonl` (copied), then a copy of it with one more user+assistant pair appended to the first session → second summary `n_new == 2`, `n_duplicate` equals the first run's `n_new`.
  - `test_legacy_file_in_hermes_folder_is_skipped_and_kept`: `hermes_legacy/session_export_multi.jsonl` copied into a folder ingested as `source="hermes"` → `n_skipped == 1`, `rejected == []`, `n_new == 0`, file still present.
  - `test_only_cron_file_is_rejected_and_kept`: a folder with one `session_export_cron.jsonl` holding only the cron session of `runtime.jsonl` → one `rejected` entry whose reason contains `"no events parsed"`, file still present.
  - `test_both_formats_land_in_the_same_documents`: ingest the legacy multi fixture as `hermes-legacy`, then the new multi fixture as `hermes` into the same log → second run `n_new == 0`, `n_duplicate == 4`.
- [ ] **Step 2: Run** `uv run --extra app --with pytest pytest tests/test_ingest_hermes.py -q` — Expected: the re-export/ingest tests pass or fail only for missing helpers; fix test wiring until they fail/pass for the right reason (if one passes on first run, mutate the normalizer briefly to confirm it can fail, then revert).
- [ ] **Step 3: Update helpers, app texts, template and docs** as listed. `docs/sources.md`: one row for **Hermes** (official export, flat session per line, full history incl. compacted turns without repeats, runtime messages dropped, `hermes`) and one for **Hermes, old format** (`hermes-legacy`, today's text). `docs/app.md:381`: older formats name `hermes-legacy`; main formats include Hermes.
  `docs/sources.md` also gets this section after the table (exact copy; adjust only headings/levels to the file):

  ````markdown
  ### Hermes: the export job

  Spine reads what `hermes sessions export` writes. A job on the Hermes host runs, for example once a week:

  ```bash
  hermes sessions export --format jsonl --redact --newer-than <cursor minus overlap> export.jsonl
  ```

  The file reaches Spine named `session_export*.jsonl` (e.g. `session_export_2026-11-23.jsonl`), by upload or copied into the source's folder. Spine leaves out cron sessions (`source` `cron`) itself.

  - **Keep an overlap.** `--newer-than` does not compare exactly against a session's `ended_at`. Query from the cursor minus a few days (e.g. 7) and, if you like, drop sessions with `ended_at` up to the cursor yourself. The overlap costs nothing: Spine does not add a turn it already has (same chat, same role, same text after the same previous turn), and within a file it keeps each `message_uid` once. A session missed at the border, though, is lost.
  - **Redact.** For `jsonl`, `--redact` is opt-in: turn it on. It works on the message content and knows no list of values of your own; redact those (e.g. the values of an `.env`) in a step of your own before the file leaves the host. Keep the redaction stable: when a turn Spine already has comes back with a different text, Spine keeps both versions, as two branches of the chat from that turn on.
  - **Unattended runs: check the exit code.** Move the cursor on only after a successful export (exit code 0, file written). Otherwise a failed run silently skips the sessions of its window.
  ````
- [ ] **Step 4: Run** the full suite — Expected: all pass, including `tests/test_app_i18n.py` (catalog keys for `format.names.hermes-legacy` in both languages).
- [ ] **Step 5: Commit** `feat(app): offer Hermes' official export; docs for hermes and hermes-legacy`

---

### Task 4: Check against the real exports (orchestrator, not a subagent)

- [ ] **Step 1:** In the scratchpad, run a script that parses both real files (also print how many sessions have `source == "cron"`; expected none in these two) (`/Users/me/PycharmProjects/knowledge-pipeline/knowledge/hermes/*.jsonl`, read-only) with `HermesNormalizer` and prints per session: kept turns by role, distinct keys == count, any content starting with `[OUT-OF-BAND`, `[PRIOR CONTEXT`, `[CONTEXT COMPACTION`, `[IMPORTANT:`, `[ASYNC DELEGATION`, `Gateway shutting down`, `Operation interrupted` (expected: none), every `ts_source == "original"`, timestamps non-decreasing per document.
- [ ] **Step 2:** Ingest copies of both files into a throwaway `EventLog` in the scratchpad (`source="hermes"`); expected: no rejection, `n_new` == sum of kept turns, a second ingest of fresh copies adds 0.
- [ ] **Step 3:** Spot-read the kept turns of the 736-message session around the compaction (ids ~320–440) and the two steer turns.
- [ ] **Step 4:** Whole-branch review (fresh reviewer), then report the user's manual steps (spec §5.6).
