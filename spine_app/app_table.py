"""The app's own settings: the [app] table of spine.toml. The core only checks that [app] is a
table (spine.config); app_settings_of is the one place that checks its keys, so a key written
below [app] by mistake (TOML puts a later top-level key into that table) is an error, not a silent
default. A broken spine.toml does not stop the app: it starts with the defaults and shows the
error, so the file can be repaired with the app running.

One key is left out of spine.toml.example, the docs and every message listing [app]'s keys, so
that only who knows of it sets it: `unlock`, the hidden options the app offers too (UNLOCKS). Hidden
is all it is, not a lock: a hidden option still works where it is set, by hand or before it was
hidden. "unsupported" offers what works but is kept up by nobody (formats that may break with
their provider at any time), "experimental" what is not done yet."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from spine.errtext import os_reason
from spine.messages import Message, coded_text
from spine_app.i18n import KeyedText

DEFAULT_PORT = 47117
DEFAULT_ENRICH_BATCH = 25
# The largest enrich_batch: one click of "Update now" is one run of the CLI; a larger one is a
# typo.
MAX_ENRICH_BATCH = 10000
# The earlier versions of a summary a chat's page lists at most (its git history holds the rest).
DEFAULT_SUMMARY_VERSIONS = 10
MAX_SUMMARY_VERSIONS = 100
# The hidden options `unlock` may name, each a list of what it offers (unsupported_formats).
UNLOCKS = ("unsupported", "experimental")
# The keys a message about an unknown key names as valid: never `unlock`.
_SHOWN_APP_KEYS = frozenset({"port", "enrich_batch", "summary_versions", "thalamus",
                             "colliculus", "update_check"})
_APP_KEYS = _SHOWN_APP_KEYS | {"unlock"}


@dataclass(frozen=True)
class AppSettings:
    port: int = DEFAULT_PORT        # the port on 127.0.0.1 the app prefers
    # chats one click of "Update now" enriches (`spine run --enrich --limit N`)
    enrich_batch: int = DEFAULT_ENRICH_BATCH
    # the earlier versions of a summary a chat's page lists at most
    summary_versions: int = DEFAULT_SUMMARY_VERSIONS
    # whether the app starts these companion apps (spine_app.companions) with itself
    thalamus: bool = False
    colliculus: bool = False
    # whether the app looks for a newer Dr.Thimble (spine_app.release_check)
    update_check: bool = True
    # the hidden options the app offers too (UNLOCKS); none unless named
    unlock: frozenset[str] = frozenset()
    # Why the defaults stand in for the file's [app], if they do: English, holding the core's
    # coded message (CodedText) or the app's catalog key (KeyedText), so a page shows it in its
    # language (spine_app.web.language.core_text).
    error: str | None = None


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
        return _refused("config.not_utf8", path=config_path)
    except OSError as exc:                  # no permission, a folder, an I/O error
        return _refused("config.unreadable", path=config_path, why=os_reason(exc))
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return _refused("config.invalid_toml", path=config_path, why=exc)
    return app_settings_of(data)


def _refused(code: str, **params) -> AppSettings:
    """The defaults with the core's coded message `code` (one the core says the same way about
    spine.toml) as the error."""
    return AppSettings(error=coded_text(Message(code, params)))


def app_settings_of(data: dict) -> AppSettings:
    """The [app] table of `data`, a spine.toml as tomllib read it (for a caller that has read
    the file already); the defaults without one. An [app] that is no table, an unknown key, a
    port that is no integer from 1024 to 65535, an enrich_batch that is no integer from 1 to
    MAX_ENRICH_BATCH, a summary_versions that is no integer from 1 to MAX_SUMMARY_VERSIONS, a
    thalamus, colliculus or update_check that is no bool, or an unlock that is no list of UNLOCKS gives the
    defaults with `error` saying so."""
    app = data.get("app", {})
    if not isinstance(app, dict):
        return _refused("config.app_not_table")
    unknown = set(app) - _APP_KEYS
    if unknown:
        return _refused("config.unknown_keys", where="[app]:", keys=", ".join(sorted(unknown)),
                        valid=", ".join(sorted(_SHOWN_APP_KEYS)))
    numbers = {}
    for key, default, low, high in (("port", DEFAULT_PORT, 1024, 65535),
                                    ("enrich_batch", DEFAULT_ENRICH_BATCH, 1, MAX_ENRICH_BATCH),
                                    ("summary_versions", DEFAULT_SUMMARY_VERSIONS, 1,
                                     MAX_SUMMARY_VERSIONS)):
        value = app.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            return _refused("config.integer_from_to", where="[app]", key=key, low=low, high=high)
        numbers[key] = value
    port, batch, versions = numbers["port"], numbers["enrich_batch"], numbers["summary_versions"]
    switches = {key: app.get(key, default) for key, default in (
        ("thalamus", False), ("colliculus", False), ("update_check", True))}
    for key, on in switches.items():
        if not isinstance(on, bool):
            return _refused("config.not_a_boolean", where="[app]", key=key)
    unlock = app.get("unlock", [])
    if not isinstance(unlock, list) or not all(isinstance(u, str) and u in UNLOCKS for u in unlock):
        return AppSettings(error=KeyedText("app_table.unlock", valid=", ".join(UNLOCKS)))
    return AppSettings(port=port, enrich_batch=batch, summary_versions=versions,
                       unlock=frozenset(unlock), **switches)
