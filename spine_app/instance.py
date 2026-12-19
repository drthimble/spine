# spine_app/instance.py
"""The instance folder: one folder holds a spine.toml and what the app keeps next to it (spine.db,
secrets/, logs/, app.json, app.lock). Without --config the app uses a folder of the user
(default_home) and creates it with a minimal spine.toml; with --config the folder of that
spine.toml is the instance, so the app and the CLI can point at the same one."""
# Counterpart: Thalamus' src/thalamus/app/instance.py.
# The same pattern, adapted to each side: a change to what both share goes to both.
from __future__ import annotations

import contextlib
import glob
import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from spine.backup import COPY_SUFFIX, SIDE_FILES, UNPACKED_PREFIX, UNPACKED_SUFFIX
from spine.config import NO_HOME
from spine_app.queries.ssot import load_checked

# The lock of try_lock, chosen once: a lock of the first byte with msvcrt on Windows, flock on
# POSIX; _HELD is the error _lock_now raises when another holder has the lock.
if os.name == "nt":
    import msvcrt

    def _lock_now(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)    # msvcrt locks from the current position on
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

DIR_NAME = "spine"          # the instance folder's name, until the app has a name of its own
MINIMAL_CONFIG = ('# spine.toml of this instance, created by spine-app; its settings page\n'
                  '# edits this file and keeps your comments.\n'
                  'db = "spine.db"\n')
HEALTH_NONCE = re.compile(r"[0-9a-f]{32}")  # the challenge of GET /health: secrets.token_hex(16)

log = logging.getLogger(__name__)


class InstanceError(Exception):
    """An instance the app cannot open; the message names the path."""


def default_home(*, platform: str = sys.platform, env: Mapping[str, str] = os.environ,
                 user_home: Path | None = None) -> Path:
    """The user's instance folder: below Application Support on macOS, in %LOCALAPPDATA% on
    Windows (not the roaming %APPDATA%, which may lie on a network share, where SQLite's WAL mode
    fails), in $XDG_DATA_HOME or ~/.local/share elsewhere. `user_home` defaults to the user's
    home folder."""
    if user_home is None:
        user_home = Path.home()
    if platform == "darwin":
        return user_home / "Library" / "Application Support" / DIR_NAME
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        return Path(local) / DIR_NAME if local else user_home / "AppData" / "Local" / DIR_NAME
    return Path(env.get("XDG_DATA_HOME") or user_home / ".local" / "share") / DIR_NAME


@dataclass(frozen=True)
class Instance:
    home: Path              # the instance folder
    config_path: Path       # its spine.toml

    @property
    def secrets_dir(self) -> Path:
        return self.home / "secrets"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def app_json(self) -> Path:
        """Where the running app notes its port and pid."""
        return self.home / "app.json"

    @property
    def backup_dir(self) -> Path:
        """Where `spine backup` writes the download of the settings' Backup card, a zip of its
        own per request (with the database copied beside it while it is made)."""
        return self.home / "backup-tmp"

    @property
    def restore_dir(self) -> Path:
        """Where the card's "Restore" keeps the uploaded backup zip (web.settings.data's
        RESTORE_FILE) until its job ran."""
        return self.home / "restore"

    @property
    def app_lock(self) -> Path:
        """The file of try_lock. It is never deleted: deleting it while one start holds it would
        let the next start lock a new file beside it."""
        return self.home / "app.lock"

    @property
    def instance_id(self) -> str:
        """12 hex characters derived from the folder's resolved path: stable across starts, and
        different for two instances on one machine."""
        return hashlib.sha256(str(self.home.resolve()).encode()).hexdigest()[:12]


def locate_instance(config: str | None, *, home: Path | None = None) -> Instance:
    """The instance open_instance opens, with the same paths, but nothing is created: the
    spine.toml at `config` (~ expanded, resolved) must exist (else an InstanceError, as with
    open_instance), and without `config` the folder `home` (by default default_home()) need not.
    `config` and `home` together are a ValueError."""
    if config is not None and home is not None:
        raise ValueError("an instance takes config or home, not both")
    if config is not None:
        try:
            config_path = Path(config).expanduser().resolve()
        except RuntimeError:                    # a ~ that cannot be expanded
            raise InstanceError(f"no spine.toml at {config!r}: {NO_HOME}") from None
        if not config_path.is_file():
            raise InstanceError(f"no spine.toml at {config_path}")
        return Instance(home=config_path.parent, config_path=config_path)
    home = home if home is not None else default_home()
    return Instance(home=home, config_path=home / "spine.toml")


def open_instance(config: str | None, *, home: Path | None = None) -> Instance:
    """The instance of the spine.toml at `config` (~ expanded, resolved), whose folder is the
    instance; a `config` that is no file is an InstanceError. Without `config`, the folder `home`
    (by default default_home()), created with a spine.toml holding MINIMAL_CONFIG unless it has
    one: an existing spine.toml is left as it is. Either way secrets/ (mode 0o700 when created)
    and logs/ are created. `config` and `home` together are a ValueError."""
    instance = locate_instance(config, home=home)
    if config is None:
        instance.home.mkdir(parents=True, exist_ok=True)
        try:
            with open(instance.config_path, "x", encoding="utf-8") as fh:
                fh.write(MINIMAL_CONFIG)
        except FileExistsError:
            pass
    instance.secrets_dir.mkdir(mode=0o700, exist_ok=True)
    instance.logs_dir.mkdir(exist_ok=True)
    return instance


class InstanceLock:
    """The lock of one instance, held through an open file descriptor of its app.lock. release()
    unlocks and closes it; the end of the process releases it as well, also by a crash."""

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

    def __exit__(self, *exc_info) -> None:
        self.release()


def try_lock(instance: Instance) -> InstanceLock | None:
    """The lock of `instance`, without waiting: app.lock is opened (created with mode 0o600) and
    locked exclusively, with flock on POSIX and a lock of its first byte on Windows. None when
    another holder has it; a lock is held per open file, so a second try_lock in the same process
    is None as well. Any other OSError rises. The descriptor is not inheritable (os.open's
    default, PEP 446): a child process of the app does not keep the lock once the app ends."""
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
    """The app's secret from secrets/app.secret, without surrounding whitespace; None while there
    is none (no start of the instance has made it yet: load_or_create_secret). What a start reads
    before it has the instance's lock, and `spine-app --quit` and `--url`, which never take it. An
    empty file is an InstanceError, since an empty secret would let anyone in, and so is one that
    is no UTF-8 text. Messages name the file, never the secret."""
    path = instance.secrets_dir / "app.secret"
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
    """The app's secret (read_secret), created when there is none: a new
    secrets.token_urlsafe(32), written to a draft of its own (mode 0o600 on POSIX) and linked into
    place, so that no reader sees it half written and it never overwrites a file. Called by the
    start that holds the instance's lock (try_lock), so no other start creates it meanwhile. A
    file that reads as missing yet blocks the link into place (a dangling symlink) is an
    InstanceError."""
    secret = read_secret(instance)
    if secret is not None:
        return secret
    path = instance.secrets_dir / "app.secret"
    try:
        return _create_secret(path)
    except FileExistsError:
        raise InstanceError(f"the app secret file {path} cannot be read, yet it is there (a "
                            "symlink to a missing file?); delete it to get a new one") from None


def _create_secret(path: Path) -> str:
    """A new secret, written to a draft beside `path` and hard linked to `path`; FileExistsError
    when `path` is there. The draft is removed either way, as far as it can be: on Windows a
    virus scanner may hold it open, and a draft left behind must not fail a start whose secret
    is in place."""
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
    """The app's answer to the challenge `nonce` (HEALTH_NONCE) of GET /health: HMAC-SHA256 with
    the app's `secret` over "spine-app health <nonce>", as hex. It shows the launcher that the
    server on the port of app.json holds the instance's secret, without showing the secret; the
    instance id alone is no proof, anyone can compute it from the folder."""
    return hmac.new(secret.encode("utf-8"), b"spine-app health " + nonce.encode("ascii"),
                    hashlib.sha256).hexdigest()


def remove_ssot_copies(instance: Instance) -> None:
    """Remove the backup_dir and the restore_dir of `instance` with whatever is left in them: an
    app that ended mid-download keeps its copy of the SSOT in backup_dir; an upload neither
    confirmed nor cancelled (a confirmation refused while a job ran, say) or one its restore job
    could not remove stays in restore_dir; either would hold chats deleted since. Then
    what a restore that died (a crash, a power cut) left beside the SSOT of the instance's
    spine.toml: its copy of the backup `<db>.restore-tmp` with that file's -wal, -shm and
    -journal (spine.backup.restore_database, COPY_SUFFIX), and the database it unpacked from the
    backup zip (`.<db-name>.restore-zip.<random>.tmp`, spine.backup_run, UNPACKED_PREFIX and
    UNPACKED_SUFFIX of spine.backup), each with chats deleted since; a
    spine.toml the core rejects names no SSOT and is passed over. Called as the app starts, when
    no download, upload or job can be in flight; a folder or file that cannot be removed is
    logged, never a reason not to start."""
    for folder in (instance.backup_dir, instance.restore_dir):
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.error("cannot remove the copies of the SSOT in %s: %s", folder, exc)
    cfg, _ = load_checked(instance.config_path)
    if cfg is None:
        return
    db = Path(cfg.db)
    try:
        for side in ("", *SIDE_FILES):
            Path(f"{db}{COPY_SUFFIX}{side}").unlink(missing_ok=True)
        for unpacked in db.parent.glob(
                f".{glob.escape(db.name)}{UNPACKED_PREFIX}*{UNPACKED_SUFFIX}"):
            unpacked.unlink(missing_ok=True)
    except OSError as exc:
        log.error("cannot remove what a restore left beside %s: %s", cfg.db, exc)
