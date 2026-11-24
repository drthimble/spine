"""How spine runs git for a wiki (v2-wiki-team-app-design §5.5, §5.5.4): every command, local or
not, goes through `run` with one hardened environment (auth_env), and a failure that is not
handled on the spot is `git <command> failed: <git's message>` (`output`, `error`). One environment
for all, so a commit sees the same identity, locale and configuration as the merge before it, and
spine matches git's English messages wherever it runs. The token reaches git only as an entry of
that environment (an `http.extraHeader`), never in a URL, a command line or `.git/config`, and no
message holds it."""
from __future__ import annotations

import base64
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

# git over http(s) gives up once less than LOW_SPEED_LIMIT bytes a second came for
# LOW_SPEED_TIME seconds (a forge that accepts the connection and never answers); ssh after
# SSH_OPTIONS' timeouts. A module constant, so a test can wait less.
LOW_SPEED_LIMIT = 1000
LOW_SPEED_TIME = 60
SSH_OPTIONS = ("-o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 "
               "-o ServerAliveCountMax=4")

# Variables removed from git's environment: those that would point it at another repo, work tree
# or index than `-C <repo>`, and those that change how it reads pathspecs (literal would take
# `:(glob)chats/**/*.md` as a file name and never commit a chat file).
IGNORED_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_LITERAL_PATHSPECS",
               "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS")

# Inherited configuration left out of a command that carries the token, as it could send the
# token elsewhere, another header with it, or hand it to a credential helper: git takes a
# URL-scoped key (`http.<url>.followRedirects`) over spine's plain one, and reads
# GIT_CONFIG_PARAMETERS (what `git -c` hands down to an alias or a hook) after the GIT_CONFIG_*
# entries. TOKEN_SECTIONS are the sections of the GIT_CONFIG_* entries left out; include and
# includeIf because an included file could carry any of the others.
TOKEN_SECTIONS = ("http.", "credential.", "url.", "include.", "includeif.")
TOKEN_IGNORED_ENV = ("GIT_CONFIG_PARAMETERS",)


@dataclass(frozen=True)
class Author:
    """Who spine's commits name as their author: spine.toml's top-level `author` and
    `author_email` (author_of), self-declared, never checked. With a shared forge token the
    forge shows the token's owner as the pusher; the commits still name the person. The
    committer stays the machine's git identity. Each part reaches git only as the value of an
    environment variable of that one command (GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL; `env`), never
    as an argument, so it can carry no git option; a part that is None leaves git's own."""
    name: str | None
    email: str | None

    def env(self) -> dict[str, str]:
        """The environment entries that make git take this author."""
        entries = {"GIT_AUTHOR_NAME": self.name, "GIT_AUTHOR_EMAIL": self.email}
        return {key: value for key, value in entries.items() if value is not None}


def author_of(name: str | None, email: str | None) -> Author | None:
    """The Author of spine.toml's `author` (`name`) and `author_email` (`email`); None without
    either, so git's own identity is the author as it is the committer."""
    if name is None and email is None:
        return None
    return Author(name, email)


class WikiRepoError(Exception):
    """Raised on a wiki repo path that is not the top of a git work tree, a missing git, or a
    git command that failed; the message says which."""


def auth_env(token: str | None) -> dict[str, str]:
    """The environment entries for spine's git commands:
    - no prompt: none on the terminal, no askpass program (an empty GIT_ASKPASS also hides
      core.askPass and SSH_ASKPASS, which IDE terminals set), ssh in batch mode with timeouts
      (SSH_OPTIONS; unless the user set his own GIT_SSH_COMMAND);
    - English messages (the C locale), which spine matches on;
    - a trace (GIT_TRACE_CURL) shows no Authorization header, whatever GIT_TRACE_REDACT says;
    - as command-scope configuration, after the GIT_CONFIG_* entries of the environment
      (_inherited_config: they stay in force, like a safe.directory or user.name set that way,
      except, with `token`, those of TOKEN_SECTIONS): spine's come last, so they win over an
      inherited entry of the same key and its empty values reset the lists (a URL-scoped key of
      a config file, `http.<url>.extraHeader`, still wins over spine's plain one); with
      `token`, the header `Authorization: Basic base64("spine:" + token)` as the only extra
      header and no credential helper (a helper's stale password, the keychain's, never stands
      in for a wrong token);
      always, no redirects (git would take the new host for the remote and send it the header
      with its next request) and the low-speed limit (LOW_SPEED_LIMIT, LOW_SPEED_TIME), so a
      stalled forge fails the command instead of hanging the run."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "GIT_TRACE_REDACT": "1",
           "LC_ALL": "C", "LANGUAGE": "C"}
    if "GIT_SSH_COMMAND" not in os.environ:
        env["GIT_SSH_COMMAND"] = f"ssh {SSH_OPTIONS}"
    config = _inherited_config(token)
    if token is not None:
        basic = base64.b64encode(f"spine:{token}".encode("utf-8")).decode("ascii")
        config += [("http.extraHeader", ""),
                   ("http.extraHeader", f"Authorization: Basic {basic}"),
                   ("credential.helper", "")]
    config += [("http.followRedirects", "false"),
               ("http.lowSpeedLimit", str(LOW_SPEED_LIMIT)),
               ("http.lowSpeedTime", str(LOW_SPEED_TIME))]
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for index, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = value
    return env


def _inherited_config(token: str | None) -> list[tuple[str, str]]:
    """The GIT_CONFIG_* entries of the environment as (key, value), in their order
    (GIT_CONFIG_COUNT; unset or empty is none, as for git); with `token`, without those of
    TOKEN_SECTIONS (a section's name in any case, as git reads it). Raises WikiRepoError on a
    count that is not one, or an entry of it that is missing, which git refuses as well."""
    count = os.environ.get("GIT_CONFIG_COUNT", "")
    if not count:
        return []
    if not (count.isascii() and count.isdigit()):
        raise WikiRepoError(f"GIT_CONFIG_COUNT in the environment is not a count: {count!r}")
    entries = []
    for index in range(int(count)):
        key, value = (os.environ.get(f"GIT_CONFIG_{part}_{index}")
                      for part in ("KEY", "VALUE"))
        if key is None or value is None:
            name = f"GIT_CONFIG_{'KEY' if key is None else 'VALUE'}_{index}"
            raise WikiRepoError(f"{name} is missing in the environment (GIT_CONFIG_COUNT is "
                                f"{count})")
        if token is None or not key.lower().startswith(TOKEN_SECTIONS):
            entries.append((key, value))
    return entries


def run(repo: str | Path, *args: str, token: str | None = None,
        author: Author | None = None) -> subprocess.CompletedProcess:
    """git `args` in `repo` (`git -C <repo>`), its exit code left to the caller: without the
    variables of IGNORED_ENV (with `token`, of TOKEN_IGNORED_ENV too) and the GIT_CONFIG_*
    entries of the environment, with auth_env(`token`), which carries those it keeps, and with
    `author`'s entries (Author.env; for a command that commits). Raises
    WikiRepoError when there is no git on PATH. Its output is decoded as UTF-8, a byte that is
    not UTF-8 (a file name from Linux) replaced by U+FFFD: spine reads names and messages from
    it, and a chat file's earlier text (`git show`, versions.chat_versions), which spine writes
    as UTF-8."""
    ignored = IGNORED_ENV if token is None else IGNORED_ENV + TOKEN_IGNORED_ENV
    env = {key: value for key, value in os.environ.items()
           if key not in ignored and not key.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
    env.update(auth_env(token))
    if author is not None:
        env.update(author.env())
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                              encoding="utf-8", errors="replace", env=env)
    except FileNotFoundError:
        raise WikiRepoError(
            "git not found on PATH (the wiki needs the git command line)") from None


def output(repo: str | Path, *args: str, token: str | None = None,
           author: Author | None = None) -> str:
    """git `args` in `repo` as `run` runs them: its stdout, or `error` when it fails."""
    done = run(repo, *args, token=token, author=author)
    if done.returncode != 0:
        raise error(done)
    return done.stdout


def error(done: subprocess.CompletedProcess) -> WikiRepoError:
    """The error of the failed command `done` (as `run` returned it): `git <command> failed:
    <message>`."""
    return WikiRepoError(f"git {done.args[3]} failed: {message(done)}")


def message(done: subprocess.CompletedProcess) -> str:
    """git's message of a failed command: its stderr, else its stdout (a hook may print there)."""
    return done.stderr.strip() or done.stdout.strip()
