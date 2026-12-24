"""What the SSOT of one spine.toml says of a source: up to when the console fetch of claude.ai's
chats has brought them (console_since), for the script the settings show to copy."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from spine.log import EventLog
from spine.normalizer.claude_chat import SOURCE, ClaudeChatNormalizer
from spine_app.queries.ssot import DB_ERRORS, ConfigUnusable, checked_ssot, read_only


def console_since(config_path: Path, source_name: str) -> str | None:
    """The time (ISO 8601, UTC) of the newest message the claude-chat source `source_name` has
    brought into the SSOT of the spine.toml at `config_path`, read only. Only files of the console
    fetch count: the official export has no attachments, so what it brought is still to be
    fetched. None, which fetches every chat, without such a message, for a time that is none, or
    when the spine.toml or the database cannot be read."""
    try:
        ssot = checked_ssot(config_path)
        if not ssot.exists:
            return None
        with read_only(EventLog, ssot.path) as log:
            newest = log.newest_ts(SOURCE, source_name, ClaudeChatNormalizer.files_glob)
        if newest is None:
            return None
        ts = datetime.fromisoformat(newest)       # a ValueError (in DB_ERRORS) for any other text
    except (ConfigUnusable, *DB_ERRORS):
        return None
    return (ts if ts.tzinfo else ts.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
