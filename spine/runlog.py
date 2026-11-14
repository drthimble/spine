# spine/runlog.py
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

_DDL = """
CREATE TABLE IF NOT EXISTS runs (
  run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  command     TEXT NOT NULL,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  rc          INTEGER,
  details     TEXT NOT NULL DEFAULT '{}'
);
"""


@dataclass(frozen=True)
class RunRecord:
    run_id: int
    command: str
    started_at: str
    finished_at: str | None      # None while the run is going on, or after a hard kill
    rc: int | None
    details: dict                # per-stage / per-sink counts; only the stages that ran


class RunLog:
    """One row per `ingest` / `sync` / `run` / `delete` invocation, in a MUTABLE table of the
    SSOT file (the CursorStore pattern; never in the append-only events table). It lets a reader
    see the status of the last runs without parsing CLI output. `start` writes the row at the
    beginning, so an unfinished row is a run still going on or one that was killed."""

    def __init__(self, db_path: str | Path):
        db_path = Path(db_path)
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)  # it may be opened before EventLog
        except OSError as exc:      # a file in the way, no permission: the database cannot be used
            raise sqlite3.OperationalError(str(exc)) from exc
        self._con = sqlite3.connect(str(db_path))
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.executescript(_DDL)
        self._con.commit()

    def start(self, command: str, started_at: str) -> int:
        cur = self._con.execute("INSERT INTO runs (command, started_at) VALUES (?, ?)",
                                (command, started_at))
        self._con.commit()
        return cur.lastrowid

    def finish(self, run_id: int, finished_at: str, rc: int, details: dict) -> None:
        cur = self._con.execute(
            "UPDATE runs SET finished_at = ?, rc = ?, details = ? WHERE run_id = ?",
            (finished_at, rc, json.dumps(details, ensure_ascii=False), run_id))
        self._con.commit()
        if cur.rowcount == 0:
            raise LookupError(f"unknown run: {run_id}")

    def last(self, n: int = 1) -> list[RunRecord]:
        """The n most recent runs, newest first."""
        rows = self._con.execute(
            "SELECT run_id, command, started_at, finished_at, rc, details FROM runs "
            "ORDER BY run_id DESC LIMIT ?", (n,)).fetchall()
        return [RunRecord(run_id, command, started_at, finished_at, rc, json.loads(details))
                for run_id, command, started_at, finished_at, rc, details in rows]

    def close(self) -> None:
        self._con.close()
