# spine_app/instance.py
"""The instance folder: one folder holds a spine.toml and what the app keeps next to it (spine.db,
secrets/, logs/, app.json). Without --config the app uses a folder of the user (default_home) and
creates it with a minimal spine.toml; with --config the folder of that spine.toml is the
instance, so the app and the CLI can point at the same one."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DIR_NAME = "spine"          # the instance folder's name, until the app has a name of its own
MINIMAL_CONFIG = ('# spine.toml of this instance, created by spine-app; see spine.toml.example.\n'
                  'db = "spine.db"\n')
HEALTH_NONCE = re.compile(r"[0-9a-f]{32}")  # the challenge of GET /health: secrets.token_hex(16)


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
    def instance_id(self) -> str:
        """12 hex characters derived from the folder's resolved path: stable across starts, and
        different for two instances on one machine."""
        return hashlib.sha256(str(self.home.resolve()).encode()).hexdigest()[:12]


def open_instance(config: str | None, *, home: Path | None = None) -> Instance:
    """The instance of the spine.toml at `config` (~ expanded, resolved), whose folder is the
    instance; a `config` that is no file is an InstanceError. Without `config`, the folder `home`
    (by default default_home()), created with a spine.toml holding MINIMAL_CONFIG unless it has
    one: an existing spine.toml is left as it is. Either way secrets/ (mode 0o700 when created)
    and logs/ are created. `config` and `home` together are a ValueError."""
    if config is not None and home is not None:
        raise ValueError("open_instance takes config or home, not both")
    if config is not None:
        config_path = Path(config).expanduser().resolve()
        if not config_path.is_file():
            raise InstanceError(f"no spine.toml at {config_path}")
        instance = Instance(home=config_path.parent, config_path=config_path)
    else:
        home = home if home is not None else default_home()
        home.mkdir(parents=True, exist_ok=True)
        instance = Instance(home=home, config_path=home / "spine.toml")
        try:
            with open(instance.config_path, "x", encoding="utf-8") as fh:
                fh.write(MINIMAL_CONFIG)
        except FileExistsError:
            pass
    instance.secrets_dir.mkdir(mode=0o700, exist_ok=True)
    instance.logs_dir.mkdir(exist_ok=True)
    return instance


def load_or_create_secret(instance: Instance) -> str:
    """The app's secret from secrets/app.secret, without surrounding whitespace. A missing file is
    created (O_EXCL, never overwriting one that appeared meanwhile; mode 0o600 on POSIX) with a
    new secrets.token_urlsafe(32). An empty file is an InstanceError, since an empty secret would
    let anyone in, and so is one that is no UTF-8 text. Messages name the file, never the
    secret."""
    path = instance.secrets_dir / "app.secret"
    try:
        secret = path.read_text(encoding="utf-8").strip()
    except UnicodeDecodeError:
        raise InstanceError(f"{path} is not UTF-8 text") from None
    except FileNotFoundError:
        secret = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(secret + "\n")
        return secret
    if not secret:
        raise InstanceError(f"the app secret file {path} is empty; delete it to get a new one")
    return secret


def health_proof(secret: str, nonce: str) -> str:
    """The app's answer to the challenge `nonce` (HEALTH_NONCE) of GET /health: HMAC-SHA256 with
    the app's `secret` over "spine-app health <nonce>", as hex. It shows the launcher that the
    server on the port of app.json holds the instance's secret, without showing the secret; the
    instance id alone is no proof, anyone can compute it from the folder."""
    return hmac.new(secret.encode("utf-8"), b"spine-app health " + nonce.encode("ascii"),
                    hashlib.sha256).hexdigest()
