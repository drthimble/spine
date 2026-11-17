"""The wiki repo and its remote `origin` (v2-wiki-team-app-design §5.5, step 6; §5.5.4): fetch,
merge and push over the git command line. The forge token reaches git only as entries of its
environment (an `http.extraHeader`), never in a URL, a command line or `.git/config`. Every git
command here, the local ones too, runs with auth_env: no prompt, no redirect, English messages. A
failure is a WikiRepoError with git's own message, which never holds the header."""
from __future__ import annotations

import base64
import os
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from spine.wiki.chatfile import FrontMatterError, parse_front_matter
from spine.wiki.repo import WikiRepoError, _git, _run, commit_all

# git over http(s) gives up once less than LOW_SPEED_LIMIT bytes a second came for
# LOW_SPEED_TIME seconds (a forge that accepts the connection and never answers); ssh after
# SSH_OPTIONS' timeouts. A module constant, so a test can wait less.
LOW_SPEED_LIMIT = 1000
LOW_SPEED_TIME = 60
SSH_OPTIONS = ("-o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 "
               "-o ServerAliveCountMax=4")

# The files spine generates and rewrites (the WIKI_PATHS but the chat files): a merge whose
# conflicts all lie in them takes spine's side. Never a chat file, _meta/topics.toml or notes/,
# which are the user's too; a page below pages/ only when spine wrote it (_written_by_spine).
_GENERATED = re.compile(r"README\.md|SCHEMA\.md|wiki-schema\.toml|_meta/mapping\.toml"
                        r"|_meta/review\.md|chats/[0-9]{4}/README\.md|pages/.+|_meta/pages/.+")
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


def auth_env(token: str | None) -> dict[str, str]:
    """The environment entries for spine's git commands:
    - no prompt: none on the terminal, no askpass program (an empty GIT_ASKPASS also hides
      core.askPass and SSH_ASKPASS, which IDE terminals set), ssh in batch mode with timeouts
      (SSH_OPTIONS; unless the user set his own GIT_SSH_COMMAND);
    - English messages (the C locale), which spine matches on;
    - a trace (GIT_TRACE_CURL) shows no Authorization header, whatever GIT_TRACE_REDACT says;
    - as command-scope configuration, replacing any GIT_CONFIG_* entries of the environment:
      with `token`, the header `Authorization: Basic base64("spine:" + token)` and no credential
      helper (a helper's stale password, the keychain's, never stands in for a wrong token);
      always, no redirects (git would take the new host for the remote and send it the header
      with its next request) and the low-speed limit (LOW_SPEED_LIMIT, LOW_SPEED_TIME), so a
      stalled forge fails the command instead of hanging the run."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "GIT_TRACE_REDACT": "1",
           "LC_ALL": "C", "LANGUAGE": "C"}
    if "GIT_SSH_COMMAND" not in os.environ:
        env["GIT_SSH_COMMAND"] = f"ssh {SSH_OPTIONS}"
    config = []
    if token is not None:
        basic = base64.b64encode(f"spine:{token}".encode("utf-8")).decode("ascii")
        config += [("http.extraHeader", f"Authorization: Basic {basic}"),
                   ("credential.helper", "")]
    config += [("http.followRedirects", "false"),
               ("http.lowSpeedLimit", str(LOW_SPEED_LIMIT)),
               ("http.lowSpeedTime", str(LOW_SPEED_TIME))]
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for index, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def has_origin(repo: Path) -> bool:
    """Whether `repo` has a remote named origin. Raises WikiRepoError when git fails."""
    return "origin" in _git(repo, "remote", extra_env=auth_env(None)).stdout.splitlines()


def check_origin(repo: Path, full_name: str) -> None:
    """Make sure origin of `repo` is the repository `full_name` (its whole path as web_url names
    it: owner/repo, or group/subgroup/project on GitLab): the URL git fetches from and every URL
    it pushes to. Only as many last parts of a URL's path as `full_name` has count (https, ssh,
    scp-like `git@host:owner/repo.git`, a local path), in any case and with or without ".git";
    the host does not (a clone over an internal name of the same forge). Otherwise a
    WikiRepoError naming both repositories, never the URL, which may hold credentials. Reads
    git's configuration only (`git remote get-url`)."""
    env = auth_env(None)
    urls = (_git(repo, "remote", "get-url", "origin", extra_env=env).stdout.splitlines()
            + _git(repo, "remote", "get-url", "--push", "--all", "origin",
                   extra_env=env).stdout.splitlines())
    for url in dict.fromkeys(urls):
        found = _repository_of(url, full_name.count("/") + 1)
        if found.lower() != full_name.lower():
            raise WikiRepoError(f"wiki repo {repo}: origin is {found or 'no repository'} but "
                                f"web_url names {full_name}; clone the repository web_url names")


def _repository_of(url: str, depth: int = 2) -> str:
    """The repository of a remote URL: the last `depth` parts of its path (owner/repo for two),
    ".git" dropped. Never the credentials or the host: those of a URL are not in its path, and
    anything up to an "@" left in the parts (a malformed URL) is dropped too."""
    if "://" in url:
        try:
            path = urllib.parse.urlsplit(url).path
        except ValueError:                    # a malformed host ("[" without "]")
            path = ""
    else:
        # git's scp-like syntax [user@]host:path, where no "/" comes before the ":"; else a path.
        scp = re.fullmatch(r"(?:[^@/]*@)?(?:\[[^\]/]*\]|[^:/\[]+):(.*)", url, re.DOTALL)
        path = scp.group(1) if scp else url
    parts = [part for part in path.split("/") if part][-depth:]
    if parts:
        parts[-1] = re.sub(r"\.git$", "", parts[-1], flags=re.IGNORECASE)
    return "/".join(parts).rpartition("@")[2]


def check_branch(repo: Path, branch: str) -> None:
    """Make sure `HEAD` of `repo` is on `branch`. An unborn HEAD of another name (a fresh
    `git init` or the clone of an empty repo, on init.defaultBranch) is pointed at `branch` while
    no such branch exists, which moves nothing; the first commit then lands on `branch`. Another
    branch (an orphan one beside an existing `branch` too) or a detached HEAD is a
    WikiRepoError."""
    # The full ref: the short name of refs/heads/main is "heads/main" while a tag main exists.
    done = _local(repo, "symbolic-ref", "-q", "HEAD")
    if done.returncode not in (0, 1):
        raise WikiRepoError(f"git symbolic-ref failed: {_message(done)}")
    if done.returncode == 1:
        raise WikiRepoError(f"wiki repo {repo} has a detached HEAD, not branch {branch!r}")
    ref, wanted = done.stdout.strip(), f"refs/heads/{branch}"
    if ref == wanted:
        return
    if head_commit(repo) is None and _commit_of(repo, wanted) is None:
        _git(repo, "symbolic-ref", "HEAD", wanted, extra_env=auth_env(None))
        return
    name = ref.removeprefix("refs/heads/")
    raise WikiRepoError(f"wiki repo {repo} is on branch {name!r}, not {branch!r}")


def fetch(repo: Path, token: str | None) -> None:
    """Fetch the branches of origin into `repo` (origin/*, dropping those the remote no longer
    has). Raises WikiRepoError with git's message when that fails."""
    done = _run(repo, "fetch", "--quiet", "--prune", "origin", extra_env=auth_env(token))
    if done.returncode != 0:
        raise WikiRepoError(f"git fetch failed: {_message(done)}")


def merge_remote(repo: Path, branch: str) -> str:
    """Merge origin/`branch` (as last fetched) into the current branch of `repo`: "no remote
    branch" when there is none, else "up to date" or "merged" (a fast-forward too). A conflict
    in spine's generated files alone (_GENERATED, a page only when spine wrote it; after the
    forge squash-merged an older state of spine's pull request) takes spine's side and commits
    the merge: "merged". Any other conflict, one in an own page too, aborts the merge, leaving
    the tree as before, and raises WikiRepoError naming the files; so does a merge left
    unfinished in `repo`, which stays as it is. Any other failure raises WikiRepoError with
    git's message."""
    files = _unfinished_merge(repo)
    if files is not None:
        raise _conflict(repo, branch, files)
    if remote_commit(repo, branch) is None:
        return "no remote branch"
    before = head_commit(repo)
    # --ff: a fast-forward when possible, a merge commit otherwise, whatever merge.ff says.
    done = _local(repo, "merge", "--ff", "--no-edit", f"origin/{branch}")
    if done.returncode != 0:
        files = _unfinished_merge(repo)
        if files is None:
            # Refused before merging (unrelated histories, local changes in the way).
            raise WikiRepoError(f"git merge failed: {_message(done)}")
        failure = None
        if files and all(_GENERATED.fullmatch(name) for name in files):
            try:
                if _take_ours(repo, files):
                    return "merged"
            except WikiRepoError as exc:
                failure = str(exc)
        abort = _local(repo, "merge", "--abort")
        if abort.returncode != 0:
            raise WikiRepoError(
                f"merging origin/{branch} failed (conflict in {_names(files)}) and git merge "
                f"--abort failed: {_message(abort)}; resolve it in {repo} by hand")
        if not files:
            # Stopped without a conflict (a hook refused the merge commit).
            raise WikiRepoError(f"git merge failed: {_message(done)}")
        if failure is not None:
            raise WikiRepoError(
                f"merging origin/{branch} failed (conflict in {_names(files)}); taking spine's "
                f"side failed: {failure}; resolve it in {repo} by hand")
        raise _conflict(repo, branch, files)
    return "up to date" if head_commit(repo) == before else "merged"


def _take_ours(repo: Path, files: list[str]) -> bool:
    """Resolve the conflict of a merge in `repo` in `files` (all of _GENERATED) with the current
    branch's side (removed where it deleted the file) and commit the merge with git's message:
    True. False, before anything is changed, when a page below pages/ among them is not spine's
    (_written_by_spine): an own page is the user's and never taken over. Raises WikiRepoError
    with git's message when a step fails; the caller aborts the merge."""
    # Each path literally: a page's name may hold a glob character.
    specs = [f":(literal){name}" for name in files]
    # "<mode> <object> <stage>\t<path>" per entry: stage 2 is the current branch's side, 3 the
    # merged one's; a side that deleted the file has none.
    stages: dict[str, set[str]] = {}
    for entry in _step(repo, "ls-files", "-u", "-z", "--", *specs).split("\0"):
        if entry:
            meta, name = entry.split("\t", 1)
            stages.setdefault(name, set()).add(meta.split()[2])
    if not all(_written_by_spine(repo, name, stages.get(name, set()))
               for name in files if name.startswith("pages/")):
        return False
    kept = [spec for name, spec in zip(files, specs) if "2" in stages.get(name, ())]
    gone = [spec for name, spec in zip(files, specs) if "2" not in stages.get(name, ())]
    steps = []
    if kept:
        steps += [("checkout", "--ours", "--", *kept), ("add", "--", *kept)]
    if gone:
        steps.append(("rm", "-q", "--", *gone))
    # --cleanup=strip: without it --no-edit keeps git's "# Conflicts:" lines in the message.
    steps.append(("commit", "-q", "--no-edit", "--cleanup=strip"))
    for args in steps:
        _step(repo, *args)
    return True


def _written_by_spine(repo: Path, page: str, stages: set[str]) -> bool:
    """Whether the conflicted `page` is spine's on each side of the merge that has it (`stages`:
    "2" this branch, "3" the merged one): its front matter has `synthesized: true`. A side
    without it (an own page) or whose front matter cannot be read is the user's. A side that
    deleted the page holds nothing of the user's."""
    sides = [stage for stage in ("2", "3") if stage in stages]
    if not sides:
        return False
    for stage in sides:
        try:
            done = _local(repo, "show", f":{stage}:{page}")
            front = parse_front_matter(done.stdout) if done.returncode == 0 else {}
        except (FrontMatterError, UnicodeDecodeError):
            return False
        if front.get("synthesized") is not True:
            return False
    return True


def _step(repo: Path, *args: str) -> str:
    """git `args` in `repo` (with auth_env(None)): its output, or a WikiRepoError with git's
    message."""
    done = _local(repo, *args)
    if done.returncode != 0:
        raise WikiRepoError(_message(done))
    return done.stdout


def head_commit(repo: Path) -> str | None:
    """The commit `HEAD` of `repo` points at; None before the first commit."""
    return _commit_of(repo, "HEAD")


def remote_commit(repo: Path, branch: str) -> str | None:
    """The commit of origin/`branch` as last fetched; None when there is no such branch."""
    return _commit_of(repo, f"origin/{branch}")


def differs(repo: Path, branch: str) -> bool:
    """Whether the tree of `HEAD` differs from that of origin/`branch`: the content, not the
    commits (after a squash-merged pull request HEAD is commits ahead with the same tree). True
    without the remote branch, False without a commit. The trees' ids decide, not `git diff`,
    which the user's diff tools (diff.external, a textconv) could sway."""
    if head_commit(repo) is None:
        return False
    if remote_commit(repo, branch) is None:
        return True
    done = _local(repo, "rev-parse", "HEAD^{tree}", f"origin/{branch}^{{tree}}")
    if done.returncode != 0:
        raise WikiRepoError(f"git rev-parse failed: {_message(done)}")
    ours, theirs = done.stdout.split()
    return ours != theirs


def commit_pending(repo: Path, message: str) -> bool:
    """Commit the WIKI_PATHS changed in `repo` (what an aborted run left) like commit_all; False
    when nothing changed. Raises WikiRepoError while a merge is unfinished, before staging
    anything: staging would mark the conflicts resolved, their markers in the files."""
    files = _unfinished_merge(repo)
    if files is not None:
        detail = f" (conflict in {_names(files)})" if files else ""
        raise WikiRepoError(f"wiki repo {repo} has an unfinished merge{detail}; "
                            f"resolve it by hand")
    return commit_all(repo, message, extra_env=auth_env(None))


def push(repo: Path, ref: str, token: str | None, *, force: bool = False) -> Pushed:
    """Push `HEAD` of `repo` to the branch `ref` of origin, with `force` over a history that
    does not contain the remote's. A refused or failed push is Pushed(ok=False) with git's
    report; the caller decides what follows."""
    done = _run(repo, "push", *(["--force"] if force else []), "origin",
                f"HEAD:refs/heads/{ref}", extra_env=auth_env(token))
    return Pushed(ok=done.returncode == 0, stderr=done.stderr.strip())


def behind(pushed: Pushed) -> bool:
    """Whether git refused the push because origin has commits `HEAD` lacks (another push came
    first): a line `! [rejected] … (fetch first)` or `(non-fast-forward)` in its report (git runs
    in the C locale). A refusal by the remote (`[remote rejected]`: a hook, a protected branch,
    a ref another push held) never is."""
    return _BEHIND.search(pushed.stderr) is not None


def auth_refused(message: str) -> bool:
    """Whether `message` (git's report, or the forge API's error) says the forge refused the
    token (_AUTH_FAILURE)."""
    return _AUTH_FAILURE.search(message) is not None


def token_hint(token_source: str) -> str:
    """The hint at the forge token that a message about a refused or blind token ends with:
    `check the token in <token_source>` ("token_env NAME" or "token_file PATH"), or, for ""
    (no token), `no token configured: set token_env or token_file`. Never the token."""
    if token_source:
        return f"check the token in {token_source}"
    return "no token configured: set token_env or token_file"


def _commit_of(repo: Path, rev: str) -> str | None:
    """The commit `rev` names in `repo`, or None when it names none. Raises WikiRepoError when
    git fails otherwise (no repo)."""
    done = _local(repo, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}")
    if done.returncode == 0:
        return done.stdout.strip()
    if done.returncode == 1:
        return None
    raise WikiRepoError(f"git rev-parse failed: {_message(done)}")


def _unfinished_merge(repo: Path) -> list[str] | None:
    """None unless `repo` is in the middle of a merge or has unmerged files; then the files with
    a conflict, in git's order ([] when all were resolved but the merge is not committed)."""
    merging = _local(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    names = _git(repo, "diff", "--name-only", "-z", "--diff-filter=U",
                 extra_env=auth_env(None)).stdout.split("\0")
    files = [name for name in names if name]
    return files if merging or files else None


def _names(files: list[str]) -> str:
    return ", ".join(files) or "an unfinished merge"


def _conflict(repo: Path, branch: str, files: list[str]) -> WikiRepoError:
    return WikiRepoError(f"merging origin/{branch} failed (conflict in {_names(files)}); "
                         f"resolve it in {repo} by hand")


def _local(repo: Path, *args: str):
    """git `args` in `repo` with auth_env(None): a command that needs no token."""
    return _run(repo, *args, extra_env=auth_env(None))


def _message(done) -> str:
    """git's message of a failed command: its stderr, else its stdout."""
    return done.stderr.strip() or done.stdout.strip()
