"""The wiki repo and its remote `origin` (v2-wiki-team-app-design §5.5, step 6; §5.5.4): fetch,
merge and push over the git command line, as spine/wiki/git.py runs it (the token only in git's
environment; no prompt, no redirect, English messages). A failure is a WikiRepoError with git's own
message, which never holds the token."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from spine.wiki import git
from spine.wiki.authors import file_kind, owned_by_spine
from spine.wiki.git import WikiRepoError
from spine.wiki.paths import PATHS_FILE, PathsFileError, load_paths, parse_paths
from spine.wiki.repo import commit_all, write_file

# The files spine generates and rewrites (the WIKI_PATHS but the chat files, and the authors'
# facts files `_facts/<author>.json`: only an author's instances write one, so a conflict there
# is two of them writing at once, or a hand edit): a merge
# whose conflicts all lie in them or in spine's topic pages (_topic_pages: told by their head and
# _meta/paths.toml, not by their path) resolves itself (_resolve). Never a chat file or
# _meta/topics.toml, which are the user's too. A topic page takes the merged side when that
# side's page is not spine's (_adopted): a person adopted it, and their text is kept.
_GENERATED = re.compile(r"README\.md|INDEX\.md|SCHEMA\.md|wiki-schema\.toml|_meta/mapping\.toml"
                        r"|_meta/review\.md|_meta/candidates\.md|_meta/paths\.toml"
                        r"|_meta/set-aside\.json"
                        r"|chats/[0-9]{4}/README\.md|_meta/pages/.+|_facts/[^/]+\.json")
# An author's facts file: only the author's instances write it, so a conflict there is two of
# them writing at once; both sides are merged (_merged_facts).
_FACTS_FILE = re.compile(r"_facts/[^/]+\.json")
# git's status line of a push it refused itself because origin has commits HEAD lacks: "fetch
# first" while the repo has not seen them, "non-fast-forward" once it has. A line of its own,
# never one a hook prints ("remote: …"), and never "[remote rejected]".
_BEHIND = re.compile(r"^\s*! \[rejected\] .*\((?:fetch first|non-fast-forward)\)\s*$",
                     re.MULTILINE)
# git's words when the forge refuses the token: the HTTP status 401 or 403 (a number of its
# own, not digits inside a path such as a temp folder pytest-403, or inside a commit id),
# "Authentication failed", and "could not read Username" (the forge asked for a login git may
# not prompt for).
_AUTH_FAILURE = re.compile(
    r"(?<![\w./-])40[13](?![\w./-])|Authentication failed|could not read Username")


@dataclass(frozen=True)
class Pushed:
    """The outcome of a push: whether the remote took it, and git's report."""
    ok: bool
    stderr: str


def has_origin(repo: Path) -> bool:
    """Whether `repo` has a remote named origin. Raises WikiRepoError when git fails."""
    return "origin" in git.output(repo, "remote").splitlines()


def require_origin(repo: Path) -> None:
    """Raise WikiRepoError `wiki repo <repo> has no remote 'origin' (forge needs one)` unless
    `repo` has a remote origin (has_origin): a wiki with a forge publishes there."""
    if not has_origin(repo):
        raise WikiRepoError(f"wiki repo {repo} has no remote 'origin' (forge needs one)")


def check_origin(repo: Path, clone_url: str) -> None:
    """Make sure origin of `repo` is `clone_url`, the URL its wiki connection clones
    (spine.wiki.forge.clone_url): the URL git fetches from and every URL it pushes to, each
    exactly as given (no form of it counts as the same: without ".git", another host name, ssh
    for https). Otherwise a WikiRepoError that names `clone_url` (from web_url, which holds no
    credentials), never origin's URL, which may. Reads git's configuration only (`git remote
    get-url`)."""
    urls = (git.output(repo, "remote", "get-url", "origin").splitlines()
            + git.output(repo, "remote", "get-url", "--push", "--all", "origin").splitlines())
    if any(url != clone_url for url in urls):
        raise WikiRepoError(f"wiki repo {repo}: origin is not {clone_url}, the clone URL of its "
                            f"wiki connection; clone it (spine wiki init)")


def check_branch(repo: Path, branch: str) -> None:
    """Make sure `HEAD` of `repo` is on `branch`. An unborn HEAD of another name (a fresh
    `git init` or the clone of an empty repo, on init.defaultBranch) is pointed at `branch` while
    no such branch exists, which moves nothing; the first commit then lands on `branch`. Another
    branch (an orphan one beside an existing `branch` too) or a detached HEAD is a
    WikiRepoError."""
    # The full ref: the short name of refs/heads/main is "heads/main" while a tag main exists.
    done = git.run(repo, "symbolic-ref", "-q", "HEAD")
    if done.returncode not in (0, 1):
        raise git.error(done)
    if done.returncode == 1:
        raise WikiRepoError(f"wiki repo {repo} has a detached HEAD, not branch {branch!r}")
    ref, wanted = done.stdout.strip(), f"refs/heads/{branch}"
    if ref == wanted:
        return
    if head_commit(repo) is None and _commit_of(repo, wanted) is None:
        git.output(repo, "symbolic-ref", "HEAD", wanted)
        return
    name = ref.removeprefix("refs/heads/")
    raise WikiRepoError(f"wiki repo {repo} is on branch {name!r}, not {branch!r}")


def fetch(repo: Path, token: str | None) -> None:
    """Fetch the branches of origin into `repo` (origin/*, dropping those the remote no longer
    has). Raises WikiRepoError with git's message when that fails."""
    git.output(repo, "fetch", "--quiet", "--prune", "origin", token=token)


def merge_remote(repo: Path, branch: str, *, author: git.Author | None = None,
                 facts_kept: list[str] | None = None) -> str:
    """Merge origin/`branch` (as last fetched) into the current branch of `repo`: "no remote
    branch" when there is none, else "up to date" or "merged" (a fast-forward too). A conflict
    in spine's generated files and topic pages alone (_GENERATED, _topic_pages; another instance
    wrote them too, or an older state of spine's commits reached the branch squashed) resolves
    itself and commits the merge: "merged". Spine's side wins, but for a topic page the merged
    side holds as no page of spine's (a person adopted it, or its front matter cannot be read:
    _adopted): that side wins there, the person's text kept and spine's rewrite dropped (the
    next run makes a new page next to it). Any other conflict aborts the merge, leaving the tree
    as before, and raises WikiRepoError naming the files; so does a merge left unfinished in
    `repo`, which stays as it is. Any other failure raises WikiRepoError with git's message. A
    merge commit names `author` (git.Author; None: git's identity) as its author. A facts file
    (`_facts/<author>.json`) in conflict gets both sides merged (two instances of the author
    wrote it at once: facts.shared.merge_facts_files); one that cannot be merged (a side is no
    facts file of this author: a hand edit) takes spine's side and is added to `facts_kept`,
    for the caller to name."""
    files = _unfinished_merge(repo)
    if files is not None:
        raise _conflict(repo, branch, files)
    if remote_commit(repo, branch) is None:
        return "no remote branch"
    before = head_commit(repo)
    # --ff: a fast-forward when possible, a merge commit otherwise, whatever merge.ff says.
    done = git.run(repo, "merge", "--ff", "--no-edit", f"origin/{branch}", author=author)
    if done.returncode != 0:
        files = _unfinished_merge(repo)
        if files is None:
            # Refused before merging (unrelated histories, local changes in the way).
            raise git.error(done)
        failure = None
        pages = _topic_pages(repo, files)
        if files and all(_GENERATED.fullmatch(name) or name in pages for name in files):
            try:
                kept = _resolve(repo, files, _adopted(repo, pages), author)
                if facts_kept is not None:
                    facts_kept.extend(kept)
                return "merged"
            except WikiRepoError as exc:
                failure = str(exc)
        abort = git.run(repo, "merge", "--abort")
        if abort.returncode != 0:
            raise WikiRepoError(
                f"merging origin/{branch} failed (conflict in {_names(files)}) and git merge "
                f"--abort failed: {git.message(abort)}; resolve it in {repo} by hand")
        if not files:
            # Stopped without a conflict (a hook refused the merge commit).
            raise git.error(done)
        if failure is not None:
            raise WikiRepoError(
                f"merging origin/{branch} failed (conflict in {_names(files)}); taking spine's "
                f"side failed: {failure}; resolve it in {repo} by hand")
        raise _conflict(repo, branch, files)
    return "up to date" if head_commit(repo) == before else "merged"


def _topic_pages(repo: Path, files: list[str]) -> set[str]:
    """The conflicted `files` outside _GENERATED that are spine's topic pages: this side's page
    (stage 2) is one (`author: spine`) and lies at a path of this side's _meta/paths.toml (its
    stage 2 when it is in conflict itself, else `HEAD`'s), or is the very file `HEAD` holds at
    such a path (the same blob: git followed the merged side's move of the page, which a person
    may have adopted in the same edit). A page this side deleted (no stage 2) counts when the
    merge base's (stage 1) was a topic page of spine's. A paths.toml that cannot be read names
    no page, nor does a file git cannot show."""
    names = [name for name in files if not _GENERATED.fullmatch(name)]
    if not names:
        return set()
    stages = _stages(repo, names)
    registered = _registered(repo, files)
    kept: set[str] | None = None
    pages = set()
    for name in names:
        held = stages.get(name, {})
        if "2" in held:
            if name not in registered:
                if kept is None:
                    kept = _head_objects(repo, registered)
                if held["2"] not in kept:
                    continue
            if file_kind(_show(repo, f":2:{name}") or "") == "topic":
                pages.add(name)
        elif "1" in held and file_kind(_show(repo, f":1:{name}") or "") == "topic":
            pages.add(name)
    return pages


def _registered(repo: Path, files: list[str]) -> set[str]:
    """The paths of this side's _meta/paths.toml during a merge in `repo` with the conflicted
    `files`: its stage 2 when it is among them, else `HEAD`'s; none when it is missing or cannot
    be read."""
    text = _show(repo, f":2:{PATHS_FILE}" if PATHS_FILE in files else f"HEAD:{PATHS_FILE}")
    if text is None:
        return set()
    try:
        return set(parse_paths(text.encode("utf-8")).values())
    except PathsFileError:
        return set()


def _head_objects(repo: Path, paths: set[str]) -> set[str]:
    """The objects (blob ids) of the files `HEAD` of `repo` holds at `paths`; one `git ls-tree`
    ("<mode> <type> <object>\t<path>" per entry), none without a commit."""
    if not paths:
        return set()
    done = git.run(repo, "ls-tree", "-z", "HEAD", "--", *sorted(paths))
    if done.returncode != 0:
        return set()
    return {entry.split("\t", 1)[0].split()[2]
            for entry in done.stdout.split("\0") if "\t" in entry}


def _show(repo: Path, rev: str) -> str | None:
    """The content of the object `rev` (`:2:<path>`, `HEAD:<path>`) in `repo`; None when git
    cannot show it (no such file on that side)."""
    done = git.run(repo, "show", rev)
    return done.stdout if done.returncode == 0 else None


def _adopted(repo: Path, pages: set[str]) -> set[str]:
    """The topic pages among `pages` (conflicted, _topic_pages) that are not spine's on the
    merged side (stage 3, `git show :3:<path>`): its front matter names a person or cannot be
    read. A side that deleted the page holds none, and so adopts nothing; a page git cannot show
    is not spine's."""
    names = sorted(pages)
    stages = _stages(repo, names)
    adopted = set()
    for name in names:
        if "3" not in stages.get(name, ()):
            continue
        theirs = _show(repo, f":3:{name}")
        if theirs is None or not owned_by_spine(theirs):
            adopted.add(name)
    return adopted


def _stages(repo: Path, files: list[str]) -> dict[str, dict[str, str]]:
    """The stages of the unmerged `files` in `repo`'s index, by name, each with its object
    (blob id): "1" the merge base's, "2" the current branch's side, "3" the merged one's; a side
    that deleted the file has none."""
    stages: dict[str, dict[str, str]] = {}
    if not files:
        return stages
    # Each path literally: a page's name may hold a glob character. "<mode> <object>
    # <stage>\t<path>" per entry.
    specs = [f":(literal){name}" for name in files]
    for entry in git.output(repo, "ls-files", "-u", "-z", "--", *specs).split("\0"):
        if entry:
            meta, name = entry.split("\t", 1)
            _mode, blob, stage = meta.split()
            stages.setdefault(name, {})[stage] = blob
    return stages


def _resolve(repo: Path, files: list[str], adopted: set[str],
             author: git.Author | None) -> list[str]:
    """Resolve the conflict of a merge in `repo` in `files` (each of _GENERATED or a topic page
    of spine's: _topic_pages) and commit the
    merge with git's message and `author`: the pages of `adopted` (each held by the merged side,
    stage 3: _adopted) with the merged side, a facts file with both sides merged
    (_merged_facts), every other file with the current branch's side (removed where it deleted
    the file). Returns the facts files that could not be merged and so kept the current
    branch's side. Raises WikiRepoError with git's message when a step fails; the caller aborts
    the merge."""
    # Each path literally: a page's name may hold a glob character.
    specs = {name: f":(literal){name}" for name in files}
    stages = _stages(repo, files)
    merged = _merged_facts(repo, [name for name in files if _FACTS_FILE.fullmatch(name)],
                           stages)
    unmerged = [name for name in files if _FACTS_FILE.fullmatch(name) and name not in merged]
    theirs = [specs[name] for name in files if name in adopted]
    ours = [name for name in files if name not in adopted and name not in merged]
    kept = [specs[name] for name in ours if "2" in stages.get(name, ())]
    gone = [specs[name] for name in ours if "2" not in stages.get(name, ())]
    steps = []
    if theirs:
        steps += [("checkout", "--theirs", "--", *theirs), ("add", "--", *theirs)]
    if kept:
        steps += [("checkout", "--ours", "--", *kept), ("add", "--", *kept)]
    if gone:
        steps.append(("rm", "-q", "--", *gone))
    for name, text in merged.items():
        write_file(repo / name, text, repo=repo)
    if merged:
        steps.append(("add", "--", *(specs[name] for name in merged)))
    # --cleanup=strip: without it --no-edit keeps git's "# Conflicts:" lines in the message.
    steps.append(("commit", "-q", "--no-edit", "--cleanup=strip"))
    for args in steps:
        git.output(repo, *args, author=author if args[0] == "commit" else None)
    return unmerged


def _merged_facts(repo: Path, names: list[str],
                  stages: dict[str, dict[str, str]]) -> dict[str, str]:
    """The merged text of each facts file of `names` in conflict whose two sides (stages 2 and
    3) are facts files of one author (facts.shared.merge_facts_files): two instances of the
    author wrote it at once, and nothing either added is lost. A file one side deleted, or with
    a side that cannot be read or merged, is not in the result."""
    # Imported here: spine.facts.shared loads spine.wiki modules.
    from spine.facts.shared import merge_facts_files
    merged = {}
    for name in names:
        held = stages.get(name, {})
        if "2" not in held or "3" not in held:
            continue
        try:
            sides = [git.output(repo, "cat-file", "blob", held[stage]) for stage in ("2", "3")]
        except WikiRepoError:
            continue
        text = merge_facts_files(*sides)
        if text is not None:
            merged[name] = text
    return merged


def head_commit(repo: Path) -> str | None:
    """The commit `HEAD` of `repo` points at; None before the first commit."""
    return _commit_of(repo, "HEAD")


def remote_commit(repo: Path, branch: str) -> str | None:
    """The commit of origin/`branch` as last fetched; None when there is no such branch."""
    return _commit_of(repo, f"origin/{branch}")


def uncommitted(repo: Path) -> list[str]:
    """The tracked files of `repo` with uncommitted changes, staged or not, as `git status`
    names them (a rename by its new name); untracked files do not count."""
    entries = iter(git.output(repo, "status", "--porcelain", "-z",
                              "--untracked-files=no").split("\0"))
    files = []
    for entry in entries:
        if len(entry) > 3:
            files.append(entry[3:])
            if entry[0] in "RC":
                next(entries, None)          # -z: the original name follows as its own entry
    return files


def commits_ahead(repo: Path, branch: str) -> int:
    """How many commits `HEAD` of `repo` has that origin/`branch` (as last fetched) lacks: all
    of HEAD's without that branch, 0 before the first commit."""
    if head_commit(repo) is None:
        return 0
    lacking = f"origin/{branch}..HEAD" if remote_commit(repo, branch) is not None else "HEAD"
    return int(git.output(repo, "rev-list", "--count", lacking).strip())


def differs(repo: Path, branch: str) -> bool:
    """Whether the tree of `HEAD` differs from that of origin/`branch`: the content, not the
    commits (after spine's commits reached the branch squashed, HEAD is commits ahead with the
    same tree). True without the remote branch, False without a commit. The trees' ids decide,
    not `git diff`, which the user's diff tools (diff.external, a textconv) could sway."""
    if head_commit(repo) is None:
        return False
    if remote_commit(repo, branch) is None:
        return True
    ours, theirs = git.output(repo, "rev-parse", "HEAD^{tree}",
                              f"origin/{branch}^{{tree}}").split()
    return ours != theirs


def commit_pending(repo: Path, message: str, *, author: git.Author | None = None) -> bool:
    """Commit the WIKI_PATHS changed in `repo` (what an aborted run left) and the topic pages at
    the paths of its _meta/paths.toml like commit_all (only spine's: never a page or chat file a
    person adopted), with `author` as its author (None: git's identity); False when nothing
    changed. Raises WikiRepoError while a merge is unfinished, before staging anything: staging
    would mark the conflicts resolved, their markers in the files. A _meta/paths.toml that cannot
    be read commits nothing (False) and lets the pull go on: the run's page step writes it anew,
    and the run commits it (or names why it cannot)."""
    files = _unfinished_merge(repo)
    if files is not None:
        detail = f" (conflict in {_names(files)})" if files else ""
        raise WikiRepoError(f"wiki repo {repo} has an unfinished merge{detail}; "
                            f"resolve it by hand")
    try:
        pages = load_paths(repo).values()
    except PathsFileError:
        return False
    return commit_all(repo, message, author=author, pages=pages)


def push(repo: Path, ref: str, token: str | None) -> Pushed:
    """Push `HEAD` of `repo` to the branch `ref` of origin. A refused or failed push is
    Pushed(ok=False) with git's report; the caller decides what follows."""
    done = git.run(repo, "push", "origin", f"HEAD:refs/heads/{ref}", token=token)
    return Pushed(ok=done.returncode == 0, stderr=done.stderr.strip())


def behind(pushed: Pushed) -> bool:
    """Whether git refused the push because origin has commits `HEAD` lacks (another push came
    first): a line `! [rejected] … (fetch first)` or `(non-fast-forward)` in its report (git runs
    in the C locale). A refusal by the remote (`[remote rejected]`: a hook, a protected branch,
    a ref another push held) never is."""
    return _BEHIND.search(pushed.stderr) is not None


def remote_rejected(pushed: Pushed) -> bool:
    """Whether the remote itself refused the push: a line `! [remote rejected] …` in git's report
    (a hook, a protected branch). Not a push that never reached it (the network, a missing
    repository), nor one that was behind."""
    return "! [remote rejected]" in pushed.stderr


def auth_refused(message: str) -> bool:
    """Whether `message` (git's report, or the forge API's error) says the forge refused the
    token (_AUTH_FAILURE)."""
    return _AUTH_FAILURE.search(message) is not None


def _commit_of(repo: Path, rev: str) -> str | None:
    """The commit `rev` names in `repo`, or None when it names none. Raises WikiRepoError when
    git fails otherwise (no repo)."""
    done = git.run(repo, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}")
    if done.returncode == 0:
        return done.stdout.strip()
    if done.returncode == 1:
        return None
    raise git.error(done)


def _unfinished_merge(repo: Path) -> list[str] | None:
    """None unless `repo` is in the middle of a merge or has unmerged files; then the files with
    a conflict, in git's order ([] when all were resolved but the merge is not committed)."""
    merging = git.run(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    names = git.output(repo, "diff", "--name-only", "-z", "--diff-filter=U").split("\0")
    files = [name for name in names if name]
    return files if merging or files else None


def _names(files: list[str]) -> str:
    return ", ".join(files) or "an unfinished merge"


def _conflict(repo: Path, branch: str, files: list[str]) -> WikiRepoError:
    return WikiRepoError(f"merging origin/{branch} failed (conflict in {_names(files)}); "
                         f"resolve it in {repo} by hand")

