# Daily work in the app

The pages of [the local app](app.md) for the daily work: the overview with **Update now**,
**Approvals** and **Chats**. The settings are in [The settings](app-settings.md).

## The overview

The overview shows the instance at a glance:

- **Chats in the database**: how many, and how many of them have new messages in the last 7 days
  (today and the six days before: chats with activity, not new chats). While a sink takes
  approvals and some are open, a line says how many ("3 approvals open"), and another while facts
  wait for your decision ("3 facts open"). The numbers link to **Chats**, **Approvals** and
  **Unconfirmed facts**.
- **Topic pages in the wiki "<name>"**: the topic pages of the wiki whose pages you maintain. With
  several such wikis the tile is called **Topic pages** and has a line for each, in the order of
  `spine.toml`. The home wiki keeps no topic pages, and a wiki that takes only facts gets none from
  chats, so neither is listed. A "–" stands for a wiki without a topic page yet; with one wiki or
  none, the tile says why: "no topic page made yet" or "no wiki maintains topic pages".
- **Last run**: what happened ("Update", "Sources read in", "Sending", "Summarizing", "Wiki
  change", "Approval", …), when it started and how long it took, and its state, in the same
  words as the run panel: "finished, no errors", "finished, with warnings", "finished, with
  errors", "cancelled", "running" (the app's own run) or "not finished (running in a terminal,
  or cancelled)" for a run that never ended: it may run in a terminal, or it was cancelled or
  killed. Its warnings are a folded list ("2 warnings"), each with its text. A decision on an
  approval or a fact shows here only when it failed. The overview is loaded anew when you come back
  to it, so it also shows an update that began in the meantime.

  A run that summarized says "5 chats summarized" and how many are left: "84 not summarized
  yet, the next 5 with the next click" (or "with the next click" when one click takes them
  all). Chats whose summary failed show as "1 chat not summarized (error)", with the chat and
  the reason under **Reasons**.

  Each sink gets a line, by its name ("Home wiki home", "team (Wiki)", "notes (Hindsight)"):
  "3 chats sent", the chats it held back and why ("2 chats held back, no summary yet" or "…, not
  in the home wiki yet"; a chat held back for both counts in both), "1 chat not sent, approval
  open", "1 chat not sent (error)" with the reasons under **Reasons**, and for a wiki where it
  published ("published to the branch main"), "2 topic pages not updated (error)" and, in a wiki
  that accepts facts, "facts not reconciled (1 error)". A sink with nothing to do
  says "nothing to send". Backups, previews of a deletion and successful approval decisions do
  not count as the last run.

  With a language model and a sink, **What does this mean?** at the end of the card unfolds a
  short help: what a click on **Update now** does (reads the sources in, summarizes up to N
  chats, sends the chats to the sinks); that "not summarized yet" also means a summary out of
  date because the chat has grown since or Spine now writes summaries differently, which the
  sinks that have the chat keep in its old version until it is summarized anew; and that "held
  back" is no error: a sink does not take a chat yet because the chat is missing its summary or
  its file in the home wiki, and once that is there the next run sends it.
- **Sources** and **Sinks** of `spine.toml`. A source shows how many files it has, or "file or
  folder missing – not read in". Each wiki and Hindsight bank links to its row in the settings
  and shows chips for what it does: "Home wiki", where a wiki publishes ("publishes directly to
  <branch>"), what a bank gets ("gets whole chats" or "gets
  summaries"), "approved only · N approvals open" for a sink that takes only approved chats
  (just "approved only" while none are open), "Tags: …" (with "+ no tag" when it also takes
  chats without one) for a tag filter, "all chats" for a sink that takes everything, and
  "names the author". A radar sink, which has no form, shows its name alone.
- **Companion apps**, the apps that come with Spine, one row each: "**Thalamus**: MCP server for
  your agents' memory" and "**Colliculus**: questions worth talking about". A row shows
  only while the app's switch is on (**Start Thalamus with Spine**, **Start Colliculus with
  Spine**: `[app] thalamus` and `colliculus`, see
  [Data & instance](app-settings.md#data--instance)); with none on there is no card. Each load of
  the overview asks each app once whether it runs (`thal app --url`, `colli app --url`, both
  at the same time, waiting at most 3 seconds). **Thalamus is running.** comes with **Open ↗**,
  which opens its page in a new tab, and **Stop** (`thal app --quit`). **Thalamus is not
  running or does not answer.** comes with **Start**, which starts it as the switch does and waits
  until it answers. Spine opens its overview at once, before the apps it starts with itself
  answer: until such a start has ended the row says **Thalamus is starting …**, without a button,
  and updates itself every second. The buttons do not change the switch: it decides whether the
  app starts with Spine. A start or stop that fails shows the app's output in its row ("no output,
  see logs/thalamus.log" when it printed nothing). An app that is not installed (a development
  install) says so in its row. Quitting Spine never ends a companion app. On Windows only the
  tests have done this so far.
- **New version of Dr.Thimble**, across the whole width below all other cards: only while a newer
  package than the installed one is published. It names both builds, shows the first paragraph of
  the release's text. **Update Dr.Thimble** opens the page that
  updates all three apps ([Updating with one click](update.md)); where Spine cannot do that, the card links to the release's page on GitHub (**Changes and download ↗**). The same card
  says how an update ended, until you click **OK**; it stands above all else when the former version
  has to be brought back with a command. **New version ↓** beside the date leads to it,
  **Update ↓** when it tells of an update. When it looks, and how to switch that off:
  [Data & instance](app-settings.md#data--instance).

The overview also says when a wiki has no working copy yet (create it in the settings, see
[Sinks](app-settings.md#sinks)) and when the home wiki is missing.

The overview only reads: it never creates or changes the database. Until the instance is set
up (while the core rejects `spine.toml`, or it has no source yet), the overview sends you to the
settings, which say what is missing.

## Update now

The button at the top of the overview reads the sources (an OpenWebUI source with a URL fetches
its chats first), summarizes the chats and passes them on to the sinks, by running the CLI in
the folder of `spine.toml`:

- with a language model (`[enrich]`) and a sink: one `spine run --enrich --limit N`, N being
  **Chats per update** (`[app] enrich_batch`, default 25). It summarizes the newest chats first
  and passes them on to the sinks; the chats past N stay not summarized yet and get their turn
  with the following clicks, up to N each. One click never summarizes more: each summarized chat
  can bring approvals to decide, and clicking again paces them. A chat whose summary failed is
  tried again by the next click and counts toward N there too;
- with a sink but no language model: one `spine run`;
- without a sink: one `spine ingest` (the chats are read in, not summarized or sent).

Beside the button the page names the same command for a terminal, with **Copy**: run it in the
folder of `spine.toml`, where `spine` finds that file.

While a run goes on, every page shows it under its head, titled with what it does ("Update"):
its state ("running · started …"), the output live (the last 200 lines), folded under
**Output**, and a bar with the section it is in and how far it got, counted with a noun:
"Reading sources", "Summarizing chats: 2 of 9 chats", "Sending to the sinks: 3 of 7 chats",
"Sending to <name>: 1 of 200 chats", "Archiving raw data: 3 of 10 files", "Rewriting chat
files: 2 of 5 chats" ([Redo every summary](app-settings.md#processing)). Once an update with
a language model ended, it shows "x of y chats summarized that needed a new summary" (with "k
chats not summarized (error)" and their reasons under **Reasons**) and, while some are left,
how many are not summarized yet and how many more the next click summarizes. Its state uses
the overview's words; the return code is only in the state's tooltip. Close the tab and the run
goes on; the app shows it again when you come back. Once it ends, the page loads anew and shows
the result; the output stays open after an error or a cancel. Under the output the page explains
the messages it knows, such as a wiki without a working copy, or a language model that cut its
answers off (press **Check** at the language model, see [Processing](app-settings.md#processing)).

**Cancel** ends the running command now. What it wrote until then stays. A restore has none (see
[Backup and restore](backup.md)).

One run at a time: while one runs (an update, a **Check**, **Create working copy**, approving,
rejecting, deleting, restoring), the other buttons that start one are locked. A run that cannot
start says why on the page. Runs in a terminal at the same time are not prevented. The full
output of each run is in `logs/run-<date>-<time>-<n>.log` (the newest 50 are kept).

## Approvals

**Approvals** is in the sidebar while `spine.toml` has a sink with `approval = "manual"`: a wiki
or bank with **Approval: by me (approved chats only)**, or a radar sink written so by hand. Its
number is how many approvals are open. How manual approval works in the core is in
[sinks.md](sinks.md) and [wiki.md](wiki.md).

The page has a card per such sink with "N approvals open" and its open chats, newest activity
first: the title (the chat's own and, below it, the title of its enrichment when that differs),
the source, the date of the newest turn, and "new" (never decided) or "changed" (decided on an
older state of the chat). Only chats the sink would get once approved are listed: one the sink
still holds back (no summary yet, or not in the home wiki yet), or one its tag filter leaves
out, is not. The filter keeps the chats whose title or id contains its text; **also show decided
chats** adds the approved and rejected ones. A card lists at most 200 chats. A sink that cannot
be built (an unreadable key file, a wiki without its working copy, …) shows the core's message
instead.

- **View** (or the title) opens the chat's page with what this sink would get
  ([A chat's page](#a-chats-page)).
- **Approve selected** and **Reject selected** run `spine approve` or `spine reject` for the
  ticked chats as a run, at most 200 at a time.

Approving only decides: the next **Update now** sends the chat. Rejecting removes the chat from
this sink only: from a bank its documents, from a wiki its chat file in a commit that is
published at once; a radar sink cannot delete, so a copy it got stays. To take an approval back,
reject the chat. An approval covers the chat as it is now: when it grows it comes up again
("changed"). A summary you correct in the home wiki reaches every sink that has the chat with
the next run, without a new approval.

The decisions are kept in the SSOT under the sink's name. A sink removed and added again under
the same name gets them back; to start afresh, give it another name. That is also why a sink
keeps its name (see **Sinks**).

## Unconfirmed facts

This page is beta, like the [facts](facts.md) it shows.

**Unconfirmed facts** is in the sidebar while `spine.toml` has a wiki whose facts you decide
(`facts` in its `accepts`, you its `maintainer`, see [Facts](facts.md)); its number is how many
proposals are open over all of them. From the facts all users share with the wiki, Spine
proposes exact edits to its human pages; nothing is written until you decide here.

The page has a card per such wiki, its proposals grouped by page, the newest chat first. A
proposal shows its fact or facts, each with its chat (the chat file on the forge when the wiki
has one, else, for your own facts, the chat's page here, else its title), the day of the chat,
and whether it was "seen" in the chat, "said by you" or "said by <user>"; the file it edits (a
link to the page on the forge, with "More context" beside it), the edit as a diff (by default
only the changed lines with 1 line around them; "More context" shows 5 lines, if there are
more), and the reason the language model gave.

- **Yes** runs `spine facts confirm <id> --sink <name>` as a run: Spine commits exactly that edit
  and pushes it to the wiki's branch (a local wiki without a forge only gets the commit).
- **No** runs `spine facts reject <id> --sink <name>`: the proposal is dropped and its facts are
  not proposed again (unless a newer chat changes them); the wiki stays as it is.
- **✗** beside a fact (only when an edit carries several) marks it; nothing is decided yet, a
  second click unmarks it. While a fact is marked, **Yes** is greyed out (the edit was written
  for all of its facts; Yes works again after the next run, which proposes a new edit for the
  others) and **Reject marked** stands for **No**: it runs `spine facts reject <id> --fact <n>…
  --sink <name>`, the marked facts are rejected, the others go back to the basket.

After each decision the page comes back at the page you decided on, and stays there once the
job has ended.

A proposal whose place changed in the page (the text it replaces is no longer there exactly
once, or the page is gone or cannot be read) shows "place changed" instead of a diff. It has no
**Yes** but **Match again**, which runs `spine facts release <id> --sink <name>`: the proposal is
dropped and its facts go back to the basket, so the next run compares them with the page as it
is then (often: the page says so already). Nothing is pulled or written into the wiki, also
when the page cannot be read (the app logs that). **No** drops them as above. The page only
reads: the SSOT read-only and the affected pages in the sink's clone of the wiki.
At most 200 proposals are decided at a time.

## Chats

**Chats** lists every chat of the SSOT, whatever the sinks: also one not summarized
yet, and on an instance without a language model or without sinks. Newest activity
first, each row has a checkbox, the title (as on the approvals page), the source, the date of
the newest turn, whether the home wiki has its summary ("yes" or "not yet") and **View**. The
list shows at most 200 chats. The filter keeps the chats whose title, id or summary contains its
text, in any case ("ÄRZTIN" finds "Ärztin"): that is how a sensitive chat is found.

### A chat's page

**View** opens the chat's page: its title, source, date and id, whether the home wiki has its
summary, and **Delete …**. Below:

- **Approvals** (while a sink has **Approval: by me**): the chat's state for each such sink
  ("new", "changed", "approved", "rejected", or "not up for approval"), with **Approve** and
  **Reject**, and **Preview**, which shows exactly what that sink would get, with **Copy**.
  **View** on the approvals page opens the chat with that preview.
- **Summary**: the summary from the home wiki in a field. Correct it and **Save** (it runs
  `spine wiki edit`). The summary belongs to the chat, not to a sink: every sink of summaries
  gets the corrected text, those that have the chat already with the next run, without a new
  approval. If the chat changed since the page was loaded and its summary was written anew, the
  save is refused and your text stays in the field; reload the page. There is no field while
  the home wiki has no summary of the chat as it is now.
- **Earlier versions (n)**, folded beside the field (below it on a narrow window): what the
  summary said before, newest first, from the home wiki's git history, which the page reads
  anew each time it is shown (nothing is stored). Each version folds on its own: its date and
  time, its kind ("corrected by hand", "kept before a run rewrote it", "restored from a
  backup", "written by a run") and its text, read-only, to compare or copy a paragraph from.
  Unfolding keeps what you typed. **Put into the field** replaces the field's text with that
  version; nothing is saved until **Save**, which makes it the current summary. The current
  summary is not listed, nor a version equal to it; at most `summary_versions` of `[app]` are
  (default 10), and the older ones stay in the git history. With a forge, edits in an editor
  that the pull before a run commits (`spine: changes from an unfinished run`) are listed as
  written by a run. If git cannot read the history, a note says why and the field stays.
- **Conversation**, folded: the chat's main branch as text, to find what the summary leaves
  out.

While a run goes on, the page's buttons but **Put into the field** are locked, and a note says
which ones wait for it.

### Deleting chats

**Delete selected …** on the list and **Delete …** on a chat's page first show a preview: what
`spine delete` would delete, and every sink with what it does: "deletes the chat", "cannot
delete; a copy already sent stays" (a radar sink), or "unreachable" with the reason (a token or
key that cannot be read, a wiki without its working copy). Then what stays wherever the chat
went: its text in the git history of every wiki, a radar's copy, older backups and exports, the
source files and the archive of **Archive raw data** (the chat is never read in again, though).

**Delete permanently** runs the deletion. When a sink cannot be reached, the button is **Delete
from the reachable sinks**; the deletion then stays incomplete: the chat is on the delete list
(no run reads, enriches or sends it again), and the list marks it **Deletion incomplete: still
in <sinks>** until a later deletion reaches the rest. With no reachable sink there is no button.
An instance without sinks deletes from the SSOT alone. At most 200 chats at a time. What
deleting does in the core is in [deleting.md](deleting.md).
