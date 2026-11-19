# spine/backup_config.py
"""The part `config` of a backup (spine.backup_zip): spine.toml as it stands on disk, and the
files it names as settings of its own (NAMED_FILE_KEYS) that lie in its folder or below it. Never
a key (`api_key_file`, `token_file`), the database or the archive: those are data or secrets, not
settings (forbidden_paths). A restore writes only spine.toml and the files that very spine.toml
names, after checking it where it is going to stand: a backup passed on to a colleague may hold
anything else, and nothing of it may land on a key, in a `.git` or behind a link."""
from __future__ import annotations

import os
import shutil
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from spine.backup import _SIDE_FILES, REPLACED_SUFFIX
from spine.backup_zip import BackupError, BackupZip, _is_git
from spine.config import Config, ConfigError, config_from_text, home_wiki
from spine.fsio import replace_atomically
from spine.wiki.repo import LinkedFileError, refuse_linked, write_bytes_file

# The settings whose files come along: of [enrich], and of each wiki sink (provider "wiki").
NAMED_FILE_KEYS: dict[str, tuple[str, ...]] = {
    "enrich": ("areas", "prompt", "merge_prompt", "thinking_off"),
    "wiki": ("chat_template", "page_template", "page_prompt", "split_prompt"),
}
# The config's name in the part; a restore writes it to the config path it is given.
_CONFIG_NAME = "spine.toml"


@dataclass(frozen=True)
class ConfigFiles:
    """What the part `config` takes (config_files): (name, source) with the name relative to
    the config's folder (with `/`), spine.toml first; and the files spine.toml names outside the
    folder, which are not taken, as spine.toml names them."""
    files: tuple[tuple[str, Path], ...]
    outside: tuple[str, ...]


@dataclass(frozen=True)
class ConfigPreview:
    """What restoring the part `config` would do (config_restore_preview): the files it replaces
    and creates (names as in the part, spine.toml first; a file that holds the same is neither);
    what this computer still lacks for the restored config, the keys (`<table>: <key> <value>`)
    and the sources ([[knowledge]] path as written); the author it enters, and the config
    itself, anchored where it is going to stand."""
    replaced: tuple[str, ...]
    created: tuple[str, ...]
    missing_secrets: tuple[str, ...]
    missing_sources: tuple[str, ...]
    author: str | None
    config: Config


def forbidden_paths(cfg: Config) -> frozenset[Path]:
    """The resolved paths no part of a backup may take, nor a restore write: every key file
    (`api_key_file`, `token_file`), the database with its side files (`-wal`, `-shm`,
    `-journal`) and the archive's folder. A file that resolves to one of them, or lies below
    one, is refused (_is_forbidden)."""
    paths = [cfg.enrich.api_key_file] if cfg.enrich is not None else []
    for sink in cfg.sinks.values():
        paths += [sink.api_key_file, sink.token_file]
    paths += [cfg.db + suffix for suffix in ("", *_SIDE_FILES)]
    if cfg.archive is not None:
        paths.append(cfg.archive.path)
    return frozenset(Path(path).resolve() for path in paths if path is not None)


def config_files(cfg: Config, config_path: Path, *,
                 wiki_root: Path | None) -> ConfigFiles:
    """The files of the part `config` for the config `cfg` at `config_path`: spine.toml, then
    each existing file the settings NAMED_FILE_KEYS name ([enrich]'s, then each wiki sink's), once,
    when it lies below the config's folder without a link on the way; one elsewhere (outside, or
    behind a link) is named in `outside`, not taken. A file below `wiki_root` (the home wiki,
    when its part goes into the same backup) is in neither: the part `wiki` holds it. A missing
    file is in neither (`spine check` names it). A file to take that is forbidden
    (forbidden_paths) raises BackupError `backup.secret_in_part`."""
    folder = Path(config_path).resolve().parent
    forbidden = forbidden_paths(cfg)
    files: list[tuple[str, Path]] = [(_CONFIG_NAME, Path(config_path))]
    outside: list[str] = []
    for path in _named_paths(cfg):
        file = Path(path)
        if not file.is_file():
            continue
        if wiki_root is not None and file.resolve().is_relative_to(Path(wiki_root).resolve()):
            continue
        name = _name_below(path, folder)
        if name is None or _linked(folder, name):
            outside.append(_shown(path, folder))
            continue
        if _is_forbidden(file, forbidden):
            raise BackupError("backup.secret_in_part", part="config", name=name)
        files.append((name, folder / name))
    return ConfigFiles(files=tuple(files), outside=tuple(outside))


def allowed_config_names(zip_cfg: Config, config_path: Path) -> frozenset[str]:
    """The names the part `config` may hold for the config `zip_cfg` at `config_path`:
    spine.toml, and each file its settings NAMED_FILE_KEYS name below the config's folder
    (relative to it, with `/`), whether it exists or not."""
    folder = Path(config_path).resolve().parent
    names = (_name_below(path, folder) for path in _named_paths(zip_cfg))
    return frozenset({_CONFIG_NAME, *(name for name in names if name is not None)})


def config_restore_preview(z: BackupZip, config_path: Path) -> ConfigPreview:
    """What restoring the part `config` of `z` to the config `config_path` would do, checked
    whole and changing nothing. The zip's spine.toml must pass config_from_text at
    `config_path` (anchored there, whether a config stands there or not): else BackupError
    `restore.config_invalid` with the reason. Every other entry must be a name
    allowed_config_names gives, and must not resolve to a forbidden path of the zip's config
    (forbidden_paths), lie behind a link (refuse_linked, from the config's folder) or in a
    `.git`: else BackupError `restore.config_entry` naming it. Keys are looked for, never
    read: a `*_file` that does not exist, a `*_env` that is not set."""
    config_path = Path(config_path)
    zip_cfg = _zip_config(z, config_path)
    folder = config_path.resolve().parent
    allowed = allowed_config_names(zip_cfg, config_path)
    forbidden = forbidden_paths(zip_cfg)
    replaced: list[str] = []
    created: list[str] = []
    for name in _ordered(z.names("config")):
        target = _target(name, config_path, folder)
        if name not in allowed or (name != _CONFIG_NAME and (
                any(_is_git(part) for part in name.split("/"))
                or _is_forbidden(target, forbidden) or _linked(folder, name))):
            raise BackupError("restore.config_entry", name=name)
        try:
            same = target.read_bytes() == z.read("config", name)
        except FileNotFoundError:
            created.append(name)
            continue
        if not same:
            replaced.append(name)
    return ConfigPreview(
        replaced=tuple(replaced), created=tuple(created),
        missing_secrets=_missing_secrets(zip_cfg, folder),
        missing_sources=tuple(entry.path for entry in zip_cfg.knowledge
                              if not os.path.exists(entry.resolved)),
        author=zip_cfg.author, config=zip_cfg)


def restore_config(z: BackupZip, config_path: Path) -> tuple[str, ...]:
    """Restore the part `config` of `z` to the config `config_path`, after the whole check of
    config_restore_preview (whose BackupError leaves everything as it was). Writes the files it
    replaces and creates, spine.toml last, each atomically and never through a link; a file in
    the zip config's home wiki as a wiki file (write_bytes_file). A file it replaces is copied
    to `<file>.before-restore` first (an earlier copy is replaced). Whatever fails or interrupts
    (any BaseException), the files replaced so far get their copies back and the ones created
    are removed, and the error goes on. Returns the names written, in the preview's order."""
    config_path = Path(config_path)
    preview = config_restore_preview(z, config_path)
    folder = config_path.resolve().parent
    home = home_wiki(preview.config)
    wiki_root = Path(os.path.normpath(home.repo)) if home is not None else None
    names = {*preview.replaced, *preview.created}
    kept: list[tuple[Path, Path]] = []       # (a replaced file, its copy)
    made: list[Path] = []
    try:
        for name in sorted(names, key=lambda name: name == _CONFIG_NAME):   # spine.toml last
            data = z.read("config", name)
            target = _target(name, config_path, folder)
            if name in preview.replaced:
                copy = Path(f"{target}{REPLACED_SUFFIX}")
                replace_atomically(copy, lambda temp, src=target: shutil.copy2(src, temp),
                                   follow_symlinks=False)
                kept.append((target, copy))
            else:
                made.append(target)
            _write(name, target, data, folder, wiki_root)
    except BaseException:
        for target in made:
            with suppress(OSError):
                target.unlink(missing_ok=True)
        for target, copy in reversed(kept):
            with suppress(OSError):
                replace_atomically(target, lambda temp, src=copy: shutil.copy2(src, temp),
                                   follow_symlinks=False)
        raise
    return tuple(name for name in _ordered(z.names("config")) if name in names)


def _zip_config(z: BackupZip, config_path: Path) -> Config:
    """The config of the zip's spine.toml, checked at `config_path`; BackupError
    `restore.config_invalid` with the ConfigError when the core rejects it."""
    data = z.read("config", _CONFIG_NAME)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        error = ConfigError("config.not_utf8", path=config_path)
        raise BackupError("restore.config_invalid", why=error) from error
    try:
        return config_from_text(text, config_path)
    except ConfigError as exc:
        raise BackupError("restore.config_invalid", why=exc) from exc


def _write(name: str, target: Path, data: bytes, folder: Path, wiki_root: Path | None) -> None:
    """Write `data` to `target` (the entry `name`) atomically, not through a link: spine.toml
    where the config path says, a file below `wiki_root` as a wiki file, any other below the
    config's `folder`, its missing folders made once refuse_linked found no link on the way."""
    def fill(temp: Path) -> None:
        temp.write_bytes(data)

    if name == _CONFIG_NAME:
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_atomically(target, fill, follow_symlinks=False)
    elif wiki_root is not None and _name_below(str(target), wiki_root) is not None:
        write_bytes_file(target, data, repo=wiki_root)
    else:
        refuse_linked(folder, target, name=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        replace_atomically(target, fill, follow_symlinks=False)


def _named_paths(cfg: Config) -> list[str]:
    """The (anchored) paths the settings NAMED_FILE_KEYS of `cfg` name: [enrich]'s, then each
    wiki sink's in declaration order, each once."""
    tables = [(cfg.enrich, NAMED_FILE_KEYS["enrich"])] if cfg.enrich is not None else []
    tables += [(sink, NAMED_FILE_KEYS["wiki"]) for sink in cfg.sinks.values()
               if sink.provider == "wiki"]
    paths = (getattr(table, key) for table, keys in tables for key in keys)
    return list(dict.fromkeys(path for path in paths if path is not None))


def _missing_secrets(cfg: Config, folder: Path) -> tuple[str, ...]:
    """The keys `cfg` names that this computer lacks, [enrich] first, then the sinks in
    declaration order: a `*_env` that is not set, a `*_file` that does not exist (never read)."""
    tables = [("[enrich]", cfg.enrich)] if cfg.enrich is not None else []
    tables += [(f"[[sink]] {sink.name}", sink) for sink in cfg.sinks.values()]
    missing = []
    for where, table in tables:
        for kind in ("api_key", "token"):
            env = getattr(table, f"{kind}_env", None)
            file = getattr(table, f"{kind}_file", None)
            if env is not None and env not in os.environ:
                missing.append(f"{where}: {kind}_env {env}")
            if file is not None and not os.path.exists(file):
                missing.append(f"{where}: {kind}_file {_shown(file, folder)}")
    return tuple(missing)


def _ordered(names: list[str]) -> list[str]:
    """The names of the part, spine.toml first, the others in their (sorted) order."""
    return sorted(names, key=lambda name: name != _CONFIG_NAME)


def _target(name: str, config_path: Path, folder: Path) -> Path:
    """Where the entry `name` of the part goes: spine.toml to the config path, any other below
    the config's folder."""
    return config_path if name == _CONFIG_NAME else folder / name


def _name_below(path: str, folder: Path) -> str | None:
    """The path `path` relative to `folder` (with `/`) when it lies below it as written (`..`
    taken out, no link followed), else None."""
    p = Path(os.path.normpath(path))
    if p == folder or not p.is_relative_to(folder):
        return None
    return p.relative_to(folder).as_posix()


def _shown(path: str, folder: Path) -> str:
    """How a line names the anchored path `path`: relative to the config's `folder` when it
    lies below it, as spine.toml names it, else as it is."""
    name = _name_below(path, folder)
    return path if name is None else name


def _linked(folder: Path, name: str) -> bool:
    """Whether `name` below `folder` is a link, lies in a linked folder or resolves outside
    `folder` (refuse_linked)."""
    try:
        refuse_linked(folder, folder / name)
    except LinkedFileError:
        return True
    return False


def _is_forbidden(path: Path, forbidden: frozenset[Path]) -> bool:
    """Whether `path` resolves to one of the `forbidden` paths or below one."""
    resolved = path.resolve()
    return any(resolved.is_relative_to(other) for other in forbidden)
