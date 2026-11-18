# V2 open review points — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the `sync`/`run` override flags, make an empty wiki name fail loudly, delete `spike/`, and bring the regular docs in line with the code.

**Architecture:** Pure removal and tightening in `spine/` (CLI, wiring, config) plus one app form fix; the docs pass comes last so it describes the finished code. W9 (unifying the "like the home wiki" mechanisms) was checked and stays as it is.

**Tech Stack:** Python 3, argparse, Flask app (`spine_app`), pytest, TOML catalogs (`spine_app/i18n/en.toml`, `de.toml`).

**Spec:** `docs/superpowers/specs/2026-11-18-v2-offene-punkte-design.md` (German; read it).

## Global Constraints

- Work only in the worktree `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/v2-open-points-1e01f2` (branch `claude/v2-open-points-1e01f2`). Verify there, never in the main checkout.
- TDD: a failing test first, then the code.
- Targeted tests: `uv run --extra app --with pytest pytest -q -x -p no:cacheprovider tests/<file>.py`. Full suite (~190 s): `uv run --extra app --with pytest pytest -q -x -p no:cacheprovider`. Without `--extra app --with pytest` the app tests are silently skipped.
- Pre-v1: breaking changes are fine. No compatibility shims, no migration notes or "formerly …" remarks in the repo.
- SSOT schema untouchable. Fail loud: never silently replace a missing or wrong input.
- CLI output the app parses stays byte-identical (e.g. the `new_events=… synced=…` counts line, `FAILED`, `FINISH FAILED`).
- A new core message the app can show: a code in `spine/messages.py` CODES, `core.<code>` in both `spine_app/i18n/en.toml` and `de.toml`, and an end-to-end `SPINE_MESSAGES=json` test. A removed code leaves CODES and both catalogs.
- Code, docstrings, docs in English. `docs/superpowers/` is history: do not edit it (this plan and the spec excepted).
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Do not push or merge.

## Review Focus

1. `spine sync --bank x` (or any removed flag) → argparse "unrecognized arguments", rc 2; `allow_abbrev=False` stays, so no removed flag survives as a prefix of a kept one (`--sink`, `--replay`). Test in Task 2.
2. `spine sync` / `spine run` with a config without any `[[sink]]` (and `--sink x` there) → one clear error, rc 2, before `run` ingests or enriches anything. Test in Task 2.
3. A `hindsight` or `radar` `[[sink]]` without `base_url` or `bank` → refused when spine.toml loads (also by `spine check` and by the app's config edit), naming the missing keys. Test in Task 1.
4. App wiki form with the name blank or only spaces → 422 refusal with the name rule, the typed input kept, spine.toml unchanged. Test in Task 3.
5. Docs: no remaining mention of a removed flag, of `spike/`, of German URLs or of behaviour the refactor changed (`grep` gate in Task 5/6).

---

### Task 1: A hindsight/radar sink needs base_url and bank in spine.toml

Without the flags nothing can supply them at run time, so `_parse_sink` must refuse a sink that lacks them.

**Files:**
- Modify: `spine/config.py` (`_parse_sink`, its docstring: drop "base_url and bank may stay open here: a flag can give them…"; the bank-sharing loop comment `# a bank from --bank at run time` and its `if sink.bank is None: continue`, which becomes dead)
- Modify: `spine/messages.py` CODES, `spine_app/i18n/en.toml`, `spine_app/i18n/de.toml`
- Test: `tests/test_config_messages.py` (CASES table), `tests/test_config.py`

**Interfaces:**
- Produces: ConfigError code `config.sink_without_keys`, text `"{where} provider {provider!r} needs {keys}"` (e.g. `[[sink]] 'k': provider 'hindsight' needs base_url, bank`), `keys` comma-joined in the order base_url, bank, only the missing ones. Raised right after the `wiki_without_repo` check's position (after `_str` of base_url/bank) for every provider but `wiki`.

- [ ] **Step 1:** Add CASES entries in `tests/test_config_messages.py` for a hindsight sink without `bank` and a radar sink without `base_url` and `bank` (expected lines as above); add a `tests/test_config.py` test that `load_config` raises for both. German catalog text: `"{where} Der Anbieter {provider} braucht {keys}"` — follow how `wiki_without_repo`/`keys_not_taken` render `!r` values in the catalogs.
- [ ] **Step 2:** Run both test files; expect FAIL.
- [ ] **Step 3:** Implement in `_parse_sink`; add the code to CODES and both catalogs.
- [ ] **Step 4:** Run `tests/test_config.py tests/test_config_messages.py tests/test_app_i18n.py tests/test_messages.py`; fix any existing test whose fixture spine.toml has a hindsight/radar sink without base_url/bank (give it values; never weaken the check).
- [ ] **Step 5:** Commit `feat(config): a hindsight or radar sink names its base_url and bank`.

### Task 2: Remove the sync/run override flags

**Files:**
- Modify: `spine/wiring.py` — delete `SinkFlags`, `sink_flags`, `_SINK_OVERRIDE_FLAGS`, `_SINK_BOOL_FLAGS`, `_flag_given`; `add_sink_flags` keeps only `--sink` and `--replay` (rename to `add_sync_flags`); drop the `flags` parameter from `select_sinks`, `select_named_sinks`, `_resolve`, `sink_for`, `prepared_sink_for`, `gate_for`, `runner_for`; `_resolve` loses the given-flags merge, the "missing provider/base_url/bank" check (Task 1 made it load-time), the refused-flag and `--base-url` URL checks and the `resolve_routing` call; module docstring updated.
- Modify: `spine/config.py` — delete `resolve_routing`; `SinkConfig.provider: str` (required, no default; adjust field order or give every construction the provider); docstrings/comments naming flags (`COMMON_SINK_KEYS`/`SINK_PROVIDER_KEYS` comment "and with them the flag --api-key").
- Modify: `spine/messages.py` and both catalogs — delete `config.routing_without_tags` and `config.routing_without_tags_flag` (the `_parse_sink` code `config.untagged_without_tags` already enforces the rule at load).
- Modify: `spine/cli.py` — `_cmd_sync`, `_sync_one`, `_cmd_run`, the delete/approval callers (`select_sinks(cfg, None, …)` at ~937), parser setup (~1443/1448), `filtered = …` without flags, the comment at ~1383 if it names `--tags`.
- Modify: `spine/sink/__init__.py` (`ResolvedSink` docstring: no "(flags)"), `spine/approval_view.py` and `spine/check.py` callers/docstrings, `spine_app/actions.py:603-606` docstring ("a `run` would fail in its sync for a missing provider" → it refuses without a [[sink]]).
- Test: `tests/test_cli.py` (~45 refs), `tests/test_config.py`, `tests/test_config_messages.py` (drop `test_the_routing_rule_*`, the two codes in `test_every_config_code_is_printed_by_a_case`), `tests/test_cli_wiki.py`, `tests/test_cli_enrich.py`, plus whatever `grep -rn "SinkFlags\|sink_flags\|resolve_routing\|has_flags\|(flags)\|--provider\|--bank\|--base-url\|--api-key\|--timeout\|--tags\|--include-untagged" tests spine spine_app` finds.

**Interfaces:**
- Produces: `select_sinks(cfg, name, cmd)`, `select_named_sinks(cfg, names, cmd)`, `sink_for(cfg, sink)`, `prepared_sink_for(cfg, sink, *, enrich_store)`, `gate_for(cfg, sink, *, log, enrich_store, approval_store, area_error)`, `runner_for(cfg, sink, *, log, cursor, enrich_store, approval_store, area_error, progress=None)`, `add_sync_flags(parser)`.
- No-sink error (plain text, not coded: the app never runs `sync`/`run` without a sink, it runs `ingest`): `f"{cmd}: no [[sink]] is defined; add one to spine.toml (or pass --config)"`, for both with and without `--sink`. Unknown `--sink` keeps its current message.

- [ ] **Step 1: Failing tests** in `tests/test_cli.py`: (a) for each of `--provider hindsight`, `--bank x`, `--base-url http://x`, `--api-key k`, `--timeout 1`, `--tags a`, `--include-untagged` on both `sync` and `run`: rc 2 and argparse's "unrecognized arguments" on stderr; (b) `sync` and `run` with a config without `[[sink]]`, with and without `--sink x`: rc 2, the no-sink message, and for `run` no event in the DB afterwards (nothing ingested); (c) `wiring.SinkFlags`/`wiring.sink_flags`/`config.resolve_routing` no longer exist (`not hasattr`).
- [ ] **Step 2:** Run them; expect FAIL.
- [ ] **Step 3:** Remove as listed above.
- [ ] **Step 4:** Convert every test that synced via flags to a spine.toml with a `[[sink]]` (reuse the existing config helpers in `tests/cli_helpers.py`/`tests/helpers.py`); delete tests whose only subject is a flag (overrides, fan-out gating of flags, flag-vs-config precedence, `--provider` with config). Keep each converted test's original assertion on behaviour.
- [ ] **Step 5:** `grep -rn` (list above) over `spine spine_app tests` returns nothing but deliberate negative tests; run `tests/test_cli.py tests/test_cli_wiki.py tests/test_cli_enrich.py tests/test_cli_approvals.py tests/test_config.py tests/test_config_messages.py tests/test_check.py tests/test_approval_view.py tests/test_app_i18n.py tests/test_imports.py`; then the full suite.
- [ ] **Step 6:** Commit `refactor(cli)!: drop the sync/run override flags and sync without [[sink]]`.

### Task 3: An empty wiki name fails loudly

**Files:**
- Modify: `spine_app/web/settings/sinks.py` — `_WikiInput.of`: `name=form.get("name", "").strip()` (no `or DEFAULT_WIKI`); the `name: str  # DEFAULT_WIKI when sent blank` comment. `DEFAULT_WIKI` stays only as the prefilled value of the first wiki's form.
- Modify: `spine/wiki/publish.py` — `Publisher.__init__`: `name: str` keyword-only and required (no default); every caller passes it (`spine/sink/__init__.py:74`, tests).
- Test: `tests/test_app_settings_web.py` (or wherever the wiki form's save tests live), `tests/test_wiki_publish*.py` / whatever constructs `Publisher`.

- [ ] **Step 1: Failing tests:** POST the wiki form (new wiki, and editing an existing one) with `name=""` and `name="   "`: 422, the refusal is the name rule (`settings.sinks.errors.name_rule` text via the same `bad_name` path the bank form uses), the form shows the typed name, spine.toml is byte-unchanged. A test that `Publisher(repo, forge)` without `name` is a `TypeError`.
- [ ] **Step 2:** Run; expect FAIL (today the wiki is saved as "wiki").
- [ ] **Step 3:** Implement; fix `Publisher` callers in tests to pass a name.
- [ ] **Step 4:** Run the touched test files plus `tests/test_app_i18n.py`.
- [ ] **Step 5:** Commit `fix: an empty wiki name is refused instead of becoming "wiki"`.

### Task 4: Delete spike/

**Files:**
- Modify: `docs/architecture.md:~706` — state the fact itself: Hindsight replaces a document retained again under the same `document_id` in place (one document, `updated_at` newer, `recall` returns only the new text; verified live in phase 0, 2026-06), which the sync relies on (re-sending a grown chat replaces it, no duplicates). No link.
- Modify: `README.md:78,162`, `docs/extending.md:291`, `spine/sink/hindsight.py:42` (docstring: "verified, see docs/architecture.md"), `pyproject.toml:28` (comment: drop `spike/`).
- Delete: `spike/` (git rm -r).

- [ ] **Step 1:** Edit the references, `git rm -r spike`.
- [ ] **Step 2:** `grep -rn "spike" --exclude-dir=.git --exclude-dir=superpowers .` returns nothing; `tests/test_packaging.py` passes.
- [ ] **Step 3:** Commit `chore: delete spike/; its one fact lives in docs/architecture.md`.

### Task 5: Docs pass — README, architecture, example configs

**Files:** `README.md`, `docs/architecture.md`, `spine.toml.example`, `areas.txt.example`.

Goal (spec §Punkt 11): accurate first, then slimmer. Every statement checked against the code on this branch.
- README: what spine and the app are, install (`tools/build_app_zip.py` + `install.sh`, `uv` for dev), a 5-line quick start, the command list in one short table, links to the docs. Drop the component table (D3: it repeats `architecture.md` and omits `spine_app`), stale status lines (D1 "V2 is being built … later an app", D2 "three extension points" → four, D22 "sync is LLM-free" is false for the wiki).
- `architecture.md`: overview + module map including `spine_app`, the glossary (one place), the design invariants; no retelling of private function names or query parameters (D21); one explanation of the home wiki (D20), others link to it.
- `spine.toml.example`: the one key reference — every key `load_config` accepts (check `_TOP_LEVEL_KEYS`, `_SINK_KEYS`, the enrich/archive/app keys), commented, no LAN IP or personal path (D11); no removed flag.
- `areas.txt.example`: check against `spine/enrich/areas.py`'s format.

- [ ] **Step 1:** Write a key-coverage check (scratch script, not committed): every key of the config parser's key sets appears in `spine.toml.example`; run it; fix gaps.
- [ ] **Step 2:** Rewrite the four files.
- [ ] **Step 3:** `grep -n "\-\-provider\|\-\-bank\|\-\-base-url\|\-\-api-key\|\-\-timeout\|\-\-tags\|\-\-include-untagged\|spike\|/einstellungen\|/settings/eingang\|192\.168\." README.md docs/architecture.md spine.toml.example` returns nothing; every relative link in the four files resolves (scratch check); `tests/test_packaging.py` and any test reading `spine.toml.example` pass (`grep -rln "spine.toml.example" tests`).
- [ ] **Step 4:** Commit `docs: slim README, architecture overview and example configs`.

### Task 6: Docs pass — the other docs

**Files:** `docs/wiki.md`, `docs/app.md`, `docs/sinks.md`, `docs/enrichment.md`, `docs/extending.md`, `docs/sources.md`, `docs/deleting.md`, `docs/claude-chat-import.md`. May split `wiki.md` and `app.md` into a guide and a reference where that reads better (new files under `docs/`, links updated everywhere incl. README and `spine_app` templates/code that link docs — `grep -rn "docs/" spine spine_app`).

Same rules as Task 5. Known stale points: `app.md` lacks the chats page (D6) and the backup card (D7), says "everything else via the CLI" (D8), and must reflect the English URLs and the EN/DE language switch (`spine_app/i18n`, the page-language rule for `[app]`/config-edit messages); `wiki.md` run-log actions incomplete (D9); the home wiki explained five times (D20) — keep one, link it; no query parameters, `<details>`, cookies or private function names narrated (D21); sync/run override flags gone; Hindsight replace fact lives in `architecture.md`.

- [ ] **Step 1:** For each file, list its claims that name code (commands, flags, keys, URLs, messages) and check them against the code; fix.
- [ ] **Step 2:** Cut repetition; split if chosen.
- [ ] **Step 3:** The grep of Task 5 Step 3 over `docs/*.md` returns nothing; every relative link resolves; `grep -rn "docs/[a-z-]*\.md" spine spine_app README.md docs/*.md` points only at existing files; full suite green.
- [ ] **Step 4:** Commit `docs: bring the guides in line with the code and slim them`.

### Task 7: Final verification

- [ ] Full suite green; `ruff check spine spine_app` no new findings vs. `ee792b8`.
- [ ] Whole-branch review (opus) of `git diff ee792b8..HEAD`.
- [ ] `du -ch README.md docs/*.md spine.toml.example areas.txt.example | tail -1` reported (before: ~362 KB).
