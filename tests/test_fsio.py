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
