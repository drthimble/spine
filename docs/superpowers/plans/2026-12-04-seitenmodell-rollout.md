# Rollout: wiki page model (slices 1–3)

For the agent that installs and tests the branches. Code: `feature/fakten-abgleich` in spine and thalamus.

Rules:
- Do **one step at a time**. After each step, show the user the result and wait for their "yes".
- Never touch the **real facts wiki** until the checkpoint before the merge into `develop`, which is step 9.
- Spine is pre-release, so the code has no upgrade help. The steps below are the whole upgrade.

## Order (important)

1. Bring the Spine wikis up to date (step 5) **before** the new Thalamus runs (step 8). If you skip this order, Thalamus
   reads the old chat summaries as curated until the wikis are rebuilt.
2. Each instance writes its author's facts to `_facts/<author>.json`. Nothing to set: `instance` is no key of
   spine.toml any more (a spine.toml that still has it does not load). Two machines of one author extend the one
   file.
3. Run only one instance of the maintainer's author against a wiki with topic pages or facts. A second one would also
   build pages and decide facts, which gives duplicate proposals and duplicate LLM costs.

## Steps

### 1. Stop the instance and back it up
Stop the app and every `spine sync`. Copy `spine.db` to `spine.db.vor-seitenmodell`, including `-wal` and `-shm` if they
exist. Keep a copy of `spine.toml`.

### 2. Drop the old fact tables
On every instance that ran a facts sink:

```bash
sqlite3 spine.db "DROP TABLE IF EXISTS fact_inbox; DROP TABLE IF EXISTS fact_proposals; DROP TABLE IF EXISTS fact_pages; DELETE FROM sink_cursors WHERE provider = 'facts'; DELETE FROM sink_failures WHERE provider = 'facts';"
```

The open proposals of the old facts sink are lost. That is intended: the next run creates them again from the chats.
If an old table is left behind, it shows up later as `FACTS ERROR`.

### 3. Update spine.toml
- Remove a top-level `instance = "..."` if an earlier state of the branch put one there: it is an unknown key now.
- Make every `[sinks.<x>]` with `provider = "facts"` a `provider = "wiki"` on the same wiki connection. If a second
  wiki sink already points at the same wiki, merge the two into **one** sink.
- Remove `mode`, `maintain_pages` and `with_author` from the wiki sinks. They are now unknown keys and make the load fail.
- Check: `spine check` must be green, apart from the wiki settings that steps 5–7 create.

### 4. Update the Thalamus config (do not start it yet)
- Remove `mode` from the wiki sources (`facts_wiki`, `agent_wiki`).
- A wiki's `wiki-schema.toml` with `types` or `managed_by` is refused. Steps 5–7 replace those files.

### 5. Rebuild the Spine wikis
For `spine_wiki_full`, `spine_wiki_partly` and the home wiki:
1. Delete the local clone and the forge repo.
2. Run `spine wiki init --sink <x>`, with `--pages no` for the home wiki. On a new wiki this writes `_meta/wiki.toml`:
   - the maintainer is `author`
   - `accepts` is `chats`, the default; set it with `--accepts`
3. Run `spine sync --replay`.

Check:
- the topic pages sit in folders named after the first tag segment, each with the short suffix
- there is no `pages/` folder
- `_meta/paths.toml` exists
- `review.md` lists no copies

### 6. Agent wiki
If `_meta/wiki.toml` is missing, create it in the clone:

```toml
maintainer = "tcgoellnitz"
accepts    = []
pages      = false
agents     = true
```

Commit and push.

Check:
- `agent_wiki_check` reports no `SETTINGS` finding
- a test write through `agent_wiki_write` works

### 7. Convert facts_test

1. Dry run, which writes nothing and shows the diff and notes:
   `uv run python docs/superpowers/scripts/2026-12-03-facts-wiki-umstellen.py <clone> --name tcgoellnitz`
2. Show the diff to the user. After their yes, run the same command with `--commit` and push.
3. The script writes the settings for this wiki: `accepts = ["facts"]`, `pages = true`, no agents.
4. Delete every file under `_facts/` that an earlier state of the branch wrote (`git rm`, commit, push): one named
   after an instance (`_facts/laptop.json`: its `author` is not its name) and one without an `author` field. The
   maintainer's run stops on them.
5. `spine sync`.

Check:
- `_facts/<author>.json` exists in `facts_test`
- the proposals show up under "Unbestätigte Fakten" with forge and chat links
- try one yes and one no
- the run uses no LLM calls for pages
- there are link lists per tag, plus `README.md` and `INDEX.md`
- `startseite-vorher.md` is unchanged
- `facts_test_check` shows no new errors

### 8. Install and start the new builds
Install the Dr.Thimble build from both branches, the same way as for the facts comparison. Start the new Thalamus only
now, after step 5.

### 9. The real facts wiki (only at the checkpoint before the merge into `develop`)
Do the same as step 7, on the real facts wiki, with the user's yes at every step. After that, update the Hermes skill
files (under `skill/**` in the facts wiki) to the page model:
- `author` instead of `type`
- `template`
- `_templates/`

## Still open
- **GitLab:** check whether `read_api` plus `write_repository` is enough for `spine check`'s members query, using a
  real token.
- **One maintainer instance per wiki:** see "Order", point 3 above.
