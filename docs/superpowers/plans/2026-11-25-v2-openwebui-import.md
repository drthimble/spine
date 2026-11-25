# OpenWebUI Import (file or API) and a Name for Every Source — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new format `openwebui` reads OpenWebUI's chat export, uploaded or fetched by every
ingest from the instance's API (with text attachments), archived as "newest download + backup on
loss"; every `[[sources]]` entry gets an optional unique `name`.

**Architecture:** The fetch writes `chat-export-api.json` into the source's folder before
`ingest_path` reads it, so upload and API share one reading path (the normalizer). Ingest carries
a per-entry `IngestEntry` (format, name, fetch settings) instead of `(path, source)` pairs and
stamps `source_name` into each event's meta. The archive gains `keep_latest`, used for formats
whose normalizer has a `covers(old, new)` predicate.

**Tech Stack:** Python 3.14, stdlib (`urllib`, `json`, `lzma`), Flask + Jinja (spine_app), pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-v2-openwebui-import-design.md` (German; read it
whole before any task — section numbers below are its §).

## Global Constraints

- Python 3.14 only stdlib for the core; no new dependencies.
- Full test run: `uv run --extra app --with pytest pytest` (without `--with pytest` the app tests
  are skipped silently). Single files the same way with a path.
- Code, comments, docstrings, commit messages in English, in the repo's style (docstrings say
  what and why, including failure behaviour). Specs/plans stay German/English as they are.
- Every new core error text is a coded message: a code in `spine/messages.py` `CODES`, raised via
  `ConfigError(code, **params)` / the existing coded helpers, with an English and a German text in
  `spine_app/i18n/en.toml` and `de.toml`; `tests/test_config_messages.py` needs a case printing
  each new config code (`test_every_config_code_is_printed_by_a_case`).
- Every new app text exists in `en.toml` and `de.toml` (`tests/test_app_i18n.py` checks).
- The API key never appears in `spine.toml`, stdout, a log, an exception text or a rejection
  reason. Secrets only via `api_key_env` / `api_key_file` and `spine.secret.read_secret`.
- Pre-v1: no migration shims, no compat aliases, no migration comments.
- Real exports (`/Users/me/Desktop/chat-export-1795507957387.json`,
  `/Users/me/Downloads/chat-export-1795596848500.json`, `knowledge/openwebui-probe/`)
  are never copied into the repo; fixtures are synthetic, derived structurally from them.
- "source" (the event's `source`, the normalizer's, e.g. `openwebui`) and "source name" (the
  `[[sources]]` entry's `name`) are different things; never mix them in names or texts.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Work and run tests
  in the worktree `/Users/me/PycharmProjects/knowledge-pipeline/.claude/worktrees/openwebui-chat-import-0b2b1f`.

## Review Focus

1. **A new account with no chats:** `/chats/all` returns nothing → the fetch writes no file and
   the run reports no rejection (else every run of a fresh user fails with "no events parsed").
   Test in Task 4.
2. **A 200 response that is not chat data** (an HTML login page of a reverse proxy, a wrong base
   path): the fetch fails with a reason naming the content type, and writes no file. Task 4.
3. **401/403** (keys disabled, endpoint not allowed): the reason carries the hint to the three
   OpenWebUI settings and never the key. Task 4.
4. **Two sources of one format without names** (the common hand-edit): one clear config error
   telling to give each a `name`, not a crash in the app or a silent merge. Task 2.
5. **The fetch fails while uploads lie in the folder:** the uploads are still ingested, the
   failure is one rejection; `--strict` stops at it. Task 4.

---

### Task 1: Normalizer `openwebui`

**Files:**
- Create: `spine/normalizer/openwebui.py`
- Modify: `spine/normalizer/__init__.py` (register `"openwebui": OpenWebUINormalizer()`)
- Modify: `spine_app/queries/settings.py` (`FORMAT_NAMES["openwebui"] = "OpenWebUI"`, append
  `"openwebui"` to `MAIN_FORMATS`) — the app test keeps `FORMAT_NAMES == NORMALIZERS`
- Create: `tests/fixtures/openwebui/` (synthetic `chat-export-*.json` files, see Step 1)
- Test: `tests/test_normalizer_openwebui.py`, `tests/test_ingest_openwebui.py`

**Interfaces:**
- Produces: `SOURCE = "openwebui"`; `class OpenWebUINormalizer` with `source`, `files_glob =
  "chat-export-*.json"`, `consume = True`, `detect(path, text) -> bool`,
  `parse(path, text) -> Iterator[RawEvent]`, `covers(old: str, new: str) -> bool` (Task 3 uses
  it; implemented here because it reads the format); module function
  `attachment_text(entry: dict) -> str | None` (Task 4's tests reuse the guard).

- [ ] **Step 1: Write fixtures** under `tests/fixtures/openwebui/`, each a JSON array of chat
  objects shaped like the real export (§2: top-level `id`, `title`, `created_at`, `updated_at`,
  `archived`, `pinned`, `folder_id`, `meta.tags`, `chat.history.messages`, `chat.messages` stale):
  - `chat-export-basic.json`: one chat with user→assistant(`output` with `reasoning`,
    `function_call`, `function_call_output`, `message`; `content` set) and a regenerated
    assistant sibling (branch), one assistant with `error` and empty `content`, an archived chat
    with tags, a chat titled `New Chat`, an assistant with `done: false`.
  - `chat-export-output-only.json`: assistant with empty `content`, text only in
    `output[type=message].content[type=output_text]` (one with two text parts), a user message
    with only an image (`files: [{"type": "image", "url": "data:image/png;base64,…"}]`, empty
    `content`) whose child must hang on the grandparent.
  - `chat-export-attachments.json`: user message with three `files[]` of `type: "file"`: one with
    `file.data.content` = shell text, one with `file.data` = `{"status": "completed"}` only,
    one with control-character junk (`"bookmark\x01\x02..."`).
  - `chat-export-details.json`: assistant `content` with `<details type="reasoning" done="true"
    duration="3">\n<summary>Thought for 3 seconds</summary>\n> x\n</details>\nAnswer`, and the
    same for `tool_calls` and `code_interpreter`.
  - `chat-export-unknown-details.json`: assistant `content` with `<details type="mystery">`.

- [ ] **Step 2: Write failing tests** in `tests/test_normalizer_openwebui.py`:
  - `test_document_and_keys`: all events `source == "openwebui"`, `document_id ==
    compute_document_id("openwebui", chat_id)`, `key == f"{chat}:{msg}"`.
  - `test_branch_order_and_parents`: regenerated siblings both present, ordered by `timestamp`;
    `parent_key` of each is the user message's key.
  - `test_empty_content_gives_no_event_children_reattach` (error answer, image-only user).
  - `test_text_from_output_when_content_empty`: event content == part texts stripped, joined
    with `"\n\n"`.
  - `test_content_wins_over_output`.
  - `test_running_answer_skipped` (`done: false` → no event, its children reattach).
  - `test_new_chat_title_is_empty` (`meta["title"] == ""`).
  - `test_meta_fields`: `chat_id`, `message_id`, `parent_id`, `title`, `tags`, `archived`,
    `pinned`, `folder_id`, `model` (assistant only), `source_file`.
  - `test_known_details_blocks_removed`: content == `"Answer"` for all three types; a user
    message containing `<details type="reasoning">` keeps it verbatim.
  - `test_unknown_details_block_rejects` (NormalizationError naming `mystery`).
  - `test_attachment_leaf`: exactly one extra event, `role == "user"`, content == the shell text,
    `key == f"{chat}:{msg}:file:{file_id}"`, `parent_key` == the message's key, meta
    `attachment is True`, `file_id`, `file_name`, `content_type`; no event hangs on it.
  - `test_attachment_guard`: `attachment_text` returns None for text with `"\x00"`, for text
    with a C0 control char other than `\t \n \r \f`, for empty/whitespace, for a missing
    `data.content`; returns the text otherwise.
  - Rejections (each a NormalizationError with a count, before any event): not a list/dict,
    chat without string `id`, missing `history.messages` dict, message key ≠ `id`, non-string
    `content`, role `system`, `parentId` not in the chat, duplicate ids/cycles (via `walk_tree`).
  - `test_single_chat_dict_accepted`.
  - `test_covers`: `covers(old, new)` True when equal; True when an answer's `content` grew
    (old is prefix); False when a chat is missing, a message is missing, a message's content was
    edited (not a prefix), or an attachment text present in old is missing/different in new;
    False when `old` is not valid JSON; title/tag changes do not matter.

- [ ] **Step 3: Run** `uv run --extra app --with pytest pytest tests/test_normalizer_openwebui.py -q` → FAIL (module missing).

- [ ] **Step 4: Implement** `spine/normalizer/openwebui.py` following `claude_chat.py`'s
  structure (module docstring describing both ways and the rules of §5; `_check` over the whole
  file first; `walk_tree` with `parent_id = parentId`, sort key `(timestamp, index in parent's
  childrenIds, index in dict)`; `nearest_anchor`; `epoch_iso` for `ts`). Details stripping:
  `re.compile(r'<details type="(reasoning|tool_calls|code_interpreter)"[^>]*>.*?</details>',
  re.S)` on assistant content only; any remaining `<details type="([^"]*)"` in an assistant's
  content is the unknown-type rejection. Title placeholder constant `_PLACEHOLDER_TITLE =
  "New Chat"`. `covers` parses both as the export (array or dict), builds
  `{(chat, msg): content}` and `{(chat, msg, file_id): text}` from the raw `content` (not the
  normalized text) and `file.data.content`, and checks every old entry per §7.

- [ ] **Step 5: Ingest test** `tests/test_ingest_openwebui.py`, modelled on
  `test_ingest_claude_chat.py`: ingesting the fixture folder appends events and removes the files
  (`consume`); a second ingest of the same content is all duplicates (`n_new == 0`).

- [ ] **Step 6: Run** both test files and `tests/test_app_settings_web.py tests/test_app_i18n.py`
  → PASS (add the `format.names` text only if FORMAT_NAMES' value were None — it is not).

- [ ] **Step 7: Commit** `feat(normalizer): read OpenWebUI's chat export`.

---

### Task 2: A name for every source

**Files:**
- Modify: `spine/config.py` (`SourceEntry`, `_SOURCE_KEYS`, parse loop ~:841)
- Modify: `spine/messages.py`, `spine_app/i18n/en.toml`, `de.toml` (new config codes)
- Modify: `spine/ingest.py` (`IngestEntry`, `IngestRun`, `ingest_path`, `StrictAbort`)
- Modify: `spine/cli.py` (`_ingest_targets`, `_source_entries`, `_print_ingest`,
  `_print_mirror`, ingest parser: `--name`)
- Modify: `spine/check.py` (`_check_source` subject)
- Test: `tests/test_config.py`, `tests/test_config_messages.py`, `tests/test_ingest.py`,
  `tests/test_cli.py`, `tests/test_check.py`

**Interfaces:**
- Produces (config): `SOURCE_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")`;
  `SourceEntry(path: str, format: str, resolved: str, name: str, url: str | None = None,
  api_key_env: str | None = None, api_key_file: str | None = None, timeout: float | None = None)`
  — `name` is the given one or the format. (The fetch fields are parsed in Task 4; add them to
  the dataclass now so Task 4 only adds parsing.)
- Produces (ingest): `@dataclass(frozen=True) class IngestEntry: path: str; format: str; name:
  str; fetch: FetchSettings | None = None` (FetchSettings defined in Task 4; type it as `object |
  None` here or forward-declare); `IngestRun(entries: Sequence[IngestEntry], ...)`, whose
  `ingest()` and `mirror()` yield `(entry: IngestEntry, summary_or_result)`;
  `ingest_path(path, *, source: str, name: str | None = None, ...)` (`name` defaults to
  `source`); `StrictAbort(entry: IngestEntry, error)` message
  `strict abort [<name> <path>]: …`.
- Produces (cli): `_source_entries(args) -> (list[IngestEntry] | None, rc)`.

- [ ] **Step 1: Failing config tests** in `tests/test_config.py`:
  - `test_source_name_defaults_to_format` (`cfg.sources[0].name == "openwebui"` without `name`).
  - `test_source_name_given`.
  - `test_source_name_rule` (`"Home"`, `"1x"`, 41 chars → ConfigError code `config.source_name`;
    `"claude-chat-export"`, `"home_2"` accepted).
  - `test_source_name_taken` (two entries same format, no name → code `config.source_name_taken`
    with both numbers; also explicit duplicate names across formats).
  And a case per new code in `tests/test_config_messages.py`.

- [ ] **Step 2: Run** them → FAIL.

- [ ] **Step 3: Implement** in `spine/config.py`: `_SOURCE_KEYS` gains `"name"` (Task 4 adds the
  fetch keys); codes in `messages.py`:
  - `"config.source_name": "[[sources]] #{number}: name {name!r}: a lowercase letter, then up to 39 lowercase letters, digits, _ or -"`
  - `"config.source_name_taken": "[[sources]] #{number}: name {name!r} is taken by [[sources]] #{other}; give each source of one format its own `name`"`
  with German texts in `de.toml`, English in `en.toml` (same section as `sources_incomplete`).

- [ ] **Step 4: Failing ingest/cli/check tests:**
  - `tests/test_ingest.py::test_source_name_in_meta`: every appended event's `meta["source_name"]
    == "home"` when ingested with `name="home"`; `== "chatgpt"` with the default.
  - `tests/test_cli.py::test_ingest_lines_show_the_name`: `  [home] <path>: n_files=…`.
  - `tests/test_cli.py::test_ingest_name_flag`: `spine ingest <file> --source openwebui --name
    home` stamps `home`; `--name` without a path is the misused-flag error (extend the existing
    `misused` list); `--name Bad` is rc 2 with the `SOURCE_NAME` rule text.
  - `tests/test_check.py`: the subject of a source is `source <name> <path>`.

- [ ] **Step 5: Implement**: `ingest_path` stamps the name by wrapping `normalizer.parse(...)`
  with `dataclasses.replace(raw, meta={**raw.meta, "source_name": name})` before `build_events`
  (meta is not part of the id — `spine/schema.py` `content_hash_id`). Replace the `(path,
  source)` pairs everywhere (`IngestRun`, `mirrored`, `mirror`, `cli._print_*`, `cmd run` at
  `spine/cli.py:~1328`) by `IngestEntry`; print `entry.name`. Update existing tests that build
  pairs or `SourceEntry(...)` directly.

- [ ] **Step 6: Run** the full suite → PASS.

- [ ] **Step 7: Commit** `feat(config)!: give every source a name`.

---

### Task 3: Archive — newest download plus backup on loss

**Files:**
- Modify: `spine/archive.py` (new `Archive.keep_latest`, module docstring layout block)
- Modify: `spine/ingest.py` (`ingest_path` chooses `keep_latest` when the normalizer has `covers`)
- Test: `tests/test_archive.py`, `tests/test_ingest_openwebui.py`

**Interfaces:**
- Consumes: `OpenWebUINormalizer.covers(old: str, new: str) -> bool` (Task 1); `name` in
  `ingest_path` (Task 2).
- Produces: `Archive.keep_latest(fmt: str, name: str, file: Path, covers: Callable[[str, str],
  bool]) -> None`. Layout `<root>/<fmt>/<name>/chat-export.json.xz` (main) and backups via the
  existing `_dated_name(main, "chat-export.json")` → `chat-export.json.<YYYYMMDDTHHMMSS>[-n].xz`
  (this naming replaces the spec's `chat-export.<ts>.json.xz`; update §7 of the spec in this
  task's commit).

- [ ] **Step 1: Failing tests** in `tests/test_archive.py` (use two tiny JSON exports and a
  stub `covers`, plus one test with the real `OpenWebUINormalizer().covers`):
  - `test_keep_latest_first_file_becomes_main` (content byte-identical after unpacking).
  - `test_keep_latest_covered_replaces_main_without_backup`.
  - `test_keep_latest_not_covered_moves_main_to_backup` (backup holds the old bytes).
  - `test_keep_latest_unreadable_main_counts_as_not_covered` (main is not xz → it becomes a
    backup, the new file the main; the broken file is kept).
  - `test_keep_latest_failure_leaves_source_and_no_temp` (archive root read-only → OSError
    raised, no `.tmp` left).
  - `test_keep_latest_never_deletes` (three uncovered files in a row → main + two backups).
  In `tests/test_ingest_openwebui.py`: with an `Archive`, ingesting `chat-export-basic.json`
  writes `<root>/openwebui/<name>/chat-export.json.xz`, not a `<sha12>-…` file; a following
  upload that drops a chat leaves one backup; an upload lacking an attachment text present in
  the main leaves one backup.

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement** `keep_latest`: main missing → `_write_xz(file, main, level, None)`;
  else read main fully (`lzma.open(...).read().decode("utf-8")`; any `_FILE_ERRORS` or
  `UnicodeDecodeError` → not covered) and `file.read_text("utf-8")`; covered → `_write_xz` over
  main; not covered → `os.replace(main, _dated_name(main, "chat-export.json"))` then
  `_write_xz(file, main, …)`. In `ingest_path`: `if hasattr(normalizer, "covers"):
  archive.keep_latest(source, name, file, normalizer.covers) else: archive.keep(source, file)`;
  error handling unchanged (`unarchived`, file not removed). Extend the archive module
  docstring's layout block and the `ingest_path` docstring.

- [ ] **Step 4: Run** the suite → PASS.

- [ ] **Step 5: Commit** `feat(archive): keep a format's newest download, back it up on loss`.

---

### Task 4: The fetch

**Files:**
- Create: `spine/normalizer/openwebui_api.py`
- Modify: `spine/normalizer/openwebui.py` (`fetch = staticmethod(openwebui_api.fetch)` on the
  class)
- Modify: `spine/config.py` (fetch keys), `spine/messages.py` + catalogs (codes)
- Modify: `spine/ingest.py` (`FetchSettings`, fetch step in `IngestRun.ingest`)
- Modify: `spine/cli.py` (`_source_entries` passes fetch settings)
- Test: `tests/test_openwebui_api.py`, `tests/test_config.py`, `tests/test_ingest_openwebui.py`

**Interfaces:**
- Consumes: `SourceEntry.url/api_key_env/api_key_file/timeout` (Task 2), `IngestEntry` (Task 2),
  `spine.request.bearer_request`, `spine.secret.read_secret`, `spine.fsio.replace_atomically(path, fill)`.
- Produces:
  - `class FetchError(Exception)` in `openwebui_api` — message safe to print (never the key).
  - `fetch(url: str, api_key: str, timeout: float, folder: Path) -> Path | None`: writes
    `folder / "chat-export-api.json"` (JSON array, UTF-8, atomic) and returns it; returns None
    without writing when the instance has no chats.
  - `FETCH_FILE = "chat-export-api.json"`, `DEFAULT_TIMEOUT = 300.0`.
  - `@dataclass(frozen=True) class FetchSettings: url: str; api_key_env: str | None;
    api_key_file: str | None; timeout: float` in `spine/ingest.py`.

- [ ] **Step 1: Failing config tests**: `url` + `api_key_file` parsed (`api_key_file` anchored
  like other `_file` keys via `_secret_source`); `timeout` positive number, default None (the
  fetch uses `DEFAULT_TIMEOUT`); codes, each with a messages case:
  - `config.source_no_fetch`: `"[[sources]] #{number}: format {format!r} fetches nothing; `url`, api_key_env, api_key_file and timeout are for {formats}"` — when the format's normalizer has no `fetch`.
  - `config.source_fetch_needs_url`: `"[[sources]] #{number}: {key} needs `url`"`.
  - `config.source_url_needs_key`: `"[[sources]] #{number}: `url` needs api_key_env or api_key_file"`.
  - an invalid `url` reuses `_check_base_url(url, f"[[sources]] #{number}:", "url")`.

- [ ] **Step 2: Failing fetch tests** in `tests/test_openwebui_api.py`, against a local
  `http.server.ThreadingHTTPServer` on 127.0.0.1 serving scripted responses:
  - `test_ndjson_becomes_array` (two chats as NDJSON, `application/x-ndjson`) → file is a JSON
    array equal to the two objects; the request carried `Authorization: Bearer <key>`.
  - `test_array_response_accepted` (older versions).
  - `test_no_chats_writes_nothing` (empty body and `[]`) → returns None, no file. *(Review 1)*
  - `test_html_200_fails` (`text/html` login page) → FetchError naming the content type, no
    file. *(Review 2)*
  - `test_401_and_403_hint` → FetchError text contains `ENABLE_API_KEYS` and
    `API_KEYS_ALLOWED_ENDPOINTS`, and not the key. *(Review 3)*
  - `test_broken_ndjson_fails`, `test_timeout_fails` (server sleeps > timeout), `test_500_fails`
    → no file left, no temp file left.
  - `test_attachment_text_inserted`: a chat whose user message has `files: [{"type": "file",
    "id": "f1", "file": {"id": "f1", "data": {"status": "completed"}}}]`; `/api/v1/files/f1`
    returns `{"id": "f1", "data": {"content": "TEXT"}}` → the written file has
    `files[0].file.data.content == "TEXT"`, `status` kept.
  - `test_attachment_404_keeps_reference`, `test_attachment_500_fails_the_fetch`,
    `test_image_files_not_requested` (no request for `type: "image"`).
  - `test_key_never_in_any_message`: run every failing case with key `sk-SECRET123` and assert
    it is in no exception text.
  - `test_existing_fetch_file_replaced` (a previous rejected `chat-export-api.json` is
    overwritten).

- [ ] **Step 3: Run** → FAIL.

- [ ] **Step 4: Implement** `openwebui_api.fetch`: `bearer_request(f"{url.rstrip('/')}/api/v1/chats/all",
  api_key=api_key)`, `urllib.request.urlopen(req, timeout=timeout)`; read the body streamed line
  by line; first non-blank char `[` → `json.load` of the whole body, else one JSON object per
  non-blank line; a non-JSON body or a content type outside `application/json` /
  `application/x-ndjson` → FetchError `"cannot fetch {url}: not chat data ({content type})"`;
  HTTP errors → `"cannot fetch {url}: HTTP {code} {reason}"` plus, for 401/403, the hint
  `"; check ENABLE_API_KEYS=true, ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS and API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files on the instance and that the key is valid"`;
  `URLError`/`TimeoutError`/`OSError` → `"cannot fetch {url}: {typed_text(exc)}"`. Then for each
  `files[]` entry of `type == "file"` with an id, `GET {url}/api/v1/files/{id}`: 200 with a
  string `data.content` → set `entry["file"]["data"]["content"]` (create `file`/`data` dicts if
  absent); 404 → leave; other errors → FetchError. Write with `spine.fsio.replace_atomically`
  (`spine/fsio.py`). The `url` in messages is the configured base URL (config forbids
  credentials in it).

- [ ] **Step 5: Failing ingest tests** in `tests/test_ingest_openwebui.py` (monkeypatch
  `openwebui_api.fetch` or use the local server):
  - `test_fetch_runs_before_the_folder_is_read` (the fetched file's events are in; file removed).
  - `test_fetch_failure_is_one_rejection_uploads_still_ingested` *(Review 5)*:
    `summary.rejected == [(url, reason)]`, an upload in the folder is ingested, `n_files`
    counts the fetch attempt.
  - `test_fetch_failure_strict_aborts`.
  - `test_unreadable_key_is_a_rejection` (`api_key_file` missing → reason from `read_secret`,
    which names the file, never a key).

- [ ] **Step 6: Implement** in `IngestRun.ingest`: for an entry with `fetch`, before
  `ingest_path`: `key = read_secret("api_key", env, file)` (ValueError → rejection), then
  `NORMALIZERS[entry.format].fetch(url, key, timeout or DEFAULT_TIMEOUT, Path(entry.path))`;
  a `FetchError`/`ValueError` becomes a pre-summary with `n_files=1, n_rejected=1, rejected=[(url,
  reason)]` added to the entry's summary (with `strict`: raise `StrictAbort`). `_source_entries`
  builds `FetchSettings` from `SourceEntry` when `url` is set. The fetch also runs for `spine run`
  (same helper).

- [ ] **Step 7: Run** the suite → PASS.

- [ ] **Step 8: Commit** `feat(ingest): fetch an OpenWebUI source's chats before reading it`.

---

### Task 5: App — names, OpenWebUI URL and key

**Files:**
- Modify: `spine_app/queries/settings.py` (`SourceForm`, `_source`, `instance_folder`,
  `in_instance_folder`, `source_key_name`)
- Modify: `spine_app/web/settings/sources.py` (`add_source`, new `save_fetch` route, suggested
  paths, `INSTANCE_FOLDERS` use)
- Modify: `spine_app/queries/overview.py` (`SourceInfo.name`)
- Modify: `spine_app/web/templates/_settings_sources.html`, `_forms.html` (`source_line`),
  `overview.html` if it builds the label itself
- Modify: `spine_app/i18n/en.toml`, `de.toml`
- Test: `tests/test_app_settings_web.py`, `tests/test_app_overview.py`, `tests/test_app_i18n.py`

**Interfaces:**
- Consumes: config `SOURCE_NAME`, `SourceEntry` fields (Tasks 2, 4); `write_secret(instance,
  name, value) -> str` (`spine_app/config_edit.py:213`); the `_edit(..., typed=, what="key")`
  pattern of `save_enrich` (`spine_app/web/settings/processing.py:125-161`).
- Produces: `instance_folder(name: str) -> str` = `f"knowledge/{name}"`;
  `in_instance_folder(name: str, fmt: str, path: str) -> bool`; `source_key_name(name: str) ->
  str` = `f"source-{name}-api-key"`; `SourceForm` gains `name: str`, `url: str`, `key_set: bool`.

- [ ] **Step 1: Failing tests** (follow the existing ones around
  `tests/test_app_settings_web.py:319-630`):
  - `test_add_form_has_a_name_field_prefilled_with_the_format`.
  - `test_add_source_writes_the_name_and_its_folder` (`name = "home"`, `path =
    "knowledge/home"`, folder created).
  - `test_name_taken_is_refused` (replaces the "same format, same folder" refusal test
    `test_same_source_twice_is_refused`; refusal names the name); `test_bad_name_is_refused`.
  - `test_openwebui_add_with_url_and_key`: key file `secrets/source-home-api-key` written with
    mode 0600 holding the key; entry has `url` and `api_key_file =
    "secrets/source-home-api-key"`; the key is in no response body.
  - `test_openwebui_url_without_key_refused`, `test_key_without_url_refused`.
  - `test_openwebui_without_url_is_an_upload_source` (accepts `chat-export-*.json` uploads).
  - `test_save_fetch_changes_url_keeps_key_when_empty`, `test_save_fetch_removes_url_and_key_file_entry`.
  - `test_two_openwebui_sources_two_rows` (card summary lists both names; rows titled `home ·
    OpenWebUI` and `firma · OpenWebUI`); a default-named source shows just the format name.
  - Overview: source line shows the name rule above.

- [ ] **Step 2: Run** → FAIL.

- [ ] **Step 3: Implement.** Name field: prefilled with the format when no source uses that
  name, else empty; required. Always write `name` into new entries. Folder
  `instance_folder(name)` for every format but `READ_IN_PLACE`. Duplicate check: the name
  against every entry's effective name (`entry.get("name") or entry.get("format")`). OpenWebUI
  fields `url` and `api_key` show only for `openwebui` (CSS like the "Other folder…" field, no
  JavaScript). `save_fetch(index)` at `POST /settings/sources/<int:index>/fetch` with the stale
  check of `remove_source` (hidden `path`). Source label: name when it equals the format →
  `format_name(format)`; else `"{name} · {format_name}"`. Card summary: those labels. Remove
  leaves the secret file in place unless the sinks' remove already deletes their secrets — then
  do the same (check `drop_named`'s callers in `spine_app/web/settings/sinks.py`).

- [ ] **Step 4: Run** the full suite → PASS.

- [ ] **Step 5: Commit** `feat(app): name sources, set an OpenWebUI source's URL and key`.

---

### Task 6: Docs

**Files:**
- Modify: `docs/sources.md`, `spine.toml.example`, `docs/extending.md`, `docs/app.md`,
  `docs/architecture.md` (only if it lists formats)

- [ ] **Step 1: Write** per spec §11: in `docs/sources.md` an OpenWebUI section with both ways,
  the three settings verbatim

  ```
  ENABLE_API_KEYS=true
  ENABLE_API_KEYS_ENDPOINT_RESTRICTIONS=true
  API_KEYS_ALLOWED_ENDPOINTS=/api/v1/chats,/api/v1/files
  ```

  the group permission "API Keys" for non-admins, the key command

  ```bash
  umask 077 && mkdir -p secrets && pbpaste > secrets/source-home-api-key
  ```

  the archive rule (§7), attachments only via the API and no images, the fetch on every ingest
  (no incremental fetch), two instances with names, `spine ingest <file> --source openwebui
  --name home` for re-ingesting from the archive. `name` for every source in `docs/sources.md`
  and `spine.toml.example` (with a commented `openwebui` entry). `docs/extending.md`: the
  optional normalizer members `fetch` and `covers`. `docs/app.md`: the name, URL and key fields.

- [ ] **Step 2: Check** `grep -rn "\[\[sources\]\]" docs spine.toml.example` shows `name` where
  entries are listed; `uv run --extra app --with pytest pytest -q` still passes (some tests read
  `spine.toml.example`).

- [ ] **Step 3: Commit** `docs: OpenWebUI sources and source names`.

---

### Task 7: Verify against the real data

No code; run in the worktree, outputs into a scratch instance under `knowledge/openwebui-verify/`
(gitignored).

- [ ] **Step 1:** A scratch `spine.toml` with `db`, `[archive]`, and two sources: `home`
  (`openwebui`, `url = "https://openwebui.example.com"`, `api_key_file = "../../secrets/openwebui.key"`
  or the right relative path) and `firma` (`openwebui`, upload only).
- [ ] **Step 2:** Copy `/Users/me/Downloads/chat-export-1795596848500.json` into
  `firma`'s folder; run `uv run spine --config <scratch>/spine.toml ingest`. The API key call
  must be run by the user (the permission check blocks Claude): hand them the command.
  Expected: no REJECTED line; `[home]` and `[firma]` lines.
- [ ] **Step 3:** Check with a short `python3 -I` script over the DB: firma's assistant events
  == assistant messages with text in `content` or `output` (expected 63 of 64 answers: 64 minus
  the one empty error answer — recount from the file, do not trust this number); home has one
  attachment leaf for `start_all.sh` in "Funktion des Scripts" and none for the alias.
- [ ] **Step 4:** Copy `/Users/me/Desktop/chat-export-1795507957387.json` into `home`'s
  folder and ingest again: the chats also in the API give `n_duplicate`, not new events.
- [ ] **Step 5:** Ingest again without changes: `n_new=0`; the archive has
  `openwebui/home/chat-export.json.xz` and `openwebui/firma/chat-export.json.xz` and no new
  backup after the unchanged run (the browser upload in Step 4 may have created one in `home`,
  since it lacks the attachment text — expected).
- [ ] **Step 6:** Report the numbers to the user.
