# The settings

The settings' pages of [the local app](app.md). Backup and restore, on the page
**Data & instance**, are in [Backup and restore](backup.md).

**Settings** sets the instance up, on four pages in the order of setting up:

| Page | Address | Cards |
|---|---|---|
| **Sources** | `/settings/sources` | **Sources**, **Archive raw data** |
| **Processing** | `/settings/processing` | **Tags**, **Language model** |
| **Sinks** | `/settings/sinks` | **Author**, **Wiki**, **Hindsight** |
| **Data & instance** | `/settings/data` | **Backup**, **Thalamus**, **Colliculus**, **New versions**, **Instance** |

**Settings** in the sidebar opens the first page where something is still missing (its tab has a
red chip that says what, titled **Needs attention**), else **Sources**. Each card but **Instance**
folds to its title and one line of state, and is open where the setup needs something, after its
form was refused or saved, or when a link leads to it. A form that adds a source, a wiki or a bank
folds under **Add …** (open while there is none yet) and is sent with **Save**, as every other
form. Each page starts with a short help, and the cards have their own.

A form changes its section of `spine.toml` only. The app reads the file afresh, applies the
change, has the core check the result, and only then puts it in place, keeping your comments and
everything it did not change. What the core refuses is not saved: its message stands at the
form, the field it is about marked, the file unchanged and your input kept. A saved form says
**Saved.** at its card.

While the core rejects `spine.toml`, every page shows its message with the file's path and every
card is open. A file that is no valid TOML locks the forms until you repair it by hand. A form
whose entry was changed by hand meanwhile is refused: reload the page.

**Keys and tokens** never go into `spine.toml`, a page or a log. A key typed into a form goes
into a file of its own under `secrets/` (on macOS and Linux readable by you only), which
`spine.toml` names
(`…_file = "secrets/<name>"`); it is written only after `spine.toml` took the change, so a
refused form changes no key, and you type it in again. An empty field keeps the key that is
set. To keep a key out of the browser, create the file yourself, the key on one line
(`secrets/llm-api-key` for the language model, `secrets/source-<name>-api-key` for an
OpenWebUI source; the names of the sinks' files are under [Sinks](#sinks)), and save with the
field empty. A card shows a key only as "set" or "not set".

**Check** (at **Sources**, at **Language model**, at each wiki and bank) runs `spine check` for
that part as a run, and the page shows its result.

## Sources

**Sources** are the `[[sources]]` entries of `spine.toml`, each a row with its title, whether
its folder is there and how many files are waiting. The title is the format's name; a source
with a name of its own shows the name before it (`home · OpenWebUI`), here and on the overview.
**Add source** offers:

| Name | Format |
|---|---|
| Claude | `claude-chat` |
| Claude Code | `claude-code` |
| Hermes | `hermes` |
| OpenWebUI | `openwebui` |
| **Older formats:** ChatGPT, Perplexity | `chatgpt`, `perplexity` |

[sources.md](sources.md) says what each format reads.

- **Name**: left empty, a source is named after its format, as an entry without `name` is
  ([sources.md](sources.md)). No two sources share a name, so a second source of a format,
  a second Claude Code folder too, needs a name of its own (`home`, `work`): a lowercase letter,
  then up to 39 lowercase letters, digits, `_` or `-`. The name `archive` is not taken: its
  folder `knowledge/archive` is that of **Archive raw data**.
- Every format but Claude Code reads its own folder of the instance, `knowledge/<name>` (for a
  source without a name of its own, `knowledge/<format>`), and gets its files through
  **Add files** (several at once, up to 512 MB in all). Each name must match the format's
  pattern, which the page names; a name that is taken gets `-1`, `-2`, …. A run reads the files
  and deletes them, so the folder empties again.
- **OpenWebUI** also takes **Instance URL** and **API key**, the fields that show while it is
  chosen. With both, every **Update now** fetches all chats of the key's owner, with their text
  attachments, before it reads the folder; without a URL it is a source of uploaded exports
  only, and **Add files** works either way (but never a file named `chat-export-api.json`: the
  fetch writes that name and replaces it). The key goes into `secrets/source-<name>-api-key`,
  which `spine.toml` names; with the key field left empty, a key file already there under that
  name counts as the key, and the confirmation names it. At the source, the row says where it fetches from (or that it takes
  uploads only) and whether its key is set, and a form changes both: an empty key field keeps the
  key that is set, a key typed in replaces one from an environment variable, and an empty URL
  makes it a source of uploads only again (its key file stays). What the instance must allow:
  [OpenWebUI](sources.md#openwebui-upload-or-fetch).
- **Claude** also has **Upload manifest**: see
  [Fetching the claude.ai export](#fetching-the-claudeai-export).
- **Claude Code** is read where Claude Code keeps its transcripts (`~/.claude/projects`, on
  Windows `%USERPROFILE%\.claude\projects`, or the `projects` folder of `CLAUDE_CONFIG_DIR`
  when that is set in the environment the app was started in); nothing is copied. For
  transcripts elsewhere, open **Other folder…** and give the folder. Claude Code deletes
  transcripts after `cleanupPeriodDays` (30 by default), and Spine reads them only on **Update
  now**: update more often than that, or raise the value in Claude Code's `settings.json`.

**Remove** takes the entry out of `spine.toml`; its files stay, and so does its key file.

**Archive raw data**, the box **Archive every imported file**, switches the raw-file archive
([sources.md](sources.md#keeping-the-raw-files)). It is for further development, so that chats
can be imported again from the original once importing has been improved; normally it stays off.
Ticked, a run packs a copy of every upload into it before deleting it, and mirrors the Claude
Code folders; it writes `[archive]` with `path = "knowledge/archive"` and an `ignore` list of
the usual junk of macOS, Windows and Linux (`.DS_Store`, `Thumbs.db`, …). Unticked, `[archive]`
goes, but the archive on disk stays: it grows with every import and Spine never cleans it up, not
even when a chat is deleted. The card shows the archive's folder and size, and while it is on
the field **Never archive** with that `ignore` list, one name per line (`*` and `?` as
wildcards): add a name there or take one out, and **Save** writes the list; an empty field takes
`ignore` out, and then nothing is left out. A table written by hand keeps its path and level.
What these names mean, and how to remove junk archived before:
[Keeping the raw files](sources.md#keeping-the-raw-files).

### Fetching the claude.ai export

1. Request the export in your settings at claude.ai. Its e-mail brings a manifest file
   (`manifest-*.json`).
2. **Upload manifest** at the source. The page lists a link per chat file
   (`conversations-000.zip`, …); the rest of the export, and any link that is not claude.ai's,
   is left out.
3. Click the links one by one, signed in to claude.ai. They are valid for 24 hours and often
   only once: let each download finish; if one fails, request a new export.
4. **Add files** takes the downloaded zips, or the `conversations.json` a browser unpacked from
   one (Safari does).
5. **Update now** reads them in and deletes them.

For older chats the export may lack the text of attached files (see
[What's captured](claude-chat-import.md#whats-captured)). One source takes the exports of all your
accounts.

## Processing

**Tags** writes the instance's `tags.txt`: one tag per line as a short lowercase name
(`a-z`, `0-9`, `-`), optionally followed by `: ` and a hint; the format is that of
`tags.txt.example`, whose list the empty field shows as a placeholder. The field starts empty:
keep the list your team agreed on. The core checks the text before it is written; a refused
list names the line.
Below the field the card shows, read-only, the tags each wiki brings along in its own
`_meta/tags.txt`, tags the lists describe differently, and warnings about a wiki's list that
cannot be used. The language model and the tag filters of the sinks use all of them together;
the app never writes a wiki's list ([enrichment.md](enrichment.md), [wiki-sharing.md](wiki-sharing.md#the-tags-a-wiki-brings-along-_metatagstxt)).

**Language model** writes `[enrich]`: **Address** (`base_url`, an endpoint that speaks the OpenAI
API), **Model**, **Key**, and **Chats per update** (`[app] enrich_batch`, 1 to 10000). The
language of the summaries is chosen at the home wiki ([Sinks](#sinks)), as the card's help says:
this form leaves `[enrich] language` as it is, and a new `[enrich]` gets none (the default `de`
applies); one written by hand that is no pack refuses this form too, until it is repaired at the
home wiki. Save the tags first: without a valid `tags.txt` the form is refused. Other keys of
`[enrich]` you wrote by hand stay. When `[enrich]` names another tag file (by hand), the card
says so, and the box **Use tags from tags.txt** switches it to `tags.txt`. With address and
model unchanged and no key typed in, the form changes only **Chats per update**.

**Advanced** (folded) in the same form holds the token limits `max_output_tokens` and
`max_input_tokens` (whole numbers; empty: the default, 8192 and 100000, shown in the field) and
the sampling parameters `temperature`, `top_p`, `top_k`, `min_p`, `presence_penalty` and
`repetition_penalty` as a table of the two modes: the row **Standard** is `[enrich]` (the
summaries and the topic pages), the row **Strict** is `[enrich.strict]` (matching facts; see
[Sampling](enrichment.md#sampling)). An empty field takes the key out, so the default applies
(for sampling the server's, with vLLM the model's `generation_config.json`; in the row Strict,
`temperature` 0.2, shown in the field); `[enrich.strict]` goes once its row is empty. A decimal
may have a comma. The fold is open while one of them is set. Its help gives the budget rule of the token
limits (`max_input_tokens` = context − 2 × `max_output_tokens` − about 4096 for the prompt; large
topic pages need more output, a wiki of almost 1000 chats needed 32768), the sampling ranges and,
as an example, the maker's values for Qwen; what they do and why `temperature = 0` can fail:
[Sampling](enrichment.md#sampling).

**Check** of the language model asks it a test question. A model that thinks first spends its
output limit on thinking, and long chats fail. **Check** finds the setting that turns the
thinking off (in `extra_body`), or, when no known way turns it off, raises `max_output_tokens`,
and writes that into `[enrich]`. The card's state says "thinking off" only in the first case,
while `extra_body` holds such a setting. Saving a new model or address takes the old model's setting out and starts
**Check** by itself. If the model must think, do not press **Check**. When nothing works, the
card's help (under **More**) and [enrichment.md](enrichment.md) say what is left to set by hand.

Saving the language model also sets up the home wiki ([Starting](app.md#starting)); if that cannot be
done right now, the card says so. **Remove** takes `[enrich]` out of `spine.toml`; the key file
and `tags.txt` stay. The home wiki stays in `spine.toml` too, and since a wiki needs the
enrichment, every run then reports it as an error and leaves it out, until you remove it under
**Wiki**, which offers that once there is no language model.

**Redo every summary**, a folded card below the others (with a language model only), is for the
rare case that every chat should be summarized anew: a clearly better model, a changed prompt or
template. Otherwise a chat file is only written anew when its chat grows. **Continue to
confirmation** opens a page that says what it costs and does, as the instance has it: the
number of chats (the deleted ones left out), one call of the language model per chat (a very
long chat one per part and one to merge them); the home wiki's chat files written anew from the
new summaries; topic pages whose chats change rewritten by the language model (with a wiki that maintains
pages); a sync at the end (with another wiki or a bank with summaries, which take the new texts
over); and that the wording changes, while every previous version stays retrievable on the
chat's page under **Earlier versions**. Without chats the page has no button. You choose the
basis:

- **With the previous summary as a basis** (preselected): the model takes your corrections and
  wording as its basis and mostly keeps them, without a guarantee (the old text stays under
  **Earlier versions**); good after a change to the prompt or template;
- **Fresh from the chat** lets a new, better model write everything from the chat alone; your
  corrections are then only under **Earlier versions**.

**Redo every summary now** starts one run of up to three steps, shown in the run panel like any
other, each step whatever the one before returned:

1. `spine enrich --all` (with **Fresh from the chat** `--fresh`);
2. with a home wiki `spine wiki rewrite --since <the click's time>` ([wiki-pages.md](wiki-pages.md#spine-wiki-rewrite)): only
   chats summarized anew in step 1 get their file written anew, so a chat whose new summary
   failed keeps its file and a correction in it;
3. with a sink `spine sync`, so other wikis and banks with summaries take the new texts.

**Cancel** loses nothing: chat files already rewritten stay new, the others stay as they were,
and every old version stays retrievable under **Earlier versions**. A new click starts over: it
summarizes every chat again.

## Sinks

The page's help, under **What both forms share**, says what the wiki and bank forms have in
common:

- **Approval**: **automatic (all chats)** (`approval = "auto"`) or **by me (approved chats
  only)** (`approval = "manual"`: only the chats you approve on [Approvals](app-daily-work.md#approvals)).
- **Tags** (`tags`): a box per tag; only chats in a ticked tag go in, and with **also chats
  without a tag** those without one too. No box ticked means every tag. What a sink got
  already stays. A tag that is in no list is refused. Without a valid tag list the boxes are
  locked and a save keeps the filter as it is.
- **with author** (`with_author`, banks only): the bank gets the name of the card **Author**
  with every chat. It needs an author. A wiki has no such box: its chat files always carry the
  author.
- A sink's **name** is its name in Spine (lowercase letters, digits and `_`, starting with a
  letter, at most 40; the rule Thalamus shares), not the repository's or the bank's.
  A name the rule refuses gets a valid one proposed (`Team Bank` → `team_bank`).
- **Sink and connection**: a form writes the sink as `[sinks.<name>]` and where it connects to
  as a connection of the same name, a wiki's remote in `[wikis.<name>]` (named by the sink's
  `wiki`), a bank's server in `[hindsight.<name>]` (named by its `hindsight`); the token or key
  belongs to the connection and goes into `secrets/wiki-<name>-token` or
  `secrets/hindsight-<name>-key`. A connection that is there already under that name (written
  by hand, perhaps for another program) is never taken over: the form refuses the name. A
  connection written by hand under another name, or shared by several sinks, is shown in each
  sink's form, and saving a sink writes into the connection its reference names.

**Author** sets the top-level `author` of `spine.toml`, the name in every wiki's chat files and
commits, the maintainer of a new wiki and the name a bank with **with author** sends, and beside
it `author_email` (optional). A wiki needs it: without one the **Wiki** card says so with a link
here, its form is refused, and the home wiki waits (saving the language model says so); saving
the author sets the home wiki up. Every commit Spine makes in a wiki names both as
its git author, self-declared and not checked; with a forge token the team shares, the forge
shows the token's owner as the pusher. A field left empty removes its key; one of the two is
needed. **Remove** removes both, once no wiki and no bank with **with author** needs it.

**Wiki** lists the wiki sinks, the home wiki first, each with **Check**, **Create working
copy** (while its working copy is missing; beside it the box **Build topic pages**, ticked, and
the boxes of what the wiki accepts, **chat summaries** ticked, which the home wiki lacks: it never
builds pages and accepts chats), **Remove** and **Edit**. Once a wiki has its working
copy, its row has a second line with its settings, read from its `_meta/wiki.toml`: **Topic
pages: yes · Maintainer: … · accepts: chat summaries · Agents: no**, or that the file cannot be read,
and why, or that it is missing: a working copy kept from a wiki removed and added again, or from
before the settings, has **Set up settings** (with the box, but not for the home wiki) in place
of **Create working copy**, the same `spine wiki init`, which writes them into it. The app does
that for the home wiki itself at the start. Where your author is the
maintainer, **Rebuild all topic pages** (only with **Build topic pages** on, after a confirmation)
runs `spine wiki regen --sink <name> --all` as a job: one LLM call per generated page at least
(lists of links none), so it costs. **Edit** holds a form of them, maintainer, what the wiki
accepts (chats, facts), **Build topic pages** (not for the home wiki) and **Agents may write**:
**Change settings** runs `spine wiki settings --sink <name> …` as a job, which writes, commits
and publishes the file. Entering another maintainer hands the wiki over. For everyone else the
line shows them only. The home wiki says **Home of
your summaries; stays on this computer**; its **Edit** holds only the language of the summaries
(below), and **Remove** shows only while there is no language model (with one, the app would set
it up again). What the home wiki is, and how
several wikis share the chat files, is in [the wiki](wiki-sharing.md#the-home-wiki).

With a language model, the home wiki's row has, folded under **Edit** as every wiki's form,
**Language of the summaries and the home wiki** (`[enrich] language`) with its own **Save**: a choice of the [language packs](wiki-pages.md#languages) by
their names, the shipped ones (**Deutsch**, the default, and **English**) and your own in
`languages/` next to `spine.toml`. Below it the row says what a change does: it applies to the
summaries of new and growing chats, and existing summaries stay as they are. Only for a home wiki
whose pages this instance builds (its `_meta/wiki.toml`; the app sets it up without) does it add that
`README.md`, `INDEX.md`, the year lists and the page headings follow with the next run, the text of
a page when the page is next rebuilt, all pages at once with `spine wiki regen --all`. The home wiki
has no `language` of its own, and its own form (with a connection, by hand) has no language field.
One written by hand counts only with pages: then it wins for its pages, the row says so (and leaves
out the sentence on the pages), and a save keeps it. A language written by hand that is no pack
shows as `<id> (unknown)`: the core refuses it until another is chosen. A pack that cannot be used
is not in the choice: the card names it with the reason, as it does a folder `languages/` that is a
file or cannot be read. Without a language model there are no summaries and no choice (the default
`de` applies), and the only wiki's form keeps its own language.

**Add wiki** sets up a further wiki on a forge, Forgejo, GitLab or GitHub:

1. Create an empty repository on the forge (on GitLab a project), without a README.
2. Choose the **Forge**, enter the **Repository address (https)**, the repository's page in the
   browser (`web_url`: `https://host/owner/repo` on Forgejo, `https://host/group/project` on
   GitLab, subgroups too; no `.git`, no user or password): Spine clones it as `web_url` + `.git`
   and builds the links to the pages from it. Then a name, the branch (default `main`), the
   **Language of the wiki**, the token, **Build topic pages**, what the wiki **Accepts**
   (**chat summaries** ticked; a wiki for facts ticks only **facts (beta)**, so no chat summaries are
   pushed into it),
   approval and tags, and save. Forge, address, branch and token go into the connection
   `[wikis.<name>]`, the rest into the sink `[sinks.<name>]`, which names the connection with
   `wiki = "<name>"`. The card's help says which token each forge needs, and what GitLab needs
   for the first push.
3. Saving clones `web_url` + `.git` into `wikis/<name>` of the instance by itself
   (`spine wiki init --pages yes|no --accepts …`, shown in the run panel), so a wrong address
   or a missing token shows at once. Unless the repository has a `_meta/wiki.toml` already
   (whose values win), it writes one: your author the maintainer, topic pages and what it
   accepts as the boxes say. The working copy's `origin` must be exactly that URL. Only then
   does **Update now** write into that wiki. While a run or another action is in progress the
   save only says so, and while the working copy is missing (a failed clone, say) **Create
   working copy** tries again, with its own boxes, as does the next save of the wiki. A save of
   a wiki that has its working copy clones nothing.

**Publish**: Spine pushes every change straight to the branch, so the token needs push rights
there, also on a protected branch; there is no pull request. The review is the maintainer's:
edits of human pages come as proposals the maintainer confirms (see
[Unconfirmed facts](app-daily-work.md#unconfirmed-facts)).
Whether the wiki gets topic pages, and which instance writes them, is the wiki's own
`_meta/wiki.toml` (its maintainer's form under **Edit**, or `spine wiki settings`), not the
sink's form: a wiki whose pages another instance maintains writes only its chat files.

A wiki whose pages this instance builds (a wiki without its settings yet counts as one, as
`spine wiki init` sets it up; the home wiki without a forge does not) has the thresholds of its
topic pages under **Advanced** (folded,
open while one is set): `page_batch_tokens`, `split_tokens`, `related_limit`,
`related_min_shared` and `split_excerpt_chars`, whole numbers ([Topic pages](wiki-pages.md)). An
empty field takes the key out, so the default applies (shown in the field). Its help gives the
rule of thumb: `split_tokens` about a third of `max_output_tokens`, with the value the language
model has. A wiki without pages shows no thresholds; those written stay as they are.

**Language of the wiki** (`language`) is a choice of the language packs, first **as the
summaries (…)**, which names the language of the summaries and leaves `language` out of the
sink. It is the language of the wiki's topic pages, `README.md`, `INDEX.md` and year lists;
the chat files stay in the language of their summary. Below the choice the form says what a
change does: `README.md`, `INDEX.md`, the year lists and the page headings are in the new
language with the next run, the text of a page when the page is next rebuilt, all pages at once
with `spine wiki regen --all` ([Languages](wiki-pages.md#languages)). A wiki without **Build
topic pages** has no choice: its language does nothing, and a save keeps it as it stands. A language
that is no pack is refused, and a pack that cannot be used is named with the reason below the
card's forms.

The core checks the rules of several wikis on every save (each needs a repository or branch of
its own, and more; see [the wiki](wiki-sharing.md#the-home-wiki)), and its message stands at the form.

At a sink's row the app notes tags worth a look: **The wiki has tags that your filter leaves
out: …** with **Add**, which adds them to that sink's filter, and **No longer in the list: …**
with **Remove**, which takes them out (**Remove (drops the filter)** when none would be left).
The home wiki has neither: its filter exists only by hand.

A wiki without a connection (the home wiki, or one written by hand) shows **local**; it has no
form and is changed in `spine.toml` by hand.

**Hindsight** lists the Hindsight banks, each with **Check**, **Remove** and **Edit**. **Add bank**
takes a name, the **Server URL** (`url`), the **Bank**, the **Content** (**whole chats** or
**summaries**), the key if the Hindsight instance needs one, approval, tags and author. Server URL
and key go into the connection `[hindsight.<name>]`, the bank and the rest into the sink
`[sinks.<name>]`, which names the connection with `hindsight = "<name>"`. Several banks may share
one connection written by hand, each with a bank of its own. Your own bank is best given whole
chats; a team bank the summaries with **Approval: by me**, so you approve exactly the text it gets
([sinks.md](sinks.md)). **Summaries** work once the language model is set up, since they come from
the home wiki. **Do not create the bank** (`create_bank = false`): Spine delivers
only once the bank exists in Hindsight, for example after you imported its template; unticked
(the default), the first delivery creates a missing bank with Hindsight's default settings
([sinks.md](sinks.md#a-bank-that-must-exist-first-create_bank)). **Send async** has a box per
source of the chats (chatgpt, claude-chat, claude-code, hermes, openwebui, perplexity): the
chats of the ticked ones go out last and Hindsight extracts them in the background
(`async_sources`), for whole chats and summaries alike; worth it for sources with long chats,
such as claude-code. None ticked writes no key. A save from a page without the boxes (one
loaded before an update) leaves `async_sources` as written.

**Remove** of a wiki or bank takes its sink out of `spine.toml`, and its connection unless
another sink names it too; its key or token file, its working copy and its approvals stay. A
sink keeps its name, whatever it is: the name is its identity, as a bank's is in Hindsight, and
its approvals are kept under it. Its form shows the name read-only; for another name, remove the
sink and add a new one. A new bank gets a new connection, and a bank's sync cursor is kept by its
connection and bank: its next run sends every chat again, and Hindsight extracts each one again,
which costs time and language model tokens. A radar sink has no form and does not show on this
page: it is written into `spine.toml` by hand.

## Data & instance

**Backup** saves up to three parts of the instance in one zip, and restores them: see
[Backup and restore](backup.md).

**Thalamus** and **Colliculus**, the companion apps, have a card each, with the same switch. The
following says it for Thalamus; for Colliculus read `colliculus` for the key, `colli` for the
command and `logs/colliculus.log` for the log.

**Thalamus** has the switch **Start Thalamus with Spine** (`[app] thalamus`, off by default).
Thalamus lets Claude Desktop and Claude Code read your wikis and banks. Ticked and saved, the
app writes `thalamus = true` into `[app]` and starts Thalamus at once
(`thal app --include <spine.toml> --no-browser`, its output appended to
`logs/thalamus.log`; one that runs already, started by hand perhaps, takes the include over and
no second one starts), and waits until it answers: **Saved. Thalamus is running.** From then on
every start of the app starts it too, and its row in the card **Companion apps** on
[the overview](app-daily-work.md#the-overview) opens, starts and stops it. While the switch is on, the sidebar
of every page has **Thalamus ↗** after **Settings**: it opens Thalamus' page in a new tab, or,
when Thalamus is not installed, does not run or does not answer within a few seconds, the card
**Companion apps**, which says which (with **Start** when it is installed). Only the click asks
Thalamus (`thal app --url`), after the app's own start of it has ended; a page reads just the
switch for it. Unticked and saved, the
key goes (and `[app]` with it when nothing else is left in it), and the app stops a running
Thalamus (`thal app --quit`): **Saved. Thalamus has stopped.**, or **Saved. Thalamus is not
running or does not answer.** when there was none to stop. A start or stop that fails keeps the
switch as saved and shows Thalamus' output at the card (a start: the last lines it wrote to
`logs/thalamus.log`; "no output, see logs/thalamus.log" when it printed nothing).
`logs/thalamus.log` collects Thalamus' console output of every start and is not rotated.
Quitting Spine never ends Thalamus: agents use it with the app closed as well. Without Thalamus
(a development install) the card says **Thalamus is not installed; reinstall Spine with
Dr.Thimble.** and the box is greyed; one switched on before can still be switched off. On
Windows only the tests have done this so far.

**Colliculus** has the switch **Start Colliculus with Spine** (`[app] colliculus`, off by
default). Colliculus finds questions in the chats of your home wiki, and your agent talks about
them with you. It needs a home wiki and a language model, and its first search reads all your
chats, which may keep the language model busy for an hour. It reads one Spine: started from here,
it takes this instance's `spine.toml`, also in place of another one it read before. With the
switch on, every run also takes your answers about contradictions into the wiki whose pages this
instance builds ([Corrections](wiki-pages.md#corrections)).

**New versions** has the switch **Look for new versions of Dr.Thimble** (`[app] update_check`, on by
default; only `update_check = false` is written). While it is on, opening the overview asks GitHub
for the latest release of Dr.Thimble (`https://api.github.com/repos/drthimble/drthimble/releases/latest`),
at most once in 24 hours, and an hour after a check that failed at the earliest; the page does not
wait for the answer. The request holds nothing about you, your chats or the version installed;
GitHub sees your IP address, as with every visit. Nothing is installed by itself: you press
**Update Dr.Thimble** on the overview, then **Start update** ([Updating with one click](update.md)). **Check now**
asks at once, also while the switch is off. The card says when the last check was, which newer build
there is, and why a check failed: only here, never on the overview. What was found is kept in
`updates/check.json` of the instance. After an update, the row **Backup made before the last
update** names its folder and time.

The card is there only when Spine was installed from a published package of Dr.Thimble. Installed
from PyPI, run from the source code or installed from a package built for development (its build ends
in `.dev`), Spine never asks.

**Instance** shows where the instance keeps its files: its folder (with `secrets/` and
`wikis/`), `spine.toml`, the database and the logs. Its first row, **Version**, names Spine's
release and the build number of the Dr.Thimble package it was installed from (**Spine 2.0.0 ·
Build 26k26p07**); run from the source code, it names the release alone. The sidebar of every
page names the release alone under **Spine** (**2.0.0**), as Thalamus' sidebar does; the
build number is here only.

## What the forms leave to you

These are changed in `spine.toml` by hand (each is in `spine.toml.example`):

- a radar sink, a wiki without a forge, which wiki is your own (`home`);
- `[enrich]` keys beyond the form, such as `timeout`, `chars_per_token` and `extra_body` (the
  token limits and the sampling parameters are under **Advanced**);
- a wiki's `page_prompt` or `push_attempts`, a bank's `timeout`.

Some changes the forms cannot make well:

- A sink keeps its name (its approvals are kept under it): for another name, remove it and add
  a new one, then approve its chats again.
- A `spine.toml` that is a symbolic link becomes a regular file when a form saves it; the file
  the link pointed to stays unchanged.
- Removing the last source can take a comment just before the next table with it.

A value the forms cannot work with (`sources = "x"` instead of `[[sources]]`, say) is
refused at the form: repair it by hand.
