# tests/test_ingest.py
import json
import lzma
import shutil
from contextlib import closing
from dataclasses import fields
from pathlib import Path
from typing import get_type_hints

import pytest

from spine.archive import Archive
from spine.ingest import ingest_path, IngestSummary
from spine.log import EventLog
from spine.schema import NormalizationError
from spine.normalizer import NORMALIZERS
from tests.helpers import (FOUR_EVENT_FILES, LATIN1_REASON, copy_to, dir_with_a_latin1_file,
                           ingest_copy, needs_an_unlistable_folder, read_events,
                           unlistable_folder, unsearchable_folder)

FIX = Path(__file__).parent / "fixtures" / "perplexity"
FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"
FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"     # 4 events
LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"
NOW = "2026-06-05T10:00:00+00:00"
# A Claude Code record whose `message` is a string, not an object.
BROKEN_SESSION = json.dumps({"type": "assistant", "sessionId": "s1", "uuid": "a1",
                             "message": "not an object"})

def test_ingest_single_file_reports_new_counts(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_copy(FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md",
                    source="perplexity", log=log, now=NOW)
    assert s.n_files == 1
    assert s.n_new == 4 and s.n_duplicate == 0 and s.n_rejected == 0
    log.close()

def test_ingest_rejects_non_perplexity_without_writing(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# Not perplexity\njust text", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(bad, source="perplexity", log=log, now=NOW)
    assert s.n_rejected == 1 and s.n_new == 0
    assert log.stats()["count"] == 0
    assert s.rejected[0][0].endswith("bad.md")
    log.close()

def test_ingest_directory_processes_all_md(tmp_path):
    log = EventLog(tmp_path / "db")
    s = ingest_copy(FIX, source="perplexity", log=log, now=NOW)
    assert s.n_files == 5
    assert s.n_new == 14 and s.n_rejected == 0
    log.close()


ING = "2026-06-06T00:00:00+00:00"


@pytest.mark.parametrize("name, expected", [("home", "home"), (None, "chatgpt")])
def test_source_name_in_meta(tmp_path, name, expected):
    """Every appended event carries its source name in meta (the format without one); the
    event's source and id stay the normalizer's: meta is not part of the id."""
    kwargs = {} if name is None else {"name": name}
    ids = []
    for db in ("named", "plain"):
        with closing(EventLog(tmp_path / db)) as log:
            export = copy_to(tmp_path, FIX_CHATGPT / "linear.json", f"{db}.json")
            assert ingest_path(export, source="chatgpt", log=log, now=ING,
                               **(kwargs if db == "named" else {})).n_new == 4
            events = read_events(log)
        ids.append([ev.id for ev in events])
        if db == "named":
            assert [ev.meta["source_name"] for ev in events] == [expected] * 4
            assert {ev.source for ev in events} == {"chatgpt"}
    assert ids[0] == ids[1]


def test_ingest_dir_finds_conversations_json_only(tmp_path):
    # ChatGPT export = a conversations.json in a folder with junk siblings.
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (tmp_path / "conversations.json").write_text(src, encoding="utf-8")
    (tmp_path / "user.json").write_text('{"email": "x"}', encoding="utf-8")  # junk sibling
    log = EventLog(tmp_path / "db")
    summary = ingest_path(tmp_path, source="chatgpt", log=log, now=ING)
    log.close()
    assert summary.n_files == 1        # only conversations.json discovered
    assert summary.n_rejected == 0     # junk sibling not picked up
    assert summary.n_new == 4


def test_ingest_missing_path_is_rejected_not_crash(tmp_path):
    log = EventLog(tmp_path / "db")
    missing = tmp_path / "does-not-exist.md"
    s = ingest_path(missing, source="perplexity", log=log, now=NOW)
    assert s.n_files == 1 and s.n_rejected == 1 and s.n_new == 0
    assert s.rejected[0][0].endswith("does-not-exist.md")
    assert log.stats()["count"] == 0
    log.close()


def test_ingest_missing_path_strict_raises_normalization_error(tmp_path):
    log = EventLog(tmp_path / "db")
    with pytest.raises(NormalizationError):
        ingest_path(tmp_path / "nope.md", source="perplexity", log=log, strict=True, now=NOW)
    log.close()


# --- a broken file is rejected, the others are ingested ----------------------------------------

def test_a_file_that_is_not_utf8_is_rejected_and_the_rest_ingested(tmp_path):
    folder, latin1 = dir_with_a_latin1_file(tmp_path, BASE)
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_new, s.n_rejected) == (2, 4, 1)
    assert s.rejected == [(str(latin1), LATIN1_REASON)]


def test_a_recognized_export_of_the_wrong_shape_is_a_rejection(tmp_path):
    """Review Focus 2: a conversations.json whose second element is not an object."""
    conversations = tmp_path / "conversations.json"
    linear = json.loads((FIX_CHATGPT / "linear.json").read_text(encoding="utf-8"))
    conversations.write_text(json.dumps([*linear, 5]), encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(conversations, source="chatgpt", log=log, now=NOW)
    assert log.stats()["count"] == 0                 # nothing of the file, not even its first chat
    log.close()
    assert (s.n_new, s.n_rejected) == (0, 1)
    assert s.rejected[0][1] == "AttributeError: 'int' object has no attribute 'get'"


def test_an_unexpected_error_in_one_session_rejects_only_that_file(tmp_path):
    """Review Focus 2: a Claude Code record with `message` as a string."""
    folder = tmp_path / "cc"
    folder.mkdir()
    shutil.copy(FIX_CLAUDE_CODE / "linear.jsonl", folder / "good.jsonl")
    broken = folder / "broken.jsonl"
    broken.write_text(BROKEN_SESSION + "\n", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="claude-code", log=log, now=NOW)
    log.close()
    assert s.n_new == 4
    assert s.rejected == [(str(broken), "AttributeError: 'str' object has no attribute 'get'")]


def test_strict_turns_an_unexpected_error_into_a_normalization_error_naming_the_file(tmp_path):
    broken = tmp_path / "broken.jsonl"
    broken.write_text(BROKEN_SESSION + "\n", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    with pytest.raises(NormalizationError) as exc:
        ingest_path(broken, source="claude-code", log=log, strict=True, now=NOW)
    log.close()
    assert str(exc.value) == f"{broken}: AttributeError: 'str' object has no attribute 'get'"


# --- a folder that cannot be listed or searched is rejected like a file that cannot be read ----

@needs_an_unlistable_folder
def test_a_folder_that_cannot_be_listed_is_rejected(tmp_path):
    log = EventLog(tmp_path / "db")
    with unlistable_folder(tmp_path, BASE) as folder:
        s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    assert log.stats()["count"] == 0
    log.close()
    assert (s.n_files, s.n_new, s.n_rejected) == (1, 0, 1)
    ((path, reason),) = s.rejected
    assert path == str(folder)
    assert reason.startswith(f"cannot read {folder}: [Errno 13] ")


@needs_an_unlistable_folder
def test_strict_stops_at_a_folder_that_cannot_be_listed(tmp_path):
    log = EventLog(tmp_path / "db")
    with unlistable_folder(tmp_path, BASE) as folder:
        with pytest.raises(NormalizationError) as exc:
            ingest_path(folder, source="perplexity", log=log, strict=True, now=NOW)
    log.close()
    assert str(exc.value).startswith(f"{folder}: cannot read {folder}: [Errno 13] ")


@needs_an_unlistable_folder
def test_files_of_a_folder_that_cannot_be_searched_are_rejected(tmp_path):
    log = EventLog(tmp_path / "db")
    with unsearchable_folder(tmp_path, BASE, LORA) as folder:
        s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_new, s.n_rejected) == (2, 0, 2)
    assert sorted(path for path, _ in s.rejected) == [str(folder / LORA.name),
                                                      str(folder / BASE.name)]
    for path, reason in s.rejected:
        assert reason.startswith(f"cannot read {path}: [Errno 13] ")


@needs_an_unlistable_folder
def test_a_named_file_in_a_folder_that_cannot_be_searched_is_rejected(tmp_path):
    """chatgpt's `files_glob` names one file, which Path.glob checks with `lstat`, dropping
    the error along with the file."""
    src = tmp_path / "src"
    src.mkdir()
    shutil.copy(FIX_CHATGPT / "linear.json", src / "conversations.json")
    log = EventLog(tmp_path / "db")
    with unsearchable_folder(tmp_path, src / "conversations.json") as folder:
        s = ingest_path(folder, source="chatgpt", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_rejected) == (1, 1)
    ((path, reason),) = s.rejected
    assert path == str(folder / "conversations.json")
    assert reason.startswith(f"cannot read {path}: [Errno 13] ")


@needs_an_unlistable_folder
def test_a_subfolder_that_cannot_be_listed_is_rejected_under_a_recursive_glob(tmp_path):
    """Review Focus 5: claude-code searches its folder recursively (`**/*.jsonl`)."""
    cc = tmp_path / "cc"
    cc.mkdir()
    shutil.copy(FIX_CLAUDE_CODE / "linear.jsonl", cc)
    log = EventLog(tmp_path / "db")
    with unlistable_folder(cc, FIX_CLAUDE_CODE / "forks.jsonl") as sub:
        s = ingest_path(cc, source="claude-code", log=log, now=NOW)
        with pytest.raises(NormalizationError) as exc:
            ingest_path(cc, source="claude-code", log=log, strict=True, now=NOW)
    log.close()
    assert s.n_files == 2 and s.n_new == 4 and s.n_rejected == 1
    ((path, reason),) = s.rejected
    assert path == str(sub)
    assert reason.startswith(f"cannot read {sub}: [Errno 13] ")
    assert str(exc.value).startswith(f"{sub}: cannot read {sub}: [Errno 13] ")


@needs_an_unlistable_folder
def test_a_file_in_a_folder_that_cannot_be_searched_is_rejected(tmp_path):
    log = EventLog(tmp_path / "db")
    with unsearchable_folder(tmp_path, BASE) as folder:
        s = ingest_path(folder / BASE.name, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_rejected) == (1, 1)
    ((path, reason),) = s.rejected
    assert path == str(folder / BASE.name)
    assert reason.startswith(f"cannot read {folder / BASE.name}: [Errno 13] ")


@needs_an_unlistable_folder
def test_a_flat_glob_does_not_look_into_subfolders(tmp_path):
    """Review Focus 5: perplexity's `*.md` reads only the folder itself, so a subfolder that
    cannot be listed is none of its business."""
    folder = tmp_path / "in"
    folder.mkdir()
    shutil.copy(BASE, folder)
    log = EventLog(tmp_path / "db")
    with unlistable_folder(folder, LORA):
        s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_rejected) == (1, 0)


def test_an_empty_folder_is_no_rejection(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_rejected) == (0, 0)


def test_an_error_without_a_message_is_named_by_its_type(tmp_path, monkeypatch):
    from spine.normalizer import NORMALIZERS

    def parse(path, text):
        raise RuntimeError()

    monkeypatch.setattr(NORMALIZERS["perplexity"], "parse", parse)
    log = EventLog(tmp_path / "db")
    src = copy_to(tmp_path, BASE)
    s = ingest_path(src, source="perplexity", log=log, now=NOW)
    log.close()
    assert s.rejected == [(str(src), "RuntimeError")]
    assert src.exists()                                             # rejected: the file stays


def test_ingest_summaries_add_up():
    a = IngestSummary(n_files=1, n_new=2, rejected=[("x", "r")])
    b = IngestSummary(n_files=3, n_rejected=1, rejected=[("y", "s")])
    a.add(b)
    assert a.counts_line() == ("n_files=4 n_new=2 n_duplicate=0 n_deleted=0 n_skipped=0 "
                               "n_rejected=1")
    assert a.rejected == [("x", "r"), ("y", "s")]


def test_the_counts_are_the_int_fields_of_the_summary():
    """COUNTS, what add sums and counts_line prints, names every int field: a count added to
    the summary but not to COUNTS would be dropped by add and never printed."""
    hints = get_type_hints(IngestSummary)
    assert set(IngestSummary.COUNTS) == {f.name for f in fields(IngestSummary)
                                         if hints[f.name] is int}


def test_removed_files_are_added_up_and_named_only_when_there_are_some():
    a = IngestSummary(n_files=1, n_removed=1, unremoved=[("x", "r")])
    assert "n_removed" not in IngestSummary(n_files=1).counts_line()
    a.add(IngestSummary(n_files=2, n_removed=2, unremoved=[("y", "s")]))
    assert a.counts_line() == ("n_files=3 n_new=0 n_duplicate=0 n_deleted=0 n_skipped=0 "
                               "n_rejected=0 n_removed=3")
    assert a.unremoved == [("x", "r"), ("y", "s")]


class _FakeNormalizer:
    """A normalizer of plain text files: one event per file, its text."""
    source = "perplexity"
    files_glob = "*.txt"

    def __init__(self):
        self.texts = []

    def detect(self, path, text):
        return True

    def parse(self, path, text):
        from spine.schema import RawEvent
        self.texts.append(text)
        yield RawEvent(source="perplexity", document_id="perplexity:fake", role="user",
                       content=text, ts=None, ts_source="ingest", meta={}, key="k",
                       parent_key=None)


def test_ingest_uses_read_hook_only_when_present(tmp_path, monkeypatch):
    from spine.normalizer import NORMALIZERS

    plain = tmp_path / "a.txt"
    plain.write_text("as it is", encoding="utf-8")
    without = _FakeNormalizer()
    monkeypatch.setitem(NORMALIZERS, "perplexity", without)
    log = EventLog(tmp_path / "db")
    s = ingest_path(plain, source="perplexity", log=log, now=NOW)
    assert (s.n_new, without.texts) == (1, ["as it is"])
    assert plain.exists()                        # no `consume`: the file stays

    with_read = _FakeNormalizer()
    with_read.read = lambda path: f"read from {path.name}"
    monkeypatch.setitem(NORMALIZERS, "perplexity", with_read)
    s = ingest_path(plain, source="perplexity", log=log, now=NOW)
    log.close()
    assert (s.n_new, with_read.texts) == (1, ["read from a.txt"])


def test_a_read_hook_oserror_is_a_rejection(tmp_path, monkeypatch):
    from spine.normalizer import NORMALIZERS

    def read(path):
        raise PermissionError(13, "Permission denied")

    fake = _FakeNormalizer()
    fake.read = read
    monkeypatch.setitem(NORMALIZERS, "perplexity", fake)
    plain = tmp_path / "a.txt"
    plain.write_text("x", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(plain, source="perplexity", log=log, now=NOW)
    log.close()
    assert s.rejected == [(str(plain), f"cannot read {plain}: [Errno 13] Permission denied")]


# Per old format, a name its `files_glob` matches, for its four-event fixture.
_GLOB_NAMES = {"chatgpt": "conversations.json", "perplexity": "chat.md",
               "hermes-legacy": "session_export_multi.jsonl"}


@pytest.mark.parametrize("fmt", ["chatgpt", "perplexity", "hermes-legacy"])
def test_old_formats_remove_their_files_after_ingest(tmp_path, fmt):
    folder = tmp_path / "in"
    folder.mkdir()
    copy_to(folder, FOUR_EVENT_FILES[fmt], _GLOB_NAMES[fmt])
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source=fmt, log=log, now=NOW)
    log.close()
    assert (s.n_files, s.n_new, s.n_removed, s.unremoved) == (1, 4, 1, [])
    assert list(folder.glob(NORMALIZERS[fmt].files_glob)) == []


def test_which_formats_consume_their_files():
    consuming = {name for name, n in NORMALIZERS.items() if getattr(n, "consume", False)}
    assert consuming == {"chatgpt", "perplexity", "hermes", "hermes-legacy", "claude-chat",
                         "claude-chat-export", "openwebui"}
    assert not getattr(NORMALIZERS["claude-code"], "consume", False)


def _raise(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


def _upload(tmp_path) -> Path:
    """A copy of BASE (perplexity, a format that consumes its files) in `tmp_path/in`."""
    folder = tmp_path / "in"
    folder.mkdir()
    return copy_to(folder, BASE)


def test_consumed_file_is_archived_before_it_is_removed(tmp_path):
    src = _upload(tmp_path)
    log = EventLog(tmp_path / "db")
    s = ingest_path(src, source="perplexity", log=log, now=NOW, archive=Archive(tmp_path / "arc"))
    log.close()
    assert (s.n_archived, s.n_removed, s.unarchived) == (1, 1, [])
    assert not src.exists()
    [kept] = (tmp_path / "arc" / "perplexity").iterdir()
    assert lzma.decompress(kept.read_bytes()) == BASE.read_bytes()
    assert s.counts_line().endswith(" n_removed=1 n_archived=1")


def test_a_file_whose_content_is_archived_already_counts_as_archived(tmp_path):
    log = EventLog(tmp_path / "db")
    archive = Archive(tmp_path / "arc")
    ingest_path(_upload(tmp_path), source="perplexity", log=log, now=NOW, archive=archive)
    again = copy_to(tmp_path / "in", BASE, "again.md")             # same content, other name
    s = ingest_path(again, source="perplexity", log=log, now=NOW, archive=archive)
    log.close()
    assert (s.n_duplicate, s.n_archived, s.n_removed) == (4, 1, 1)
    assert not again.exists()
    assert len(list((tmp_path / "arc" / "perplexity").iterdir())) == 1


@pytest.mark.parametrize("exc, reason", [
    (OSError(28, "No space left on device"), "OSError: [Errno 28] No space left on device"),
    (lzma.LZMAError("Input format not supported by decoder"),
     "LZMAError: Input format not supported by decoder"),
])
def test_file_that_cannot_be_archived_stays(tmp_path, monkeypatch, exc, reason):
    src = _upload(tmp_path)
    monkeypatch.setattr(Archive, "keep", _raise(exc))
    log = EventLog(tmp_path / "db")
    s = ingest_path(src, source="perplexity", log=log, now=NOW, archive=Archive(tmp_path / "arc"))
    log.close()
    assert src.exists() and s.n_removed == 0 and s.n_archived == 0 and s.n_new == 4
    assert s.unarchived == [(str(src), reason)]
    assert s.unremoved == [] and s.rejected == []


def test_an_unarchived_file_does_not_stop_the_next_one(tmp_path, monkeypatch):
    folder = tmp_path / "in"
    folder.mkdir()
    first, second = copy_to(folder, BASE, "a.md"), copy_to(folder, LORA, "b.md")
    keep = Archive.keep

    def keep_all_but_a(self, fmt, file):
        if file.name == "a.md":
            raise OSError(5, "Input/output error")
        return keep(self, fmt, file)

    monkeypatch.setattr(Archive, "keep", keep_all_but_a)
    log = EventLog(tmp_path / "db")
    s = ingest_path(folder, source="perplexity", log=log, now=NOW,
                    archive=Archive(tmp_path / "arc"))
    log.close()
    assert first.exists() and not second.exists()
    assert (s.n_archived, s.n_removed) == (1, 1)
    assert s.unarchived == [(str(first), "OSError: [Errno 5] Input/output error")]


def test_without_archive_nothing_changes(tmp_path):
    src = _upload(tmp_path)
    log = EventLog(tmp_path / "db")
    s = ingest_path(src, source="perplexity", log=log, now=NOW)
    log.close()
    assert not src.exists() and (s.n_removed, s.n_archived, s.unarchived) == (1, 0, [])
    assert "n_archived" not in s.counts_line()


def test_a_rejected_upload_is_not_archived(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# Not perplexity\njust text", encoding="utf-8")
    log = EventLog(tmp_path / "db")
    s = ingest_path(bad, source="perplexity", log=log, now=NOW, archive=Archive(tmp_path / "arc"))
    log.close()
    assert bad.exists() and (s.n_rejected, s.n_archived) == (1, 0)
    assert not (tmp_path / "arc").exists()


def test_a_format_that_does_not_consume_is_not_archived_by_ingest(tmp_path):
    cc = copy_to(tmp_path, FIX_CLAUDE_CODE / "linear.jsonl")
    log = EventLog(tmp_path / "db")
    s = ingest_path(cc, source="claude-code", log=log, now=NOW, archive=Archive(tmp_path / "arc"))
    log.close()
    assert cc.exists() and s.n_new == 4 and s.n_archived == 0
    assert not (tmp_path / "arc").exists()


def test_archived_and_unarchived_files_are_added_up_and_named_only_when_there_are_some():
    a = IngestSummary(n_files=1, n_archived=1, unarchived=[("x", "r")])
    assert "n_archived" not in IngestSummary(n_files=1).counts_line()
    a.add(IngestSummary(n_files=2, n_archived=2, unarchived=[("y", "s")]))
    assert a.counts_line() == ("n_files=3 n_new=0 n_duplicate=0 n_deleted=0 n_skipped=0 "
                               "n_rejected=0 n_archived=3")
    assert a.unarchived == [("x", "r"), ("y", "s")]
