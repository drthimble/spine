"""What instance.py and running.py need of Spine alone; both files are the same in Thalamus and Colliculus."""
from __future__ import annotations

from pathlib import Path

DIR_NAME = "spine"  # the instance folder's name below the user's data folder
CONFIG_NAME = "spine.toml"
FOLDERS = ("logs",)  # what an instance has besides secrets/
# What else no other user of the computer may read.
PRIVATE = ("spine.db*", "knowledge", "backup-tmp", "restore", "updates")
COMMAND = "spine-app"
APP_NAME = "spine-app"  # in its messages and in the answer of GET /health
NOT_FOUND = "no spine.toml at "
MINIMAL_CONFIG = ('# spine.toml of this instance, created by spine-app; its settings page\n'
                  '# edits this file and keeps your comments.\n'
                  'db = "spine.db"\n')


def minimal_config(home: Path) -> str:
    return MINIMAL_CONFIG


class OwnPaths:
    home: Path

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
    def updates_dir(self) -> Path:
        """What the app knows of newer versions of Dr.Thimble (release_check)."""
        return self.home / "updates"
