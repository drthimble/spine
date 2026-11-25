# tests/test_ingest_openwebui.py
import json
import lzma
from pathlib import Path

from spine.archive import Archive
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


# --- the archive: newest download plus a backup on loss ---------------------------------------

def _without(fixture, drop):
    """The fixture's chats with `drop(chats)` applied, as JSON text."""
    chats = json.loads((FIX / fixture).read_text(encoding="utf-8"))
    drop(chats)
    return json.dumps(chats)


def _upload(tmp_path, n, text):
    d = tmp_path / f"in{n}"
    d.mkdir()
    (d / "chat-export-1.json").write_text(text, encoding="utf-8")
    return d


def test_ingest_keeps_the_newest_download_under_the_source_name(tmp_path):
    d = tmp_path / "in"
    d.mkdir()
    copy_to(d, FIX / "chat-export-basic.json")
    log = EventLog(tmp_path / "t.db")
    s = ingest_path(d, source="openwebui", name="home", log=log, now=ING,
                    archive=Archive(tmp_path / "arc"))
    log.close()
    assert (s.n_archived, s.n_removed, s.unarchived) == (1, 1, [])
    assert [p.name for p in (tmp_path / "arc" / "openwebui").iterdir()] == ["home"]
    main = tmp_path / "arc" / "openwebui" / "home" / "chat-export.json.xz"
    assert [p.name for p in main.parent.iterdir()] == [main.name]
    assert lzma.decompress(main.read_bytes()) == (FIX / "chat-export-basic.json").read_bytes()


def test_an_upload_that_drops_a_chat_leaves_one_backup(tmp_path):
    log, arc = EventLog(tmp_path / "t.db"), Archive(tmp_path / "arc")
    basic = (FIX / "chat-export-basic.json").read_text(encoding="utf-8")
    ingest_path(_upload(tmp_path, 1, basic), source="openwebui", name="home", log=log,
                now=ING, archive=arc)
    fewer = _without("chat-export-basic.json", lambda chats: chats.pop())
    s = ingest_path(_upload(tmp_path, 2, fewer), source="openwebui", name="home", log=log,
                    now=ING, archive=arc)
    log.close()
    assert (s.n_archived, s.n_rejected) == (1, 0)
    folder = tmp_path / "arc" / "openwebui" / "home"
    backups = [p for p in folder.iterdir() if p.name != "chat-export.json.xz"]
    assert len(backups) == 1
    assert lzma.decompress(backups[0].read_bytes()).decode("utf-8") == basic
    assert lzma.decompress((folder / "chat-export.json.xz").read_bytes()).decode() == fewer


def test_an_upload_lacking_an_attachment_text_leaves_one_backup(tmp_path):
    def drop_text(chats):
        [f] = [f for f in chats[0]["chat"]["history"]["messages"]["e-u1"]["files"]
               if f["id"] == "file-sh"]
        del f["file"]["data"]["content"]

    log, arc = EventLog(tmp_path / "t.db"), Archive(tmp_path / "arc")
    full = (FIX / "chat-export-attachments.json").read_text(encoding="utf-8")
    ingest_path(_upload(tmp_path, 1, full), source="openwebui", name="home", log=log, now=ING,
                archive=arc)
    lacking = _without("chat-export-attachments.json", drop_text)
    s = ingest_path(_upload(tmp_path, 2, lacking), source="openwebui", name="home", log=log,
                    now=ING, archive=arc)
    log.close()
    assert (s.n_archived, s.n_rejected) == (1, 0)
    folder = tmp_path / "arc" / "openwebui" / "home"
    backups = [p for p in folder.iterdir() if p.name != "chat-export.json.xz"]
    assert len(backups) == 1
    assert lzma.decompress(backups[0].read_bytes()).decode("utf-8") == full
