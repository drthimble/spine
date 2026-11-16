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
   each topic is a path `area/topic[/subtopic]` below one of them.
2. **`[enrich]` in `spine.toml`** (see `spine.toml.example`): `base_url`, `model` and `areas` are
   required; `provider` (default `openai`: any OpenAI-compatible `/chat/completions`, such as a
   LiteLLM proxy, vLLM or Ollama), `api_key_file` or `api_key_env`, `language` (default
   `German`), `max_input_tokens`, `chars_per_token` (default `3.0`), `max_output_tokens`,
   `timeout`, `extra_body`, `prompt` and `merge_prompt` are optional. There are no CLI flags for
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
the area list, both prompt files, the vocabulary of every wiki sink (its repo and `topics.toml`),
`--since`, `--limit` and every id before the first LLM call; `--enrich` checks the first five
before anything is read in. A problem is a message and rc 2,
and nothing is enriched (or read in). The one exception is a wiki other than the home wiki whose
vocabulary cannot be read: a `WARNING` names it, its vocabulary is left out, everything else goes
on, and the command ends with rc 2 (see
[The vocabulary for the enrichment](wiki.md#the-vocabulary-for-the-enrichment)). `enrich` writes
a run record like `ingest` and `sync`: the counts, the tokens, the failed chats and the warnings.
`import --enrich` enriches as well, but `import` is not a recorded command and writes no run
record.

**Thinking models.** A chat whose answer was cut off fails with `output cut off at
max_output_tokens (8192): raise [enrich] max_output_tokens, or turn off the model's thinking
through [enrich] extra_body (a thinking model spends its output on reasoning first)`; the number
is the `max_tokens` the client sent (a provider's client that does not name it leaves it out),
and a wiki page fails the same way (`PAGE FAILED <topic>: …`). A model with a thinking mode
writes its reasoning before the answer, and the reasoning counts against `max_output_tokens`:
long chats can fail at the default 8192 although the JSON alone would fit. Turn thinking off for
the enrichment through `extra_body`, which is merged into every request body:

```toml
[enrich]
extra_body = { chat_template_kwargs = { enable_thinking = false } }
```

That is the vLLM/Qwen style; other endpoints and models switch thinking off another way, so check
your own endpoint. Raising `max_output_tokens` (say to 16384; leave room for it in
`max_input_tokens`, see `spine.toml.example`) helps as well, but the reasoning still costs time
and tokens.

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
runs wrote is what the next `spine enrich` sees. Topics whose area is not in the area list are
left out; without a vocabulary the model sees `(none yet)`.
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
