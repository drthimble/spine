"""Reading the SSOT of one spine.toml, as every query of the app (and the Runner's look at the run
log) does: the spine.toml as the core checks it (load_checked, checked_ssot), the file opened
read-only (read_only: reading never writes the SSOT, nor waits for a
CLI run that writes it, and never creates it), and one mapping of what such a read can fail with
(DB_ERRORS) to the page's message (db_message), with the missing table of a file from before it
(missing_table)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from spine.config import Config, ConfigError, load_config
from spine.log import no_such_table

# What reading an SSOT the core cannot read raises: SQLite's errors, and a ValueError for a
# stored JSON value (meta, details) that is broken.
DB_ERRORS = (sqlite3.Error, ValueError)


class ConfigUnusable(Exception):
    """The core rejects spine.toml, or it cannot be read; the message says why."""


def load_checked(config_path: Path) -> tuple[Config | None, str | None]:
    """(the Config, None) of the spine.toml at `config_path`, or (None, why not): the core's
    message for a file it rejects or cannot read."""
    try:
        return load_config(config_path), None
    except ConfigError as exc:
        return None, str(exc)


@dataclass(frozen=True)
class Ssot:
    """The SSOT of a spine.toml the core accepts: its Config and the path of its file (the
    Config's `db`, anchored by the core)."""
    config: Config
    path: Path

    @property
    def exists(self) -> bool:
        """Whether there is anything at `path` (never raises, unlike Path.exists): without it the
        SSOT stays unopened, a read-only store cannot create it."""
        return os.path.exists(self.path)


def checked_ssot(config_path: Path) -> Ssot:
    """The SSOT of the spine.toml at `config_path`; ConfigUnusable (load_checked's message) when
    the core rejects it or it cannot be read."""
    cfg, error = load_checked(config_path)
    if cfg is None:
        raise ConfigUnusable(error)
    return Ssot(cfg, Path(cfg.db))


def read_only(store: type, path: Path) -> closing:
    """`store` (EventLog, EnrichStore, RunLog) of the SSOT file `path`, opened read-only, to use in
    a `with`, which closes it."""
    return closing(store(path, readonly=True))


def missing_table(exc: Exception, table: str) -> bool:
    """Whether `exc` is SQLite's error for the table `table` that the file does not have: a
    read-only store meets it in a file from before the table (spine.log.no_such_table)."""
    return isinstance(exc, sqlite3.OperationalError) and no_such_table(exc, table)


def db_message(exc: Exception) -> str:
    """The page's message for one of DB_ERRORS: SQLite's own, or that a stored value is
    broken."""
    if isinstance(exc, ValueError):
        return f"malformed data in the database: {exc}"
    return str(exc)

