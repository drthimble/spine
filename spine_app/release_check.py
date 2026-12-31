"""Whether there is a newer Dr.Thimble: the latest release as GitHub names it, asked at most once a
day (refresh, due) and kept in check.json below the instance's updates_dir, so a restart asks
nothing anew. What is compared is the build of the whole package, which sorts as text in the order
of time (newer). Only the build of a published package counts: a package built for development
carries a mark behind its number (Dr.Thimble's build_zip.py), and a release built later may hold
less than it does.

The request names neither the user nor the version installed. No address of the answer is ever
used: Release makes its own from the build. What this reads of a release is in Dr.Thimble's
docs/contract.md. No Flask here."""
from __future__ import annotations

import http.client
import json
import logging
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from spine.errtext import os_reason
from spine_app.config_edit import write_text_file

_REPOSITORY = "drthimble/drthimble"
LATEST_URL = f"https://api.github.com/repos/{_REPOSITORY}/releases/latest"
TIMEOUT = 10.0                      # seconds the request may take per connect and read
EVERY = timedelta(hours=24)
RETRY = timedelta(hours=1)          # after a check that failed
STATE_FILE = "check.json"
_MAX_ANSWER = 1024 * 1024           # bytes read of the answer
_MAX_NOTES = 500                    # characters kept of the release's text
# The build of a published package, whole (Dr.Thimble's docs/versions.md).
_BUILD = re.compile(r"[0-9]{2}[a-l][0-9]{2}[a-x][0-5][0-9]")
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
_ERRORS = ("unreachable", "answer")

logger = logging.getLogger(__name__)
# Held while a check runs. Only "Check now" waits for it (refresh).
_checking = threading.Lock()


class CheckError(Exception):
    """A check that failed: `kind` "unreachable" (no answer, or none with status 200) or "answer"
    (one that names no release of ours), `detail` the reason in English."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail = kind, detail


@dataclass(frozen=True)
class Release:
    """A published Dr.Thimble: its build, the first paragraph of its text (plain text, never to be
    shown as markup), and the SHA-256 (None: GitHub names none) and size in bytes of its zip."""
    build: str
    notes: str
    sha256: str | None = None
    size: int = 0

    @property
    def url(self) -> str:
        """The release's page."""
        return f"https://github.com/{_REPOSITORY}/releases/tag/build-{self.build}"

    @property
    def zip_url(self) -> str:
        return (f"https://github.com/{_REPOSITORY}/releases/download/build-{self.build}/"
                f"{_zip_name(self.build)}")


@dataclass(frozen=True)
class CheckState:
    """What is known: when the last check was (None: none yet), the latest release any check found,
    and why the last one failed (`error` a CheckError's kind; None when it did not)."""
    checked_at: datetime | None = None
    release: Release | None = None
    error: str | None = None
    detail: str = ""


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    """Follows a redirect to https alone."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise urllib.error.URLError("redirected to an address without https")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def is_published(build: str | None) -> bool:
    """Whether `build` is the build of a published package: not None, and no mark behind it."""
    return build is not None and _BUILD.fullmatch(build) is not None


def _zip_name(build: str) -> str:
    return f"DrThimble-{build}.zip"


def fetch_latest(urlopen: Callable | None = None) -> Release:
    """Ask GitHub for the latest release (never a draft or a pre-release); CheckError when that
    fails. `urlopen` takes the request and `timeout`, as urllib's does."""
    request = urllib.request.Request(LATEST_URL, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "drthimble"})
    try:
        urlopen = urlopen or urllib.request.build_opener(HttpsOnly).open
        with urlopen(request, timeout=TIMEOUT) as answer:
            body = answer.read(_MAX_ANSWER)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise CheckError("unreachable", f"HTTP {exc.code}") from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        raise CheckError("unreachable", os_reason(reason) if isinstance(reason, BaseException)
                         else str(reason)) from None
    except (OSError, http.client.HTTPException, ValueError) as exc:
        # A ValueError: a proxy in the environment, or a redirect, that is no address.
        raise CheckError("unreachable", os_reason(exc)) from None
    return parse_release(body)


def _sendable(text: str) -> str:
    """`text` without what UTF-8 cannot hold (half of a surrogate pair, which JSON may name): a
    page with it could not be sent."""
    return text.encode("utf-8", "replace").decode("utf-8")


def parse_release(body: bytes) -> Release:
    """The release in GitHub's answer `body`; CheckError when it is no JSON, its tag is no
    `build-<build>` or it has no zip of that build."""
    try:
        data = json.loads(body)
        build = data["tag_name"].removeprefix("build-")
        if data["tag_name"] != f"build-{build}" or not is_published(build):
            raise ValueError("tag_name")
        asset = next(a for a in data["assets"] if a["name"] == _zip_name(build))
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration, RecursionError):
        raise CheckError("answer") from None
    digest, size, text = asset.get("digest"), asset.get("size"), data.get("body")
    match = _DIGEST.fullmatch(digest) if isinstance(digest, str) else None
    notes = "\n".join(text.splitlines()).strip().split("\n\n")[0] if isinstance(text, str) else ""
    return Release(build, _sendable(notes[:_MAX_NOTES]), match and match.group(1),
                   size if isinstance(size, int) else 0)


def read_state(folder: Path) -> CheckState:
    """What check.json in `folder` keeps; an empty CheckState when it is missing or broken."""
    try:
        data = json.loads((folder / STATE_FILE).read_text(encoding="utf-8"))
        checked_at = datetime.fromisoformat(data["checked_at"])
        build, error = data.get("build"), data.get("error")
        if checked_at.tzinfo is None or error not in (None, *_ERRORS):
            return CheckState()
        release = None
        if build is not None:
            if not is_published(build):
                return CheckState()
            if not isinstance(data["size"], int):
                return CheckState()
            release = Release(build, _sendable(str(data["notes"])), data["sha256"], data["size"])
        return CheckState(checked_at, release, error, _sendable(str(data.get("detail", ""))))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return CheckState()


def _write_state(folder: Path, state: CheckState) -> None:
    """Keep `state`; a failure goes into the log: the check itself has worked."""
    release = state.release
    data = {"checked_at": state.checked_at.isoformat(), "error": state.error,
            "detail": state.detail}
    if release is not None:
        data |= {"build": release.build, "notes": release.notes, "sha256": release.sha256,
                 "size": release.size}
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_text_file(folder / STATE_FILE, json.dumps(data, indent=2) + "\n")
    except OSError as exc:
        logger.warning("cannot write %s: %s", folder / STATE_FILE, os_reason(exc))


def due(state: CheckState, now: datetime) -> bool:
    """Whether it is time to ask again: EVERY after the last check, RETRY after one that failed;
    also when the last one lies in the future (the clock was set back)."""
    if state.checked_at is None or state.checked_at > now:
        return True
    return now - state.checked_at >= (EVERY if state.error is None else RETRY)


def newer(state: CheckState, build: str | None) -> Release | None:
    """The known release when it is newer than the installed `build`, a published one."""
    if state.release is None or not is_published(build) or state.release.build <= build:
        return None
    return state.release


def refresh(folder: Path, *, force: bool = False, now: datetime | None = None,
            fetch: Callable[[], Release] = fetch_latest) -> CheckState:
    """What is known after a check, made only when one is due (always with `force`) and kept in
    `folder`. One that fails keeps the release known before.

    Never two at once, and as few as possible waiting: each caller holds one of the server's few
    threads. While one runs, another caller gets what is known before it; with `force` it waits
    and takes that one's result, so impatient clicks ask once."""
    if not _checking.acquire(blocking=False):
        if force:
            with _checking:
                pass
        return read_state(folder)
    try:
        state = read_state(folder)
        now = now or datetime.now(UTC)
        if not force and not due(state, now):
            return state
        try:
            state = CheckState(now, fetch())
        except CheckError as exc:
            logger.info("no answer about new versions: %s", exc)
            state = CheckState(now, state.release, exc.kind, exc.detail)
        _write_state(folder, state)
        return state
    finally:
        _checking.release()
