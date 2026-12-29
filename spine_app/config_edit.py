"""The app writes spine.toml through the core's check (spec §5.4): it reads the file afresh with
tomlkit, applies a change, writes the result to a draft next to it (so relative paths such as a
token_file resolve as they will), has spine.config.load_config check that draft, and only then
puts it in place (toml_file.write_document). What the change does not touch stays as it was,
comments and order included. Valid is what load_config accepts; the app checks only its own [app] table on
top. Secrets never go into spine.toml: write_secret puts each into a file of its own under
secrets/, which spine.toml names by a relative `…_file = "secrets/<name>"`.

No Flask here: the routes call this module and show a ConfigRejected next to their form."""
# Counterparts: Thalamus' src/thalamus/core/config_edit.py and Colliculus' colliculus/config_edit.py, each with code of
# its own for the same job. What all three need of TOML stands in toml_file.py, the same file in all three.
from __future__ import annotations

import os
import re
import secrets
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

import tomlkit
import tomlkit.exceptions
import tomlkit.items

from spine.config import ConfigError, load_config
from spine.errtext import os_reason
from spine.messages import Message, coded_text
from spine_app.app_table import read_app_settings
from spine_app.i18n import KeyedText
from spine_app.instance import Instance
from spine_app.toml_file import (add_table, keep_comments, read_document, set_keys, take_trailing,
                                 write_document)

# A secret file's name: one plain file name below secrets/, never a path, never hidden.
_SECRET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# One edit at a time: the server answers in several threads, and an edit reads before it writes.
_edit_lock = threading.Lock()


class ConfigRejected(Exception):
    """A change spine.toml did not take: why (`text`), for the form. The file is unchanged. The
    core's message is a CodedText holding its coded message, this module's and [app]'s
    (read_app_settings) a CodedText or a KeyedText, which the form shows in the page's language
    (spine_app.web.language.core_text); a route's own is the text t() made."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text

    @classmethod
    def coded(cls, code: str, **params: str) -> ConfigRejected:
        """The refusal with the core's coded message `code` (a `config.*` one that the app
        finds before load_config would), as the core says it."""
        return cls(coded_text(Message(code, params)))


def edit_config(config_path: Path, change: Callable[[tomlkit.TOMLDocument], None]) -> None:
    """Apply `change` to the spine.toml at `config_path` (an empty document when there is none)
    and write it, if load_config and read_app_settings accept the result: else ConfigRejected
    with their message, spine.toml is as it was and no draft is left. A file that cannot be read,
    is no UTF-8 text or no TOML tomlkit can parse is a ConfigRejected before `change` runs. The
    written file keeps the mode of the one it replaces, and a spine.toml that is a link stays one. An error of `change`
    itself, or one writing the file, goes to the caller (nothing is replaced then)."""
    config_path = Path(config_path)
    with _edit_lock:
        try:
            doc = read_document(config_path)
        except FileNotFoundError:
            doc = tomlkit.document()
        except UnicodeDecodeError:
            raise ConfigRejected.coded("config.not_utf8", path=str(config_path)) from None
        except OSError as exc:
            raise ConfigRejected.coded("config.unreadable", path=str(config_path),
                                       why=os_reason(exc)) from None
        except tomlkit.exceptions.TOMLKitError as exc:
            raise ConfigRejected.coded("config.invalid_toml", path=str(config_path),
                                       why=str(exc)) from None
        change(doc)
        write_document(config_path, doc, _check)


def _check(path: Path) -> None:
    """Whether load_config and read_app_settings accept the file at `path`, else a ConfigRejected
    with their message."""
    try:
        load_config(path)
    except ConfigError as exc:
        raise ConfigRejected(coded_text(exc.message)) from None
    error = read_app_settings(path).error
    if error is not None:
        raise ConfigRejected(error)


def app_table(doc: tomlkit.TOMLDocument, *, create: bool = False) -> dict | None:
    """The [app] table of `doc`, itself (changing it changes `doc`); None without one, unless
    `create` starts an empty one at the end of the document. An `app` that is no table (`app =
    3`, by hand) is a ConfigRejected (config.app_not_table), `doc` unchanged."""
    app = doc.get("app")
    if app is None:
        if not create:
            return None
        doc["app"] = tomlkit.table()
        return doc["app"]
    if not isinstance(app, dict):
        raise ConfigRejected.coded("config.app_not_table")
    return app


def tables(doc: tomlkit.TOMLDocument, key: str) -> list:
    """The array of tables `key` of `doc` (`[[key]]`: the sources), itself (changing it changes
    `doc`); [] without `key`. A `key` that holds anything else (`key = "x"`, a `[key]` table, by
    hand) is a ConfigRejected."""
    entries = doc.get(key)
    if entries is None:
        return []
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise ConfigRejected(KeyedText("config_edit.not_tables", key=key))
    return entries


def append_table(doc: tomlkit.TOMLDocument, key: str, values: dict) -> None:
    """Append a table of `values` to the array of tables `key` of `doc` (`[[key]]`), which a
    missing or empty `key` starts at the end of the document, after a blank line; a further one
    goes above the comment of the next section. A `key` that holds anything else than an array of
    tables is a ConfigRejected (`tables`), `doc` unchanged. For a `change` of edit_config: the
    routes never import tomlkit."""
    entries = tables(doc, key)
    if entries == []:
        doc.pop(key, None)
        text = tomlkit.dumps(doc)
        if text and not text.endswith("\n\n"):
            doc.add(tomlkit.nl())
        doc.append(key, tomlkit.aot())
        entries = doc[key]
    trailing = take_trailing(entries[-1]) if entries and isinstance(entries, tomlkit.items.AoT) else []
    if trailing:
        entries[-1].add(tomlkit.nl())
    entries.append(values)
    entries[-1].value.body.extend(trailing)


def named_tables(doc: tomlkit.TOMLDocument, key: str):
    """The table of named tables `key` of `doc` (`[key.<name>]`: the sinks, the connections),
    itself (changing it changes `doc`). A missing `key` is started at the end of the document,
    after a blank line, as a table that holds tables only (written as `[key.<name>]` once it
    holds one). A `key` that holds anything else (`key = "x"`, `[[key]]`, a key of its own in
    `[key]`, an inline table, which tomlkit cannot give a table: by hand) is a ConfigRejected,
    `doc` unchanged."""
    named = doc.get(key)
    if named is None:
        text = tomlkit.dumps(doc)
        if text and not text.endswith("\n\n"):
            doc.add(tomlkit.nl())
        doc.append(key, tomlkit.table(is_super_table=True))
        return doc[key]
    if (not isinstance(named, dict) or isinstance(named, tomlkit.items.InlineTable)
            or not all(isinstance(t, dict) for t in named.values())):
        raise ConfigRejected(KeyedText("config_edit.not_named_tables", key=key))
    return named


def set_named(doc: tomlkit.TOMLDocument, key: str, name: str, values: dict) -> None:
    """Set `values` in the table [key.<name>] of `doc`: a new table at the end of `[key]` (which
    named_tables starts if need be), else `values` set in the one there, whose other keys,
    layout and comments stay. A `key` that holds no named tables is a ConfigRejected. New keys
    and tables go above the comment of the next section (toml_file)."""
    named = named_tables(doc, key)
    set_keys(named[name] if name in named else add_table(doc, key, name), values)


def drop_named(doc: tomlkit.TOMLDocument, key: str, name: str) -> None:
    """Take the table [key.<name>] out of `doc`; `[key]` goes as well once it holds none (no
    empty `[key]` left behind), but not the comment of the next section. A `key` that holds no named
    tables is a ConfigRejected."""
    if key not in doc:
        return
    named = named_tables(doc, key)
    keep_comments(doc, named.get(name))
    named.pop(name, None)
    if not named:
        del doc[key]


def lay_over(table, piece: dict) -> None:
    """Lay `piece` over `table` (a table of a tomlkit document), in place and deep, as
    spine.enrich.thinking.merged does on plain dicts: where both hold a table, `piece`'s is laid
    over it in turn; any other key of `piece` is set, a table as an inline table. The rest of
    `table` stays as it is, its layout and comments included. For a `change` of edit_config."""
    for key, value in piece.items():
        if isinstance(value, dict) and isinstance(table.get(key), dict):
            lay_over(table[key], value)
        else:
            table[key] = _inline(value)


def keep_only(table, kept: dict) -> None:
    """Take every key out of `table` (a table of a tomlkit document) that `kept` lacks, in place
    and deep: where both hold a table, the same in turn. `kept` is `table` as plain data with
    keys taken out (spine.enrich.thinking.strip_ways makes one). What stays keeps its layout and
    comments. For a `change` of edit_config."""
    for key in list(table):
        if key not in kept:
            del table[key]
        elif isinstance(kept[key], dict) and isinstance(table[key], dict):
            keep_only(table[key], kept[key])


def multiline_array(values) -> tomlkit.items.Array:
    """`values` as an array for a tomlkit document written one item per line (a long list of
    names stays readable in spine.toml)."""
    array = tomlkit.array()
    array.extend(values)
    return array.multiline(True)


def _inline(value):
    """`value` for a tomlkit document: a dict as an inline table, all the way down."""
    if not isinstance(value, dict):
        return value
    table = tomlkit.inline_table()
    for key, item in value.items():
        table[key] = _inline(item)
    return table


def write_secret(instance: Instance, name: str, value: str) -> str:
    """Write the secret `value` into secrets/`name` of `instance` and return "secrets/<name>", the
    relative path for spine.toml. The value goes into a new private file (mkstemp: mode 0o600 on
    POSIX) put in place with os.replace, never into the old file truncated: a reader sees the
    old secret or the new one, and a secret placed by hand with a wider mode is replaced by a
    0o600 file. A `value` that is empty or only whitespace, or a `name` that is no plain file
    name, is a ValueError, which never holds the value."""
    if not _SECRET_NAME.fullmatch(name):
        raise ValueError(f"not a file name for a secret: {name!r}")
    if not value.strip():
        raise ValueError("the secret is empty")
    instance.secrets_dir.mkdir(mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=instance.secrets_dir, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            _synced(fh, value + "\n")
        os.replace(tmp, instance.secrets_dir / name)
    finally:
        Path(tmp).unlink(missing_ok=True)   # gone after os.replace; left by an error
    return f"secrets/{name}"


def write_text_file(path: Path, text: str) -> None:
    """Write `text` (UTF-8, line ends as given) to `path` atomically: into a temporary file in the
    same folder, put in place with os.replace, so a reader sees the old file or the new one,
    never a part. A file that was there keeps its mode; a new one gets the mode the umask
    gives."""
    path = Path(path)
    fd, tmp_path = new_hidden_file(path.parent, path.name, ".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            _synced(fh, text)
        if path.exists():
            shutil.copymode(path, tmp_path)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def new_hidden_file(folder: Path, name: str, suffix: str) -> tuple[int, Path]:
    """A new file `.<name>.<random><suffix>` in `folder`, created exclusively (O_EXCL: never a
    file or a link that is there) with the mode the umask gives, unlike mkstemp's 0o600:
    (its descriptor, open for writing in binary; its path). Hidden, and with a `suffix` no
    source's pattern ends in, no run ever reads it as a part."""
    flags = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NOINHERIT", 0))
    while True:
        path = Path(folder) / f".{name}.{secrets.token_hex(6)}{suffix}"
        try:
            return os.open(path, flags, 0o666), path
        except FileExistsError:
            continue


def _synced(fh, text: str) -> None:
    """Write `text` to the open file `fh` and flush it to the disk (fsync) before the caller puts
    the file in place with os.replace: after a crash the new name never holds an empty file."""
    fh.write(text)
    fh.flush()
    os.fsync(fh.fileno())
