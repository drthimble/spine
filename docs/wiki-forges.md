# A forge (Forgejo, GitLab, GitHub)

Part of [the wiki](wiki.md); several wikis and a wiki shared with colleagues are in
[Several wikis](wiki-sharing.md).

With a forge the wiki lives in a repo there too: before every run spine brings the forge's
branch in (a merge), and after it publishes its commit, pushed to the branch or as a pull
request. What changes on the forge (a merged pull request, your notes) comes in with the next
run; a summary, though, is corrected in the home wiki. Three forges are known, and each works the
same for you: `forge = "forgejo"`, `forge = "gitlab"` (gitlab.com or self-hosted) and
`forge = "github"` (github.com or GitHub Enterprise Server). On GitLab a pull request is a **merge
request**; this page says pull request for all.

## Connecting a forge

1. Create the repo on the forge (private, if your summaries are) and a token for spine that may
   read and write it.
   - Forgejo: an access token with the permission "repository: read and write".
   - GitLab: a project or personal access token with the role Developer and the scopes `api` and
     `write_repository` (`read_api` is not enough: opening a merge request needs `api`). To push
     straight into a protected `main` the token needs Maintainer; gitlab.com protects `main`
     against Developers by default, so with a Developer token the run's changes go as a merge
     request (the [fallback](#publishing-mode-and-the-fallback)). The first push into an empty
     project needs a Maintainer on gitlab.com: use a Maintainer token for the first run, or let
     a Maintainer push the repo's first commit after a run committed it. `spine check` cannot
     see that protection beforehand, and it reports an instance admin who is no member of the
     project as unable to push (the run itself pushes all the same).
   - GitHub: a fine-grained personal access token limited to this repository ("Only select
     repositories"), with the repository permissions Contents and Pull requests: Read and write
     (Metadata: Read comes by itself). A classic token with the scope `repo` works too, but for
     all your repositories. GitHub says of a branch only whether it is protected, not whether the
     token may push to it: a protected branch counts as one the token cannot push to, so a push
     it refuses goes as a pull request (the [fallback](#publishing-mode-and-the-fallback)) and
     `spine check` says "main is protected: changes go as pull requests". An admin pushes into a
     protected branch anyway unless the rule forbids bypassing it, and on your own account you
     are always admin. Branch protection on a private repository needs GitHub Pro or Team.
     A ruleset protects the branch for spine only with "Require a pull request before merging"
     and nobody in its bypass list; "Restrict deletions" or "Block force pushes" alone still let
     a plain push through. Tried against github.com on 2026-11-29: `spine wiki init`, `spine
     check`, a push to `main`, a pull request opened and updated (`pr_only`), and the fallback.
2. Give the wiki a connection and name it in its sink:

   ```toml
   [wikis.wiki]
   web_url    = "https://git.example/you/wiki"   # the repo's page: no ".git", no "/" at the end
   forge      = "forgejo"
   token_file = ".forgejo-token"                  # or token_env = "SPINE_WIKI_TOKEN"
   # branch   = "main"                            # the branch spine pulls, publishes and links

   [sinks.wiki]
   provider   = "wiki"
   wiki       = "wiki"
   repo       = "~/wiki"
   # mode     = "direct_write"                    # or "pr_only", see "Publishing"
   ```

3. Let spine clone the repo into `repo`: `spine wiki init --sink wiki` (see
   [`spine wiki init`](wiki.md#spine-wiki-init)).

The keys of the connection `[wikis.<name>]` (Thalamus reads the same table):

- `forge` (`forgejo`, `gitlab` or `github`) and `web_url` are required. `web_url` is the repository's page, without
  credentials, `.git` or a `/` at the end, and the connection's one address: git clones, fetches
  and pushes `web_url` + `.git` (over https, or http), the pages link to it, and the forge's API
  address comes from it. Forgejo:
  `http(s)://host/owner/repo`; GitLab: `http(s)://host/group[/subgroup…]/project`, subgroups at
  any depth. A GitLab installed under a sub-path of its host cannot be told from a subgroup and is
  not supported. GitHub: `http(s)://host/owner/repo`; on github.com the API is
  `https://api.github.com`, on any other host (GitHub Enterprise Server) `/api/v3` below it.
- `token_env` names an environment variable, `token_file` a file (relative to the config file's
  directory), that holds the token; one of them, not both. Without either, git uses its own
  credentials (a credential helper) and the forge's API none. A token that cannot
  be read skips the wiki with a message naming its source, never the token (rc 2); the other
  sinks still run.
- `branch` (default `main`) is the forge's branch spine pulls, publishes to and links. The repo
  must be on it: a fresh clone of an empty repo (or a `git init`) is pointed at it before the
  first commit; another branch or a detached HEAD skips the wiki.
- `description` (optional) is read by Thalamus; spine leaves it alone.

The sink names its connection with `wiki = "<name>"` and keeps what it does with it:

- `mode` (default `direct_write`) says how spine publishes, `push_attempts` (default 3) bounds
  the pushes of one publish; see [Publishing](#publishing-mode-and-the-fallback). The sink's name
  names spine's own branch `spine/<name>`.
- `mode` and `push_attempts` without a connection are a config error, and so is
  `mode = "pr_only"` without a token.
- The repo's remote `origin` must be exactly `web_url` + `.git`, and so must every URL origin
  pushes to: no other form of it counts (not without `.git`, not ssh, not another host name).
  Another URL skips the wiki before anything is fetched or pushed.

The token goes to git only in the environment of its commands, as an HTTP header (git's
credential helper is off then), and to the forge's API as a header; never into a URL, a command
line, `.git/config`, a message or the run log. git sends it to the host of `origin`, which is
`web_url`'s. A forge that refuses it (401, 403) gives git's or the API's message
with `(check the token in token_env SPINE_WIKI_TOKEN)` (or the token file) at the end, and
without a token `(no token configured: set token_env or token_file)`. git never asks for
anything (no prompt), and a forge that stops answering fails the command after a minute below
1000 bytes a second.

## Pulling before every run

Every command that writes into the wiki (`sync`, `run`, `spine wiki regen`, `relabel` and
`rewrite`, `spine delete --yes` and `spine reject`) first **pulls**: it checks the repo, its
remote `origin` and that it is on `branch`; commits what an aborted run left in spine's paths
(`spine: changes from an unfinished run`); fetches origin and merges `origin/<branch>`: a
fast-forward when spine has no commit of its own, else a merge commit. Not a rebase: after
spine's pull request was squash-merged a rebase would fail, while a merge recognises the same
changes on both sides. A pull that fails skips the wiki before anything is written or pushed
(`sink 'wiki': <reason>`, rc 2); `sync` and `run` still run the other sinks.

**A conflict** in spine's generated files alone resolves itself: spine takes its own side of
`README.md`, `INDEX.md`, the year lists, `_meta/mapping.toml`, `_meta/candidates.md`,
`_meta/review.md`, `_meta/paths.toml`, every file
below `_meta/pages/`, `SCHEMA.md` and `wiki-schema.toml`, and commits the merge. Spine's topic
pages count too: a conflicted file is one when its own side has `author: spine` and its path is
in its `_meta/paths.toml`. Where the page was adopted on the forge (it has another `author`
there), the person's side wins, also when the person moved the page; otherwise spine's side.
This happens when the forge squash-merged an older state of spine's pull request, so merge
spine's pull requests with "Create merge commit" rather than squash.

Any other conflict (the same lines changed here and on the forge in a chat file,
`_meta/topics.toml` or a human page) needs you. The merge is aborted and the tree left as it was:
`sink 'wiki': merging origin/main failed (conflict in chats/2026/….md); resolve it in
/home/you/wiki by hand`. Resolve it in the repo (`git merge origin/main`, fix the files,
`git commit`), then run spine again: it publishes the merge. A merge left unfinished is refused
the same way (`… has an unfinished merge …; resolve it by hand`).

## Publishing: `mode` and the fallback

After every run spine publishes `HEAD`, also when the run made no commit, so a run publishes what
an earlier one could not. Whether there is something to publish is decided by the content: when
the tree of `HEAD` is that of the forge's branch (say, after you squash-merged spine's pull
request), nothing is pushed and no pull request opened.

- **`mode = "direct_write"`** pushes to `branch` (`pushed=main` on the `finish:` line). When the
  forge refuses the push and its API says the branch is protected and the token may not push to
  it, the same state goes out as a pull request (the **fallback**): `pull_request=<url>
  fallback=True` and `NOTE: push to main refused (protected branch); opened pull request <url>`
  (`updated` when that pull request was open already). Every other refused push is an error.
- **`mode = "pr_only"`** never pushes to `branch`. It pushes to spine's own branch
  `spine/<name>`, with `--force` (the branch is spine's alone), and opens a pull request from
  there into `branch`, or updates the open one: `pull_request=<url>`.

A pull request closed without a merge is opened anew by the next run, as long as there is
something to publish. Switching from `pr_only` to `direct_write`, or lifting the protection of
`branch` after a fallback, leaves spine's pull request open: close it by hand; its changes reach
`branch` with the next push.

**When another push came first** (another instance writes the same wiki): with `direct_write`,
git refuses a push to `branch` once the forge's branch has moved on since spine fetched it.
Spine then fetches, merges as it does before every run (a conflict in its generated files alone
resolves itself) and pushes again, `push_attempts` pushes in all. No page is computed again: what
came in by the merge goes into the pages on the next run. The `finish:` line shows
`push_retries=<n>` after a retry. Any other conflict in that merge, and a last push that is still
refused (`… (origin/main kept moving: 3 attempts)`), fail the publish. Only this refusal is
tried again, never one by the forge itself (a hook, or a protected branch, which goes to the
fallback); two pushes at the very same moment are such a refusal by the forge and fail the
publish too.

A publish that fails (the forge out of reach, a refused push, a failed API call) prints
`PUBLISH FAILED: <reason>` after the `finish:` line, and the run ends with rc 2. Its counts and
its commit stay, and the next run publishes what this one could not.

## Good to know

- **A local wiki with a history of its own** cannot be pulled into a forge repo (git's
  `refusing to merge unrelated histories`). Start from a clone of the forge's repo, or push the
  local wiki to an empty forge repo first, with your own credentials.
- **`pr_only` against an empty forge repo** needs `branch` on the forge first: a pull request
  needs something to go into. Push a first commit there, or start with `direct_write`.
- **A staged `topics.toml`** can block a merge that is no fast-forward: commit or unstage it.
- **A forge URL that redirects** (http to https, a renamed repo) fails with git's `The requested
  URL returned error: 301` (or 302): spine never follows a redirect with the token. Use the URL
  the forge redirects to as `web_url` (and its `.git` form as the remote `origin`).
- **Your own git configuration** scoped to the URL (`http.<url>.extraHeader`,
  `http.<url>.followRedirects`) overrides spine's settings for that remote.
- **Proxies** in the environment (`HTTPS_PROXY`, …) are honoured, by git and by the API calls.
  Use an `https://` `web_url`, so the token never goes to a proxy in clear.
- **`CERTIFICATE_VERIFY_FAILED`** on every https call with the python.org Python on macOS: it
  ships without CA certificates. Run its `Install Certificates.command`, or point
  `SSL_CERT_FILE` at a CA bundle.

## Reading the wiki through Thalamus

Agents read the wiki through Thalamus; spine itself never does. Give the wiki a forge
(or push the repo to one yourself). Thalamus reads the same connection `[wikis.<name>]` as spine:
it includes `spine.toml` (each wiki there becomes a read-only source) or names the connection
from a source of its own (`wiki = "<name>"`), as Thalamus' own documentation describes; a private
repo needs the connection's token. Thalamus leaves `_meta/` (spine's bookkeeping) out of search
by default, as every path segment that starts with `_`; `SCHEMA.md` stays searchable, since
agents need the conventions. Spine is the wiki's only writer.
`thalamus validate <clone>` checks the wiki against its `wiki-schema.toml`, which leaves out
`_meta/`, `_templates/`, `_facts/` and `SCHEMA.md`, takes `README.md` and `INDEX.md` as index pages and builds
heading anchors by the rule its `anchors` names (GitLab's for a wiki on GitLab).
