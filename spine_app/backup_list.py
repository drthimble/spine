"""What an update must save of this instance (`spine-app --backup-list`): the helper that updates
Dr.Thimble copies these paths before it installs and puts them back when the update fails, so a
path missing here is lost data. Thalamus and Colliculus name theirs in the same JSON. Reads only,
creates nothing. No Flask here."""
from __future__ import annotations

import logging
import stat
from collections.abc import Callable
from pathlib import Path

from spine.backup_config import config_files, named_paths
from spine.backup_zip import BackupError
from spine.config import DEFAULT_DB, Config, home_wiki
from spine_app.instance import Instance
from spine_app.queries.settings import TAGS_FILE
from spine_app.queries.ssot import load_checked
from spine_app.version import installed_version, split_version

FORMAT = 1
# What the instance folder holds that no update saves, on purpose: raw data Spine can read again,
# logs, the updates and their backups themselves, what lasts one request, the running app's notes.
LEFT = frozenset({"archive", "knowledge", "logs", "updates", "backup-tmp", "restore",
                  "app.json", "app.lock"})

log = logging.getLogger(__name__)


class ListError(Exception):
    """The list cannot be made; the message says why. An update must not go on without it."""


def backup_list(instance: Instance) -> dict:
    """{"version", "build", "databases", "files", "folders"} of `instance`: absolute, resolved
    paths of what is there (none of an instance that is not). The database and the home wiki are
    where spine.toml says, also outside the folder; the settings' files are those of `spine
    backup` (config_files), and one it cannot take goes into the log. ListError for a spine.toml
    that cannot be used (where the database is, is then unknown) and for a path that may not be
    looked at: the list is never silently shorter."""
    try:
        cfg = _config(instance)
        databases, files, folders = _named(instance, cfg)
        return {"version": FORMAT, "build": _build(),
                "databases": _there(databases, stat.S_ISREG),
                "files": _there(files, stat.S_ISREG),
                "folders": _there(folders, stat.S_ISDIR)}
    except (BackupError, OSError) as exc:
        raise ListError(str(exc)) from exc


def _config(instance: Instance) -> Config | None:
    """The instance's Config; None without a spine.toml (a dangling link is one that cannot be
    read)."""
    path = instance.config_path
    if _mode(path, follow_symlinks=False) is None:
        return None
    cfg, error = load_checked(path)
    if cfg is None:
        raise ListError(error)
    return cfg


def _named(instance: Instance, cfg: Config | None) -> tuple[list[Path], list[Path], list[Path]]:
    """(databases, files, folders) to save, whether they exist or not."""
    wikis = instance.home / "wikis"
    files: list[Path] = []
    folders = [instance.secrets_dir, wikis]
    if cfg is None:     # both places a database can be without a config that names one
        databases = [instance.home / "spine.db", instance.home / DEFAULT_DB]
    else:
        databases = [Path(cfg.db)]
        for path in named_paths(cfg):   # config_files passes over one that may not be looked at
            _mode(Path(path))
        named = config_files(cfg, instance.config_path)
        files = [source for _, source in named.files]
        for name in named.outside:
            log.warning("not in the backup of an update, as it lies outside the config's "
                        "folder: %s", name)
        home = home_wiki(cfg)
        if home is not None:
            repo = Path(home.repo)
            _mode(repo)                 # also below wikis/, where it may be a link
            if not repo.resolve().is_relative_to(wikis.resolve()):
                folders.append(repo)
    files.append(instance.home / TAGS_FILE)     # also when [enrich] does not name it
    return databases, files, folders


def _mode(path: Path, *, follow_symlinks: bool = True) -> int | None:
    """The st_mode of `path`, None when nothing is there. Any other OSError rises: unlike
    Path.is_file and its kin, which call a path that may not be looked at missing."""
    try:
        return path.stat(follow_symlinks=follow_symlinks).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


def _there(paths: list[Path], kind: Callable[[int], bool]) -> list[str]:
    """The resolved ones of `paths` that are there and of `kind` (stat.S_ISREG, S_ISDIR), each
    once, in their order."""
    modes = ((path, _mode(path)) for path in paths)
    return list(dict.fromkeys(str(path.resolve()) for path, mode in modes
                              if mode is not None and kind(mode)))


def _build() -> str | None:
    version = installed_version()
    return None if version is None else split_version(version)[1]
