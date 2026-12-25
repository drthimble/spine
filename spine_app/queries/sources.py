"""What the SSOT of one spine.toml says of its sources: the chats the console script of claude.ai
has fetched (console_known), for the script the settings show to copy."""
from __future__ import annotations

from pathlib import Path

from spine.log import EventLog
from spine.normalizer.claude_chat import SOURCE
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable, checked_ssot, read_only


def console_known(config_path: Path) -> dict[str, str]:
    """The claude.ai chats the console script has brought into the SSOT of the spine.toml at
    `config_path`, each with its state there (EventLog.fetched), read only. {}, which fetches
    every chat, when the spine.toml or the database cannot be read."""
    try:
        ssot = checked_ssot(config_path)
        if not ssot.exists:
            return {}
        with read_only(EventLog, ssot.path) as log:
            return log.fetched(SOURCE)
    except (ConfigUnusable, *DB_ERRORS):
        return {}
