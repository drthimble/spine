# Enrichment (optional)

One LLM call per chat — the whole chat, on the branch with the newest turn, one model — yields
its title, `areas`, `topics`, a `summary` (prose, 150–400 words, chronological), the decisions,
state changes, rejected options, open questions and hard facts. JSON keys and slugs stay English;
all prose is in `[enrich] language`. The result is stored per chat in the `enrichments` table of
the SSOT file, never in `events`.

1. **The area list.** Copy `areas.txt.example` to `areas.txt`: one area per line, a lowercase
   slug (`a-z`, `0-9`, `-`), optionally with a steering hint after a colon
   (`homelab: servers, network, self-hosting`); blank lines and `#` lines are skipped. The areas
   are the fixed top level, around 8–12 broad domains. A chat may get several areas or none, and
   each topic is a path `area/topic[/subtopic]` below one of them. A wiki may bring areas of its
   own (`_meta/areas.txt`, a team wiki the team's): the enrichment uses this list merged with
   theirs, the effective area list (see
   [The areas a wiki brings along](wiki.md#the-areas-a-wiki-brings-along-_metaareastxt)).
2. **`[enrich]` in `spine.toml`** (see `spine.toml.example`): `base_url`, `model` and `areas` are
   required; `provider` (default `openai`: any OpenAI-compatible `/chat/completions`, such as a
   LiteLLM proxy, vLLM or Ollama), `api_key_file` or `api_key_env`, `language` (default
   `German`), `max_input_tokens`, `chars_per_token` (default `3.0`), `max_output_tokens`,
   `timeout`, `extra_body`, `prompt`, `merge_prompt` and `thinking_off` (see "Thinking models"
   below) are optional. There are no CLI flags for
   it. The endpoint's key never stands in `spine.toml`, so the file can be passed on without it:
   `api_key_file` names the file that holds it (relative to the config file's directory, e.g.
   `secrets/llm.key`), `api_key_env` instead the environment variable, not both. A source that
   is missing, empty or unreadable stops the command before the first LLM call and names the
   source, never the key (`enrich: the api_key file '/…/secrets/llm.key' cannot be read (No such
   file or directory)`, rc 2).
3. **The prompts (optional).** The system prompts are files: `prompt` for each chat (or each part
   of a split chat), `merge_prompt` for merging the parts. Without the keys the shipped defaults
   `spine/enrich/prompts/enrich.md` and `merge.md` are used. To adapt one — another LLM, or other
   emphases in the summary such as which customer was affected — copy the default next to
   `spine.toml` (say as `enrich-prompt.md`), edit it and set `prompt = "enrich-prompt.md"` (or
   `merge_prompt`; relative to the config file's directory), then run `spine enrich --all` and
   `spine sync --replay --sink NAME`.
   Placeholders: `$areas` (required: the model must see the area list), `$topics` (the known
   topics; required in `prompt`, optional in `merge_prompt`) and `$language` (optional), `$$`
   for a literal `$`; braces need no escaping, so JSON examples can stand as they are. Any other
   placeholder, a `$` that starts none, or a missing required one is an error (rc 2 before the
   first LLM call). The result fields stay fixed; steer through the prompt what goes into them.
4. **Run it:**

```bash
python -m spine enrich                        # every chat whose enrichment is missing or stale, newest first
python -m spine enrich --limit 40             # at most 40 chats to the LLM; the rest waits for the next run
python -m spine enrich --since 2026-07-10     # only chats whose last turn is on or after that day
python -m spine enrich perplexity:3f2a… claude-code:9b1c…   # only these chats
python -m spine enrich --all                  # re-enrich every chat, current or not (narrow it with ids or --since)
python -m spine run --enrich                  # ingest -> enrich -> sync (also: ingest --enrich, import --enrich)
python -m spine run --enrich --limit 40       # the same, at most 40 chats to the LLM; the rest waits (left=…)
python -m spine run --enrich --skip perplexity:3f2a…   # leave this chat out of this run (repeatable; also on enrich)
```

An enrichment is **current** when it was made from the chat as it is now (its content
fingerprint) with the current code version (`ENRICH_VERSION`: schema, message layout, branch
choice, validation). Raising it makes every stored enrichment stale once, so the next
`spine enrich` sends every chat again. `spine enrich` skips a current chat without an LLM call,
so re-running it is cheap; a chat that grows becomes stale and is enriched again. A **different
model does not make an enrichment stale**, and neither does a change to `language`, to the area
list or to a prompt file: after changing any of them, run `spine enrich --all` (narrowed with
`--since` or ids, if you like), then `spine sync --replay --sink NAME` to bring the new areas to
each sink — a new enrichment of an unchanged chat appends no events, so an incremental sync does
not pick it up.
If a chat fails during `spine enrich --all`, it keeps its previous result, and that still counts
as current: enrich the ids from the `FAILED` lines again with `--all`.

Each chat sent to the LLM prints `[i/n] <document_id> -> enriched parts=… repairs=… in=… out=… s=…`
(after repair rounds followed by `; repaired: ` and every error that triggered one, joined by
` | `) or `-> FAILED: <reason>` (a current chat prints nothing), then the totals
`total=… enriched=… skipped=… failed=… left=… split=… repaired=… input_tokens=… output_tokens=… seconds=…`
(`left`: stale chats past `--limit`). A call whose connection dropped (e.g. `Connection reset by
peer`) is sent once more right away; an HTTP error or a timeout is not retried. An answer that
does not match the schema gets one repair round with the error; a chat that still fails — or
whose answer was cut off at `max_output_tokens` — is listed as `FAILED <document_id>: <reason>`,
nothing is stored for it, the others go on, the next run retries it, and the command ends with
rc 2. A chat above
`max_input_tokens` (estimated as characters / `chars_per_token`) is split at turn boundaries, one
call per part plus one call that merges the parts. `run --enrich` still syncs when single chats
failed (they wait there) and then ends with rc 2. `run --enrich --limit N` enriches in portions:
at most N chats go to the LLM, the rest (`left`, recorded as `n_left`) waits in every sink that
needs the enrichment until a later run enriches it; `--limit` without `--enrich`, or below 1, is
a message and rc 2 before anything is read in. `--skip DOCUMENT_ID` (repeatable; on `run` only
with `--enrich`, else a message and rc 2 before anything is read in; also on `spine enrich`)
leaves that chat out of this run's candidates: it is not sent and not counted (`total`, `left`),
and an id of no chat is no error. The app passes it for every chat that failed in an earlier
portion of the same update, so a chat that keeps failing costs one LLM call per update, not one
per portion. `spine enrich` checks `[enrich]`, the provider,
the effective area list (with every wiki's `_meta/areas.txt`), both prompt files, the
vocabulary of every wiki sink (its repo and `topics.toml`),
`--since`, `--limit` and every id before the first LLM call; `--enrich` checks the first five
before anything is read in. A problem is a message and rc 2,
and nothing is enriched (or read in). The one exception is a wiki other than the home wiki whose
vocabulary or area list cannot be read, or that has no working copy (a home wiki without one
stops the command, for its vocabulary): a `WARNING` names it, its vocabulary or areas are left
out, everything else goes on, and the command ends with rc 2 (see
[The vocabulary for the enrichment](wiki.md#the-vocabulary-for-the-enrichment) and
[The areas a wiki brings along](wiki.md#the-areas-a-wiki-brings-along-_metaareastxt)). `enrich` writes
a run record like `ingest` and `sync`: the counts, the tokens, the failed chats and the warnings.
`import --enrich` enriches as well, but `import` is not a recorded command and writes no run
record.

**Thinking models.** A chat whose answer was cut off fails with `output cut off at
max_output_tokens (8192): run spine check --enrich (it finds what turns the model's thinking off,
or says what is left), or raise [enrich] max_output_tokens`; the number is the `max_tokens` the
client sent (a provider's client that does not name it leaves it out), and a wiki page fails the
same way (`PAGE FAILED <topic>: …`). A model with a thinking mode writes its reasoning before the
answer, and the reasoning counts against `max_output_tokens`: long chats can fail at the default
8192 although the JSON alone would fit. Turn thinking off for the enrichment through
`extra_body`, which is merged into every request body:

```toml
[enrich]
extra_body = { chat_template_kwargs = { enable_thinking = false } }
```

How a server switches thinking off differs, and **`spine check --enrich` finds it out**. Once the
endpoint answered its `GET <base_url>/models` with the model listed (or without a `/models`), it
asks the model a test question, `Reply with the word OK only.`, with the configured
`extra_body`, at most 64 output tokens and a timeout of 60 seconds. The model answers directly
when the answer is finished (`stop`), has text and shows no thinking: no reasoning text
(`reasoning_content` or `reasoning`), no reasoning tokens in the usage, no `<think>` block with
text at the start of the answer and no text before a `</think>` (a chat template that puts the
opening tag into the prompt). A model that thinks first runs out of the 64 tokens or shows it.
Then the check tries the known ways in order, each laid over the configured `extra_body` (deep:
the way's keys win, `chat_template_kwargs` of the way joins yours, every other key stays), with
one more test question each, until the model answers directly:

| Way | `extra_body` | For |
|---|---|---|
| `chat_template_kwargs.enable_thinking` | `{ chat_template_kwargs = { enable_thinking = false } }` | vLLM and SGLang with Qwen3 and other templates that read `enable_thinking`, also behind LiteLLM |
| `chat_template_kwargs.thinking` | `{ chat_template_kwargs = { thinking = false } }` | chat templates in the style of DeepSeek-V3.1 (vLLM, SGLang) |
| `reasoning_effort=none` | `{ reasoning_effort = "none" }` | OpenAI (gpt-5.1 and later), vLLM, LiteLLM, and Ollama's `/v1` endpoint, which knows no `think` |
| `reasoning_effort=minimal` | `{ reasoning_effort = "minimal" }` | OpenAI's gpt-5 family, which knows no `none` |

A way the server refuses (HTTP 400 or 422, e.g. an unknown parameter) does not work, and the
next one follows. Any other failure (a timeout, HTTP 429, a 5xx) says nothing about the way and
ends the check as `fail`; so does a refusal of the configured `extra_body` itself. The check
sends at most one test question per way and the first, and it changes nothing. Its line is one
of these (after the finding of the `GET`, here `reachable; model qwen3 listed`):

```text
ok    [enrich]: reachable; model qwen3 listed; answers directly
warn  [enrich]: reachable; model qwen3 listed; thinks first; turn it off with [enrich] extra_body = { chat_template_kwargs = { enable_thinking = false } }
warn  [enrich]: reachable; model qwen3 listed; thinks first, no known way turns it off; set [enrich] max_output_tokens = 16384
warn  [enrich]: reachable; model qwen3 listed; thinks first and no known way turns it off
fail  [enrich]: the endpoint answered a test request with HTTP 503
```

- **answers directly**: nothing to do.
- **turn it off with**: the whole `extra_body` to set, your own keys and the way's, as a TOML
  inline table to copy into `[enrich]` as it stands.
- **set max_output_tokens = 16384**: no way works, so leave room for the reasoning. The check
  recommends 16384 only when the configured value is lower, never more: 16384 leaves room in a
  128K context next to the default `max_input_tokens = 100000`. A model that needs more is your
  call (raise `max_output_tokens` and lower `max_input_tokens` so that both fit the context).
- **no known way turns it off**: `max_output_tokens` is 16384 or more already; nothing is
  recommended. The reasoning still costs time and tokens.
- **fail**: why the test question failed (`the endpoint refused a test request (HTTP 400)` when
  the server refuses your `extra_body`, `the endpoint answered a test request with HTTP <code>`,
  or `a test request failed: <reason>`, e.g. `timed out`). The endpoint's answer is not repeated:
  a server may echo what it was sent.

After the two `warn` lines that recommend a setting comes a line for programs (the local app reads
it): `thinking-setting: ` and the setting as one line of JSON, with the model it was found for,
`{"model":"qwen3","way":"chat_template_kwargs.enable_thinking","extra_body":{"chat_template_kwargs":{"enable_thinking":false}}}`
(only the way's piece of `extra_body`) or `{"model":"qwen3","max_output_tokens":16384}`. It never
holds the key.

**Your own list of ways.** The list is a file, `spine/enrich/thinking_off.json`; a server the
list does not know needs a new entry, not a new program. `thinking_off = "ways.json"` in
`[enrich]` (relative to the config file's directory) names your own, which replaces the shipped
list: a JSON list of objects with exactly the keys `name` (for the output, each way its own) and
`extra_body` (the piece to lay over yours, no empty table in it, every value one TOML can hold),
tried in order, e.g. `[{"name": "my_server_flag", "extra_body": {"my_server_flag": false}}]`
(a made-up key: use the one your server documents). A file that cannot be read or is no such list
fails the check with its path and the reason (`…/ways.json: way 2: name must be a non-empty
string`, `…/ways.json: way 3 (my_server_flag): name already used by way 1`), before any request.

**Another model.** A way set for one model can trouble the next: a server in the OpenAI style
answers an unknown `chat_template_kwargs` with HTTP 400, and the first test question fails. When
you change `base_url` or `model` in `spine.toml` by hand, take the way's setting out of
`extra_body` yourself (the keys of the table above, with exactly that value), then run `spine
check --enrich` again. The local app does both when you change the model there.

**Thinking on purpose.** To have the model think during the enrichment (say
`extra_body = { chat_template_kwargs = { enable_thinking = true } }` and a high
`max_output_tokens`), do not press **Prüfen** at the language model in the local app: it turns
thinking off where it can, for that is what it is for. The app also checks by itself when you set
up or change the model there; set yours again after that. `spine check --enrich` in the terminal
only says what it found and writes nothing.

With `[enrich]` configured, a sink that uses or needs the enrichment waits until a chat's
enrichment is current: a Hindsight sink always does (the chat's areas become its Hindsight tags),
a wiki sink always does (it needs the summary and the topics; see [The wiki](wiki.md)), and so
does any sink with a `tags` filter (see [Sinks and routing](sinks.md)). **Non-LLM mode**: without
`[enrich]` nothing is enriched (`spine enrich` and `--enrich` stop with `no [enrich] in
spine.toml (non-LLM mode)`, rc 2), nothing waits, Hindsight and the radar get each conversation
at once without tags, and a wiki sink and a sink with a `tags` filter are a config error.

The enrichments are derived state, rebuilt by re-enriching, and **not part of `spine export`**:
after an `import` into a fresh database, run `spine enrich` (or `import --enrich`) again.

## Topics, known topics and hard facts

Each topic is a path `area/topic[/subtopic]` whose first segment is an area from the list. A path
the model makes up has at most three segments. The wiki's topics may be deeper (see
[The wiki](wiki.md)); the model may use a deeper path only as it stands in the vocabulary, as an
id or an alias, and never invents one. Any other path of more than three segments is an invalid
answer (`… (at most three segments; deeper only for a known topic)`) and gets the repair round.
**`$topics`** shows the model the topic vocabulary, one line per topic with its aliases
(`- homelab/reverse-proxy (also: homelab/caddy)`), so it reuses a fitting topic instead of
inventing a new name for it. The vocabulary comes from the wikis: the vocabularies of every wiki
sink, merged into one, every topic once with the aliases any wiki gives it (see
[The vocabulary for the enrichment](wiki.md#the-vocabulary-for-the-enrichment)); what their last
runs wrote is what the next `spine enrich` sees. Topics whose area is in no area list (the
effective one) are left out; without a vocabulary the model sees `(none yet)`.
Every topic of a result carries **`known`**: `true` if its raw label is an id or an alias of the
vocabulary. The code sets it; a `known` from the model is ignored. It records the vocabulary of
the moment the chat was enriched: a grown vocabulary does not make an enrichment stale.

The `topic` of every decision, state change, rejected option and hard fact must be one of the
chat's own topics (`""` for a chat without topics); anything else is an invalid answer and gets
the repair round. Every **hard fact** carries its context besides `kind`, `key` and `value`:

- `scope`: where the value holds (a host, an instance, a project); empty if unclear.
- `status`: `confirmed` (seen in output or a file, or stated by the user as the current state)
  or `discussed` (proposed, planned, unchecked).
- `origin`: `observed`, `user`, `assistant` or `recalled` (from a memory system, the facts wiki
  or earlier notes). A recalled fact is not this chat's own finding: the code drops it after the
  check, so it is never stored. So is a fact whose `kind` names a commit (`commit`,
  `commit_hash`, `git commit`, …): a commit hash is a one-off id, not a value anyone looks up.
