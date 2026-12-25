import hashlib
import lzma
import os
import re
import shutil
from pathlib import Path
import stat

from datetime import UTC, datetime

import pytest

import spine.archive as archive_mod
from spine.archive import Archive, _extended_length, _relation, anchor
from tests.helpers import raising


def _file(tmp_path, rel, data):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_keep_writes_packed_copy_named_by_hash(tmp_path):
    src = tmp_path / "in" / "claude-export-2026-11-17.json"; src.parent.mkdir()
    src.write_bytes(b'[{"uuid": "a"}]')
    Archive(tmp_path / "arc").keep("claude-chat", "mine", src)
    [kept] = (tmp_path / "arc" / "claude-chat" / "mine").iterdir()
    sha12 = hashlib.sha256(src.read_bytes()).hexdigest()[:12]
    assert kept.name == f"{sha12}-claude-export-2026-11-17.json.xz"
    assert lzma.decompress(kept.read_bytes()) == src.read_bytes()
    assert src.exists()                                   # keep never removes the source


def test_keep_same_content_twice_writes_once(tmp_path):
    a = _file(tmp_path, "a/conversations-000.zip", b"same")
    b = _file(tmp_path, "b/other-name.zip", b"same")
    arc = Archive(tmp_path / "arc")
    arc.keep("claude-chat-export", "mine", a)
    arc.keep("claude-chat-export", "mine", b)
    [kept] = (tmp_path / "arc" / "claude-chat-export" / "mine").iterdir()
    assert kept.name.endswith("-conversations-000.zip.xz")      # the first name stays


def test_keep_same_name_other_content_keeps_both(tmp_path):
    arc = Archive(tmp_path / "arc")
    arc.keep("claude-chat-export", "mine", _file(tmp_path, "a/conversations-000.zip", b"one"))
    arc.keep("claude-chat-export", "mine", _file(tmp_path, "b/conversations-000.zip", b"two"))
    folder = tmp_path / "arc" / "claude-chat-export" / "mine"
    assert len(list(folder.glob("*-conversations-000.zip.xz"))) == 2


def test_keep_gives_each_source_its_own_folder(tmp_path):
    # Two accounts of one format: each file lies under its source, the same content under both.
    arc = Archive(tmp_path / "arc")
    src = _file(tmp_path, "in/claude-export-1.json", b"same")
    arc.keep("claude-chat", "work", src)
    arc.keep("claude-chat", "home", src)
    assert [len(list((tmp_path / "arc/claude-chat" / name).iterdir()))
            for name in ("work", "home")] == [1, 1]


def test_keep_leaves_no_temp_file_when_writing_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "fsync", raising(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
        Archive(tmp_path / "arc").keep(
            "hermes", "mine", _file(tmp_path, "in/session_export_1.jsonl", b"x"))
    assert list((tmp_path / "arc" / "hermes" / "mine").iterdir()) == []


def test_keep_fsyncs_the_folder_after_the_rename(tmp_path, monkeypatch):
    real_fsync, synced = os.fsync, []
    def recording_fsync(fd):
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)
    monkeypatch.setattr(os, "fsync", recording_fsync)
    Archive(tmp_path / "arc").keep(
        "hermes", "mine", _file(tmp_path, "in/session_export_1.jsonl", b"x"))
    assert synced == [False, True]                        # the packed file, then its folder


def test_keep_skips_the_folder_fsync_where_a_folder_cannot_be_opened(tmp_path, monkeypatch):
    real_open = os.open
    def open_refusing_folders(path, flags, *args, **kwargs):
        if os.path.isdir(path):
            raise PermissionError(13, "Permission denied")  # what Windows does for a folder
        return real_open(path, flags, *args, **kwargs)
    monkeypatch.setattr(os, "open", open_refusing_folders)
    Archive(tmp_path / "arc").keep("hermes", "mine", _file(tmp_path, "in/a.jsonl", b"x"))
    assert len(list((tmp_path / "arc" / "hermes" / "mine").glob("*-a.jsonl.xz"))) == 1


# --- mirror: a folder read in place (Claude Code) ---------------------------------------------

_PROJ = "-Users-x-proj"
_DATED = re.compile(r"s1\.jsonl\.\d{8}T\d{6}(-\d+)?\.xz")


def _projects(tmp_path, name="projects"):
    """A Claude Code tree: one project folder with a session, its subagent and tool-result files,
    and an image."""
    root = tmp_path / name
    _file(root, f"{_PROJ}/s1.jsonl", b'{"uuid": "a"}\n{"uuid": "b"}\n')
    _file(root, f"{_PROJ}/s1/subagents/a.jsonl", b'{"uuid": "sub"}\n')
    _file(root, f"{_PROJ}/s1/tool-results/t.json", b'{"result": 1}')
    _file(root, f"{_PROJ}/img.jpg", b"\xff\xd8\xff\xe0 jpeg")
    return root


def _append(path, data):
    with path.open("ab") as f:
        f.write(data)
    _bump_mtime(path)


def _bump_mtime(path, seconds=10):
    """Move `path`'s mtime clearly forward, so the change does not depend on clock resolution."""
    st = path.stat()
    later = st.st_mtime_ns + seconds * 1_000_000_000
    os.utime(path, ns=(later, later))


def _unpacked(path):
    return lzma.decompress(path.read_bytes())


def _versions(folder):
    return sorted(p.name for p in folder.glob("s1.jsonl*.xz"))


def test_anchor_is_the_root_unless_it_holds_sessions_directly(tmp_path):
    root = _projects(tmp_path)
    assert anchor(root) == root
    assert anchor(root / _PROJ) == root


def test_relation_compares_source_and_packed_copy(tmp_path):
    arc = tmp_path / "x.xz"
    arc.write_bytes(lzma.compress(b"abcdef", format=lzma.FORMAT_XZ))
    assert _relation(_file(tmp_path, "same", b"abcdef"), arc) == "same"
    assert _relation(_file(tmp_path, "short", b"abc"), arc) == "src_is_prefix"
    assert _relation(_file(tmp_path, "long", b"abcdefgh"), arc) == "packed_is_prefix"
    assert _relation(_file(tmp_path, "other", b"abXdef"), arc) == "diverged"
    assert _relation(_file(tmp_path, "empty", b""), arc) == "src_is_prefix"


def test_relation_reads_past_the_first_block(tmp_path, monkeypatch):
    monkeypatch.setattr("spine.archive._CHUNK", 4)
    arc = tmp_path / "x.xz"
    arc.write_bytes(lzma.compress(b"0123456789", format=lzma.FORMAT_XZ))
    assert _relation(_file(tmp_path, "a", b"0123456789"), arc) == "same"
    assert _relation(_file(tmp_path, "b", b"012345678"), arc) == "src_is_prefix"
    assert _relation(_file(tmp_path, "c", b"0123456789A"), arc) == "packed_is_prefix"
    assert _relation(_file(tmp_path, "d", b"01234567X9"), arc) == "diverged"


def test_mirror_copies_every_file_under_the_anchor(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    r = arc.mirror("claude-code", root)
    assert r.n_files == 4 and r.n_archived == 4 and r.failed == []
    out = tmp_path / "arc" / "claude-code" / _PROJ
    assert _unpacked(out / "s1.jsonl.xz") == (root / _PROJ / "s1.jsonl").read_bytes()
    assert (out / "s1/subagents/a.jsonl.xz").exists() and (out / "img.jpg.xz").exists()
    assert _unpacked(out / "s1/tool-results/t.json.xz") == b'{"result": 1}'


def test_mirror_without_ignore_archives_junk_too(tmp_path):
    # No list, nothing ignored: a Finder .DS_Store is archived like any file (as before).
    root = _projects(tmp_path)
    _file(root, ".DS_Store", b"finder")
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert r.n_files == 5 and (tmp_path / "arc/claude-code/.DS_Store.xz").exists()


def test_mirror_skips_ignored_files_and_whole_folders(tmp_path):
    # Matched against the name of each file and folder below the root (glob, any case); a
    # matching folder is skipped whole. Skipped files are not counted, nor reported.
    root = _projects(tmp_path)
    _file(root, ".DS_Store", b"finder")
    _file(root / _PROJ, "thumbs.DB", b"windows")
    _file(root / _PROJ, "s1.jsonl~", b"backup")
    _file(root / _PROJ / "__MACOSX", "s1.jsonl", b"apple double")
    _file(root / _PROJ / "s1" / ".Trash-1000" / "x", "old.jsonl", b"trash")
    arc = Archive(tmp_path / "arc", ignore=(".DS_Store", "Thumbs.db", "*~", "__MACOSX",
                                            ".Trash-*"))
    r = arc.mirror("claude-code", root)
    assert r.n_files == 4 and r.n_archived == 4 and r.failed == []
    out = tmp_path / "arc" / "claude-code"
    archived = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.xz"))
    assert archived == sorted(f"{_PROJ}/{n}" for n in (
        "s1.jsonl.xz", "s1/subagents/a.jsonl.xz", "s1/tool-results/t.json.xz", "img.jpg.xz"))


def test_mirror_ignore_never_skips_the_root_itself(tmp_path):
    # Only names below the root are compared: a root whose own name matches is mirrored.
    root = _projects(tmp_path)
    r = Archive(tmp_path / "arc", ignore=(_PROJ,)).mirror("claude-code", root / _PROJ)
    assert r.n_files == 4 and (tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz").exists()


def test_mirror_ignore_keeps_what_the_archive_has(tmp_path):
    # Spine never deletes in the archive: junk archived before the list stays there.
    root = _projects(tmp_path)
    _file(root, ".DS_Store", b"finder")
    Archive(tmp_path / "arc").mirror("claude-code", root)
    _append(root / ".DS_Store", b" changed")
    r = Archive(tmp_path / "arc", ignore=(".DS_Store",)).mirror("claude-code", root)
    assert r.n_files == 4 and r.n_archived == 0
    assert _unpacked(tmp_path / "arc/claude-code/.DS_Store.xz") == b"finder"


def test_keep_ignores_nothing(tmp_path):
    # An upload is archived whatever its name: the list is for folders read in place.
    src = _file(tmp_path / "in", "conversations.json~", b"[]")
    Archive(tmp_path / "arc", ignore=("*~",)).keep("chatgpt", "mine", src)
    assert len(list((tmp_path / "arc" / "chatgpt" / "mine").iterdir())) == 1


def test_mirror_of_a_project_folder_anchors_at_its_parent(tmp_path):
    root = _projects(tmp_path)
    Archive(tmp_path / "arc").mirror("claude-code", root / _PROJ)
    assert (tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz").exists()


def test_mirror_of_dot_anchors_at_the_project_folder(tmp_path, monkeypatch):
    root = _projects(tmp_path)
    monkeypatch.chdir(root / _PROJ)
    r = Archive(tmp_path / "arc").mirror("claude-code", Path("."))
    assert r.n_archived == 4 and r.failed == []
    assert (tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz").exists()
    assert sorted(p.name for p in (tmp_path / "arc").iterdir()) == ["claude-code"]


def test_mirror_of_a_path_with_dotdot_anchors_like_its_target(tmp_path):
    root = _projects(tmp_path)
    r = Archive(tmp_path / "arc").mirror("claude-code", root / _PROJ / "s1" / "..")
    assert r.n_archived == 4 and r.failed == []
    assert (tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz").exists()
    assert (tmp_path / "arc/claude-code" / _PROJ / "s1/tool-results/t.json.xz").exists()
    assert sorted(p.name for p in (tmp_path / "arc").iterdir()) == ["claude-code"]


def test_mirrored_file_carries_the_source_mtime(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    s1 = root / _PROJ / "s1.jsonl"
    out = tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz"
    assert out.stat().st_mtime_ns == s1.stat().st_mtime_ns


def test_unchanged_file_is_not_rewritten(tmp_path):                 # rule 1
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz"
    inode = out.stat().st_ino
    r = arc.mirror("claude-code", root)
    assert r.n_files == 4 and r.n_archived == 0 and r.failed == []
    assert out.stat().st_ino == inode                     # not even rewritten in place


def test_grown_session_replaces_its_version(tmp_path):              # rule 4
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    s1 = root / _PROJ / "s1.jsonl"; _append(s1, b'{"more": 1}\n')
    assert arc.mirror("claude-code", root).n_archived == 1
    out = tmp_path / "arc/claude-code" / _PROJ
    assert _unpacked(out / "s1.jsonl.xz") == s1.read_bytes()
    assert _versions(out) == ["s1.jsonl.xz"]
    assert (out / "s1.jsonl.xz").stat().st_mtime_ns == s1.stat().st_mtime_ns


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_dangling_link_at_a_main_file_is_replaced_not_written_through(tmp_path):   # rule 2
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    out = tmp_path / "arc/claude-code" / _PROJ
    out.mkdir(parents=True)
    outside = tmp_path / "outside"; outside.mkdir()
    (out / "s1.jsonl.xz").symlink_to(outside / "victim.xz")
    r = arc.mirror("claude-code", root)
    assert r.failed == [] and r.n_archived == 4
    assert not (out / "s1.jsonl.xz").is_symlink()
    assert _unpacked(out / "s1.jsonl.xz") == (root / _PROJ / "s1.jsonl").read_bytes()
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_live_link_at_a_grown_version_is_replaced_not_written_through(tmp_path):  # rule 4
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ
    outside = tmp_path / "outside"; outside.mkdir()
    victim = outside / "victim.xz"
    os.replace(out / "s1.jsonl.xz", victim)
    (out / "s1.jsonl.xz").symlink_to(victim)
    before = victim.read_bytes()
    s1 = root / _PROJ / "s1.jsonl"; _append(s1, b'{"more": 1}\n')
    r = arc.mirror("claude-code", root)
    assert r.failed == [] and r.n_archived == 1
    assert not (out / "s1.jsonl.xz").is_symlink()
    assert _unpacked(out / "s1.jsonl.xz") == s1.read_bytes()
    assert (out / "s1.jsonl.xz").stat().st_mtime_ns == s1.stat().st_mtime_ns
    assert victim.read_bytes() == before
    assert victim.lstat().st_mtime_ns != s1.stat().st_mtime_ns


def test_rewritten_file_keeps_the_old_version_dated(tmp_path):      # rule 5
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    s1 = root / _PROJ / "s1.jsonl"
    old = s1.read_bytes()
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ
    old_mtime = (out / "s1.jsonl.xz").stat().st_mtime_ns
    s1.write_bytes(b'{"uuid": "rewritten"}\n'); _bump_mtime(s1)
    assert arc.mirror("claude-code", root).n_archived == 1
    [dated] = [n for n in _versions(out) if n != "s1.jsonl.xz"]
    assert _DATED.fullmatch(dated)
    stamp = datetime.fromtimestamp(old_mtime // 1_000_000_000, UTC)
    stamp = stamp.strftime("%Y%m%dT%H%M%S")
    assert dated == f"s1.jsonl.{stamp}.xz"                # the old main file's date, UTC
    assert _unpacked(out / dated) == old
    assert _unpacked(out / "s1.jsonl.xz") == s1.read_bytes()


def test_dated_name_already_taken_gets_a_counter(tmp_path):         # rule 5, name clash
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    s1 = root / _PROJ / "s1.jsonl"
    out = tmp_path / "arc/claude-code" / _PROJ
    fixed = 1_800_000_000 * 1_000_000_000
    for content in (b"one\n", b"two\n", b"three\n"):
        s1.write_bytes(content)
        os.utime(s1, ns=(fixed, fixed))                   # every version carries the same date
        arc.mirror("claude-code", root)
        fixed += 1000              # rule 1 must not hide the rewrite (NTFS counts in 100 ns)
    stamp = datetime.fromtimestamp(1_800_000_000, UTC).strftime("%Y%m%dT%H%M%S")
    assert _versions(out) == [f"s1.jsonl.{stamp}-2.xz", f"s1.jsonl.{stamp}.xz", "s1.jsonl.xz"]
    assert _unpacked(out / f"s1.jsonl.{stamp}.xz") == b"one\n"
    assert _unpacked(out / f"s1.jsonl.{stamp}-2.xz") == b"two\n"
    assert _unpacked(out / "s1.jsonl.xz") == b"three\n"


def test_older_copy_from_a_second_root_changes_nothing(tmp_path):   # rule 3
    a = _projects(tmp_path, "a"); b = _projects(tmp_path, "b"); arc = Archive(tmp_path / "arc")
    _append(a / _PROJ / "s1.jsonl", b'{"more": 1}\n')    # b holds the prefix of a's session
    assert arc.mirror("claude-code", a).n_archived == 4
    assert arc.mirror("claude-code", b).n_archived == 0
    assert arc.mirror("claude-code", a).n_archived == 0
    out = tmp_path / "arc/claude-code" / _PROJ
    assert _versions(out) == ["s1.jsonl.xz"]
    assert _unpacked(out / "s1.jsonl.xz") == (a / _PROJ / "s1.jsonl").read_bytes()


def test_two_roots_with_diverged_copies_do_not_swap(tmp_path):      # rules 3+5
    a = _projects(tmp_path, "a"); b = _projects(tmp_path, "b"); arc = Archive(tmp_path / "arc")
    _append(a / _PROJ / "s1.jsonl", b'{"from": "a"}\n')
    _append(b / _PROJ / "s1.jsonl", b'{"from": "b"}\n')
    _bump_mtime(b / _PROJ / "s1.jsonl")                    # Windows' clock ticks slower
    out = tmp_path / "arc/claude-code" / _PROJ
    assert arc.mirror("claude-code", a).n_archived == 4
    assert arc.mirror("claude-code", b).n_archived == 1
    assert arc.mirror("claude-code", a).n_archived == 0
    assert arc.mirror("claude-code", b).n_archived == 0
    names = _versions(out)
    assert len(names) == 2 and "s1.jsonl.xz" in names
    contents = {_unpacked(out / n) for n in names}
    assert contents == {(r / _PROJ / "s1.jsonl").read_bytes() for r in (a, b)}


def test_deleted_source_stays_in_the_archive(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    (root / _PROJ / "img.jpg").unlink()
    r = arc.mirror("claude-code", root)
    assert r.n_files == 3 and r.n_archived == 0
    assert (tmp_path / "arc/claude-code" / _PROJ / "img.jpg.xz").exists()


def test_archive_inside_the_root_is_skipped(tmp_path):
    root = _projects(tmp_path); arc = Archive(root / "archive")
    first = arc.mirror("claude-code", root)
    second = arc.mirror("claude-code", root)
    assert (first.n_files, first.n_archived) == (4, 4)
    assert (second.n_files, second.n_archived) == (4, 0)
    assert not (root / "archive/claude-code/archive").exists()


def test_archive_reached_through_another_spelling_is_skipped(tmp_path):
    root = _projects(tmp_path)
    arc = Archive(root / _PROJ / ".." / "archive")        # same folder, unresolved path
    arc.mirror("claude-code", root)
    assert arc.mirror("claude-code", root).n_files == 4
    assert not (root / "archive/claude-code/archive").exists()


def test_user_file_named_like_a_temporary_file_is_archived(tmp_path):
    root = _projects(tmp_path); arc = Archive(root / "archive")
    _file(root, f"{_PROJ}/.notes.tmp", b"mine")
    r = arc.mirror("claude-code", root)
    assert (r.n_files, r.n_archived) == (5, 5)
    assert _unpacked(root / "archive/claude-code" / _PROJ / ".notes.tmp.xz") == b"mine"


def _case_insensitive(tmp_path):
    probe = tmp_path / "case-probe"; probe.mkdir()
    return (tmp_path / "CASE-PROBE").exists()


def test_archive_spelled_in_other_case_is_skipped(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("needs a case-insensitive file system")
    root = _projects(tmp_path); (root / "archive").mkdir()
    arc = Archive(root / "ARCHIVE")                       # the folder on disk is `archive`
    arc.mirror("claude-code", root)
    second = arc.mirror("claude-code", root)
    assert (second.n_files, second.n_archived) == (4, 0)
    assert not (root / "archive/claude-code/archive").exists()


def test_root_inside_the_archive_spelled_in_other_case_is_refused(tmp_path):
    if not _case_insensitive(tmp_path):
        pytest.skip("needs a case-insensitive file system")
    root = _projects(tmp_path / "arc" / "claude-code")
    r = Archive(tmp_path / "ARC").mirror("claude-code", root)
    assert r.failed == [(str(root), f"is the archive folder {tmp_path / 'ARC'} or lies inside it")]
    assert not list((tmp_path / "arc/claude-code").glob("**/*.xz"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
@pytest.mark.parametrize("umask, mode", [(0o022, 0o644), (0o027, 0o640)])
def test_archive_files_follow_the_umask(tmp_path, umask, mode):
    old = os.umask(umask)
    try:
        arc = Archive(tmp_path / "arc")
        arc.keep("hermes", "mine", _file(tmp_path, "in/a.jsonl", b"x"))
        arc.mirror("claude-code", _projects(tmp_path))
    finally:
        os.umask(old)
    files = [*(tmp_path / "arc").rglob("*.xz")]
    assert len(files) == 5
    assert {stat.S_IMODE(f.stat().st_mode) for f in files} == {mode}


def test_root_that_is_the_archive_is_refused(tmp_path):
    root = _projects(tmp_path)
    link = tmp_path / "link"; link.symlink_to(root, target_is_directory=True)
    r = Archive(root).mirror("claude-code", link)          # same folder, other spelling
    assert (r.n_files, r.n_archived) == (0, 0)
    assert r.failed == [(str(link), f"is the archive folder {root} or lies inside it")]
    assert not (root / "claude-code").exists()


def test_root_inside_the_archive_is_refused(tmp_path):
    root = _projects(tmp_path / "arc" / "claude-code")    # e.g. the archive's own claude-code/
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert (r.n_files, r.n_archived) == (0, 0)
    assert r.failed == [(str(root), f"is the archive folder {tmp_path / 'arc'} or lies inside it")]
    assert not (tmp_path / "arc/claude-code/projects/claude-code").exists()
    assert not list((tmp_path / "arc/claude-code").glob("**/*.xz"))


def test_symlinks_are_not_followed(tmp_path):
    root = _projects(tmp_path)
    outside = _file(tmp_path, "outside/secret.jsonl", b"secret")
    (root / _PROJ / "link.jsonl").symlink_to(outside)
    (root / _PROJ / "linkdir").symlink_to(outside.parent, target_is_directory=True)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert r.n_files == 4 and r.failed == []
    out = tmp_path / "arc/claude-code" / _PROJ
    assert not (out / "link.jsonl.xz").exists() and not (out / "linkdir").exists()


def test_changed_mtime_after_mirror_is_compared_again(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    _bump_mtime(root / _PROJ / "s1.jsonl")                # same bytes, new date
    assert arc.mirror("claude-code", root).n_archived == 0      # rule 3: same content
    r = arc.mirror("claude-code", root)                   # main still has the old date: compares
    assert r.n_archived == 0 and r.failed == []
    assert _versions(tmp_path / "arc/claude-code" / _PROJ) == ["s1.jsonl.xz"]


def test_mtime_is_taken_before_the_source_is_read(tmp_path, monkeypatch):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    s1 = root / _PROJ / "s1.jsonl"
    before = s1.stat().st_mtime_ns
    import spine.archive as archive_mod
    real_write = archive_mod._write_xz
    def write_while_session_grows(src, dest, level, mtime_ns):
        if src == s1:
            _append(s1, b'{"late": 1}\n')               # the session grows during packing
        real_write(src, dest, level, mtime_ns)
    monkeypatch.setattr(archive_mod, "_write_xz", write_while_session_grows)
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz"
    assert out.stat().st_mtime_ns == before               # not the date of the grown file
    monkeypatch.setattr(archive_mod, "_write_xz", real_write)
    assert _unpacked(out) == s1.read_bytes()              # packed after it grew: same bytes
    r = arc.mirror("claude-code", root)                   # dates differ: compared, rule 3
    assert r.n_archived == 0 and r.failed == []


def test_broken_main_is_reported_kept_dated_and_replaced(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ
    (out / "s1.jsonl.xz").write_bytes(b"junk")
    s1 = root / _PROJ / "s1.jsonl"; s1.write_bytes(b'{"uuid": "changed"}\n'); _bump_mtime(s1)
    _append(root / _PROJ / "img.jpg", b"more")
    r = arc.mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(out / "s1.jsonl.xz")]   # names the archive file
    assert r.failed[0][1].startswith("LZMAError: ")
    assert r.n_files == 4 and r.n_archived == 2           # s1 (rule 5) and img.jpg
    assert _unpacked(out / "s1.jsonl.xz") == s1.read_bytes()
    [dated] = [n for n in _versions(out) if n != "s1.jsonl.xz"]
    assert _DATED.fullmatch(dated)
    assert (out / dated).read_bytes() == b"junk"          # the broken file is kept, renamed
    assert arc.mirror("claude-code", root).failed == []   # the session is archived again


def test_truncated_main_is_reported_too(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz"
    cut = out.read_bytes()[:-20]
    out.write_bytes(cut)
    s1 = root / _PROJ / "s1.jsonl"; _bump_mtime(s1)
    r = arc.mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(out)]
    assert r.failed[0][1].startswith("EOFError: ")
    assert _unpacked(out) == s1.read_bytes()
    assert [(out.parent / n).read_bytes() for n in _versions(out.parent)
            if n != "s1.jsonl.xz"] == [cut]


def test_broken_dated_version_is_reported_and_main_still_grows(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    arc.mirror("claude-code", root)
    out = tmp_path / "arc/claude-code" / _PROJ
    s1 = root / _PROJ / "s1.jsonl"; s1.write_bytes(b'{"uuid": "rewritten"}\n'); _bump_mtime(s1)
    arc.mirror("claude-code", root)                       # rule 5: the old main becomes dated
    [dated] = [n for n in _versions(out) if n != "s1.jsonl.xz"]
    (out / dated).write_bytes(b"junk")
    _append(s1, b'{"more": 1}\n')
    r = arc.mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(out / dated)]
    assert r.failed[0][1].startswith("LZMAError: ")
    assert r.n_archived == 1
    assert _versions(out) == sorted([dated, "s1.jsonl.xz"])   # rule 4: main replaced in place
    assert _unpacked(out / "s1.jsonl.xz") == s1.read_bytes()
    assert (out / dated).read_bytes() == b"junk"


def test_source_removed_during_the_run_is_skipped(tmp_path):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    def remove_s1(i, n, rel):
        if rel == f"{_PROJ}/img.jpg":                    # the file right before s1.jsonl
            s1.unlink()
    r = Archive(tmp_path / "arc").mirror("claude-code", root, remove_s1)
    assert r.failed == [] and r.n_files == 4 and r.n_archived == 3
    assert not (tmp_path / "arc/claude-code" / _PROJ / "s1.jsonl.xz").exists()


def test_source_removed_while_it_is_packed_is_skipped(tmp_path, monkeypatch):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    import spine.archive as archive_mod
    real_write = archive_mod._write_xz
    def remove_then_write(src, dest, level, mtime_ns):
        if src == s1:
            s1.unlink()
        real_write(src, dest, level, mtime_ns)
    monkeypatch.setattr(archive_mod, "_write_xz", remove_then_write)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert r.failed == [] and r.n_archived == 3
    assert list((tmp_path / "arc/claude-code" / _PROJ).glob(".*.tmp")) == []


def test_source_gone_after_its_folder_was_listed_is_skipped(tmp_path, monkeypatch):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    real_lstat = os.lstat
    def lstat_without_s1(path, *args, **kwargs):
        if Path(path) == s1:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return real_lstat(path, *args, **kwargs)
    monkeypatch.setattr(os, "lstat", lstat_without_s1)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert r.failed == [] and r.n_files == 3 and r.n_archived == 3


def test_subfolder_gone_after_it_was_listed_is_skipped(tmp_path, monkeypatch):
    root = _projects(tmp_path); sub = root / _PROJ / "s1" / "subagents"
    real_scandir = os.scandir
    removed = []
    def scandir_removing_sub(path=".", *args, **kwargs):
        if not removed and not isinstance(path, int) and Path(path) == sub:
            removed.append(sub)                   # once: rmtree may list `sub` through here
            shutil.rmtree(sub)                    # listed in its parent, then removed
        return real_scandir(path, *args, **kwargs)
    monkeypatch.setattr(os, "scandir", scandir_removing_sub)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert r.failed == [] and r.n_files == 3 and r.n_archived == 3


def test_extended_length_form_of_a_windows_path():
    assert _extended_length(r"C:\a\b") == r"\\?\C:\a\b"
    assert _extended_length(r"\\server\share\x") == r"\\?\UNC\server\share\x"
    assert _extended_length(r"\\?\C:\a") == r"\\?\C:\a"
    assert _extended_length(r"\\.\C:\a") == r"\\.\C:\a"
    assert _extended_length("C:/a/./b/../c") == r"\\?\C:\a\c"


def _windows_long_path(monkeypatch, path, plain_fails=True, extended_error=None):
    r"""Simulate Windows without LongPathsEnabled for `path`: `os.lstat` of it as spelled raises
    FileNotFoundError (unless not `plain_fails`); its extended-length form (`\\?\` + the path
    here) finds it, or raises `extended_error` when one is given."""
    real_lstat = os.lstat
    def lstat(p, *args, **kwargs):
        if not isinstance(p, int):
            s = os.fspath(p)
            if s.startswith("\\\\?\\"):
                if extended_error is not None and Path(s[4:]) == path:
                    raise extended_error
                return real_lstat(s[4:], *args, **kwargs)
            if plain_fails and Path(s) == path:
                raise FileNotFoundError(2, "No such file or directory", s)
        return real_lstat(p, *args, **kwargs)
    monkeypatch.setattr(archive_mod, "_WINDOWS", True)
    monkeypatch.setattr(archive_mod, "_extended_length", lambda p: "\\\\?\\" + p)
    monkeypatch.setattr(os, "lstat", lstat)


def test_existing_file_whose_lstat_says_not_found_is_reported(tmp_path, monkeypatch):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    _windows_long_path(monkeypatch, s1)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(s1)]
    assert r.failed[0][1].startswith("FileNotFoundError: ")
    assert r.n_files == 3 and r.n_archived == 3


def test_file_not_found_that_cannot_be_checked_again_is_reported(tmp_path, monkeypatch):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    _windows_long_path(monkeypatch, s1, extended_error=PermissionError(13, "Access is denied"))
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(s1)]
    assert r.failed[0][1].startswith("FileNotFoundError: ")
    assert r.n_files == 3 and r.n_archived == 3


def test_existing_file_not_found_while_it_is_packed_is_reported(tmp_path, monkeypatch):
    root = _projects(tmp_path); s1 = root / _PROJ / "s1.jsonl"
    _windows_long_path(monkeypatch, s1, plain_fails=False)
    real_write = archive_mod._write_xz
    def write_failing_s1(src, dest, level, mtime_ns):
        if src == s1:
            raise FileNotFoundError(2, "No such file or directory", str(src))
        real_write(src, dest, level, mtime_ns)
    monkeypatch.setattr(archive_mod, "_write_xz", write_failing_s1)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(s1)]
    assert r.failed[0][1].startswith("FileNotFoundError: ")
    assert r.n_files == 4 and r.n_archived == 3


def test_existing_subfolder_not_found_when_listed_is_reported(tmp_path, monkeypatch):
    root = _projects(tmp_path); sub = root / _PROJ / "s1" / "subagents"
    _windows_long_path(monkeypatch, sub)
    real_scandir = os.scandir
    def scandir_failing_sub(path=".", *args, **kwargs):
        if Path(path) == sub:
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return real_scandir(path, *args, **kwargs)
    monkeypatch.setattr(os, "scandir", scandir_failing_sub)
    r = Archive(tmp_path / "arc").mirror("claude-code", root)
    assert [path for path, _ in r.failed] == [str(sub)]
    assert r.failed[0][1].startswith("FileNotFoundError: ")
    assert r.n_files == 3 and r.n_archived == 3


def test_unreadable_source_file_is_reported_and_others_go_on(tmp_path):
    root = _projects(tmp_path)
    s1 = root / _PROJ / "s1.jsonl"; s1.chmod(0)
    try:
        r = Archive(tmp_path / "arc").mirror("claude-code", root)
    finally:
        s1.chmod(0o644)
    assert [path for path, _ in r.failed] == [str(s1)]
    assert r.failed[0][1].startswith("PermissionError: ")
    assert r.n_files == 4 and r.n_archived == 3
    assert list((tmp_path / "arc/claude-code" / _PROJ).glob(".*.tmp")) == []


def test_unreadable_root_is_one_failure(tmp_path):
    r = Archive(tmp_path / "arc").mirror("claude-code", tmp_path / "missing")
    assert r.n_files == 0 and r.n_archived == 0
    assert r.failed == [(str(tmp_path / "missing"), r.failed[0][1])]
    assert r.failed[0][1].startswith("FileNotFoundError: ")
    assert not (tmp_path / "arc").exists()


def test_unreadable_subfolder_is_reported_and_others_go_on(tmp_path):
    root = _projects(tmp_path)
    sub = root / _PROJ / "s1" / "subagents"; sub.chmod(0)
    try:
        r = Archive(tmp_path / "arc").mirror("claude-code", root)
    finally:
        sub.chmod(0o755)
    assert [path for path, _ in r.failed] == [str(sub)]
    assert r.n_files == 3 and r.n_archived == 3


def test_progress_names_written_files(tmp_path):
    root = _projects(tmp_path); arc = Archive(tmp_path / "arc")
    calls = []
    arc.mirror("claude-code", root, lambda i, n, rel: calls.append((i, n, rel)))
    assert calls == [(1, 4, f"{_PROJ}/img.jpg"), (2, 4, f"{_PROJ}/s1.jsonl"),
                     (3, 4, f"{_PROJ}/s1/subagents/a.jsonl"),
                     (4, 4, f"{_PROJ}/s1/tool-results/t.json")]
    calls.clear()
    _append(root / _PROJ / "s1/subagents/a.jsonl", b"x")
    arc.mirror("claude-code", root, lambda i, n, rel: calls.append((i, n, rel)))
    assert calls == [(3, 4, f"{_PROJ}/s1/subagents/a.jsonl")]


# --- keep_latest: a format's newest download, with a backup on loss (openwebui) ----------------

_OLD = b'[{"id": "c1", "messages": ["hi"]}]'
_NEW = b'[{"id": "c1", "messages": ["hi", "there"]}]'
_MAIN = "chat-export.json.xz"
_BACKUP = re.compile(r"chat-export\.json\.\d{8}T\d{6}(-\d+)?\.xz")


def _covered(answer):
    """A stub `covers` that answers `answer` and records each `(old, new)` it was asked."""
    calls = []
    def covers(old, new):
        calls.append((old, new))
        return answer
    covers.calls = calls
    return covers


def _latest_folder(tmp_path):
    return tmp_path / "arc" / "openwebui" / "home"


def _backups(folder):
    return sorted(p for p in folder.iterdir() if _BACKUP.fullmatch(p.name))


def test_keep_latest_first_file_becomes_main(tmp_path):
    src = _file(tmp_path, "in/chat-export-1.json", _OLD)
    covers = _covered(True)
    Archive(tmp_path / "arc").keep_latest("openwebui", "home", src, covers)
    folder = _latest_folder(tmp_path)
    assert [p.name for p in folder.iterdir()] == [_MAIN]
    assert _unpacked(folder / _MAIN) == _OLD
    assert covers.calls == []                             # nothing to compare with yet
    assert src.exists()                                   # the source is never removed


def test_keep_latest_covered_replaces_main_without_backup(tmp_path):
    arc = Archive(tmp_path / "arc")
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/a.json", _OLD), _covered(True))
    covers = _covered(True)
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/b.json", _NEW), covers)
    folder = _latest_folder(tmp_path)
    assert [p.name for p in folder.iterdir()] == [_MAIN]
    assert _unpacked(folder / _MAIN) == _NEW
    assert covers.calls == [(_OLD.decode(), _NEW.decode())]     # old main first, then the file


def test_keep_latest_not_covered_moves_main_to_backup(tmp_path):
    arc = Archive(tmp_path / "arc")
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/a.json", _OLD), _covered(True))
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/b.json", _NEW), _covered(False))
    folder = _latest_folder(tmp_path)
    [backup] = _backups(folder)
    assert _unpacked(backup) == _OLD
    assert _unpacked(folder / _MAIN) == _NEW
    assert len(list(folder.iterdir())) == 2


def test_keep_latest_unreadable_main_counts_as_not_covered(tmp_path):
    folder = _latest_folder(tmp_path)
    _file(folder, _MAIN, b"no xz at all")
    covers = _covered(True)
    Archive(tmp_path / "arc").keep_latest("openwebui", "home",
                                          _file(tmp_path, "in/a.json", _NEW), covers)
    [backup] = _backups(folder)
    assert backup.read_bytes() == b"no xz at all"         # the broken file is kept, as it was
    assert _unpacked(folder / _MAIN) == _NEW
    assert covers.calls == []


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
def test_keep_latest_failure_leaves_source_and_no_temp(tmp_path):
    arc = Archive(tmp_path / "arc")
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/a.json", _OLD), _covered(True))
    folder = _latest_folder(tmp_path)
    src = _file(tmp_path, "in/b.json", _NEW)
    folder.chmod(0o555)
    try:
        with pytest.raises(OSError):
            arc.keep_latest("openwebui", "home", src, _covered(True))
        names = [p.name for p in folder.iterdir()]
    finally:
        folder.chmod(0o755)
    assert names == [_MAIN]                               # no `.tmp`, no backup
    assert _unpacked(folder / _MAIN) == _OLD
    assert src.read_bytes() == _NEW


def test_keep_latest_never_deletes(tmp_path):
    arc = Archive(tmp_path / "arc")
    contents = [b'["one"]', b'["two"]', b'["three"]']
    for i, data in enumerate(contents):
        arc.keep_latest("openwebui", "home", _file(tmp_path, f"in/{i}.json", data),
                        _covered(False))
    folder = _latest_folder(tmp_path)
    backups = _backups(folder)
    assert len(backups) == 2 and len(list(folder.iterdir())) == 3
    assert sorted(_unpacked(b) for b in backups) == sorted(contents[:2])
    assert _unpacked(folder / _MAIN) == contents[2]


def test_keep_latest_with_the_openwebui_covers(tmp_path):
    from spine.normalizer.openwebui import OpenWebUINormalizer
    fix = Path(__file__).parent / "fixtures" / "openwebui"
    covers = OpenWebUINormalizer().covers
    arc = Archive(tmp_path / "arc")
    basic = (fix / "chat-export-basic.json").read_bytes()
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/a.json", basic), covers)
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/b.json", basic), covers)
    folder = _latest_folder(tmp_path)
    assert _backups(folder) == []                         # the same download covers itself
    other = (fix / "chat-export-attachments.json").read_bytes()
    arc.keep_latest("openwebui", "home", _file(tmp_path, "in/c.json", other), covers)
    [backup] = _backups(folder)                           # basic's chats are gone in `other`
    assert _unpacked(backup) == basic
    assert _unpacked(folder / _MAIN) == other
