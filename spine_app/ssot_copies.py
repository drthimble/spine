"""What a backup or a restore that ended early leaves of the SSOT: removed at the next start."""
from __future__ import annotations

import glob
import logging
import shutil
from pathlib import Path

from spine.backup import COPY_SUFFIX, SIDE_FILES, UNPACKED_PREFIX, UNPACKED_SUFFIX
from spine_app.instance import Instance
from spine_app.queries.ssot import load_checked

log = logging.getLogger(__name__)


def remove_ssot_copies(instance: Instance) -> None:
    """Remove the backup_dir and the restore_dir of `instance` with whatever is left in them: an
    app that ended mid-download keeps its copy of the SSOT in backup_dir; an upload neither
    confirmed nor cancelled (a confirmation refused while a job ran, say) or one its restore job
    could not remove stays in restore_dir; either would hold chats deleted since. Then
    what a restore that died (a crash, a power cut) left beside the SSOT of the instance's
    spine.toml: its copy of the backup `<db>.restore-tmp` with that file's -wal, -shm and
    -journal (spine.backup.restore_database, COPY_SUFFIX), and the database it unpacked from the
    backup zip (`.<db-name>.restore-zip.<random>.tmp`, spine.backup_run, UNPACKED_PREFIX and
    UNPACKED_SUFFIX of spine.backup), each with chats deleted since; a
    spine.toml the core rejects names no SSOT and is passed over. Called as the app starts, when
    no download, upload or job can be in flight; a folder or file that cannot be removed is
    logged, never a reason not to start."""
    for folder in (instance.backup_dir, instance.restore_dir):
        try:
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.error("cannot remove the copies of the SSOT in %s: %s", folder, exc)
    cfg, _ = load_checked(instance.config_path)
    if cfg is None:
        return
    db = Path(cfg.db)
    try:
        for side in ("", *SIDE_FILES):
            Path(f"{db}{COPY_SUFFIX}{side}").unlink(missing_ok=True)
        for unpacked in db.parent.glob(
                f".{glob.escape(db.name)}{UNPACKED_PREFIX}*{UNPACKED_SUFFIX}"):
            unpacked.unlink(missing_ok=True)
    except OSError as exc:
        log.error("cannot remove what a restore left beside %s: %s", cfg.db, exc)
