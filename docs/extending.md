# Extending the Spine

The four extension seams. All follow the same shape: a small **Protocol** + a concrete
implementation + a one-line **registry** entry; a generic engine does the rest. Keep the
runtime **stdlib-only**. Two smaller recipes follow them: [a coded message of the
core](#adding-a-coded-message) and [a text of the app](#adding-a-ui-text).

---

## Adding a Normalizer (a new source format)

A normalizer turns raw source files into ordered `RawEvent`s. The ingest engine adds identity.

**1. Implement the `Normalizer` Protocol** (`spine/normalizer/base.py`):

```python
class Normalizer(Protocol):
    source: str
    files_glob: str
    def detect(self, path: Path | None, text: str) -> bool: ...
    def parse(self, path: Path | None, text: str) -> Iterator[RawEvent]: ...
```

- `files_glob` — the glob that finds this format's export files inside a directory; it drives
  directory discovery in `ingest._iter_files`. Use an exact filename (`conversations.json`) to keep
  foreign siblings out, or a pattern (`*.md`) to take all matches. `detect` still guards each
  discovered file.
- `detect` — cheap signature check ("is this my format?"); must reject other formats. In a
  directory scan a file `detect` turns down is skipped quietly, so a format whose files are found
  by its own `files_glob` only may accept any text it can parse and leave the shape to `parse`,
  which rejects with a reason (claude-chat does: a drifted file is rejected, never skipped).
- `parse` — yield `RawEvent`s, **parents before children**. Each carries the content fields
  `source, document_id, role, content, ts, ts_source, meta` and two file-local handles for the
  structure: `key`, unique within the file (the default `""` only serves a file with a single
  event), and `parent_key`, the `key` of the turn before it — `None` for the first turn of a
  chat; a linear source takes the previous turn. A file may hold several chats, one
  `document_id` each; a child has its parent's `document_id`. **No `id`/`prev_id`**: the
  engine turns `parent_key` into `prev_id` (`ingest.build_events`) and computes identity
  (`finalize`); `key`/`parent_key` are not stored. A duplicate `key`, a `parent_key` not seen
  before it or a child of another chat rejects the file. Do *not* set or hash identity yourself.
- Shared helpers in `spine/normalizer/base.py`: `walk_tree` orders a chat with forks (parents
  first, the oldest sibling first; it rejects a node without an id, an id two nodes share, and a
  node no root reaches: a parent cycle or a missing parent), `nearest_anchor` gives the `parent_key` of a turn whose parent was dropped (its nearest
  kept ancestor), `ts_fields` the `ts`/`ts_source` pair, `source_file` the file name for the meta,
  `json_lines` the JSON objects of a JSONL file (what to do with a bad line is the format's choice:
  claude-code skips it, hermes rejects the file).

Two members are optional (ingest asks with `getattr`, so they are not in the Protocol):

- `read(path) -> str` — the text `detect` and `parse` get, for a file that is not the text
  itself (the official claude.ai export reads the `conversations.json` inside its zip). Without
  it ingest reads the file as UTF-8. Raise `NormalizationError` for a file it cannot read; an
  `OSError` becomes `cannot read <file>: …`.
- `consume: bool` — `True` makes the engine delete each file once its events are appended (also
  when all were known already), so the next run does not read it again. A rejected file stays; a
  file that cannot be deleted is reported as `NOT REMOVED <file>: <reason>`, a warning, not a
  rejection. Every format but claude-code sets it. A source whose files are the user's only
  copy (Claude Code's transcripts) must not.

**2. Set `document_id` correctly — this is the part that matters most.** It's the conversation
anchor: it must be **stable across re-exports of the same conversation** and **distinct across
different conversations**. Use `schema.compute_document_id(source, anchor)`. Perplexity anchors
on the first user question (`normalizer/perplexity.py`). A process-style source with templated
openings may need a different anchor (e.g. a per-run discriminator) — choose deliberately.

**3. Normalize only format/decoration; leave the text alone.** Strip your format's markup/logo/
citation artifacts in `parse` (they can drift across export-format versions). Do **not** casefold
or strip whitespace/punctuation — `finalize` applies Unicode **NFC** and that's it.

**4. Register it** in `spine/normalizer/__init__.py`:

```python
NORMALIZERS = {"perplexity": PerplexityNormalizer(), "yourformat": YourNormalizer()}
```

That single registry line is enough — the CLI `--source` `choices` derive from `NORMALIZERS`
(`spine/cli.py`), so `spine ingest --source yourformat` works with no `cli.py` edit.

**5. Test** (mirror `tests/test_normalizer_*` + `tests/test_ingest_idempotency.py`): `detect`
true/false; golden `parse` (assert the `(role, content)` sequence); `document_id` stable across
trivial drift; and an end-to-end growth/fork check by ingesting real export fixtures.

> Real example of a JSONL, line-per-record source with defensive parsing and a
> `**/*.jsonl` discovery glob: `spine/normalizer/claude_code.py` (Claude Code sessions).

> Real example of a JSONL, **one-session-per-line**, linear source with a content-prefix
> drop-denylist: `spine/normalizer/hermes.py` (Hermes assistant exports).

---

## Adding a Sink (a new memory provider, e.g. Honcho)

A sink writes each conversation branch to a provider — by default as one rendered document per
branch. The generic engine (`SinkRunner`, `cursor`, `render`, and the core module
`spine/branches.py`) is **provider-agnostic — you don't touch it.**

**1. Implement the `Sink` Protocol** (`spine/sink/base.py`) in a new file `spine/sink/<provider>.py`
(the *only* provider-specific file):

```python
class Sink(Protocol):
    namespace: str
    def upsert(self, doc: SinkDocument, *, async_: bool = False) -> None: ...

# SinkDocument(document_id, content, context, timestamp, tags)
```

`upsert` writes/replaces one document keyed by `doc.document_id`. Model it on
`spine/sink/hindsight.py` (`HindsightSink` — a ~20-line `urllib` POST). `async_` is a hint the
runner sets for `[[sink]].async_sources`. A provider without an async mode still accepts the
argument but leaves `async_sources` out of its keys in `SINK_PROVIDER_KEYS` (step 2), as the radar
does: on its `[[sink]]` the key is then a config error, never silently ignored.

**Optional: render the branch yourself.** If your provider wants another shape than one
transcript per branch, give the sink a `render(branch, tags)` method. The runner then calls it
instead of `render_branch` and hands `upsert` whatever it returns. `spine/sink/radar.py`
(`RadarSink`) is the example: `render` returns the branch's `role == "user"` events, minus
attachments (`meta["attachment"]`), as `{"id", "role", "content", "ts"}` dicts; `upsert` POSTs
that list (and skips an empty one).

`render` can also keep the transcript and change only the `context`: call
`render_branch(branch, tags)` and swap the field with `dataclasses.replace`. `HindsightSink` does
this for a sink with `with_author = true`: the builder passes the top-level `author`, and
`render` replaces the context (the chat title) with `author_context(author, title)` from
`spine/sink/render.py` — `Conversation between <author> ("User") and an AI assistant: <title>`.
Without an `author` it returns `render_branch`'s document unchanged.

**Optional: take the whole chat.** If your provider wants one item per chat rather than per
branch, give the sink a `render_chat(document_id, events, tags) -> list` method. The runner then
hands it all of the chat's events (in offset order; `tags` are the chat's areas) instead of
enumerating branches — it wins over `render` — and hands `upsert` each item of the list it
returns. A raise counts the chat as failed, like a failed `upsert`: it goes on the retry list.
`spine/sink/wiki.py` (`WikiSink`) is the example: one chat file per chat, rendered from the
chat's stored enrichment. `HindsightSummarySink` (`spine/sink/hindsight.py`) is another: one
summary document per chat, `<chat id>#summary`, the body of the home wiki's chat file.

**Optional: take the home wiki's chat files.** A sink that sends what the home wiki wrote,
instead of rendering from the SSOT, has the home wiki's working copy as its attribute `home` (a
`Path`, from `ResolvedSink.home`, which `wiring._resolve` sets for another wiki and for a summary
sink; `wiring.prepared_sink_for` checks that repo before a run). `wiring.gate_for` reads it with
`getattr` and gives the sink's gate `HomeWikiCurrent` (`spine/sink/preconditions.py`) as a delivery
precondition: a chat waits until the home wiki has its file for the chat as it is now, which
`home_chat_file` (`spine/wiki/chatfile.py`) reads. `HindsightSummarySink` is the example.

**Optional: correct what the provider already holds.** A sink whose items can change without a
new event (a summary sink: you correct the home wiki's chat file) gets them corrected by the
correction pass at the end of every sync, after the cursor and before `finish`. Give it
`delivered() -> dict[str, str]`, what the provider holds as `{chat id: content hash}`, and
`outdated(doc, content_hash) -> bool`, whether the provider's copy of a rendered item differs
from it. The runner renders every listed chat that this run has not handled, that has events
in this SSOT and that its gate would deliver, and upserts each item that `outdated` calls
different again (synchronously); `SyncSummary.n_synced` counts those chats (`spine sync`:
` synced=<n>`). A raise for one chat counts it as failed and puts it on the retry list; a
raise of `delivered()` is the run's `finish_error`. So `outdated` raises when the provider
answers something unexpected, rather than answer "differs": the chat is then reported as failed
(rc 2), and the next run delivers it in full from the retry list, so a broken check never
re-sends an item silently, run after run.
`HindsightSummarySink` (`spine/sink/hindsight.py`) is the example: `delivered()` pages the
bank's `#summary` documents (a bank not created yet holds nothing: only Hindsight's 404 `Bank
'<bank>' not found` says so, any other 404 raises), `outdated` compares the
SHA-256 first and only on a mismatch the document's `original_text`.

**Optional: delete documents.** To let a deleted chat disappear from your provider, give the sink
a `delete(document_ids: list[str]) -> None` method. It receives the provider-side ids of all the
chat's branches — `fork_doc_id`s, so they contain `:` and `#`; encode them when they go into a
URL. An id the provider does not have counts as done (a branch it never received, or a re-run of
a deletion that stopped halfway); raise on any real failure. `HindsightSink.delete` is the
example: one `DELETE …/banks/{bank}/documents/{id}` per id, 2xx or 404 is done; after the given
ids it removes each chat's summary document (`<chat id>#summary`) too, in both `content` modes
(`HindsightSummarySink` inherits it), so a bank that switched modes keeps nothing. Only deleting a
chat (`spine delete`, `spine/delete.py`) and rejecting it (`spine reject`) call it; sync never
does — the runner simply never delivers a chat on the delete list. A sink without `delete` is
reported as `unsupported`. Add the provider to `DELETING_PROVIDERS` in `spine/sink/__init__.py`
too: `spine delete --sink` names the deleting sinks it did not touch from it, without building
them (a test checks that it lists exactly the providers whose sink has `delete`).

**Optional: finish a run.** For work that belongs to the whole run rather than to one document
(e.g. one commit per run), give the sink a `finish() -> dict | None` method. `SinkRunner` calls it
once at the end of every `sync()`/`replay()` — also when nothing changed — after the cursor has
advanced. A dict it returns lands in `SyncSummary.finish`: `spine sync` prints it after
the summary line as `  finish: key=value …` and the run log keeps it as the sink's `finish`
(`WikiSink` returns its counts). A `page_failures` list in it is printed as `PAGE FAILED <entry>`
lines instead and ends the run with rc 2, and so does a `publish_error` (`PUBLISH FAILED:
<error>`). If it raises, the run's documents are not re-sent:
`spine sync` prints `FINISH FAILED: <reason>` and exits 2, and the sink has to catch up on its
next run from state it keeps itself.

**Optional: pull before writing.** If your provider's state has to be brought in before anything
writes into it, give the sink a `pull() -> str` method (`WikiSink` fetches and merges its forge's
branch; without a forge it does nothing). The CLI (`wiring.pull`) calls it on every sink that has
one before every command step that writes into it: `spine sync`/`run` before the runner,
`spine delete --yes` before `delete_document`, `spine reject` before the removal, and `spine wiki
regen`/`relabel` before the run; the runner never does. A `WikiRepoError` it raises is the
sink's error (`sink '<name>': <reason>`): `sync` skips that sink (rc 2), the other commands stop
before they change anything.

**Optional: probe the provider.** To let `spine check` tell whether your provider is reachable
and takes the key, give the sink a `probe() -> str` method: one read-only request (a GET, never
a write), bounded by `PROBE_TIMEOUT` (`spine/probe.py`; read it at call time, as `probe_get`
there does, so a test can set it small). Return a short finding (`"bank reachable (42
documents)"`) — `spine check` shows it as ok; raise `ProbeError` (same module) with the reason
when the provider cannot be used — unreachable, no answer in time, the key refused, an invalid
URL, an unexpected answer — shown as fail. A state that is fine but worth a note (a bank not
created yet) is a returned `Notice` (same module, a `str`), which `spine check` shows as warn;
the check never reads the text to decide. Neither the finding nor the error may hold the key, a
header, the URL (it may carry a user and password) or the response body (a server may echo the
request). `probe_get(url, api_key)` sends the GET with the key as bearer token and gives
`(status, body)` for every HTTP answer, reading and closing an error's body; everything else,
an invalid URL and a failure while reading included, is a `ProbeError`. `HindsightSink.probe` is
the example: `GET …/banks/{bank}/documents?limit=1&offset=0`; Hindsight's 404 `Bank '<bank>' not
found` is the bank its first delivery creates (a `Notice`), any other 404 (a wrong `base_url`)
an error.

**Optional: declare the enrichment it depends on.** Two class attributes, both
`frozenset[str]` and empty when absent, name parts of the enrichment from `ENRICHMENT_PARTS`
(`spine/enrich/schema.py`: `"areas"`, `"topics"`, `"summary"`): `requires` — the sink cannot work
without them, so with no `[enrich]` the CLI refuses to sync it (non-LLM mode), and a name outside
`ENRICHMENT_PARTS` is an error for that sink — and `uses` — it uses them when they exist, so with
`[enrich]` configured each conversation waits until its enrichment is current. One LLM call per
chat yields every part, so either way the sink waits for the same thing: a current enrichment.
`HindsightSink` declares `uses = frozenset({"areas"})` (the runner hands the chat's areas to
`render`/`upsert` as `tags`); `RadarSink` declares neither. A `tags` filter on a `[[sink]]` adds
`"areas"` to what that sink needs, whatever its type. See "Preconditions & the non-LLM mode" in
[architecture.md](architecture.md).

`namespace` is the provider's cursor sub-identity — the named sub-target *within* this provider
that the sync cursor is partitioned by, alongside the provider name (`HindsightSink` returns its
**bank**; a future Honcho sink might return its workspace/collection). Return `""` if your
provider has no such sub-target. This is what lets the same provider type sync to two different
targets (e.g. two Hindsight banks) without their offsets colliding — see the `sink_cursors`
table in `spine/sink/cursor.py`.

**2. Register it** in `spine/sink/__init__.py`:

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

A builder takes `(resolved: ResolvedSink, prepared: dict)`. `resolved.config` is the sink's
`[[sink]]` (a `SinkConfig`) with the override flags applied; a value neither gives is `None`.
`_given` leaves those out, so the sink's constructor keeps its own default (`HindsightSink`'s
timeout). A default the CLI or the app needs too is a module constant that `load_config` fills
into the `SinkConfig` (`DEFAULT_BRANCH` and `DEFAULT_MODE` in `spine/wiki/forge.py`,
`DEFAULT_MAINTAIN_PAGES` in `spine/config.py`), so every reader sees the effective value.
`resolved.author` is the top-level `author` for a `[[sink]]` with `with_author = true`, else
`None`; `resolved.home` is the home wiki's `[[sink]]` for another wiki. `prepared` is empty except
for the wiki: its preparation (`wiring._prepare_wiki`) checks and returns the forge with its
token and the token's source, from which the builder builds the `Publisher`, and the texts
(templates and prompts), the LLM client, the enrichment lookup and the progress callback as
`WikiSink` keywords.

Register the provider's keys in `SINK_PROVIDER_KEYS` (`spine/config.py`): the keys it takes
beside the common ones (`COMMON_SINK_KEYS`: `name`, `provider`, `tags`, `include_untagged`,
`approval`), and `with_author` only if its builder hands the author on. `_SINK_KEYS` follows from
it, and a test holds the table equal to `SINK_BUILDERS`; any other key on a `[[sink]]` of your
provider is then an error when `spine.toml` is loaded. A key of its own needs a `SinkConfig`
field (`None` when absent) and its check in `_parse_sink`; from there it reaches your builder as
`resolved.config.<key>` (hand it to the sink through `_given` when the sink has a default for
it). A key (a secret) never stands in `spine.toml`: a provider that needs one takes
`api_key_env` and `api_key_file`, and `wiring._resolve` reads the key from there (or takes
`--api-key`) into `resolved.config.api_key`, which the builder hands on. The CLI requires
`base_url` and `bank` (from the `[[sink]]` or a flag) for every sink but the wiki. A provider
without banks still takes `bank` as its `namespace`: it only names the sync cursor
(`bank = "radar"`).

The CLI `--provider` choices come from this dict (all but the wiki, which needs a `[[sink]]`).
If your provider needs CLI flags the others don't, add them in `spine/wiring.py`: to
`add_sink_flags` (the flags `sync` and `run` both take), to `SinkFlags`, and to
`_SINK_OVERRIDE_FLAGS` when they override a sink's config (named after the `SinkConfig` field
they override; a `store_true` flag to `_SINK_BOOL_FLAGS` too): then they require `--sink` once
more than one sink is defined, they are an error at a sink whose provider does not take the key
(`--api-key`: `api_key_file`), and the CLI puts them into `resolved.config` in place of the
`[[sink]]`'s value.

**3. Mind the contract the engine assumes:**

- **Re-sending must be harmless.** Each sync re-emits a whole conversation (every branch, the
  shared prefix included) whenever it grows, and a failed one again on the next sync. The
  provider has to absorb that: Hindsight **replaces** the document under its stable
  `fork_doc_id` (verified against the live provider — see
  [`../spike/RESULTS.md`](../spike/RESULTS.md)); the radar **skips** a turn whose `id` (the
  Event's content hash) it already stores. If your provider can do neither, you need
  delete-then-write or a full rebuild — revisit the seam then.
- **Rendering shape.** `render_branch` produces a flat role-labeled transcript as **one document
  per branch** (Hindsight's "whole conversation as one item" model). A provider that wants
  another shape renders the `Branch` itself (the optional `render` above — RadarSink needed the
  individual user turns). Sessions/messages with their own server-side ids (Honcho) may need
  more than that; wait until the real provider's API tells you.
- **Raise on failure.** `upsert` must raise when the provider refuses (urllib's `HTTPError`
  already does). The runner records the document and retries it next sync; a swallowed error
  is a document that never arrives.
- **`fork_doc_id` is derived, never stored.** Don't try to persist it; it's recomputed from
  `prev_id` structure each sync.

**4. Test with `FakeSink`** (`tests/fakes.py`) — the in-memory reference sink with
replace-on-`document_id` semantics; it also has both optional hooks (`deleted` records the ids
passed to `delete`, `finish_calls` counts `finish`). Unit-test your provider's `upsert` (e.g.
against a stubbed `urlopen`, as `tests/test_sink_radar.py` and `tests/test_sink_hindsight.py`
do), then exercise the engine with a `FakeSink` (mirror `tests/test_sink_runner.py`: growth
replaces the trunk doc, a fork adds a branch doc, `replay()` rebuilds the same state).

**5. Verify on the live brain at ground truth.** When you run the real e2e, check the provider's
own state (document/fact listing, recall results) — **not** an agent's chat answer (agents
rationalize). This is the hardest-won lesson from Phase 0.

---

## Adding an LLM provider (a new enrichment backend)

The enrichment sends each chat to an LLM through a `ChatClient`. The built-in `openai` provider
(`OpenAIChatClient`) speaks any OpenAI-compatible `/chat/completions` endpoint — a LiteLLM proxy,
vLLM, Ollama, llama.cpp — so you need a new provider only for an API of another shape.

**1. Implement the `ChatClient` Protocol** (`spine/enrich/llm.py`):

```python
class ChatClient(Protocol):
    model: str
    def complete(self, messages: list[dict], response_format: dict | None) -> Completion: ...

# Completion(content, finish_reason, input_tokens, output_tokens, thinking=False)
```

- `messages` — OpenAI-style `{"role": ..., "content": ...}` dicts; translate them if your API
  takes another shape.
- `response_format` — an OpenAI-style structured-output spec (the strict `json_schema` from
  `spine/enrich/schema.py`) or `None`. Map it to your API's structured-output feature: without
  one the model tends to drop keys, and every invalid answer costs a repair round.
- Return a `Completion`: `content` is the answer text (`""` when there is none);
  `finish_reason` is `"length"` when the answer was cut off at the output limit (map your API's
  equivalent to it — a cut-off answer fails the chat at once instead of being repaired);
  `input_tokens`/`output_tokens` are the API's usage figures as integers, or `None`, never
  anything else: they are summed up (`OpenAIChatClient` passes on `None` for a figure that is
  missing or not an integer); `thinking` is `True` when the answer shows that the model thought
  first, if your API tells (`OpenAIChatClient`: reasoning text in the message, reasoning tokens
  in the usage, a `content` that starts with a `<think>` block with text in it, or one with text
  before a `</think>` without the opening tag, which some chat templates put into the prompt,
  e.g. Qwen3-*-Thinking-2507). The calls read only `content`; `spine check --enrich` reads
  `thinking` to tell whether the model thinks first.
- **Raise on any failure** (HTTP error, a response without an answer), with a message that says
  why: it becomes the chat's failure reason. `OpenAIChatClient` raises an `EndpointError` (a
  `RuntimeError` with the HTTP code in `status`) with the message `LLM endpoint: HTTP 400: <the
  first 500 characters of the body>`, which carries e.g. the endpoint's "context length
  exceeded". It sends a request once more, right away, when the connection dropped (a
  `ConnectionError` such as "Connection reset by peer", also inside a `URLError`); HTTP errors
  and timeouts are not retried.
- `model` — the model name; it is stored with every enrichment.
- Optional: `max_output_tokens: int` — the output limit the client sends (`OpenAIChatClient`
  sends it as `max_tokens`). The failure of a cut-off answer names it (`output cut off at
  max_output_tokens (8192): …`); a client without it gets the message without the number. Like
  `probe`, it is not part of the Protocol.
- Optional: `probe() -> str` for `spine check`, with the rules of a sink's probe (read-only,
  bounded by `PROBE_TIMEOUT`, a `Notice` for warn, `ProbeError` with a reason that never holds
  the key or the URL; see "Optional: probe the provider" above). It is not part of the Protocol,
  so a client without it still works. `OpenAIChatClient.probe` sends `GET <base_url>/models` and
  answers `"reachable; model <model> listed"`, the `Notice` `"… not listed"` (the calls would
  fail), or `"reachable (no /models)"` for a 404 (an endpoint without that route, or a
  `base_url` with a wrong path prefix: the two cannot be told apart); the tests' `FakeChatClient.probe`
  answers without a request. After a finding that is no `Notice`, `spine check` asks the model
  a test question through `complete` (a client built with `max_output_tokens` 64 and `timeout`
  60): see [Enrichment](enrichment.md), "Thinking models". A client without `probe` gets none.

**2. Register it** in `LLM_PROVIDERS` (same file):

```python
LLM_PROVIDERS = {
    "openai":  _openai,
    "yourapi": lambda cfg: YourChatClient(cfg.base_url, cfg.model, api_key=cfg.api_key, ...),
}
```

`[enrich] provider = "yourapi"` picks it (the default is `"openai"`). The builder gets the whole
`EnrichConfig`; pass on what the client needs — `base_url`, `model`, `api_key` (the key
`wiring.llm_client` read from `[enrich] api_key_env` or `api_key_file`; `None` without them),
`timeout`, `max_output_tokens`, `extra_body`. `areas`, `language` and `max_input_tokens` belong
to the enricher. `extra_body` is a free-form TOML table: `OpenAIChatClient` merges it into every
request body, where it wins over the default fields (that is how `chat_template_kwargs` reaches
a Qwen model). Give it the meaning that fits your API; if it has none, raise on a non-empty one
rather than drop it silently.

**3. Test** without the network: give the client an injectable `transport` like
`OpenAIChatClient`'s (the request body in, the parsed response out), or stub
`urllib.request.urlopen`; `tests/test_enrich_llm.py` does both. Code that calls an LLM is tested
against `FakeChatClient` (`tests/fakes.py`): it replays a list of replies — a `str` becomes
a `Completion` with `finish_reason` `"stop"`, a `Completion` is returned as is, an exception is
raised — and `calls` records each request's messages (a copy) and `response_format`.

---

## Adding a forge (a new wiki host)

A wiki `[[sink]]` with a forge pulls from and publishes to a repo there (see
[A forge](wiki.md#a-forge-forgejo-gitlab)). The git side — fetch, merge, push — is plain git and
the same for every forge (`spine/wiki/remote.py`), and so is the `Publisher` that pulls and
publishes with it (`spine/wiki/publish.py`); a forge adapter covers what differs: the addresses,
the web links, the heading anchors and the API for a branch's protection and for pull requests.
Two are built in: `ForgejoForge` (which serves Gitea too) and `GitLabForge` (gitlab.com and
self-hosted, projects in subgroups). Both build on `_RestForge`, which holds what they share: the
address check at construction, the token, the HTTP without redirects, `has_branch`, `branches`
and `branch_rights`; a REST forge sets its name, addresses, auth header and API URLs.

**1. Implement the `Forge` Protocol** (`spine/wiki/forge.py`):

```python
class Forge(Protocol):
    full_name: str    # the repository's path in web_url (owner/repo, group/…/project)
    slug: Slug        # the rule of heading anchors (spine/wiki/anchors.py), a staticmethod
    def edit_url(self, branch: str, path: str) -> str: ...          # the web editor of a file
    def history_url(self, branch: str, path: str) -> str: ...       # the commits that changed it
    def repository(self) -> tuple[bool, bool]: ...                  # (empty, user_can_push)
    def has_branch(self, branch: str) -> bool: ...                  # asked for by name
    def branches(self) -> list[str]: ...                            # the branches' names
    def branch_rights(self, branch: str) -> tuple[bool, bool]: ...  # (protected, user_can_push)
    def find_pull(self, head: str, base: str) -> str | None: ...    # an open pull request's URL
    def open_pull(self, head: str, base: str, title: str, body: str) -> str: ...  # its URL

# and on the class, which config calls without an instance:
#     @staticmethod
#     def parse_web_url(web_url: str) -> tuple[str, str]: ...      # (API base, full_name)
```

- The constructor takes `(web_url, token)`: the repository's address from `[[sink]] web_url`,
  and the token (`None` without one). Raise `ValueError` for a value it cannot use.
- `parse_web_url` is the forge's address check: the API base and `full_name` of a `web_url` of
  its form, else a `ValueError` whose message names that form and never repeats the value (it
  might hold credentials) — Forgejo `http(s)://host/owner/repo`, GitLab
  `http(s)://host/group[/subgroup…]/project`. `load_config` reports that message as the
  sink's config error, and the constructor runs the same check.
- `full_name` is the repository's whole path; the wiki repo's `origin` must end in it
  (`spine/wiki/remote.py` compares as many parts as it has, so subgroups work), and
  `spine check` names the repository by it.
- `slug` is the forge's rule of heading anchors, a function of `spine/wiki/anchors.py`
  (`slug` for Forgejo, `gitlab_slug` for GitLab; add one there for a forge that builds anchors
  otherwise). The pages' contents line links by it and the page check checks anchors by it; a
  wiki without a forge uses `anchors.slug`.
- The links go into the pages and `review.md` as they are: quote the branch and the path
  (`urllib.parse.quote`).
- `repository` tells whether the repository has no commit yet and whether the token's user may
  push to it (best effort: the user's permission, not the token's scopes). A repository the
  forge does not show (it does not exist, or the token may not see it) raises
  `RepositoryNotFound` (a `ForgeError`) with a message that says so. `has_branch` asks for one
  branch by name (`spine check` asks `repository` first); `branches` lists the branch names to
  name them in a message (one page of the forge's listing is enough). `spine check` asks them
  while the wiki's repo is not cloned yet, and `repository` in `mode = "pr_only"`.
- `branch_rights` of a branch that does not exist is not protected. With a token, ask
  `repository` then: where the forge answers "not found" also for a branch of a repository the
  token cannot see (Forgejo does), that is a `RepositoryNotFound`, not a branch anyone may push
  to; else the token's user may push to the missing branch as far as to the repository
  (`(False, user_can_push)`; an empty repository has no branch until its first push). Without
  a token the answer is an anonymous user's, and git pushes with the user's own credentials:
  `(False, True)`. The `Publisher` falls back to a pull request only for `(True, False)`,
  after a refused push.
- `find_pull` returns the open pull request from `head` into `base`, or `None`; the `Publisher`
  then calls `open_pull`, so a match it misses means a second pull request.
- **Raise `ForgeError` on every failure** — a status outside 2xx, a network failure, an answer
  of the wrong shape — with a message naming the method, the path and the status, never a
  header or the token. The `Publisher` makes it a `WikiRepoError` (the run's `publish_error`,
  or the error of a deletion); a message with 401 or 403 as a word of its own
  (`remote.auth_refused`) gets the hint at the token's source. Any other exception escapes that
  handling.
- **The token** goes only into a request header, never into a URL or a message. Follow no
  redirect, or the token follows it to another host (`ForgejoForge` refuses every one), and
  blank the token out of an answer you quote (an echoing proxy).
- HTTP over `urllib` only (stdlib). Give the class an injectable `transport` like
  `ForgejoForge`'s (`(method, url, body) -> (status, parsed JSON)`) for the tests.

**2. Register it** in `FORGES` (same file), which today reads:

```python
FORGES = {"forgejo": ForgejoForge, "gitlab": GitLabForge}
```

`[[sink]] forge` names the entry (`forge = "gitlab"` picks `GitLabForge`): `load_config`
checks the name against `FORGES` and `web_url` with `FORGES[forge].parse_web_url`
(`_parse_forge` in `spine/config.py`), the CLI builds the forge with
`FORGES[forge](web_url, token)` (`wiring._prepare_wiki_forge`, where a `ValueError` skips the
wiki with its message, rc 2), the wiki builder (`_build_wiki`) builds the `Publisher` around it,
and the wiki sink takes the forge's `slug` for its pages.

**3. Test** without the network: the adapter through its `transport` (`tests/test_wiki_forge.py`
and `tests/test_wiki_forge_gitlab.py` record every request), the sink and the CLI with a fake
forge (`FakeForge` in `tests/wiki_helpers.py`; the CLI tests patch `FORGES` with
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

**3. Give it its texts** in both catalogs of the app, under `[core…]` as `core.<code>`
(`spine_app/i18n/en.toml` and `de.toml`): plain `{name}` placeholders (no `!r`), none the code's
text lacks; a text may leave out the place the core names first (`sink 'x': `), as the page says
that itself. Then let the app use it where it needs to: a hint under a run's output is a row of
`RUN_HINTS` (`spine_app/web/run_panel.py`, the code → `text_key("run.hints.…")`); a refusal or an
error above a form shows through `core_text` / `run_refusal` (`spine_app/web/language.py`), which
finds the code in the text or the run's messages.

**4. Test it**: one end-to-end CLI test per code and per path that prints it, with
`SPINE_MESSAGES=json` (`monkeypatch.setenv(MESSAGES_ENV, "json")`), that finds its JSON line right
before its line (`assert_said(out, code, line)` in `tests/cli_helpers.py`; see
`test_the_refusals_of_wiki_edit_say_their_codes` in `tests/test_cli_wiki.py`). A forgotten `coded`
loses the code silently, the text being the same, so only such a test sees it. The terminal text
stays as it was without the variable (the existing tests of the command), and the catalog tests
(`tests/test_app_i18n.py`) fail until both catalogs have the code's text.

---

## Adding a UI text

Every text the app shows is in its catalogs: `spine_app/i18n/en.toml`, the reference, and
`de.toml` with exactly the same keys and placeholders (see [Language](app.md#language)). The app's
Python, templates and `app.js` hold no text of their own (`test_no_german_left_in_app_code`).

1. **Add the key** to `en.toml` and `de.toml`, in the table of its page and place (the comment
   above a table names its template or module): `[settings.eingang]` `add_source = "Add source"`
   is `settings.eingang.add_source`. A text is plain text with named placeholders (`{name}`); markup
   only in a key ending in `_html`, whose parameters are escaped all the same. A plural is a table
   of `one` and `other`, chosen by `t(key, count=n)` (which also fills `{count}`); a list of texts
   (`format.months`) is an array, read with `catalog(lang).list(key)`.
2. **Use it** with `t("key", **params)`: in a template (a global, which gives an `_html` key as
   Markup), in request code from `spine_app.web.language`. A table of a module, read before any
   request has a language, names its keys with `text_key("key")`, and `t()` makes the text where
   it is shown. A message the app makes outside a request (its checks of `spine.toml`) is a
   `KeyedText("key", **params)`: its English text, holding its key, which a page shows in its
   language (`core_text`, as it does a coded message of the core). Write each key as a literal:
   the catalog tests find the used keys in the source (`t("…")`, `text_key("…")`,
   `KeyedText("…")`, `.list("…")`), and a key built at run time is allowed only under the
   prefixes `core.` and `format.` (the catalog test checks each on its own). A text `app.js`
   needs goes into a `data-` attribute of the rendered HTML (`data-copy-label`,
   `data-copied-label`).
3. **Test it**: the catalog tests fail on a key one catalog lacks, a placeholder that differs, a
   used key without a text and a text no code uses. The app's tests run with missing keys failing
   (`language.STRICT`), so a page that renders a key without a text fails its test; in use the
   page would show the English text instead and log a warning. A page's test in English uses
   `english_page` of `tests/app_html.py`, which also finds an umlaut left on the page.
