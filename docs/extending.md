# Extending Spine

Spine has four extension points: a **normalizer** (a source format), a **sink** (a provider), an
**LLM client** and a **forge** (a wiki's host). Each is a small Protocol and a concrete class,
the normalizer, sink and forge also one registry entry; a generic engine does the rest (the table is in
[architecture.md](architecture.md#the-big-picture)). Keep the core **standard library only**. Three
smaller recipes follow: [a coded message of the core](#adding-a-coded-message),
[a text of the app](#adding-a-ui-text) and [the app's look](#changing-the-apps-look).

---

## Adding a normalizer (a new source format)

A normalizer turns a source file into ordered `RawEvent`s; the ingest engine adds identity.

**1. Implement the `Normalizer` Protocol** (`spine/normalizer/base.py`):

```python
class Normalizer(Protocol):
    source: str
    files_glob: str | tuple[str, ...]
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator: ...   # of RawEvent
```

- `source` is what its events record; two formats may share one (`claude-chat` and its
  older name `claude-chat-export` do).
- `files_glob` finds the format's files in a folder: an exact name (`conversations.json`) keeps
  foreign files out, a pattern (`*.md`, `**/*.jsonl`) takes every match, a tuple the matches of
  each (`file_patterns` gives a format's patterns as a tuple). `detect` still guards
  each file found.
- `detect` is a cheap signature check that must reject other formats. In a folder, a file
  `detect` turns down is skipped quietly, so a format whose files only its own `files_glob`
  finds may accept any text and leave the shape to `parse`, which rejects with a reason
  (claude-chat does: a drifted file is rejected, never skipped).
- `parse` yields `RawEvent`s (`spine/schema.py`), **parents before children**: the content
  fields `source, document_id, role, content, ts, ts_source, meta`, plus two file-local handles,
  `key` (unique in the file) and `parent_key` (the `key` of the turn before it; `None` for a
  chat's first turn; a linear source takes the previous turn). A file may hold several chats.
  **Never set `id`/`prev_id`**: the engine turns `parent_key` into `prev_id` and hashes the
  identity; `key`/`parent_key` are not stored. A duplicate `key`, a `parent_key` not seen before
  it or a child in another chat rejects the file.
- The shared helpers in `spine/normalizer/base.py`: `walk_tree` (a chat with forks in order,
  parents first, the oldest sibling first; it rejects a node without an id, a repeated id and a
  node no root reaches), `nearest_anchor` (the `parent_key` of a turn whose parent was dropped),
  `ts_fields`, `source_file`, `json_lines` (what to do with a bad line is the format's choice:
  claude-code skips it, hermes and hermes-legacy reject the file).

Five members are optional, so not in the Protocol (ingest asks with `getattr` or `hasattr`):

- `read(path) -> str`: the text `detect` and `parse` get, for a file that is not the text itself
  (the official claude.ai export reads the `conversations.json` inside its zip). Without it ingest
  reads the file as UTF-8.
- `versions(text) -> dict[str, str]`: for a way in that fetches only what changed, the chats of a
  file by the provider's id, each with its state there. Ingest notes them once the events are in
  (`EventLog.note_fetched`), and what chooses the chats leaves out those in the same state.
- `consume = True`: ingest deletes each file once its events are in (also when all were known
  already); a rejected file stays, one that cannot be deleted is a `NOT REMOVED` warning. Every
  format but claude-code sets it; a source whose files are the user's only copy (Claude Code's
  transcripts) must not. With `[archive]` such a file is archived first
  ([sources.md](sources.md#keeping-the-raw-files)).
- `fetch(url, api_key, timeout, folder) -> Path | None`: for a format that can fetch its
  exports from a server (OpenWebUI, `spine/normalizer/openwebui_api.py`). Its `[[sources]]`
  entry then takes `url`, `api_key_env` or `api_key_file`, and `timeout` (a config error on any
  other format). In the app, a source of such a format gets a form for its URL and key
  (`FETCH_FORMATS`); the add-source form shows these fields by a CSS rule in `app.css` that
  names `openwebui`, which a new format extends. Before ingest reads such an entry's folder,
  `IngestRun` calls it with the base URL, the key (read by `read_secret`) and the timeout in
  seconds (None when the entry sets none: the fetch applies its own default); it writes one
  file on the format's `files_glob` into `folder` and returns its path, or None when there was
  nothing to fetch. It must raise `spine.normalizer.base.FetchError`, whose text
  never holds the key, for every failure: that is one rejection of the URL, and the folder is
  still read. Any other exception stops the run, as a bug. A one-off `spine ingest <path>` never
  fetches.
- `covers(old, new) -> bool`: for a format whose every file holds the whole account, so that
  the archive keeps only the newest download per source name, `Archive.keep_latest`, instead of
  each upload. It gets the texts of the newest archived download and of the file just read and
  says whether the new one still holds everything of the old one; False makes the old one a
  dated backup. It must return False, not raise, for a text it cannot read. The archive names
  the files `chat-export.json.xz` whatever the format (OpenWebUI's name, the only user so far).
  It only matters with `consume = True`.

**2. Get `document_id` right; it matters most.** It anchors the chat: **stable across re-exports
of the same chat** and **distinct across chats**. Use `schema.compute_document_id(source,
anchor)`. Perplexity anchors on the first user question; a source whose chats open with the same
template may need another anchor. Choose deliberately.

**3. Normalize only the format, leave the text alone.** Strip your format's markup, logos and
citation artefacts in `parse`. Do **not** casefold or strip whitespace or punctuation: the
engine applies Unicode NFC and drops NUL bytes, nothing more.

**4. Register it** in `NORMALIZERS` (`spine/normalizer/__init__.py`):

```python
NORMALIZERS = {
    "perplexity": PerplexityNormalizer(),
    # …
    "yourformat": YourNormalizer(),
}
```

The `--source` choices of `spine ingest` and the formats `[[sources]]` accepts come from it.

**5. Test** as `tests/test_normalizer_*.py` and `tests/test_ingest_idempotency.py` do: `detect`
true and false; a golden `parse` (the `(role, content)` sequence); `document_id` stable across
trivial drift; growth and forks end to end with real export fixtures.

Examples: `spine/normalizer/claude_code.py` (JSONL, one record per line, a recursive glob,
defensive parsing) and `spine/normalizer/hermes.py` (JSONL, one session per line, a linear chat
with a content-prefix drop list and the repeats of a compaction dropped by `message_uid`).

---

## Adding a sink (a new provider)

A sink writes each chat to a provider, by default as one rendered document per branch. The
engine (`spine/sink/runner.py`, the cursor, `render.py`, `spine/branches.py`) is provider-neutral:
you do not touch it.

**1. Implement the `Sink` Protocol** (`spine/sink/base.py`) in `spine/sink/<provider>.py`:

```python
class Sink(Protocol):
    namespace: str
    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None: ...

# SinkDocument(document_id, content, context, timestamp, tags)
```

`upsert` writes or replaces one document keyed by `doc.document_id`; model it on
`HindsightSink.upsert` (`spine/sink/hindsight.py`, one `urllib` POST). `async_` is a hint the
runner sets for a sink's `async_sources`; a provider without an async mode accepts the argument
and leaves `async_sources` out of its keys (step 2), as the radar does.

`namespace` is the sub-target the sync cursor is kept by, beside the provider name:
`HindsightSink` gives `<connection>/<bank>` (`spine.config.cursor_namespace`), `WikiSink` its
repo's resolved path. It lets one provider sync to two targets without their cursors colliding;
`""` for a provider without sub-targets. `spine.config.cursor_namespace` gives the same key from
a `SinkConfig`, for what reads the cursors without building the sink (the restore preview).

**Optional hooks.** The runner and the CLI look for them with `getattr`; the docstring of `Sink`
in `spine/sink/base.py` is their contract.

| Hook | What it does | Example |
|---|---|---|
| `render_chat(document_id, events, tags) -> list` | the items `upsert` gets for the chat instead of `render_branch`'s one per branch: another shape per branch, or one per chat; a raise fails the chat | `RadarSink` (the user turns per branch); `HindsightSink` with `with_author` (only the `context`); `WikiSink`, `HindsightSummarySink` (one per chat) |
| `home` (attribute) | the home wiki's working copy: the chat waits until the home wiki has its file for the chat as it is now | `WikiSink` of another wiki, `HindsightSummarySink` |
| `delivered()`, `outdated(doc, content_hash)` | a correction pass at the end of every sync: items whose copy differs are sent again | `HindsightSummarySink` |
| `extracting() -> set[str]` | with `delivered`: the item ids the provider is still writing (an async upload); the correction pass of a sink with `async_sources` skips them | `HindsightSink` (its open operations) |
| `delete(document_ids)` | `spine delete` and `spine reject` remove the chat; sync never calls it | `HindsightSink`, `WikiSink` |
| `finish() -> dict \| None` | once per sync, after the cursor (one commit per run, say) | `WikiSink` |
| `pull()` | before a command writes into the sink | `WikiSink` (its forge's branch) |
| `use_gate(verdict, known)` | gets the gate's verdict on a chat and whether this SSOT knows a chat (`wiring.gate_for`, so only where a command gates: `sync`, `run`) | `WikiSink` (its author's facts file follows what the gate would deliver; the entries of chats it does not know stay) |
| `probe() -> str` | `spine check`'s one read-only request | `HindsightSink` |
| `enrichment` (class attribute) | `"required"` or `"used"`: how the sink depends on the enrichment | `HindsightSink.enrichment = "used"` |

What to mind with them:

- **`delete`** gets the ids of all the chat's branches (`fork_doc_id`s, holding `:` and `#`;
  encode them in a URL). An id the provider does not have counts as done; raise on a real
  failure. Add the provider to `DELETING_PROVIDERS` (`spine/sink/__init__.py`) too: `spine delete
  --sink` names the deleting sinks it did not touch from it without building them (a test holds
  it equal to the sinks that have `delete`). A sink without `delete` is reported as
  `unsupported`.
- **`finish`**: a returned dict is printed as `finish: key=value …` and kept in the run log; a
  `page_failures` list in it becomes `PAGE FAILED` lines and a `publish_error` a `PUBLISH FAILED`
  line, both rc 2. If `finish` raises, the run's documents are not sent again: the sink must
  catch up on its next run from state it keeps itself.
- **`pull`** raises `WikiRepoError` for a failure: `sync` skips that sink, the other commands stop
  before they change anything.
- **`outdated`** raises when the provider answers something unexpected rather than answer
  "differs": the chat then fails (rc 2) and the next run sends it in full from the retry list,
  so a broken check never sends again silently, run after run. A raise of `delivered()` or
  `extracting()` is the run's `finish_error`.
- **`probe`** sends one read-only request bounded by `PROBE_TIMEOUT` (`spine/probe.py`; read it
  at call time, so a test can set it small; `probe_get` does the GET). Return a short finding
  (ok), a `Notice` for a state that is fine but worth a note (warn: a bank not created yet), or
  raise `ProbeError` with the reason (fail). Neither may hold the key, a header, the URL or the
  response body.
- **`enrichment`**: the enrichment is all or nothing (one call makes its tags, topics and
  summary). Without `[enrich]` a sink with `"required"` is not synced (the non-LLM mode); with
  `[enrich]` a sink with `"required"` or `"used"` waits for a current enrichment. A `tags` filter
  makes any sink require it. See
  [Preconditions & the non-LLM mode](architecture.md#preconditions--the-non-llm-mode).

**2. Register it** in `SINK_BUILDERS` (`spine/sink/__init__.py`):

```python
def _build_honcho(resolved: ResolvedSink, prepared: dict) -> HonchoSink:
    c = resolved.config
    return HonchoSink(c.base_url, c.bank, **_given(api_key=c.api_key, timeout=c.timeout))


SINK_BUILDERS = {
    "hindsight": _build_hindsight,
    "radar":     _build_radar,
    "wiki":      _build_wiki,
    "honcho":    _build_honcho,
}
```

- `resolved.config` is the sink's `[sinks.<name>]` as a `SinkConfig`, with `api_key` read from
  its `api_key_env` or `api_key_file` (`None` without them; a Hindsight sink's come from its
  connection's `token_env` or `token_file`); a key it does not give is `None`, and
  `_given` leaves those out, so the constructor keeps its default. `resolved.author` is the
  top-level `author` for a Hindsight sink with `with_author = true`; `resolved.commit_author` the author of a
  wiki's commits (`author` and `author_email`, a `git.Author`; `None` for other providers);
  `resolved.home` the home wiki's sink for a sink that copies from it. `prepared` is `{}` for
  every provider but the wiki.
- Add the provider's keys to `SINK_PROVIDER_KEYS` (`spine/config.py`): the keys it takes beside
  `COMMON_SINK_KEYS`, with `with_author` only if its builder hands the author on and
  `async_sources` only if it has an async mode. A test holds this table equal to
  `SINK_BUILDERS`; any other key on its table is a config error when `spine.toml` is loaded.
  A key of its own needs a `SinkConfig` field (`None` when absent) and its check in
  `_parse_sink`. A secret never stands in `spine.toml`: take `api_key_env` and `api_key_file`.
- `load_config` requires what `_SINK_NEEDS` lists for a provider (the radar: `base_url` and
  `bank`). A provider without banks still takes `bank`, as its `namespace` (the radar:
  `bank = "radar"`). A provider whose address Thalamus should read too gets a
  connection table of its own, as Hindsight has (`CONNECTIONS`, `_parse_hindsight_connection`).
- A default that the CLI or the app needs too is a module constant that `load_config` fills in
  (`DEFAULT_MAX_CHAT_AGE_DAYS` in `spine/config.py`, `DEFAULT_BRANCH` and
  `DEFAULT_PUSH_ATTEMPTS` in `spine/wiki/forge.py`), so every reader sees the effective value.
- Give the provider's keys a commented example in [`spine.toml.example`](../spine.toml.example).

**3. Mind the contract the engine assumes:**

- **Sending again must be harmless.** A sync sends a whole chat (every branch, the shared prefix
  included) whenever it grows, and a failed one again on the next sync. Hindsight **replaces**
  the document under its stable `fork_doc_id` (verified live, see
  [architecture.md](architecture.md#invariants--gotchas-read-before-changing-things)); the radar
  **skips** a turn whose `id` it already stores. A provider that can do neither needs
  delete-then-write or a full rebuild: revisit the seam then.
- **Raise on failure.** `upsert` must raise when the provider refuses (urllib's `HTTPError` does).
  The runner puts the chat on the retry list; a swallowed error is a document that never arrives.
- **`fork_doc_id` is derived, never stored**: it is recomputed from the chat's tree each sync.

**4. Test** without the network: the provider's `upsert` against a stubbed `urlopen`
(`tests/test_sink_hindsight.py`, `tests/test_sink_radar.py`), the engine with `FakeSink`
(`tests/fakes.py`: replace on `document_id`, with `delete` and `finish`), as
`tests/test_sink_runner.py` does (growth replaces the trunk document, a fork adds one, `replay()`
reaches the same state).

**5. Verify against the live provider's own state** (its document listing, recall results), not
an agent's chat answer about it.

---

## Adding an LLM client (a new enrichment backend)

The enrichment talks to an LLM through a `ChatClient`. The one Spine has, `OpenAIChatClient`,
speaks any OpenAI-compatible `/chat/completions` endpoint, so `[enrich] base_url` reaches most
local and hosted models without code: Ollama (`http://localhost:11434/v1`), a llama.cpp server
(`http://localhost:8080/v1`), vLLM, a LiteLLM proxy (which also fronts APIs of another shape).
A new client is needed only for an API of another shape that none of them covers.

**1. Implement the `ChatClient` Protocol** (`spine/enrich/llm.py`):

```python
class ChatClient(Protocol):
    model: str
    def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...
    def probe(self) -> str | Notice: ...

# Completion(content, finish_reason, input_tokens, output_tokens, thinking=False)
```

- `messages` are OpenAI-style `{"role": …, "content": …}` dicts; translate them if your API
  takes another shape.
- `response_format` is an OpenAI-style strict `json_schema` (from `spine/enrich/schema.py`) or
  `None`. Map it to your API's structured output: without it the model tends to drop keys, and
  every invalid answer costs a repair round.
- Return a `Completion`: `content` is the answer text (`""` for none); `finish_reason` is
  `"length"` when the answer was cut off at the output limit (map your API's equivalent: a
  cut-off answer fails the chat at once instead of being repaired); `input_tokens` and
  `output_tokens` are integers or `None`, never anything else (they are summed); `thinking` is
  `True` when the answer shows that the model thought first, if your API tells.
  `spine check --enrich` reads `thinking`.
- **Raise on any failure** with a message that says why: it becomes the chat's failure reason.
  `OpenAIChatClient` raises an `EndpointError` (a `RuntimeError` with the HTTP code in `status`)
  carrying the first 500 characters of the answer's body, e.g. the endpoint's "context length
  exceeded"; `spine check --enrich` reads `status` to tell a refusal (400, 422). It sends a
  request once more at once when the connection dropped, never after an HTTP error or a timeout.
- `model` is stored with every enrichment.
- `probe()` is `spine check`'s one read-only request, with the rules of a sink's probe above.
  After a finding that is no `Notice`, `spine check` asks the model a test question through
  `complete`; see [Thinking models](enrichment.md#thinking-models).
- Optional, outside the Protocol: `max_output_tokens` (the limit the client sends; the failure of
  a cut-off answer names it).

**2. Build it** in `build_llm_client` (`spine/wiring.py`) instead of `OpenAIChatClient`. It gets
the whole `EnrichConfig`, its `api_key` read from `api_key_env` or `api_key_file` (`None` without
them); pass on what the client needs: `base_url`, `model`, `api_key`, `timeout`,
`max_output_tokens`, `sampling` (the sampling parameters that are set, a dict; send only these),
`extra_body`. `tags`, `language` and `max_input_tokens` belong to the enricher. `extra_body` is a
free TOML table that `OpenAIChatClient` merges into every request body; give it the meaning that
fits your API, or raise on a non-empty one rather than drop it silently.

**3. Test** without the network: give the client an injectable `transport` like
`OpenAIChatClient`'s, or stub `urlopen` (`tests/test_enrich_llm.py` does both). Code that calls an
LLM is tested against `FakeChatClient` (`tests/fakes.py`): it replays a list of replies (a `str`
becomes a `Completion` that stopped, a `Completion` is returned as it is, an exception is
raised) and records each request in `calls`.

---

## Adding a forge (a new wiki host)

A wiki with a forge pulls from and publishes to a repository there (see
[A forge](wiki-forges.md#a-forge-forgejo-gitlab-github)). Fetch, merge and push are plain git, the same for
every forge (`spine/wiki/remote.py`), and so is the `Publisher` around them
(`spine/wiki/publish.py`); an adapter covers what differs: the addresses, the web links, the
heading anchors and the API for a repository and a branch's rights. Three are built in,
one file each in `spine/wiki/forges/`: `ForgejoForge`, `GitLabForge` (gitlab.com and
self-hosted, projects in subgroups) and `GitHubForge` (github.com and GitHub Enterprise Server),
all on the shared REST base class `RestForge` of `spine/wiki/forge.py`. Everything that differs
between forges lives in the forge's file.

**1. Implement the `Forge` Protocol** (`spine/wiki/forge.py`) in a file of its own,
`spine/wiki/forges/<name>.py`, best on `RestForge`:

```python
class Forge(Protocol):
    full_name: str    # the repository's path in web_url (owner/repo, group/…/project)
    slug: Slug        # the rule of heading anchors (spine/wiki/anchors.py), a staticmethod
    def edit_url(self, branch: str, path: str) -> str: ...          # the web editor of a file
    def history_url(self, branch: str, path: str) -> str: ...       # the commits that changed it
    def view_url(self, branch: str, path: str) -> str: ...          # the file as it is
    def repository(self) -> tuple[bool, bool]: ...                  # (empty, user_can_push)
    def has_branch(self, branch: str) -> bool: ...                  # asked for by name
    def branches(self) -> list[str]: ...                            # the branches' names
    def branch_rights(self, branch: str) -> tuple[bool, bool | None]: ...  # (protected, user_can_push)

# and on the class, which load_config, the pages and the app read without an instance:
#     NAME = "Forgejo"                 # the forge's name on the pages and in messages
#     ANCHORS = "forgejo"              # its anchor rule's name in wiki-schema.toml (Thalamus)
#     @staticmethod
#     def parse_web_url(web_url: str) -> tuple[str, str]: ...      # (API base, full_name)
```

- The constructor takes `(web_url, token)`, the token `None` without one; raise `ValueError` for
  a value it cannot use.
- `parse_web_url` is the address check: the API base and `full_name` of a `web_url` of the
  forge's form, else a `ValueError` whose message names that form and never repeats the value (it
  may hold credentials). `load_config` reports that message as the sink's config error.
- `full_name` is the repository's whole path, as messages name the repository. What git clones
  is `web_url` + `.git` for every forge (`spine.wiki.forge.clone_url`, the rule Thalamus shares):
  a forge whose https clone address has another form does not fit.
- `slug` is the forge's anchor rule: `anchors.slug` for Forgejo (and a wiki without a forge),
  `gitlab_slug` and `github_slug` in their forge's file; write one there for a forge that builds
  anchors otherwise, and the same rule under the name `ANCHORS` in Thalamus' `thalamus/forges/`,
  which checks the wiki's links with it.
- The links go into the pages, `review.md` and the app's facts page as they are: quote the
  branch and the path.
- `repository` raises `RepositoryNotFound` (a `ForgeError`) for a repository the forge does not
  show. `branch_rights` of a missing branch is not protected; with a token, ask `repository`
  then (a forge may answer "not found" also for a repository the token cannot see); without a
  token answer `(False, True)`, since git pushes with the user's own credentials.
  `user_can_push` is `None` only when the forge cannot tell (GitHub: a protected branch, as
  GitHub does not say whether its rule takes the push, unless the user is an admin whose rule
  for admins can be read); `spine check` warns then. Spine only reads the
  rights: the `Publisher` pushes straight to the branch, and `spine check` fails a branch the
  token cannot push to.
- **Raise `ForgeError` on every failure** (a status outside 2xx, a network failure, an answer of
  the wrong shape) with a message naming the method, the path and the status, never a header or
  the token. A message with 401 or 403 as a word of its own gets the hint at the token's source.
- **The token** goes only into a request header, never into a URL or a message. Follow no
  redirect, or the token follows it to another host, and blank the token out of an answer you
  quote.
- HTTP over `urllib` only, with an injectable `transport` (`(method, url, body) -> (status,
  parsed JSON)`) for the tests.

**2. Register it** in `FORGES` (`spine/wiki/forges/__init__.py`), which today reads:

```python
FORGES = {"forgejo": ForgejoForge, "gitlab": GitLabForge, "github": GitHubForge}
```

A wiki connection's `forge` names the entry. `load_config` checks the name and `web_url`
(`FORGES[forge].parse_web_url`), the CLI builds the forge as `FORGES[forge](web_url, token)`, the
wiki builder puts the `Publisher` around it, and the wiki takes the forge's `slug` for its pages.

**3. Test** without the network: the adapter through its `transport`
(`tests/test_wiki_forge.py`, `tests/test_wiki_forge_gitlab.py`, `tests/test_wiki_forge_github.py`
record every request), the sink
and the CLI with `FakeForge` (`tests/wiki_helpers.py`; the CLI tests patch `FORGES` with
`monkeypatch.setitem`) and a local bare repo as `origin` (`tests/test_sink_wiki_remote.py`, the
forge tests in `tests/test_cli_wiki.py`).

---

## Adding a coded message

A message of the core that the app shows as its own, or must recognise, is coded (see
[Message codes](architecture.md#message-codes)); any other stays a plain English string.

**1. Add the code** to `CODES` (`spine/messages.py`), with a comment that says where the core
says it: a short, stable, dotted English code (`restore.not_sqlite`) and the English text, with
named placeholders only (`{path}`; `{name!r}` only where the text must stay byte for byte an
f-string's that showed a repr). The app keys on the code: renaming one renames its catalog texts
too.

**2. Say it through the module**, never as a plain string: raise it as a `CodedError` (or a
subclass, `ConfigError("config.unknown_forge", where=…, forge=…, valid=…)`), or print it with
`emit(Message(code, params))`. Where it ends up inside a longer line, carry it there as a
`CodedText` and print that line with `say`:

```python
except RestoreRefused as exc:
    say(coded(f"restore failed: {exc}", exc))   # spine/cli.py: the JSON line, then the line
```

A reason within the message (`why=os_reason(exc)`, a TOML error) is a parameter, and stays
English.

**3. Give it its texts** in both catalogs of the app, as `core.<code>` (`spine_app/i18n/en.toml`
and `de.toml`): plain `{name}` placeholders (no `!r`), none the code's text lacks; a text may leave
out the place the core names first (`sink 'x': `), as the page says that itself. Then let the
app use it where it needs to: a hint under a run's output is a row of `RUN_HINTS`
(`spine_app/web/run_panel.py`); a refusal or an error above a form shows through `core_text` or
`run_refusal` (`spine_app/web/language.py`), which find the code in the text or the run's
messages.

**4. Test it**: one end-to-end CLI test per code and per path that prints it, with
`SPINE_MESSAGES=json` (`monkeypatch.setenv(MESSAGES_ENV, "json")`), that finds its JSON line right
before its line (`assert_said(out, code, line)` in `tests/cli_helpers.py`; see
`test_the_refusals_of_wiki_edit_say_their_codes` in `tests/test_cli_wiki.py`). A forgotten `coded`
loses the code silently, the text being the same, so only such a test sees it. The terminal text
stays as it was without the variable, and the catalog tests (`tests/test_app_i18n.py`) fail until
both catalogs have the code's text.

---

## Adding a UI text

Every text the app shows is in its catalogs: `spine_app/i18n/en.toml`, the reference, and
`de.toml` with exactly the same keys and placeholders (see [Language](app.md#language)). The app's
Python, templates and `app.js` hold no text of their own (`test_no_german_left_in_app_code`).

1. **Add the key** to `en.toml` and `de.toml`, in the table of its page and place (the comment
   above a table names its template or module): `[settings.sources]` `add_source = "Add source"`
   is `settings.sources.add_source`. A text is plain text with named placeholders (`{name}`);
   markup only in a key ending in `_html`, whose parameters are escaped all the same. A plural is
   a table of `one` and `other`, chosen by `t(key, count=n)` (which also fills `{count}`); a list
   of texts (`format.months`) is an array, read with `catalog(lang).list(key)`.
2. **Use it** with `t("key", **params)`: in a template (a global, which gives an `_html` key as
   Markup), in request code from `spine_app.web.language`. A table of a module, read before any
   request has a language, names its keys with `text_key("key")`, and `t()` makes the text where
   it is shown. A message the app makes outside a request (its checks of `spine.toml`) is a
   `KeyedText("key", **params)`: its English text, holding its key, which a page shows in its
   language (`core_text`, as it does a coded message of the core). Write each key as a literal:
   the catalog tests find the used keys in the source (`t("…")`, `text_key("…")`,
   `KeyedText("…")`, `.list("…")`), and a key built at run time is allowed only under the
   prefixes `core.` and `format.`. A text `app.js` needs goes into a `data-` attribute of the
   rendered HTML (`data-copy-label`, `data-copied-label`).
3. **Test it**: the catalog tests fail on a key one catalog lacks, a placeholder that differs, a
   used key without a text and a text no code uses. The app's tests make a missing key fail
   (`language.STRICT`), so a page that renders a key without a text fails its test; in use the
   page would show the English text instead and log a warning. A page's test in English uses
   `english_page` of `tests/app_html.py`, which also finds an umlaut left on the page.

---

## Changing the app's look

The app's pages load two stylesheets from `spine_app/web/static/`: `base.css`, the look Spine,
Thalamus and Colliculus share, and then `app.css`, Spine's own rules. `base.css` is the same byte
for byte in Thalamus (`src/thalamus/interfaces/web/static/`) and Colliculus
(`colliculus_app/web/static/`): change all three copies, as Dr.Thimble builds no zip while they
differ. A rule only Spine needs goes into `app.css`.

Every colour is a token in a `:root` block of `base.css`, once for light and once for dark
(`prefers-color-scheme: dark`); rules, templates and scripts use the tokens only, so dark mode
reaches every page (`test_every_colour_is_a_token`; `bye.html`, which loads no stylesheet, holds
the few tokens it needs). A new colour is a new token with a value
for each mode, readable on the backgrounds it stands on.
