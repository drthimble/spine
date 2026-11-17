import hashlib
import lzma
import os
import stat

import pytest

from spine.archive import Archive


def _file(tmp_path, rel, data):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _raise(exc):
    def fail(*args, **kwargs):
        raise exc
    return fail


def test_keep_writes_packed_copy_named_by_hash(tmp_path):
    src = tmp_path / "in" / "claude-export-2026-11-17.json"; src.parent.mkdir()
    src.write_bytes(b'[{"uuid": "a"}]')
    assert Archive(tmp_path / "arc").keep("claude-chat", src) is True
    [kept] = (tmp_path / "arc" / "claude-chat").iterdir()
    sha12 = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    assert kept.name == f"{sha12}-claude-export-2026-11-17.json.xz"
    assert lzma.decompress(kept.read_bytes()) == src.read_bytes()
    assert src.exists()                                   # keep never removes the source


def test_keep_same_content_twice_writes_once(tmp_path):
    a = _file(tmp_path, "a/conversations-000.zip", b"same")
    b = _file(tmp_path, "b/other-name.zip", b"same")
    arc = Archive(tmp_path / "arc")
    assert arc.keep("claude-chat-export", a) is True
    assert arc.keep("claude-chat-export", b) is False
    assert len(list((tmp_path / "arc" / "claude-chat-export").iterdir())) == 1


def test_keep_same_name_other_content_keeps_both(tmp_path):          # Review Focus 5
    arc = Archive(tmp_path / "arc")
    arc.keep("claude-chat-export", _file(tmp_path, "a/conversations-000.zip", b"one"))
    arc.keep("claude-chat-export", _file(tmp_path, "b/conversations-000.zip", b"two"))
    assert len(list((tmp_path / "arc" / "claude-chat-export").glob("*-conversations-000.zip.xz"))) == 2


def test_keep_leaves_no_temp_file_when_writing_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "fsync", _raise(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        Archive(tmp_path / "arc").keep("hermes", _file(tmp_path, "in/session_export_1.jsonl", b"x"))
    assert list((tmp_path / "arc" / "hermes").iterdir()) == []


def test_keep_fsyncs_the_folder_after_the_rename(tmp_path, monkeypatch):
    real_fsync, synced = os.fsync, []
    def recording_fsync(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)
    monkeypatch.setattr(os, "fsync", recording_fsync)
    Archive(tmp_path / "arc").keep("hermes", _file(tmp_path, "in/session_export_1.jsonl", b"x"))
    assert synced == [False, True]                        # the packed file, then its folder


def test_keep_skips_the_folder_fsync_where_a_folder_cannot_be_opened(tmp_path, monkeypatch):
    real_open = os.open
    def open_refusing_folders(path, flags, *args, **kwargs):
        if os.path.isdir(path):
            raise PermissionError(13, "Permission denied")  # what Windows does for a folder
        return real_open(path, flags, *args, **kwargs)
    monkeypatch.setattr(os, "open", open_refusing_folders)
    assert Archive(tmp_path / "arc").keep("hermes", _file(tmp_path, "in/a.jsonl", b"x")) is True
    assert len(list((tmp_path / "arc" / "hermes").glob("*-a.jsonl.xz"))) == 1
