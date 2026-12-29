"""The instance folder: one folder holds the config file and what the app keeps next to it (its database, secrets/,
logs/, app.json, app.lock). Without --config the app uses a folder of the user (default_home) and creates it with a
minimal config file; with --config the folder of that file is the instance, so the app and the command line can point
at the same one.

The same file, byte for byte, in Spine, Thalamus and Colliculus: a change goes to all three (Dr.Thimble's build_zip.py
compares them). What is an app's own stands in names.py beside it."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import re
import secrets
import stat
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .names import APP_NAME, CONFIG_NAME, DIR_NAME, FOLDERS, NOT_FOUND, PRIVATE, OwnPaths, minimal_config

# The lock of try_lock, chosen once: a lock of the first byte with msvcrt on Windows, flock on POSIX; _HELD is the
# error _lock_now raises when another holder has the lock.
if os.name == "nt":
    import msvcrt

    def _lock_now(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)  # msvcrt locks from the current position on
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

    def _unlock(fd: int) -> None:
        # Windows frees a lock of a closed file only some time later; unlocking frees it now.
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

    _HELD: type[OSError] = PermissionError
else:
    import fcntl

    def _lock_now(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

    _HELD = BlockingIOError

HEALTH_NONCE = re.compile(r"[0-9a-f]{32}")  # the challenge of GET /health: secrets.token_hex(16)


class InstanceError(Exception):
    """An instance the app cannot open; the message names the path."""


def default_home(
    *, platform: str = sys.platform, env: Mapping[str, str] = os.environ, user_home: Path | None = None
) -> Path:
    """The user's instance folder: below Application Support on macOS, in %LOCALAPPDATA% on Windows (not the roaming
    %APPDATA%, which may lie on a network share, where SQLite's WAL mode fails), in $XDG_DATA_HOME or ~/.local/share
    elsewhere. `user_home` defaults to the user's home folder."""
    if user_home is None:
        user_home = Path.home()
    if platform == "darwin":
        return user_home / "Library" / "Application Support" / DIR_NAME
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        return Path(local) / DIR_NAME if local else user_home / "AppData" / "Local" / DIR_NAME
    return Path(env.get("XDG_DATA_HOME") or user_home / ".local" / "share") / DIR_NAME


@dataclass(frozen=True)
class Instance(OwnPaths):
    home: Path  # the instance folder
    config_path: Path  # its config file

    @property
    def secrets_dir(self) -> Path:
        """Tokens and the app's secret, readable by the user alone (mode 0o700)."""
        return self.home / "secrets"

    @property
    def secret_path(self) -> Path:
        """The app's secret (load_or_create_secret)."""
        return self.secrets_dir / "app.secret"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def app_json(self) -> Path:
        """Where the running app notes its port and pid."""
        return self.home / "app.json"

    @property
    def app_lock(self) -> Path:
        """The file of try_lock. It is never deleted: deleting it while one start holds it would let the next start
        lock a new file beside it."""
        return self.home / "app.lock"

    @property
    def instance_id(self) -> str:
        """12 hex characters derived from the folder's resolved path: stable across starts, and different for two
        instances on one machine."""
        return hashlib.sha256(str(self.home.resolve()).encode()).hexdigest()[:12]


def locate_instance(config: str | None, *, home: Path | None = None) -> Instance:
    """The instance open_instance opens, with the same paths, but nothing is created: the file at `config` (~
    expanded, resolved) must exist (else an InstanceError, as with open_instance), and without `config` the folder
    `home` (by default default_home()) need not. `config` and `home` together are a ValueError."""
    if config is not None and home is not None:
        raise ValueError("an instance takes config or home, not both")
    if config is not None:
        try:
            config_path = Path(config).expanduser().resolve()
        except RuntimeError:  # a ~ that cannot be expanded
            raise InstanceError(
                f"{NOT_FOUND}{config!r}: the ~ cannot be expanded (no such user or no home folder)"
            ) from None
        if not config_path.is_file():
            raise InstanceError(f"{NOT_FOUND}{config_path}")
        return Instance(home=config_path.parent, config_path=config_path)
    home = home if home is not None else default_home()
    return Instance(home=home, config_path=home / CONFIG_NAME)


def open_instance(config: str | None, *, home: Path | None = None) -> Instance:
    """The instance of the config file at `config` (~ expanded, resolved), whose folder is the instance; a `config`
    that is no file is an InstanceError. Without `config`, the folder `home` (by default default_home()), created
    with its config file (names.minimal_config) unless it has one: an existing one is left as it is.
    Either way secrets/ and FOLDERS are created. `config` and `home` together are a ValueError.

    What is created is the user's alone (POSIX; on Windows the user's data folder is). In the app's own folder that also
    holds for what an earlier version created (_keep_private); in one the user chose with `config` it stays as it
    is."""
    instance = locate_instance(config, home=home)
    if config is None:
        instance.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        # "x" creates the file only if it is missing: a config file written meanwhile is never overwritten.
        with contextlib.suppress(FileExistsError), open(instance.config_path, "x", encoding="utf-8") as fh:
            fh.write(minimal_config(instance.home))
    for folder in ("secrets", *FOLDERS):
        (instance.home / folder).mkdir(mode=0o700, exist_ok=True)
    if config is None:
        _keep_private(instance)
    return instance


def _keep_private(instance: Instance) -> None:
    """Take the rights of other users of the computer from secrets/, FOLDERS and PRIVATE. Not from the instance folder
    itself: what else lies in it, such as a wiki, the user may share on purpose. A link and what cannot be changed (a
    file system without modes) stay as they are."""
    if os.name == "nt":
        return
    for name in ("secrets", *FOLDERS, *PRIVATE):
        for path in instance.home.glob(name):
            with contextlib.suppress(OSError):
                mode = path.lstat().st_mode
                if not stat.S_ISLNK(mode) and mode & 0o077:
                    path.chmod(mode & 0o700)


class InstanceLock:
    """The lock of one instance, held through an open file descriptor of its app.lock. release() unlocks and closes
    it; the end of the process releases it as well, also by a crash."""

    def __init__(self, fd: int) -> None:
        self._fd: int | None = fd

    def release(self) -> None:
        """Release the lock; a second call does nothing."""
        fd, self._fd = self._fd, None
        if fd is not None:
            try:
                _unlock(fd)
            finally:
                os.close(fd)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


def try_lock(instance: Instance) -> InstanceLock | None:
    """The lock of `instance`, without waiting: app.lock is opened (created with mode 0o600) and locked exclusively,
    with flock on POSIX and a lock of its first byte on Windows. None when another holder has it; a lock is held per
    open file, so a second try_lock in the same process is None as well. Any other OSError rises. The descriptor is
    not inheritable (os.open's default, PEP 446): a child process of the app does not keep the lock once the app
    ends."""
    fd = os.open(instance.app_lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _lock_now(fd)
    except _HELD:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return InstanceLock(fd)


def read_secret(instance: Instance) -> str | None:
    """The app's secret from secrets/app.secret, without surrounding whitespace; None while there is none (no start of
    the instance has made it yet: load_or_create_secret). What a start reads before it has the instance's lock, and
    `--quit` and `--url`, which never take it. An empty file is an InstanceError, since an empty secret
    would let anyone in, and so is one that is no UTF-8 text. Messages name the file, never the secret."""
    path = instance.secret_path
    try:
        secret = path.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        raise InstanceError(f"{path} is not UTF-8 text") from None
    except FileNotFoundError:
        return None
    if not secret:
        raise InstanceError(f"the app secret file {path} is empty; delete it to get a new one")
    return secret


def load_or_create_secret(instance: Instance) -> str:
    """The app's secret (read_secret), created when there is none: a new secrets.token_urlsafe(32), written to a draft
    of its own (mode 0o600 on POSIX) and linked into place, so that no reader sees it half written and it never
    overwrites a file. Called by the start that holds the instance's lock (try_lock), so no other start creates it
    meanwhile. A file that reads as missing yet blocks the link into place (a dangling symlink) is an InstanceError."""
    secret = read_secret(instance)
    if secret is not None:
        return secret
    path = instance.secret_path
    try:
        return _create_secret(path)
    except FileExistsError:
        raise InstanceError(
            f"the app secret file {path} cannot be read, yet it is there (a symlink to a missing file?); delete it to "
            "get a new one"
        ) from None


def _create_secret(path: Path) -> str:
    """A new secret, written to a draft beside `path` and hard linked to `path`; FileExistsError when `path` is there.
    The draft is removed either way, as far as it can be: on Windows a virus scanner may hold it open, and a draft
    left behind must not fail a start whose secret is in place."""
    secret = secrets.token_urlsafe(32)
    draft = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    fd = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secret + "\n")
        os.link(draft, path)
    finally:
        with contextlib.suppress(OSError):
            draft.unlink(missing_ok=True)
    return secret


def health_proof(secret: str, nonce: str) -> str:
    """The app's answer to the challenge `nonce` (HEALTH_NONCE) of GET /health: HMAC-SHA256 with the app's `secret`
    over "<APP_NAME> health <nonce>", as hex. It shows the launcher that the server on the port of app.json holds the
    instance's secret, without showing the secret; the instance id alone is no proof, anyone can compute it from the
    folder."""
    return hmac.new(secret.encode("utf-8"), f"{APP_NAME} health {nonce}".encode("ascii"), hashlib.sha256).hexdigest()
