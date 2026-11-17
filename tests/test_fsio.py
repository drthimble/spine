# tests/test_fsio.py
import os
import stat

import pytest

from spine import fsio
from spine.fsio import replace_atomically, umask


def test_umask_reads_without_changing_it():
    old = os.umask(0o027)
    try:
        assert umask() == 0o027
        assert umask() == 0o027
    finally:
        os.umask(old)


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_without_fchmod_the_temp_file_gets_its_mode_by_name(tmp_path, monkeypatch):
    """Windows before Python 3.13 has no os.fchmod: the mode is set by the temp file's name."""
    monkeypatch.delattr(fsio.os, "fchmod")
    old = os.umask(0o022)
    try:
        modes = []

        def fill(temp):
            modes.append(stat.S_IMODE(temp.stat().st_mode))
            temp.write_text("x\n", encoding="utf-8")

        replace_atomically(tmp_path / "out.txt", fill)
    finally:
        os.umask(old)
    assert modes == [0o644]
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "x\n"
    assert stat.S_IMODE((tmp_path / "out.txt").stat().st_mode) == 0o644


def test_a_failing_fill_leaves_the_earlier_file_and_no_temp_file(tmp_path):
    out = tmp_path / "out.txt"
    out.write_text("old\n", encoding="utf-8")

    def fill(temp):
        temp.write_text("half", encoding="utf-8")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        replace_atomically(out, fill)
    assert out.read_text(encoding="utf-8") == "old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_by_default_a_symlink_s_target_is_written_and_the_link_stays(tmp_path):
    target = tmp_path / "target.txt"
    target.write_text("old\n", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    replace_atomically(link, lambda temp: temp.write_text("new\n", encoding="utf-8"))
    assert link.is_symlink()
    assert target.read_text(encoding="utf-8") == "new\n"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
@pytest.mark.parametrize("dangling", [False, True])
def test_without_following_a_symlink_at_the_path_is_replaced(tmp_path, dangling):
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "target.txt"
    if not dangling:
        target.write_text("old\n", encoding="utf-8")
        target.chmod(0o600)
    inside = tmp_path / "inside"
    inside.mkdir()
    link = inside / "out.txt"
    link.symlink_to(target)
    old = os.umask(0o022)
    try:
        replace_atomically(link, lambda temp: temp.write_text("new\n", encoding="utf-8"),
                           follow_symlinks=False)
    finally:
        os.umask(old)
    assert not link.is_symlink()
    assert link.read_text(encoding="utf-8") == "new\n"
    assert stat.S_IMODE(link.stat().st_mode) == 0o644      # a new file, not the target's mode
    assert sorted(p.name for p in inside.iterdir()) == ["out.txt"]
    if dangling:
        assert list(outside.iterdir()) == []
    else:
        assert target.read_text(encoding="utf-8") == "old\n"


def test_without_following_a_folder_at_the_path_fails_before_writing(tmp_path):
    called = []
    with pytest.raises(IsADirectoryError):
        replace_atomically(tmp_path, called.append, follow_symlinks=False)
    assert called == []
