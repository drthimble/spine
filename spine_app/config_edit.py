"""The app writes spine.toml through the core's check (spec §5.4): it reads the file afresh with
tomlkit, applies a change, writes the result as spine.toml.new next to it (so relative paths such
as a token_file resolve as they will), has spine.config.load_config check that file, and only
then puts it in place with os.replace. What the change does not touch stays as it was, comments
and order included. Valid is what load_config accepts; the app checks only its own [app] table on
top. Secrets never go into spine.toml: write_secret puts each into a file of its own under
secrets/, which spine.toml names by a relative `…_file = "secrets/<name>"`.

No Flask here: the routes call this module and show a ConfigRejected next to their form."""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

import tomlkit
import tomlkit.exceptions

from spine.config import ConfigError, load_config
from spine_app.instance import Instance
from spine_app.settings import read_app_settings

# A secret file's name: one plain file name below secrets/, never a path, never hidden.
_SECRET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# One edit at a time: the server answers in several threads, and spine.toml.new has one name.
_edit_lock = threading.Lock()


class ConfigRejected(Exception):
    """A change spine.toml did not take: the core's message (or [app]'s, or why the file cannot
    be read), for the form. The file is unchanged."""


def edit_config(config_path: Path, change: Callable[[tomlkit.TOMLDocument], None]) -> None:
    """Apply `change` to the spine.toml at `config_path` (an empty document when there is none)
    and write it, if load_config and read_app_settings accept the result: else ConfigRejected
    with their message, and neither spine.toml nor a spine.toml.new is left changed. A file that
    cannot be read, is no UTF-8 text or no TOML tomlkit can parse is a ConfigRejected before
    `change` runs. The written file keeps the mode of the one it replaces. An error of `change`
    itself, or one writing the file, goes to the caller (nothing is replaced then)."""
    config_path = Path(config_path)
    new = config_path.with_name(config_path.name + ".new")
    with _edit_lock:
        try:
            # Bytes, decoded: a text read would turn the file's CRLF line ends into LF.
            text = config_path.read_bytes().decode("utf-8")
        except FileNotFoundError:
            text = ""
        except UnicodeDecodeError:
            raise ConfigRejected(f"{config_path} is not UTF-8 text") from None
        except OSError as exc:
            raise ConfigRejected(f"cannot read {config_path}: {exc.strerror or exc}") from None
        try:
            doc = tomlkit.parse(text)
        except tomlkit.exceptions.TOMLKitError as exc:
            raise ConfigRejected(f"{config_path}: {exc}") from None
        change(doc)
        try:
            _write(new, tomlkit.dumps(doc))
            if config_path.exists():
                shutil.copymode(config_path, new)
            try:
                load_config(new)
            except ConfigError as exc:
                raise ConfigRejected(str(exc)) from None
            error = read_app_settings(new).error
            if error is not None:
                raise ConfigRejected(error)
            os.replace(new, config_path)
        finally:
            new.unlink(missing_ok=True)     # gone after os.replace; left by a rejection or error


def tables(doc: tomlkit.TOMLDocument, key: str) -> list:
    """The array of tables `key` of `doc` (`[[key]]`), itself (changing it changes `doc`); []
    without `key`. A `key` that holds anything else (`key = "x"`, a `[key]` table, by hand) is a
    ConfigRejected."""
    entries = doc.get(key)
    if entries is None:
        return []
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ConfigRejected(f"{key} must be an array of tables ([[{key}]]); spine.toml has "
                             f"something else there, which only a change by hand can repair")
    return entries


def append_table(doc: tomlkit.TOMLDocument, key: str, values: dict) -> None:
    """Append a table of `values` to the array of tables `key` of `doc` (`[[key]]`), which a
    missing or empty `key` starts at the end of the document, after a blank line. A `key` that
    holds anything else than an array of tables is a ConfigRejected (`tables`), `doc`
    unchanged. For a `change` of edit_config: the routes never import tomlkit."""
    entries = tables(doc, key)
    if entries == []:
        doc.pop(key, None)
        text = tomlkit.dumps(doc)
        if text and not text.endswith("\n\n"):
            doc.add(tomlkit.nl())
        doc.append(key, tomlkit.aot())
        entries = doc[key]
    entries.append(values)


def write_secret(instance: Instance, name: str, value: str) -> str:
    """Write the secret `value` into secrets/`name` of `instance` (replacing the file's content;
    mode 0o600 on POSIX, also for a file that was there) and return "secrets/<name>", the
    relative path for spine.toml. A `value` that is empty or only whitespace, or a `name` that is
    no plain file name, is a ValueError, which never holds the value."""
    if not _SECRET_NAME.fullmatch(name):
        raise ValueError(f"not a file name for a secret: {name!r}")
    if not value.strip():
        raise ValueError("the secret is empty")
    instance.secrets_dir.mkdir(mode=0o700, exist_ok=True)
    path = instance.secrets_dir / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        if sys.platform != "win32":
            os.chmod(fh.fileno(), 0o600)    # O_CREAT's mode does not change a file that was there
        fh.write(value + "\n")
    return f"secrets/{name}"


def write_text_file(path: Path, text: str) -> None:
    """Write `text` (UTF-8, line ends as given) to `path` atomically: into a temporary file in the
    same folder, put in place with os.replace, so a reader sees the old file or the new one,
    never a part. A file that was there keeps its mode."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    os.close(fd)
    tmp_path = Path(tmp)
    try:
        _write(tmp_path, text)
        if path.exists():
            shutil.copymode(path, tmp_path)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def _write(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
