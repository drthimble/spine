# Enrichment (optional)

One LLM call per chat (the whole chat, on the branch with the newest turn) yields its title,
`tags`, `topics`, a `summary` (prose, 150–400 words, chronological), the user's questions (what
you wanted to know), the decisions, state changes, rejected options, open questions and hard
facts. JSON keys and slugs stay English; all prose is in `[enrich] language`, the id of a
[language pack](wiki-pages.md#languages): `de` (the default), `en` or one of your own. The result is stored per chat in the `enrichments` table of
the SSOT file, never in `events`. How a run goes, step by step, is in
[architecture.md](architecture.md#enrich-path-optional).

## Setting it up

1. **The tag list.** Copy `tags.txt.example` to `tags.txt`: one tag per line, a lowercase
   slug (`a-z`, `0-9`, `-`), optionally with a hint after a colon
   (`homelab: servers, network, self-hosting`); blank lines and `#` lines are skipped. The tags
   are the fixed top level, around 8–12 broad domains. Tags (a fixed list) route the chats to
   the sinks; topics (from the LLM) become pages in a wiki. A chat may get several tags or none,
   and each topic is a path `tag/topic[/subtopic]` below one of them. A wiki may bring tags of its
   own (`_meta/tags.txt`): the enrichment uses your list merged with theirs, the effective tag
   list (see
   [The tags a wiki brings along](wiki-sharing.md#the-tags-a-wiki-brings-along-_metatagstxt)).
2. **`[enrich]` in `spine.toml`.** `base_url`, `model` and `tags` are required; every other key
   and its default is in [`spine.toml.example`](../spine.toml.example). Spine speaks to any
   OpenAI-compatible `/chat/completions` endpoint, so `base_url` picks it: Ollama
   (`http://localhost:11434/v1`), a llama.cpp server (`http://localhost:8080/v1`), vLLM, a
   LiteLLM proxy. There are no CLI flags for it. The endpoint's key never stands in `spine.toml`:
   `api_key_file` names a file that holds it (relative to the config file's folder),
   `api_key_env` an environment variable, not both. A key that cannot be read stops the command
   before the first LLM call; the message names the source, never the key.
3. **The prompts (optional).** The system prompts are files: `prompt` for each chat (or each part
   of a split chat), `merge_prompt` for merging the parts. Without the keys the shipped
   `spine/enrich/prompts/enrich.md` and `merge.md` are used. To adapt one (another LLM, or other
   emphases in the summary), copy it next to `spine.toml`, edit it and set
   `prompt = "enrich-prompt.md"` (or `merge_prompt`); it applies to the summaries written from
   then on, and to all of them once you redo them ([Running it](#running-it)). Placeholders:
   `$tags` (required in both), `$topics` (the known topics; required in `prompt`, optional in
   `merge_prompt`) and `$language` (optional: the `llm_language` of the pack, such as `German`);
   `$$` is a literal `$`, and braces need no escaping, so JSON examples can stand as they are.
   Any other placeholder, a `$` that starts none, or a missing required one is an error before
   the first LLM call. The result's fields stay fixed; the prompt steers what goes into them.

## Running it

```bash
spine enrich                        # every chat whose enrichment is missing or stale, newest first
spine enrich --limit 40             # at most 40 chats to the LLM; the rest waits for the next run
spine enrich --since 2026-07-10     # only chats whose last turn is on or after that day
spine enrich perplexity:3f2a… claude-code:9b1c…   # only these chats
spine enrich --all                  # every chat again, current or not (narrow it with ids or --since)
spine enrich --all --fresh          # the same, each summary from the chat alone (no previous one)
spine run --enrich                  # ingest, enrich, sync (also: ingest --enrich, import --enrich)
spine run --enrich --limit 40       # the same, at most 40 chats to the LLM
spine run --enrich --skip perplexity:3f2a…   # leave this chat out of this run (repeatable; also on enrich)
```

An enrichment is **current** when it was made from the chat as it is now (its content
fingerprint) with the current code version (`ENRICH_VERSION` in `spine/enrich/schema.py`: the
schema, the message layout with the block of the previous summary, the branch choice and turn
labels, and the validation; not the prompt files). A change to any of these raises it, which
makes every stored enrichment stale once: the next `spine enrich` sends every chat to the LLM
again, at the cost of a full run. `spine enrich` skips a current chat without an LLM call, so
running it again is cheap; a chat that grows becomes stale and is enriched again. A **different
model does not make an enrichment stale**, nor does a change to `language`, to the tag list or
to a prompt file, nor a summary corrected by hand (it counts at the chat's next enrichment: see
[The previous summary](#the-previous-summary)). A new `language` applies to new chats and chats
that grow; the existing summaries stay as they are. To redo them all after any of these changes,
use **Redo every summary** under Processing in the app ([app-settings.md](app-settings.md#processing)), or run its
steps yourself: note the time T (ISO 8601 with a time zone, such as `2026-11-24T10:00:00+00:00`),
then `spine enrich --all` (`--fresh`: without the previous summary), `spine wiki rewrite --since T`
and `spine sync`. A new enrichment of an unchanged chat appends no events, so a sync alone does not
pick it up: `wiki rewrite` writes the home wiki's chat files anew, with `--since T` only those of
chats summarized anew, so a chat whose new summary failed keeps its file and a correction in it
([`spine wiki rewrite`](wiki-pages.md#spine-wiki-rewrite)); the sync then passes the new texts on to
the other wikis and the banks with summaries.

- `spine enrich` heads its lines with `--- enrich ---`, as `run --enrich` does. Each chat sent to
  the LLM prints a line `[i/n] <document_id> -> enriched …` (its parts, repair rounds, tokens and
  seconds, then `; repaired: …` with the errors of the repair rounds and `; warned: …` with what
  the check fixed on its own, see [Topics](#topics-known-topics-and-hard-facts)) or
  `-> FAILED: <reason>`; a current chat prints nothing. The totals follow:
  `total=… enriched=… skipped=… failed=… left=… …` (`left`: stale chats past `--limit`).
- A request whose connection dropped is sent once more at once; an HTTP error or a timeout is not
  retried. An answer that does not fit the schema gets one repair round. A chat that still fails,
  or whose answer was cut off at `max_output_tokens`, is listed as `FAILED <document_id>:
  <reason>`; nothing is stored for it, the others go on, the next run tries it again, and the
  command ends with rc 2. A chat that fails during `--all` keeps its previous result, which still
  counts as current: enrich the ids of the `FAILED` lines again with `--all`.
- A chat above `max_input_tokens` (estimated as characters / `chars_per_token`) is split at turn
  boundaries: one call per part, one call that merges them.
- `run --enrich` still syncs when single chats failed (they wait there) and then ends with rc 2.
  With `--limit N` it sends at most N chats to the language model (a failed one counts): the
  rest waits in every sink that needs the enrichment until a later run enriches it. `--limit`
  and `--skip` on `run` need `--enrich`.
- `--skip ID` leaves that chat out of this run altogether: it is not sent and not counted, and an
  id of no chat is no error.
- Before the first LLM call `spine enrich` checks `[enrich]`, the key, the effective tag list,
  both prompts, the vocabulary of every wiki sink, `--since`, `--limit` and every id; `--enrich`
  checks the same for the configuration before anything is read in. A problem is a message and
  rc 2, and nothing is enriched. The exception is a wiki other than the home wiki whose
  vocabulary or tag list cannot be read, or that has no working copy: a `WARNING` names it, it
  is left out, the rest goes on, and the command ends with rc 2 (see
  [The vocabulary for the enrichment](wiki-files.md#the-vocabulary-for-the-enrichment)).
- `enrich` writes a run record: the counts, the tokens, the failed chats and the warnings.

Which sinks wait for a current enrichment, and the non-LLM mode without `[enrich]`, are in
[Preconditions & the non-LLM mode](architecture.md#preconditions--the-non-llm-mode): a Hindsight
sink, a wiki sink and every sink with a `tags` filter wait; without `[enrich]` `spine enrich`
and `--enrich` stop with `no [enrich] in spine.toml (non-LLM mode)`, and a wiki sink, a summary
sink (`content = "summary"`) or a sink with a filter cannot run.

The enrichments are derived state, rebuilt by enriching again, and **not part of
`spine export`**: after an `import` into a fresh database, run `spine enrich` (or
`import --enrich`) again.

### The previous summary

Each chat sent to the LLM gets its previous summary along, so a summary stays stable and a
correction you made survives the chat's next enrichment (when it grows, or with `--all`):

- **Where it comes from.** The body of the chat's file in the home wiki (see
  [The home wiki](wiki-sharing.md#the-home-wiki)), without its front matter, as the working copy holds it
  now: an edit by hand ([`spine wiki edit`](wiki-files.md#correcting-a-summary-spine-wiki-edit), the
  app's field or any editor) counts at once, committed or not, also when the file is of an older
  state of the chat. Without a home wiki, and while the home wiki has no file for the chat (not
  synced yet, or deleted), it is the `summary` of the chat's stored enrichment; without that too,
  there is none. A previous summary of whitespace only counts as none. `spine run --enrich`
  enriches before it pulls the wikis: an edit pushed from elsewhere counts from the chat's next
  enrichment on; if this run rewrites the chat's file, the edit is among its earlier versions.
- **A file that cannot be read** under one of the chat's names (its front matter broken by hand,
  say) fails the chat: `FAILED <document_id>: the home wiki's chat file cannot be read (…)`,
  nothing is stored, and the next run tries again once you fixed or deleted the file.
- **Where it goes.** Into the one call of the chat, after its title, source and date, marked as
  an earlier summary between `<previous_summary>` tags; for a split chat into the call that
  merges the parts only. It does not count against `max_input_tokens`.
- **What the model makes of it** is a rule of the prompt files (`enrich.md` and `merge.md`, after
  the rule for `summary`): keep what the chat still supports, in its wording, add what is new,
  and follow it where it differs from the model's own reading unless the chat clearly contradicts
  it. An own prompt file without that rule still gets the block: copy the rule from the shipped prompts.
- **`--fresh` leaves it out:** `spine enrich --fresh` (mostly with `--all`) writes each summary
  from the chat alone, for instance when a much better model should write everything anew without
  the old wording steering it. A correction by hand then does not go along: once the chat's file
  is written anew, it remains only among the file's earlier versions (see
  [Chat files](wiki-files.md#chat-files)).

## Thinking models

A model with a thinking mode writes its reasoning before the answer, and the reasoning counts
against `max_output_tokens`: long chats can fail at the default 8192 although the JSON alone
would fit. Such a chat fails with `output cut off at max_output_tokens (8192): run spine check
--enrich (it finds what turns the model's thinking off, or says what is left), or raise [enrich]
max_output_tokens`, and a wiki page the same way. Turn thinking off through `extra_body`, which
is merged into every request body:

```toml
[enrich]
extra_body = { chat_template_kwargs = { enable_thinking = false } }
```

How a server switches thinking off differs, and **`spine check --enrich` finds it out**. Once the
endpoint answered `GET <base_url>/models` with the model listed (or has no `/models`), it asks
the model `Reply with the word OK only.` with the configured `extra_body`, at most 64 output
tokens and a timeout of 60 seconds. The model answers directly when the answer is finished, has
text and shows no thinking (no reasoning text or reasoning tokens, no `<think>` block with text).
Otherwise the check tries the known ways in order, each laid over your `extra_body` (a table in
both is merged, every other key of the way wins), one test question each, until the model
answers directly:

| Way | `extra_body` | For |
|---|---|---|
| `chat_template_kwargs.enable_thinking` | `{ chat_template_kwargs = { enable_thinking = false } }` | vLLM and SGLang with Qwen3 and other templates that read `enable_thinking`, also behind LiteLLM |
| `chat_template_kwargs.thinking` | `{ chat_template_kwargs = { thinking = false } }` | chat templates in the style of DeepSeek-V3.1 (vLLM, SGLang) |
| `reasoning_effort=none` | `{ reasoning_effort = "none" }` | OpenAI (gpt-5.1 and later), vLLM, LiteLLM, and Ollama's `/v1` endpoint |
| `reasoning_effort=minimal` | `{ reasoning_effort = "minimal" }` | OpenAI's gpt-5 family, which knows no `none` |

A way the server refuses (HTTP 400 or 422) does not work, and the next one follows. Any other
failure (a timeout, HTTP 429, a 5xx), or a refusal of your own `extra_body`, ends the check as
`fail`. The check changes nothing. Its line is one of these:

```text
ok    [enrich]: reachable; model qwen3 listed; answers directly
warn  [enrich]: reachable; model qwen3 listed; thinks first; turn it off with [enrich] extra_body = { chat_template_kwargs = { enable_thinking = false } }
warn  [enrich]: reachable; model qwen3 listed; thinks first, no known way turns it off; set [enrich] max_output_tokens = 16384
warn  [enrich]: reachable; model qwen3 listed; thinks first and no known way turns it off
fail  [enrich]: the endpoint answered a test request with HTTP 503
```

- **turn it off with**: the whole `extra_body` to set, your keys and the way's, as a TOML inline
  table to copy into `[enrich]`.
- **set max_output_tokens = 16384**: no way works, so leave room for the reasoning. It is
  recommended only when the configured value is lower: 16384 leaves room in a 128K context next
  to the default `max_input_tokens`. A model that needs more is your call (raise
  `max_output_tokens` and lower `max_input_tokens` so that both fit the context; in the app
  both are fields of the language model's **Advanced**, [app-settings.md](app-settings.md#processing)).
- **no known way turns it off**: `max_output_tokens` is 16384 or more already; the reasoning
  still costs time and tokens.

After the two `warn` lines that recommend a setting comes a line for programs (the local app
reads it): `thinking-setting: ` and the setting as JSON with the model it was found for. It never
holds the key.

**Your own list of ways.** The list is a file, `spine/enrich/thinking_off.json`, so a server it
does not know needs a new entry, not new code. `thinking_off = "ways.json"` in `[enrich]`
(relative to the config file's folder) names your own, which replaces the shipped list: a JSON
list of objects with exactly the keys `name` (each way its own) and `extra_body` (the piece to
lay over yours, no empty table in it, every value one TOML can hold), tried in order, e.g.
`[{"name": "my_server_flag", "extra_body": {"my_server_flag": false}}]` (a made-up key: use the
one your server documents). A file that cannot be read or is no such list fails the check with
its path and the reason, before any request.

**Another model.** A way set for one model can trouble the next: a server in the OpenAI style may
refuse an unknown `chat_template_kwargs` with HTTP 400. When you change `base_url` or `model` in
`spine.toml` by hand, take the way's setting out of `extra_body` yourself, then run
`spine check --enrich` again. The local app does both when you change the model there, and its
**Check** writes the setting it finds; so to have the model think on purpose, set `extra_body`
by hand and do not press **Check** (see [the app](app-settings.md#processing)). `spine check --enrich` in
the terminal only reports and writes nothing.

## Sampling

How the model picks its words is set by six optional keys in `[enrich]`. Spine sends each one
only when it is set; an unset one is not sent, and the server's default applies (vLLM takes it
from the model's `generation_config.json`). Spine sets none of its own: no fixed `temperature`.

| Key | Range | Note |
|---|---|---|
| `temperature` | 0 to 2 | 0 always takes the most likely token (greedy) |
| `top_p` | above 0 to 1 | |
| `top_k` | a whole number from 0 | 0: every token |
| `min_p` | 0 to 1 | |
| `presence_penalty` | −2 to 2 | |
| `repetition_penalty` | above 0 to 2 | 1: none |

A value out of its range is a config error. `temperature`, `top_p` and `presence_penalty` are
fields of the OpenAI API; `top_k`, `min_p` and `repetition_penalty` are not: vLLM takes them
top-level (also through LiteLLM), another server may refuse them with HTTP 400. What
`extra_body` holds wins over these keys.

**Why it matters.** With `temperature = 0` some models (Qwen behind vLLM, for one) fall into a
loop, repeating a line until the answer is cut off at `max_output_tokens`; the chat then fails
with `output cut off at max_output_tokens`, like a [thinking model](#thinking-models). Sampling
with the maker's values avoids most of it at the same quality. For Qwen they are:

```toml
[enrich]
# without thinking
temperature = 0.7
top_p = 0.8
top_k = 20
min_p = 0
presence_penalty = 1.5
repetition_penalty = 1
# with thinking: temperature = 1.0, top_p = 0.95, top_k = 20, min_p = 0,
# presence_penalty = 0, repetition_penalty = 1
```

When the server's defaults already are these values, leave the keys out. The local app sets them
under **Advanced** in the card **Language model** ([the app](app-settings.md#processing)). They
apply to the wiki's page calls as well, which use the same client.

**Two modes.** These keys are the mode *standard*: the enrichment and the topic pages use it.
The [facts calls](facts.md) use the mode *strict*: they copy page text exactly, which a penalty
on repeating words works against, and it wants little randomness. Its sampling is the table
`[enrich.strict]`, with the same six keys and ranges; it inherits nothing of `[enrich]`'s. A key
it leaves out is not sent, except `temperature`, which is 0.2 unless set (not 0: see above).
Everything else (address, model, key, `extra_body`) is the same for both modes. Which part uses
which mode is fixed; there is nothing to choose.

```toml
[enrich.strict]
temperature = 0.2
```

## Topics, known topics and hard facts

Each topic is a path `tag/topic[/subtopic]` whose first segment is a tag from the list. A path
the model makes up has at most three segments. The wiki's topics may be deeper (see
[Topics](wiki-files.md#topics)); the model may use a deeper path only as it stands in the vocabulary.

The code is lenient with topics, since one bad entry must not fail a whole chat; what it fixes on
its own is a **warning**, not an error, and costs no repair round:

- Every topic path, of a topic and of a record, is **cleaned** first: URL escapes decoded
  (`br%C3%B6tchen` → `brötchen`), umlauts spelled out (`ä` → `ae`, `ö` → `oe`, `ü` → `ue`,
  `ß` → `ss`), other accents dropped, lower case, every run of other characters one `-`, outer
  `-` and empty segments removed: `AI/Topic Layer` becomes `ai/topic-layer`. A cleaned path that
  changed is a warning.
- A topic that is still no slug path (empty, a tag alone), whose first segment is no tag, or
  that has more than three segments without being in the vocabulary is **dropped**.
- Only if the model named topics and none is left is the answer invalid and gets the repair
  round.

**`$topics`** shows the model the topic vocabulary, one line per topic with its aliases
(`- homelab/reverse-proxy (also: homelab/caddy)`), so it reuses a fitting topic instead of
inventing a new name for it. The vocabulary is that of every wiki sink, merged, as their last
runs left it (see
[The vocabulary for the enrichment](wiki-files.md#the-vocabulary-for-the-enrichment)). Topics whose
tag is in no tag list are left out; without a vocabulary the model sees `(none yet)`. Every
topic of a result carries **`known`**: `true` if its raw label is an id or an alias of the
vocabulary. The code sets it (a `known` from the model is ignored), and it records the
vocabulary of the moment: a grown vocabulary does not make an enrichment stale.

The `topic` of every decision, state change, rejected option and hard fact names one of the
chat's own topics (`""` for a chat without topics). One that does not, after cleaning (empty, or
a topic missing from `topics`), is filed under the chat's first primary topic (the first topic
if none is primary, `""` without topics), with a warning. Every
**hard fact** carries its context besides `kind`, `key` and `value`:

- `scope`: where the value holds (a host, an instance, a project); empty if unclear.
- `status`: `confirmed` (seen in output or a file, or stated by the user as the current state)
  or `discussed` (proposed, planned, unchecked). The code makes a fact `discussed` when its
  origin is `assistant` or its scope is empty, whatever the model answered.
- `origin`: `observed`, `user`, `assistant` or `recalled` (from a memory system, a wiki or
  earlier notes). A recalled fact is not this chat's own finding: the code drops it after the
  check, so it is never stored. Code internals (names and paths inside the repository the chat
  works on), measurements of a moment such as test results, commit hashes and other one-off ids
  are kept out by the prompt alone; the code does not filter facts by `kind`.

Hard facts are not written into the chat files: they go only to the facts files of the wikis
that accept facts (see [Facts](facts.md)).
