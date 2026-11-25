# tests/test_ingest_openwebui.py
from pathlib import Path

from spine.branches import enumerate_branches
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.schema import compute_document_id
from tests.helpers import copy_to

FIX = Path(__file__).parent / "fixtures" / "openwebui"
ING = "2026-11-25T00:00:00+00:00"
# the fixtures that parse; the unknown-details one is rejected
ACCEPTED = ("chat-export-attachments.json", "chat-export-basic.json", "chat-export-details.json",
            "chat-export-output-only.json")
DOC_A = compute_document_id("openwebui", "aaaaaaaa-0000-4000-8000-000000000001")
DOC_E = compute_document_id("openwebui", "eeeeeeee-0000-4000-8000-000000000005")


def _folder(tmp_path, name="openwebui"):
    """A copy of the accepted fixtures in a folder of their own (ingest removes them)."""
    d = tmp_path / name
    d.mkdir()
    for f in ACCEPTED:
        copy_to(d, FIX / f)
    return d


def test_ingest_appends_events_and_consumes_the_files(tmp_path):
    d = _folder(tmp_path)
    (d / "notes.json").write_text('{"foo": 1}', encoding="utf-8")   # not on the glob
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="openwebui", log=log, now=ING)
    # basic 10 + output-only 3 + attachments 3 (one leaf) + details 6
    assert (summary.n_files, summary.n_new, summary.n_rejected, summary.n_removed) == \
        (4, 22, 0, 4)
    assert sorted(p.name for p in d.iterdir()) == ["notes.json"]
    log.close()


def test_second_ingest_of_the_same_content_is_all_duplicates(tmp_path):
    log = EventLog(tmp_path / "t.db")
    first = ingest_path(_folder(tmp_path, "one"), source="openwebui", log=log, now=ING)
    second = ingest_path(_folder(tmp_path, "two"), source="openwebui", log=log, now=ING)
    assert (first.n_new, second.n_new, second.n_duplicate) == (22, 0, 22)
    log.close()


def test_regenerated_answer_is_a_branch_and_the_attachment_a_turn(tmp_path):
    log = EventLog(tmp_path / "t.db")
    ingest_path(_folder(tmp_path), source="openwebui", log=log, now=ING)
    branches = enumerate_branches(log.events_for_document(DOC_A))
    assert [[t.content for t in b.turns] for b in branches] == [
        ["How do I list files?", "Use ls.", "Thanks, and hidden files?", "Hello?", "Use ls -a."],
        ["How do I list files?", "Try ls -la."],
    ]
    turns = [t.content for t in enumerate_branches(log.events_for_document(DOC_E))[0].turns]
    assert turns == ["What does this script do?",
                     "#!/bin/sh\n# start the services\nset -e\necho starting\n",
                     "It starts the services."]
    log.close()


def test_unknown_details_file_is_rejected_and_stays(tmp_path):
    d = tmp_path / "openwebui"
    d.mkdir()
    copy_to(d, FIX / "chat-export-unknown-details.json")
    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="openwebui", log=log, now=ING)
    assert (summary.n_rejected, summary.n_new, summary.n_removed) == (1, 0, 0)
    assert "mystery" in summary.rejected[0][1]
    assert (d / "chat-export-unknown-details.json").exists()
    log.close()
