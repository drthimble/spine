"""The wiki sink (spec §5.5): a thin adapter over spine/wiki. Per delivered chat it writes the
chat file into a local git repo; at the end of every run it maps the topic labels to topics, runs
the page step (pages.update_pages: every promoted topic's page folded, rebuilt or split through
the LLM), writes the index, the year lists, `_meta/mapping.toml`, `_meta/review.md`, `SCHEMA.md`
and `wiki-schema.toml`, and commits once. `regenerate` rebuilds pages on request, `relabel` gives
the chat files the labels of their enrichment, and `delete` removes a chat's file. With a forge
(§5.5.4), `pull` brings its branch in before a run and every commit is published to it, pushed
or as a pull request (spine/wiki/remote.py, spine/wiki/forge.py). With `maintain_pages` false
the sink writes and commits the chat files only: the pages and the derived files are another
instance's. Another wiki than the home wiki (§5.5.5, `home`) copies its chat files from the home
wiki's working copy instead of rendering them, waits for them there (HomeWikiCurrent), and at the
end of every run makes its copies equal to the home wiki's files of the same chat state.

spine.sink does not import this module (spine.enrich imports spine.sink, and this module imports
spine.wiki, which imports spine.enrich): import it as `spine.sink.wiki`. From spine.enrich it
imports submodules only, never `from spine.enrich import ...`."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

from spine.enrich.llm import ChatClient
from spine.enrich.store import Enrichment
from spine.log import EventLog, content_fingerprint
from spine.schema import Event
from spine.wiki.chatfile import (DEFAULT_CHAT_TEMPLATE, ChatFile, FrontMatterError, chat_labels,
                                 chat_paths, find_chat_file, keep_split_labels,
                                 load_chat_template, parse_front_matter, read_front_matter,
                                 relabel_chats, render_chat_file, rewrite_topics, scan_chats,
                                 set_author)
from spine.wiki.forge import Forge, ForgeError
from spine.wiki.pagefile import (DEFAULT_PAGE_TEMPLATE, SCHEMA_MD, WIKI_SCHEMA, load_page_template,
                                 template_headings)
from spine.wiki.pages import ALL, PagesReport, is_own_page, update_pages
from spine.wiki.plan import PageRules, page_topics
from spine.wiki.remote import (behind, check_branch, check_origin, commit_pending, differs,
                               fetch, has_origin, head_commit, merge_remote, push, remote_commit)
from spine.wiki.repo import WikiRepoError, check_repo, commit_all, write_file
from spine.wiki.report import render_index, render_review, render_year_index
from spine.wiki.state import WikiState, read_state, utc_today
from spine.wiki.synth import PageWriter, Splitter
from spine.wiki.topics import Rules, canonical, normalize_label, render_mapping

# Topic statuses that count as topics in the commit message and finish(); the rest are
# candidates.
_PROMOTED = ("topic", "dormant")
# What reading a chat file can raise.
_READ_ERRORS = (FrontMatterError, OSError, UnicodeDecodeError)
# A year folder below chats/: only there does spine write (and remove) a year list README.md.
_YEAR = re.compile(r"\d{4}")
# How a wiki with a forge publishes: push to its branch, or a pull request from spine/<name>.
_MODES = ("direct_write", "pr_only")
# git's words when the forge refuses the token: the HTTP status 401 or 403 (a number of its
# own, not digits inside a path such as a temp folder pytest-403, or inside a commit id),
# "Authentication failed", and "could not read Username" (the forge asked for a login git may
# not prompt for).
_AUTH_FAILURE = re.compile(
    r"(?<![\w./-])40[13](?![\w./-])|Authentication failed|could not read Username")
# The titles of the pull requests of a run and of a deletion.
_UPDATE_TITLE = "spine: wiki update"
_DELETE_TITLE = "spine: delete chat files"
_UNFINISHED = "spine: changes from an unfinished run"


class PublishError(RuntimeError):
    """Raised by WikiSink.delete when the chat file was removed and committed, and only
    publishing that failed: "publish failed: <reason>"."""


class WikiSink:
    """Writes one chat file per chat (`render_chat` instead of one item per branch) into the git
    repo `repo` and, in `finish`, the pages, the derived files and one commit. `enrichment_of(
    document_id)` gives the chat's stored enrichment (the runner delivers a chat only once it is
    current). `chat_template` is the text of a checked chat template; None means the shipped one.
    `today()` gives the date (YYYY-MM-DD) that decides dormant topics and dates rebuilt pages; by
    default the date in UTC, asked once per run.

    The pages are written through `client` (None: no LLM, and a page that needs a call fails
    with "no LLM client"), in `language`, with the thresholds `page_rules`; text is estimated at
    `chars_per_token` characters per token. `page_template`, `page_prompt` and `split_prompt` are
    checked texts (load_page_template, load_wiki_prompt); None means the shipped one. `progress`
    gets a line per page fold or rebuild and per split check.

    With a `forge` (spec §5.5.4) the repo is a clone of the forge's repo (`origin`): `pull()`
    brings the forge's `branch` in before a run, and every commit of `finish` and `delete` is
    published (`publish`): with `mode` "direct_write" pushed to `branch` (merged and pushed
    again while origin moved on before the push, up to `push_attempts` pushes in all), falling
    back to a pull request when the forge refuses the push on a protected branch; with
    "pr_only" always as a pull request from the branch `spine/<name>`, which is spine's own.
    `token` goes to git and `token_source` ("token_env NAME" or "token_file PATH") names it in
    messages; neither is ever part of one. The sources on the pages and the unreadable chat
    files in review.md link the forge's editor, the pages written in review.md their history,
    always on `branch` (also with "pr_only"). Without a forge the wiki is local: no fetch, no
    push, no forge links.

    With `maintain_pages` false another instance maintains the pages: `finish` commits the chat
    files and publishes, and touches nothing else (no topics.toml read, no page, derived file or
    LLM call); `regenerate` and `relabel` are a ValueError. `upsert` still keeps the labels a
    split gave a chat file, from the state that instance commits.

    `home` is the working copy of the home wiki (§5.5.5); None means this wiki is the home wiki.
    With it, `render_chat` copies the chat file from there instead of rendering it (the chat
    template is not used), and every finish first makes the copies equal to the home wiki's
    files (_sync_from_home). `author` (`with_author`) is set in every chat file this wiki
    writes; without it, a copy keeps the home file's `author` line as it is."""
    requires = frozenset({"summary", "topics"})

    def __init__(self, repo: str | Path, *,
                 enrichment_of: Callable[[str], Enrichment | None],
                 rules: Rules = Rules(), chat_template: str | None = None,
                 today: Callable[[], str] | None = None,
                 client: ChatClient | None = None, language: str = "German",
                 chars_per_token: float = 3.0, page_rules: PageRules = PageRules(),
                 page_template: str | None = None, page_prompt: str | None = None,
                 split_prompt: str | None = None,
                 progress: Callable[[str], None] | None = None,
                 forge: Forge | None = None, token: str | None = None,
                 token_source: str = "", branch: str = "main", mode: str = "direct_write",
                 name: str = "wiki", maintain_pages: bool = True,
                 home: str | Path | None = None, author: str | None = None,
                 push_attempts: int = 3) -> None:
        if mode not in _MODES:
            raise ValueError(f'mode must be "direct_write" or "pr_only", not {mode!r}')
        if mode == "pr_only" and forge is None:
            raise ValueError('mode "pr_only" needs a forge')
        if push_attempts < 1:
            raise ValueError(f"push_attempts must be at least 1, not {push_attempts!r}")
        self.repo = Path(repo)
        self.namespace = str(Path(repo).resolve())
        self.rules = rules
        self.page_rules = page_rules
        self._enrichment_of = enrichment_of
        self._template = (chat_template if chat_template is not None
                          else load_chat_template(DEFAULT_CHAT_TEMPLATE))
        self._page_template = (page_template if page_template is not None
                               else load_page_template(DEFAULT_PAGE_TEMPLATE))
        self._today = today if today is not None else utc_today
        self._chars_per_token = chars_per_token
        self._progress = progress
        self._writer: PageWriter | None = None
        self._splitter: Splitter | None = None
        if client is not None:
            self._writer = PageWriter(client, language=language, prompt=page_prompt,
                                      chars_per_token=chars_per_token,
                                      batch_tokens=page_rules.batch_tokens,
                                      reserved=template_headings(self._page_template))
            self._splitter = Splitter(client, prompt=split_prompt,
                                      excerpt_chars=page_rules.split_excerpt_chars,
                                      language=language)
        self._forge = forge
        self._token = token
        self._token_source = token_source
        self._branch = branch
        self._mode = mode
        self._name = name
        self._push_attempts = push_attempts
        self._maintain_pages = maintain_pages
        self.home = Path(home) if home is not None else None
        self._author = author
        # (edit_url, history_url) of a path on `branch`, as pages and review.md link it.
        self._links = None if forge is None else (
            partial(forge.edit_url, branch), partial(forge.history_url, branch))
        # Whether origin was fetched in this process (by pull, or once by publish itself).
        self._fetched = False
        # What publish returned in the last delete ({} before one, or when it failed): the CLI
        # names a pull request of a deletion from it.
        self.last_publish: dict = {}
        self._reset()

    def pull(self) -> str:
        """Bring the forge's branch in before a run: "local" without a forge. Otherwise check the
        repo, that it has a remote origin and is on `branch` (an unborn HEAD is pointed at it,
        remote.check_branch), commit what an aborted run left (remote.commit_pending), check
        that origin is the forge's repository (remote.check_origin), fetch, and merge
        origin/`branch`; returns merge_remote's "no remote branch", "up to date" or "merged" (a
        conflict in spine's generated files alone takes spine's side). Raises WikiRepoError on
        any failure, any other conflict too (the merge is aborted, the tree left clean); a
        refused token's message names token_source."""
        if self._forge is None:
            return "local"
        root = check_repo(self.repo)
        if not has_origin(root):
            raise WikiRepoError(f"wiki repo {root} has no remote 'origin' (forge needs one)")
        check_branch(root, self._branch)
        commit_pending(root, _UNFINISHED)
        self._fetch(root)
        return merge_remote(root, self._branch)

    def publish(self, title: str, body: str) -> dict:
        """Publish `HEAD` to the forge after a commit, or one that an earlier run could not
        publish; {} without a forge or without a commit. Decides by origin as last fetched (by
        pull; without pull in this process it fetches once itself), by the content: there is
        nothing to publish when HEAD's tree is origin/`branch`'s (a squash-merged pull request
        leaves HEAD commits ahead with the same tree).
        - "direct_write": {} with nothing to publish, else push to `branch`:
          {"pushed": branch}. A push git refuses because origin moved on since the fetch
          (remote.behind) is tried again, `push_attempts` pushes in all: fetch, merge
          origin/`branch` as pull does (a conflict is merge_remote's WikiRepoError; no page is
          computed again), then decide again whether there is something to publish. After a
          retry the result has "push_retries": n ({"push_retries": n} alone when the merge left
          nothing to publish); without one the key is missing. The last push behind too is a
          WikiRepoError "git push to <branch> failed: <report> (origin/<branch> kept moving:
          <push_attempts> attempts)". When the push fails on a branch the forge reports
          protected with no push right for the token, the pull request (below) plus "fallback":
          True; any other failure raises WikiRepoError with git's report (a push refused for
          the token without asking the forge about the branch).
        - "pr_only": {"pull_request": ""} with nothing to publish, else the pull request.
        The pull request: HEAD is pushed with force to `spine/<name>`, and the open pull
        request from there into `branch` is reused ({"pull_request": url, "updated": True}) or
        one is opened with `title` and `body` ({"pull_request": url}). Every failure is a
        WikiRepoError, one of the forge's API too (its message after git's report of a refused
        push); a refusal of the token (401, 403) names token_source."""
        if self._forge is None:
            return {}
        root = check_repo(self.repo)
        head = head_commit(root)
        if head is None:
            return {}
        if not self._fetched:
            self._fetch(root)
        if self._mode == "pr_only":
            if not differs(root, self._branch):
                return {"pull_request": ""}
            return self._pull_request(root, title, body)
        retries = 0
        while True:
            retried = {"push_retries": retries} if retries else {}
            if head == remote_commit(root, self._branch) or not differs(root, self._branch):
                return retried
            pushed = push(root, self._branch, self._token)
            if pushed.ok:
                return {"pushed": self._branch, **retried}
            failure = f"git push to {self._branch} failed: {pushed.stderr}"
            if not behind(pushed):
                break
            if retries + 1 == self._push_attempts:
                raise WikiRepoError(f"{failure} (origin/{self._branch} kept moving: "
                                    f"{self._push_attempts} attempts)")
            # Another push came first: bring it in and push again.
            self._fetch(root)
            merge_remote(root, self._branch)
            head = head_commit(root)
            retries += 1
        if _AUTH_FAILURE.search(failure):
            # The forge refused the token, not a push to a protected branch.
            raise WikiRepoError(self._hinted(failure))
        try:
            rights = self._forge.branch_rights(self._branch)
        except ForgeError as exc:
            # Keep git's report: it says what failed, the API's error only why we cannot tell.
            raise WikiRepoError(self._hinted(
                f"{failure}; reading the branch's protection failed: {exc}")) from None
        if rights == (True, False):
            return {**self._pull_request(root, title, body), "fallback": True, **retried}
        raise WikiRepoError(self._hinted(failure))

    def render_chat(self, document_id: str, events: list[Event],
                    tags: tuple[str, ...] = ()) -> list[ChatFile]:
        """The chat file of the chat, from its stored enrichment, with the `author` line when the
        wiki has an author (set_author); [] without events. `tags` are not used: the areas come
        from the enrichment. With `home` the chat file is copied from the home wiki (_copy).
        Raises RuntimeError without an enrichment (the runner counts the chat as failed and
        retries it)."""
        if not events:
            return []
        if self.home is not None:
            return [self._copy(document_id, events)]
        item = render_chat_file(self._enrichment(document_id), events, self._template)
        if self._author is not None:
            item = replace(item, text=set_author(item.text, self._author))
        return [item]

    def _copy(self, document_id: str, events: list[Event]) -> ChatFile:
        """The chat file of the chat, copied from the home wiki: the home wiki's file of the chat
        (find_chat_file) as it is, hand edits and line ends included, with the `topics` line of
        this wiki's labels (chat_labels of the stored enrichment: labels belong to each wiki)
        and the wiki's own `author` line, if it has an author (else the file's line stays as it
        is). Its names are the chat's (chat_paths), not the home file's. Raises RuntimeError when
        the home wiki has no file of the chat, cannot read one under its names, or has one of an
        older state of the chat (another content fingerprint than `events`), and without an
        enrichment."""
        first_ts = min(event.ts for event in events)
        content_fp = content_fingerprint([event.id for event in events])
        try:
            found = find_chat_file(self.home, document_id, first_ts)
            front = None if found is None else read_front_matter(found[1])
        except _READ_ERRORS as exc:
            raise RuntimeError(
                f"{document_id}: the home wiki's chat file cannot be read ({exc})") from exc
        if found is None:
            raise RuntimeError(f"{document_id}: no chat file in the home wiki yet")
        if front["content_fingerprint"] != content_fp:
            raise RuntimeError(
                f"{document_id}: the home wiki's chat file is of an older state of the chat")
        text = rewrite_topics(found[1], chat_labels(self._enrichment(document_id)))
        if self._author is not None:
            text = set_author(text, self._author)
        path, *fallbacks = chat_paths(document_id, first_ts)
        return ChatFile(path, document_id, content_fp, text, tuple(fallbacks))

    def _enrichment(self, document_id: str) -> Enrichment:
        """The chat's stored enrichment; RuntimeError without one."""
        enrichment = self._enrichment_of(document_id)
        if enrichment is None:
            raise RuntimeError(f"{document_id}: no enrichment to write")
        return enrichment

    def upsert(self, item: ChatFile, *, async_: bool = False) -> None:
        """Write the chat file unless it is there for the same content. Its names (`path`, then
        the `fallbacks`) are tried in order: a file of this chat under one of them is its file,
        rewritten only when its content fingerprint differs, i.e. the chat has grown
        ("rewritten"), and else left as it is, hand edits and all ("unchanged"); a name holding
        another chat's file is skipped. A rewritten file keeps the labels a split gave the old
        one (keep_split_labels; the first rewrite of a run whose labels changed reads the wiki's
        state for the topics of the labels, and a broken topics.toml fails the chat). Without a
        file of the chat, it is written under the first free name ("new"). A file that cannot be
        read is never overwritten, nor another chat's: RuntimeError on an unreadable name (before
        any later name) or when every name is taken, and the runner retries the chat on the next
        run."""
        names = (item.path, *item.fallbacks)
        free = None
        for name in names:
            file = self.repo / name
            if not file.exists():
                if free is None:
                    free = name
                continue
            try:
                front = read_front_matter(file.read_bytes().decode("utf-8"))
            except _READ_ERRORS as exc:
                raise RuntimeError(f"{name}: cannot read its front matter ({exc}); "
                                   f"fix or delete the file") from exc
            if front["chat_id"] != item.chat_id:
                continue
            if front["content_fingerprint"] == item.content_fp:
                self._counts["unchanged"] += 1
            else:
                write_file(file, self._keep_splits(item.text, front["topics"]))
                self._counts["rewritten"] += 1
            return
        if free is None:
            raise RuntimeError(
                f"{item.path}: every name is taken by another chat ({', '.join(names)})")
        write_file(self.repo / free, item.text)
        self._counts["new"] += 1

    def finish(self) -> dict:
        """Once per run: check the repo, with `home` make the copies equal to the home wiki's
        files (_sync_from_home), read its state (a broken topics.toml or mapping.toml raises
        here, before anything but the copies is written), run the page step, write the derived
        files (each atomically and only when it changes), commit the wiki paths if anything
        changed, and publish (with a forge). Returns the counts of this run and of the wiki and
        what publish returned (see _finish). With maintain_pages false it checks the repo, syncs
        the copies, commits and publishes, nothing else (see _commit_chats). The per-run state
        (chat counts, the date, the topics of labels) starts again after every finish, failed or
        not."""
        return self._finish(())

    def regenerate(self, topics: Sequence[str] | None) -> dict:
        """Rebuild the pages of `topics` from all their chats (None: every generated page), then
        finish the run as `finish` does. Each topic is normalised like a label and follows
        topics.toml (canonical). Raises ValueError, before any LLM call or write, on a topic
        without a page, on one whose page is the user's own (pages.is_own_page), and with
        maintain_pages false."""
        self._require_pages()
        if topics is None:
            return self._finish(ALL)
        if isinstance(topics, str):
            raise TypeError("topics must be a sequence of topics, not one string")
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._day())
            pages = set(page_topics(state.model))
            force: list[str] = []
            for topic in topics:
                found = canonical(normalize_label(topic), state.topics)
                if found not in pages:
                    raise ValueError(f"{topic!r} has no page (only promoted topics have one)")
                if is_own_page(root, found):
                    raise ValueError(f"{topic!r} has an own page (no synthesized: true); spine "
                                     f"does not regenerate it")
                force.append(found)
        except BaseException:
            self._reset()
            raise
        return self._finish(list(dict.fromkeys(force)))

    def relabel(self) -> dict:
        """Give every chat file the labels of its current enrichment, splits kept (relabel_chats;
        only the `topics` line changes), then finish the run as `finish` does. The result has
        the counts of finish and `relabeled`, `relabel_unchanged` and `relabel_skipped`. Raises
        ValueError with maintain_pages false, before anything is read or written."""
        self._require_pages()
        try:
            root = check_repo(self.repo)
            state = read_state(root, self.rules, self._day())
            counts = relabel_chats(root, self._enrichment_of, _topic_of(state))
        except BaseException:
            self._reset()
            raise
        return {**self._finish(()), "relabeled": counts["relabeled"],
                "relabel_unchanged": counts["unchanged"], "relabel_skipped": counts["skipped"]}

    def delete(self, document_ids: list[str]) -> None:
        """Remove the chat file of a deleted chat and commit `spine: delete <n> chat file(s)`.
        `document_ids` are the chat's branch ids; the main branch carries the chat's own id, so
        every readable chat file whose `chat_id` is among them is removed. An id without a file
        counts as done. The pages are left to the next run, which rebuilds those that lose a
        source. Raises WikiRepoError for a repo that is not the top of a git work tree (spine
        delete builds the sink without the CLI's check), and RuntimeError when a file under one
        of a chat's names (chat_paths, in any year folder) cannot be read: it may be the chat's
        own. Both before anything is removed. Then, with a forge, it publishes (titled `spine:
        delete chat files`), also when nothing was left to remove, so a re-run publishes what a
        failed call could not; a failure there is a PublishError (a RuntimeError) "publish
        failed: …", with the chat file removed and committed. What publish returned is kept as
        `last_publish` ({} on any failure)."""
        self.last_publish = {}
        root = check_repo(self.repo)
        ids = set(document_ids)
        names = {name.rsplit("/", 1)[1]
                 for document_id in document_ids for name in chat_paths(document_id, "0000")}
        chats = root / "chats"
        doomed = []
        for file in sorted(chats.glob("**/*.md")):
            if file.name == "README.md":
                continue
            try:
                front = read_front_matter(file.read_bytes().decode("utf-8"))
            except _READ_ERRORS:
                if file.name in names and file.parent.parent == chats:
                    path = file.relative_to(root).as_posix()
                    raise RuntimeError(f"{path}: cannot read its front matter; fix or delete "
                                       f"it by hand, then re-run") from None
                continue
            if front["chat_id"] in ids:
                doomed.append(file)
        for file in doomed:
            file.unlink()
        message = f"spine: delete {len(doomed)} chat file(s)"
        if doomed:
            commit_all(root, message)
        # Always: a call with nothing left to remove publishes what an earlier one could not.
        try:
            self.last_publish = self.publish(_DELETE_TITLE, message)
        except WikiRepoError as exc:
            raise PublishError(f"publish failed: {exc}") from None

    def _finish(self, force: Collection[str] | object) -> dict:
        """The end of a run, with update_pages' `force` (`()`, a list of topic ids, or ALL). With
        `home` it first syncs the copies (_sync_from_home), before the state is read, so the page
        step sees them. Returns the chat counts of the run (_chats), the counts of the wiki, the
        counts of the page step and its LLM calls, `committed` and `page_failures`, every failure
        as "<topic>: <reason>". Every value is an int or bool but `page_failures`, a list.
        `pages` counts the pages that exist after the run, `pages_failed` the pages that failed
        (each once). Then come the values of publish (titled `spine: wiki update`, the commit
        message as its body; none without a forge or with nothing to publish), or
        `publish_error`, the message of its WikiRepoError: a failed publish keeps the counts and
        is retried by the next run. With maintain_pages false the details are the chat counts
        of the run and `committed`, then publish's (see _commit_chats). The commit message
        starts `spine: <chats>` (_chats)."""
        try:
            root = check_repo(self.repo)
            synced = None if self.home is None else self._sync_from_home(root)
            if not self._maintain_pages:
                return self._commit_chats(root, synced)
            today = self._day()
            state = read_state(root, self.rules, today)
            report, state = update_pages(
                root, state, self.rules, self.page_rules, writer=self._writer,
                splitter=self._splitter, template=self._page_template, today=today,
                chars_per_token=self._chars_per_token, force=force, progress=self._progress,
                edit_url=self._links[0] if self._links else None)
            self._write_derived(root, state, report)
            model = state.model
            topics = sum(1 for topic in model.topics.values() if topic.status in _PROMOTED)
            candidates = len(model.topics) - topics
            chats, counts = self._chats(synced)
            written = report.new + report.folded + report.rebuilt
            message = (f"spine: {chats}; {written} pages written; {topics} topics, "
                       f"{candidates} candidates")
            committed = commit_all(root, message)
            tally = report.tally
            details = {**counts, "chats": len(state.chats),
                       "unreadable": len(state.unreadable), "topics": topics,
                       "candidates": candidates,
                       "pages": sum(1 for status in report.statuses.values() if status.linkable),
                       "pages_new": report.new, "pages_folded": report.folded,
                       "pages_rebuilt": report.rebuilt, "pages_deleted": report.deleted,
                       "pages_failed": len({topic for topic, _ in report.failures}),
                       "splits": report.splits, "page_calls": tally.calls,
                       "page_input_tokens": tally.input_tokens,
                       "page_output_tokens": tally.output_tokens, "committed": committed,
                       "page_failures": [f"{topic}: {reason}"
                                         for topic, reason in report.failures]}
            return self._published(details, message)
        finally:
            self._reset()

    def _commit_chats(self, root: Path, synced: int | None) -> dict:
        """The end of a run with maintain_pages false, after the sync of the copies (`synced`
        written; None without `home`): commit the wiki paths (commit_all; in effect the chat
        files of the run, since the pages and derived files come in committed from the
        maintaining instance) and publish as _finish does. No state is read (no topics.toml, no
        date), nothing else written, no LLM called."""
        chats, details = self._chats(synced)
        message = f"spine: {chats}"
        details["committed"] = commit_all(root, message)
        return self._published(details, message)

    def _chats(self, synced: int | None) -> tuple[str, dict]:
        """The chat counts of the run, for the commit message ("<n> new, <n> rewritten chats";
        with `home` "<n> new, <n> rewritten, <n> synced chats") and as details (`chats_new`,
        `chats_rewritten`, `chats_unchanged`, and with `home` `chats_synced`, the copies the
        sync wrote)."""
        new, rewritten = self._counts["new"], self._counts["rewritten"]
        details = {"chats_new": new, "chats_rewritten": rewritten,
                   "chats_unchanged": self._counts["unchanged"]}
        if synced is None:
            return f"{new} new, {rewritten} rewritten chats", details
        details["chats_synced"] = synced
        return f"{new} new, {rewritten} rewritten, {synced} synced chats", details

    def _sync_from_home(self, root: Path) -> int:
        """Make this wiki's copies equal to the home wiki's chat files (§5.5.5: "always like the
        home wiki"); returns the number of files written. For every readable chat file here
        (scan_chats) whose chat the home wiki has a readable file of (scan_chats of `home`):
        - another content fingerprint than the home file's: nothing (the chat changed, and
          delivering it takes the change over; with approval = "manual" after a new approval);
        - the target is the home file's text with this file's `topics` line (labels belong to
          each wiki) and the wiki's own `author` line, if it has an author (else the home
          file's line stays as it is);
        - an `author` of this file (or none) other than the target's: nothing (another author's
          file);
        - else the file is written (write_file) when it differs from the target.
        An unreadable file on either side is skipped (each wiki's review.md names it, if that
        wiki maintains pages). It never
        creates or removes a file, reads no topics.toml or mapping.toml, and calls no LLM. Files
        are read as bytes and decoded as UTF-8, so CRLF stays."""
        home = {chat.chat_id: chat for chat in scan_chats(self.home)[0]}
        synced = 0
        for chat in scan_chats(root)[0]:
            source = home.get(chat.chat_id)
            if source is None or source.content_fp != chat.content_fp:
                continue
            target = rewrite_topics((self.home / source.path).read_bytes().decode("utf-8"),
                                    chat.labels)
            if self._author is not None:
                target = set_author(target, self._author)
            file = root / chat.path
            text = file.read_bytes().decode("utf-8")
            if parse_front_matter(text).get("author") != parse_front_matter(target).get("author"):
                continue
            if text != target:
                write_file(file, target)
                synced += 1
        return synced

    def _published(self, details: dict, message: str) -> dict:
        """`details` with the values of publish (the commit `message` as its body), or
        `publish_error`. Always, also without a new commit: a run publishes what an earlier one
        could not. A failure is reported, not raised, so the counts of the run stay."""
        try:
            details.update(self.publish(_UPDATE_TITLE, message))
        except WikiRepoError as exc:
            details["publish_error"] = str(exc)
        return details

    def _require_pages(self) -> None:
        """Page work (regenerate, relabel) needs maintain_pages: a ValueError without it. The
        per-run state starts again, as after a failed finish."""
        if not self._maintain_pages:
            self._reset()
            raise ValueError("this wiki does not maintain pages (maintain_pages = false)")

    def _write_derived(self, root: Path, state: WikiState, report: PagesReport) -> None:
        """mapping.toml, the index, the year lists, review.md and the schema files, from the
        state after the page step. A year list is written for every year folder (four digits)
        with chat files (readable or not) and removed, with its folder if that is empty then,
        for one without. A README.md in any other folder below chats/ is the user's."""
        model = state.model
        write_file(root / "_meta" / "mapping.toml", render_mapping(model.assignments))
        write_file(root / "README.md", render_index(model, state.chats, report.statuses))
        paths = [chat.path for chat in state.chats] + [path for path, _ in state.unreadable]
        years = {parts[1] for parts in (path.split("/") for path in paths)
                 if len(parts) > 2 and _YEAR.fullmatch(parts[1])}
        for year in sorted(years):
            write_file(root / "chats" / year / "README.md", render_year_index(year, state.chats))
        for index in sorted((root / "chats").glob("*/README.md")):
            if _YEAR.fullmatch(index.parent.name) and index.parent.name not in years:
                index.unlink()
                try:
                    index.parent.rmdir()
                except OSError:
                    pass                      # something else lies there
        write_file(root / "_meta" / "review.md",
                   render_review(model, state.chats, state.unreadable, self.rules,
                                 report.statuses, report.problems, links=self._links))
        for name, shipped in (("SCHEMA.md", SCHEMA_MD), ("wiki-schema.toml", WIKI_SCHEMA)):
            write_file(root / name, shipped.read_bytes().decode("utf-8"))

    def _pull_request(self, root: Path, title: str, body: str) -> dict:
        """The pull request of publish, once it has found something to publish: always with the
        pull request's URL, or a WikiRepoError."""
        head = f"spine/{self._name}"
        pushed = push(root, head, self._token, force=True)
        if not pushed.ok:
            raise WikiRepoError(self._hinted(f"git push to {head} failed: {pushed.stderr}"))
        try:
            url = self._forge.find_pull(head, self._branch)
            if url is not None:
                return {"pull_request": url, "updated": True}
            return {"pull_request": self._forge.open_pull(head, self._branch, title, body)}
        except ForgeError as exc:
            raise WikiRepoError(self._hinted(
                f"pushed {head}, but the pull request into {self._branch} failed: "
                f"{exc}")) from None

    def _fetch(self, root: Path) -> None:
        """Fetch origin with the token, once origin is checked to be the forge's repository
        (remote.check_origin: else the token would go to another one, and publishing split
        between the two); a refused token's message names its source."""
        check_origin(root, self._forge.full_name)
        try:
            fetch(root, self._token)
        except WikiRepoError as exc:
            raise WikiRepoError(self._hinted(str(exc))) from None
        self._fetched = True

    def _hinted(self, message: str) -> str:
        """`message` (git's, or the forge API's), with a hint at the token when the forge
        refused it."""
        if not _AUTH_FAILURE.search(message):
            return message
        if self._token_source:
            return f"{message} (check the token in {self._token_source})"
        return f"{message} (no token configured: set token_env or token_file)"

    def _keep_splits(self, text: str, old: list[str]) -> str:
        """The rendered chat file `text` with the labels a split gave the chat's old file (whose
        labels are `old`) kept: its `topics` line made keep_split_labels(new, old). Labels that
        did not change need no topics, so the state is not read for them."""
        new = parse_front_matter(text)["topics"]
        if new == list(old):
            return text
        if self._topic_of is None:
            self._topic_of = _topic_of(read_state(self.repo, self.rules, self._day()))
        labels = keep_split_labels(new, old, self._topic_of)
        return text if labels == new else rewrite_topics(text, labels)

    def _day(self) -> str:
        """The date of this run, asked once."""
        if self._today_of_run is None:
            self._today_of_run = self._today()
        return self._today_of_run

    def _reset(self) -> None:
        """The state of a run, before the first upsert: the chat counts, the date (not asked
        yet) and the topics of labels (not read yet)."""
        self._counts = {"new": 0, "rewritten": 0, "unchanged": 0}
        self._today_of_run: str | None = None
        self._topic_of: Callable[[str], str] | None = None


class HomeWikiCurrent:
    """A precondition of another wiki (a WikiSink with `home`, §5.5.5): the home wiki at `home`
    has the chat's file for the chat as it is now. Ready exactly when find_chat_file finds a
    file of the chat under its names (chat_paths of its oldest event), the file can be read, and
    its content fingerprint is the chat's current one. An unreadable file is not ready, never an
    exception: the chat waits, and render_chat names the reason."""
    name = "home wiki"

    def __init__(self, log: EventLog, home: Path) -> None:
        self.log = log
        self.home = Path(home)

    def ready(self, document_id: str) -> bool:
        events = self.log.events_for_document(document_id)
        if not events:
            return False
        try:
            found = find_chat_file(self.home, document_id, min(event.ts for event in events))
            if found is None:
                return False
            front = read_front_matter(found[1])
        except _READ_ERRORS:
            return False
        return front["content_fingerprint"] == content_fingerprint([event.id for event in events])


def _topic_of(state: WikiState) -> Callable[[str], str]:
    """The topic of a label (as written) in `state`: its assignment in the topic model, else
    where topics.toml puts it (canonical)."""
    assignments, topics = state.model.assignments, state.topics

    def topic_of(label: str) -> str:
        key = normalize_label(label)
        found = assignments.get(key)
        return found.topic if found is not None else canonical(key, topics)

    return topic_of
