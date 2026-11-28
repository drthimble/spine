# Einstellungen „fehlt“ Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The settings' tab bar stops flagging a consumed (emptied-by-design) source folder, and its chip names the reason instead of „fehlt“/„incomplete“.

**Architecture:** `SourceForm` learns whether its format consumes its files (core `NORMALIZERS[fmt].consume`); `needs_attention` uses that and, via a new `attention()`, returns reasons per card. The tab bar renders each page's reasons as short catalog texts.

**Tech Stack:** Python 3.14, Flask/Jinja, TOML catalogs (`spine_app/i18n/{de,en}.toml`), pytest.

**Spec:** `docs/superpowers/specs/2026-11-26-v2-einstellungen-fehlt-design.md`

## Global Constraints

- Run tests with `uv run --extra app --with pytest pytest …` (without `--with pytest` the app tests are silently skipped).
- Every catalog key exists in both `de.toml` and `en.toml`; the catalog test fails on unused keys, so remove `settings.attention` once nothing uses it (keep `settings.attention_title`).
- Code, comments, docstrings, commit messages in English; UI texts German + English. Commit style: `fix(app): …` / `feat(app): …`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No change to which cards open apart from the consumed-folder case (`open_cards`, GET /settings redirect, `_attention_parts`).

## Review Focus

- A `url` source (openwebui) whose folder is **missing** still flags („Ordner fehlt (home)“) — existing test `test_a_fetching_source_with_an_empty_folder_needs_nothing` keeps covering it with the new chip text.
- A hand-written path of a consuming format (`path = "chats"`, claude-chat) that is empty: no flag (existing parametrized case `(_no_file, "sources")` flips).
- A claude-code source pointing at an existing folder without `*.jsonl`: flags „keine Datei (claude-code)“, and its row shows the red chip instead of „0 Dateien“.
- Two sources with the same reason: one chip part naming both, e.g. „Ordner fehlt (a, b)“.
- Core rejecting spine.toml: tab bar shows no chips (unchanged; `_attention_parts` returns `()`).

---

### Task 1: Consumed folders stop flagging; claude-code without files says so

**Files:**
- Modify: `spine_app/queries/settings.py` (`SourceForm`, its construction near line 393–406)
- Modify: `spine_app/web/settings/__init__.py:324-351` (`needs_attention` rule + docstring)
- Modify: `spine_app/web/templates/_forms.html:113-116` (`source_line`)
- Modify: `spine_app/i18n/de.toml`, `en.toml` (`[forms.source]`)
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Produces: `SourceForm.consumes: bool` — `getattr(NORMALIZERS.get(fmt), "consume", False)`; False for an unknown format.

- [ ] **Step 1: Tests.** Flip the parametrized case `(_no_file, "sources")` in `test_a_card_opens_while_its_setup_misses_something` into a new test `test_an_emptied_upload_folder_needs_nothing(client, complete)`: after `_no_file(complete)`, `_opened(_page(client)) == set()` and the sources tab has no chip. In `test_the_tab_bar_links_the_four_pages` the flagged state must come from a missing path (`chats` not created), not an empty folder: fix its comment (and its setup if it creates `chats`); the chip stays `["fehlt"]` until Task 2. Add `test_a_claude_code_folder_without_files_flags_and_says_so(client, inst, tmp_path)`: config with `format = "claude-code"`, `path` = an existing empty `tmp_path` folder → sources card opened, the row's chips == `["keine Datei nach dem Muster **/*.jsonl"]` (use the real `files_glob` of the claude-code normalizer via `NORMALIZERS["claude-code"].files_glob`), and the chip has class `red`.
- [ ] **Step 2: Run** `uv run --extra app --with pytest pytest tests/test_app_settings_web.py -q -k "emptied or claude_code_folder_without or card_opens or tab_bar_links"` → the new tests FAIL.
- [ ] **Step 3: Implement.** Add `consumes` to `SourceForm` (default `False`, after `in_instance`). In `needs_attention` replace `(s.files == 0 and not s.url)` with `(s.files == 0 and not s.consumes)`; rewrite the docstring bullet: a source of a format that consumes its files is emptied by every run, so its empty folder is no gap; only a format that reads in place and finds no file flags. In `source_line`, when `files and source.files == 0 and not source.consumes`, render `<span class="chip red" data-chip>{{ t("forms.source.no_files", pattern=source.pattern) }}</span>` instead of the count. Catalog `[forms.source]`: de `no_files = "keine Datei nach dem Muster {pattern}"`, en `no_files = "no file matching {pattern}"`.
- [ ] **Step 4: Run** the same command → PASS; then the whole file → PASS.
- [ ] **Step 5: Commit** `fix(app): an emptied upload folder no longer flags the Sources page`.

### Task 2: The tab chip names the reasons

**Files:**
- Modify: `spine_app/web/settings/__init__.py` (`needs_attention` → `attention`, `_attention_parts`, `page()` render call ~line 189)
- Modify: `spine_app/web/templates/settings.html:29`
- Modify: `spine_app/i18n/de.toml`, `en.toml` (`[settings]` / new `[settings.attention]`)
- Test: `tests/test_app_settings_web.py`

**Interfaces:**
- Consumes: `SourceForm.consumes` (Task 1).
- Produces:
  - `attention(view: SettingsView) -> dict[str, tuple[tuple[str, tuple[str, ...]], ...]]` — card → its reasons, each `(catalog key, source names)`; names only for source reasons, `()` otherwise. Empty dict when `view.config_error` is set? **No**: keep today's behaviour — `needs_attention` returns all `CARDS` on a config error; `attention` returns `{}` then and `needs_attention` handles the config-error case itself.
  - `needs_attention(view) -> frozenset[str]` unchanged signature: `CARDS` on config error, else `frozenset(attention(view))`.
  - `_attention_parts(view) -> dict[str, str]` — page → its chip text (made with `t()`), in PARTS order; `{}` on config error. Callers: `page()` passes it as `attention`; the GET /settings redirect uses `next(iter(...))` (keys) — unchanged behaviour.

Reasons (catalog keys under `[settings.attention]`, de / en):

| key | when | de | en |
|---|---|---|---|
| `no_source` | no source | keine Quelle | no source |
| `folder_missing` | `not s.exists` | Ordner fehlt | folder missing |
| `no_file` | `s.files == 0 and not s.consumes` | keine Datei | no file |
| `tags_invalid` | tags flag and `view.tags_text.strip()` | Tags ungültig | tags invalid |
| `tags_missing` | tags flag, no own text | Tag-Liste fehlt | tag list missing |
| `app_invalid` | `view.app_error` | [app] fehlerhaft | [app] invalid |
| `no_model` | `view.enrich is None and view.tag_count` | Sprachmodell fehlt | no language model |
| `no_working_copy` | a wiki without its working copy | Arbeitskopie fehlt | no working copy |

Chip text of a page: its cards' reasons in card order, each `t(key)` plus ` (name, name)` when it has names, joined with `" · "`. A source reason lists every source with that reason, in source order, under one key.

- [ ] **Step 1: Tests.** Update `test_the_tab_bar_links_the_four_pages` and `test_a_fetching_source_with_an_empty_folder_needs_nothing` to the new texts (a missing `home` folder → `["Ordner fehlt (home)"]`). Update `test_settings_frame_renders_in_english` (link text no longer "Sources incomplete"; set up a flagged state and assert e.g. `"Sources no source"` for a fresh instance). New `test_the_tab_chip_names_each_reason(client, complete)` parametrized over the changes of `test_a_card_opens_while_its_setup_misses_something` (minus the flipped one) with the expected chip on the right page: path gone → sources „Ordner fehlt (claude-chat)“; tags.txt unlinked → processing „Tag-Liste fehlt“; invalid tags → „Tags ungültig“; `_no_enrich` → „Sprachmodell fehlt“; bad `[app]` → „[app] fehlerhaft“; wiki rmtree → sinks „Arbeitskopie fehlt“. New `test_one_reason_names_every_source_it_holds(client, inst)`: two claude-chat sources (`name` a and b) with missing paths → chip „Ordner fehlt (a, b)“. Keep `assert tabs.one("[data-chip]")["title"] == "Something is still missing here"`.
- [ ] **Step 2: Run** `uv run --extra app --with pytest pytest tests/test_app_settings_web.py -q -k "tab_chip or every_source or tab_bar_links or fetching_source or in_english"` → FAIL.
- [ ] **Step 3: Implement** `attention`, adjust `needs_attention` and `_attention_parts` as above; template line 29 renders `attention[key]` as the chip text when `key in attention`. Remove `settings.attention` from both catalogs, add `[settings.attention]`. Update the module and template comments that describe the chip.
- [ ] **Step 4: Run** the full suite `uv run --extra app --with pytest pytest -q` → PASS.
- [ ] **Step 5: Commit** `feat(app): the settings' tab chip names what is missing`.
