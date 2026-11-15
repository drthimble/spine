# spine_app/settings.py
"""The app's own settings: the [app] table of spine.toml. The core only checks that [app] is a
table (spine.config); read_app_settings is the one place that checks its keys, so a key written
below [app] by mistake (TOML puts a later top-level key into that table) is an error, not a silent
default."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 47117
DEFAULT_ENRICH_BATCH = 25
_APP_KEYS = frozenset({"port", "enrich_batch"})


class AppSettingsError(Exception):
    """A spine.toml whose [app] table the app cannot use; the message names what is wrong."""


@dataclass(frozen=True)
class AppSettings:
    port: int = DEFAULT_PORT        # the port on 127.0.0.1 the app prefers
    # chats one portion of "Jetzt aktualisieren" enriches (`spine run --enrich --limit N`)
    enrich_batch: int = DEFAULT_ENRICH_BATCH


def read_app_settings(config_path: Path) -> AppSettings:
    """The [app] table of the spine.toml at `config_path`; the defaults when the file or the
    table is missing. A file that is no UTF-8 text, malformed TOML, an [app] that is no table, an
    unknown key, a port that is no integer from 1024 to 65535, or an enrich_batch that is no
    integer of at least 1 is an AppSettingsError."""
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return AppSettings()
    except UnicodeDecodeError:
        raise AppSettingsError(f"{config_path} is not UTF-8 text") from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise AppSettingsError(f"{config_path}: {exc}") from exc
    app = data.get("app", {})
    if not isinstance(app, dict):
        raise AppSettingsError("[app] must be a table")
    unknown = set(app) - _APP_KEYS
    if unknown:
        raise AppSettingsError(f"[app]: unknown key(s): {', '.join(sorted(unknown))}; "
                               f"valid: {', '.join(sorted(_APP_KEYS))}")
    port = app.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        raise AppSettingsError("[app] port must be an integer from 1024 to 65535")
    batch = app.get("enrich_batch", DEFAULT_ENRICH_BATCH)
    if isinstance(batch, bool) or not isinstance(batch, int) or batch < 1:
        raise AppSettingsError("[app] enrich_batch must be a positive integer")
    return AppSettings(port=port, enrich_batch=batch)
