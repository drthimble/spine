# tests/test_log_autoincrement.py
from spine.log import EventLog
from spine.schema import RawEvent, finalize


def _ev(content):
    return finalize(RawEvent("perplexity", "perplexity:abc", "user", content, None, "ingest", {}),
                    prev_id=None, ingested_at="2026-06-05T10:00:00+00:00")


def test_offset_is_not_reused_after_top_row_deletion(tmp_path):
    """AUTOINCREMENT guarantees a deleted top offset is never handed to a later insert, so a
    re-appended row always lands ABOVE the sink cursor's high-water-mark (no silent skip)."""
    log = EventLog(tmp_path / "db")
    log.append([_ev("a"), _ev("b")])
    con = log._con
    # Simulate out-of-band surgery: drop the append-only guard, delete the max-offset row.
    con.execute("DROP TRIGGER events_delete_only_listed")
    (max_before,) = con.execute("SELECT MAX(offset) FROM events").fetchone()
    con.execute("DELETE FROM events WHERE offset = ?", (max_before,))
    con.execute(
        "INSERT INTO events (id, source, document_id, content, ts, ts_source, ingested_at, "
        "schema_version) VALUES (?,?,?,?,?,?,?,?)",
        ("newid", "perplexity", "perplexity:z", "c", "2026-06-05T10:00:00+00:00",
         "ingest", "2026-06-05T10:00:00+00:00", 1))
    con.commit()
    (new_off,) = con.execute("SELECT offset FROM events WHERE id = 'newid'").fetchone()
    assert new_off > max_before          # rowid never reused
    log.close()
