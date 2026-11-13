"""Shared fixtures for the wiki tests."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from spine.wiki.topics import ChatRecord


def record(chat_id: str, chat_date: str, *labels: str, content_fp: str = "") -> ChatRecord:
    """A chat as the wiki reads it back from its chat file: `labels` are its raw topic labels in
    their order, the title is the chat id. The path is `chats/<year>/<name>.md`, the name the
    chat id with `:` made `-`, cut to 20 characters. For an id of lowercase letters, digits, `-`
    and `:` that starts with a letter or digit (all tests use such ids, like `c:1`), that is a
    chat file whose ref fits `pagefile.REF` (`2026/c-1`)."""
    return ChatRecord(chat_id=chat_id,
                      path=f"chats/{chat_date[:4]}/{chat_id.replace(':', '-')[:20]}.md",
                      title=chat_id, chat_date=chat_date, labels=labels, content_fp=content_fp)


def git(repo, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run git in `repo` for a test, with GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE removed from
    the environment (a test may set them to check that the wiki ignores them)."""
    env = {key: value for key, value in os.environ.items()
           if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          env=env, check=check)


def init_repo(path) -> Path:
    """A fresh git work tree at `path` (created if missing) with a local user name and email, so
    a commit does not depend on the global git configuration; commit signing is off."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "user.name", "Spine Test")
    git(path, "config", "user.email", "spine-test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    return path


def commits(repo) -> list[str]:
    """The subjects of the commits of `repo`, newest first; [] without a commit."""
    done = git(repo, "log", "--format=%s", check=False)
    return done.stdout.splitlines() if done.returncode == 0 else []


def committed_files(repo, rev: str = "HEAD") -> list[str]:
    """The paths the commit `rev` touched, sorted."""
    return sorted(git(repo, "show", "--name-only", "--format=", rev).stdout.split())


def page_reply(topic: str, *refs: str, overview: str = "") -> str:
    """A valid page answer for `topic` (as the LLM sends it) that cites each of `refs`, which
    must be the chats of the call and the sources already on the page."""
    return json.dumps({
        "title": f"Page {topic}", "description": f"About {topic}.",
        "overview": " ".join([overview, *(f"[{ref}]" for ref in refs)]).strip(),
        "state": [{"text": f"Fact {ref}", "sources": [ref]} for ref in refs],
        "sections": [], "decisions": [], "rejected": [], "history": []})
