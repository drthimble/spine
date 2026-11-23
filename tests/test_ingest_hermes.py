# tests/test_ingest_hermes.py
import json
from pathlib import Path

from spine.ingest import ingest_path
from spine.log import EventLog
from tests.helpers import copy_to

FIX = Path(__file__).parent / "fixtures" / "hermes"
FIX_LEGACY = Path(__file__).parent / "fixtures" / "hermes_legacy"
MULTI = "session_export_multi.jsonl"
NOW = "2026-11-23T10:00:00+00:00"


def _folder(tmp_path: Path, name: str = "in") -> Path:
    folder = tmp_path / name
    folder.mkdir()
    return folder


def test_multi_session_ingests_four_events_and_removes_file(tmp_path):
    folder = _folder(tmp_path)
    export = copy_to(folder, FIX / MULTI)
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="hermes", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_new, s.n_removed) == (1, 4, 1)
    assert not export.exists()


def test_reexport_adds_only_new_turns(tmp_path):
    # A later export repeats the sessions with one more exchange in the first: only that
    # exchange is new, everything else is known already.
    log = EventLog(tmp_path / "db")
    first = ingest_path(copy_to(_folder(tmp_path), FIX / "compaction.jsonl",
                                "session_export_1.jsonl"), source="hermes", log=log, now=NOW)
    lines = (FIX / "compaction.jsonl").read_text(encoding="utf-8").splitlines()
    session = json.loads(lines[0])
    last = max(m["id"] for m in session["messages"])
    for offset, (role, content) in enumerate((("user", "And where do the onions go?"),
                                              ("assistant", "Next to the herbs."))):
        session["messages"].append({**session["messages"][-1], "id": last + 1 + offset,
                                    "role": role, "content": content,
                                    "message_uid": f"reexport{offset}"})
    reexport = _folder(tmp_path, "again") / "session_export_2.jsonl"
    reexport.write_text("\n".join([json.dumps(session), *lines[1:]]) + "\n", encoding="utf-8")
    second = ingest_path(reexport, source="hermes", log=log, now=NOW)
    log.close()
    assert first.n_new > 0 and first.rejected == []
    assert (second.n_new, second.n_duplicate, second.rejected) == (2, first.n_new, [])


def test_legacy_file_in_hermes_folder_is_skipped_and_kept(tmp_path):
    # A file of the old format in a folder read as `hermes` is not recognized: skipped, not
    # rejected, and left where it is.
    folder = _folder(tmp_path)
    export = copy_to(folder, FIX_LEGACY / MULTI)
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="hermes", log=log, now=NOW)
    log.close()
    assert (s.n_skipped, s.rejected, s.n_new) == (1, [], 0)
    assert export.exists()


def test_only_cron_file_is_rejected_and_kept(tmp_path):
    # Cron sessions are dropped whole; a file of nothing else gives no events, so ingest
    # rejects it like any empty file and leaves it.
    cron = [line for line in (FIX / "runtime.jsonl").read_text(encoding="utf-8").splitlines()
            if json.loads(line)["source"] == "cron"]
    assert len(cron) == 1
    folder = _folder(tmp_path)
    export = folder / "session_export_cron.jsonl"
    export.write_text(cron[0] + "\n", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="hermes", log=log, now=NOW)
    log.close()
    ((path, reason),) = s.rejected
    assert path == str(export) and "no events parsed" in reason
    assert (s.n_new, s.n_removed) == (0, 0)
    assert export.exists()


def test_both_formats_land_in_the_same_documents(tmp_path):
    # The same sessions read in the old format and then in the new one are the same turns.
    log = EventLog(tmp_path / "db")
    old = ingest_path(copy_to(_folder(tmp_path, "old"), FIX_LEGACY / MULTI),
                      source="hermes-legacy", log=log, now=NOW)
    new = ingest_path(copy_to(_folder(tmp_path, "new"), FIX / MULTI),
                      source="hermes", log=log, now=NOW)
    log.close()
    assert old.n_new == 4
    assert (new.n_new, new.n_duplicate) == (0, 4)
