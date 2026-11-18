"""The app's own settings: the [app] table of spine.toml. The core only checks that [app] is a
table (spine.config); app_settings_of is the one place that checks its keys, so a key written
below [app] by mistake (TOML puts a later top-level key into that table) is an error, not a silent
default. A broken spine.toml does not stop the app: it starts with the defaults and shows the
error, so the file can be repaired with the app running."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from spine.errtext import os_reason

DEFAULT_PORT = 47117
DEFAULT_ENRICH_BATCH = 25
# The largest enrich_batch: a portion is one run of the CLI; a larger one is a typo.
MAX_ENRICH_BATCH = 10000
_APP_KEYS = frozenset({"port", "enrich_batch"})


@dataclass(frozen=True)
class AppSettings:
    port: int = DEFAULT_PORT        # the port on 127.0.0.1 the app prefers
    # chats one portion of "Jetzt aktualisieren" enriches (`spine run --enrich --limit N`)
    enrich_batch: int = DEFAULT_ENRICH_BATCH
    error: str | None = None        # why the defaults stand in for the file's [app], if they do


def read_app_settings(config_path: Path) -> AppSettings:
    """The [app] table of the spine.toml at `config_path`; the defaults when the file or the
    table is missing. A file that cannot be read or is no UTF-8 text, malformed TOML, or an [app]
    app_settings_of refuses gives the defaults with `error` saying so (never a value of the file:
    it may hold a secret written by hand)."""
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return AppSettings()
    except UnicodeDecodeError:
        return AppSettings(error=f"{config_path} is not UTF-8 text")
    except OSError as exc:                  # no permission, a folder, an I/O error
        return AppSettings(error=f"cannot read {config_path}: {os_reason(exc)}")
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return AppSettings(error=f"{config_path}: {exc}")
    return app_settings_of(data)


def app_settings_of(data: dict) -> AppSettings:
    """The [app] table of `data`, a spine.toml as tomllib read it (for a caller that has read
    the file already); the defaults without one. An [app] that is no table, an unknown key, a
    port that is no integer from 1024 to 65535, or an enrich_batch that is no integer from 1 to
    MAX_ENRICH_BATCH gives the defaults with `error` saying so."""
    app = data.get("app", {})
    if not isinstance(app, dict):
        return AppSettings(error="[app] must be a table")
    unknown = set(app) - _APP_KEYS
    if unknown:
        return AppSettings(error=f"[app]: unknown key(s): {', '.join(sorted(unknown))}; "
                                 f"valid: {', '.join(sorted(_APP_KEYS))}")
    port = app.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        return AppSettings(error="[app] port must be an integer from 1024 to 65535")
    batch = app.get("enrich_batch", DEFAULT_ENRICH_BATCH)
    if isinstance(batch, bool) or not isinstance(batch, int) or not 1 <= batch <= MAX_ENRICH_BATCH:
        return AppSettings(
            error=f"[app] enrich_batch must be a positive integer up to {MAX_ENRICH_BATCH}")
    return AppSettings(port=port, enrich_batch=batch)
