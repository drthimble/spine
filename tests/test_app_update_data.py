"""What an update saves of the three apps, and its way back."""
import ast
import errno
import json
import os
import shutil
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from spine_app import update_data
from spine_app.update_data import StepFailed, back_up, restore_data
from tests.wiki_helpers import git

SIDES = ("-wal", "-shm", "-journal")


def _database(path, table="chats"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as con, con:
        con.execute(f"CREATE TABLE {table} (title)")
        con.execute(f"INSERT INTO {table} VALUES ('first')")


def _listed(databases=(), files=(), folders=()):
    return {"version": 1, "build": "26l30o11",
            "databases": [str(path) for path in databases],
            "files": [str(path) for path in files],
            "folders": [str(path) for path in folders]}


@pytest.fixture
def data(tmp_path):
    """The data of the three apps: a config that is a link, a wiki that is a git repository with
    links in it, one of them dangling, and keys only the user may read."""
    data = tmp_path / "data"
    _database(data / "spine.db")
    _database(data / "thalamus" / "thalamus.db", "calls")
    _database(data / "colliculus" / "colliculus.db", "questions")
    (data / "dotfiles").mkdir()
    (data / "dotfiles" / "my.toml").write_bytes(b'db = "spine.db"\r\n')
    (data / "spine.toml").symlink_to(data / "dotfiles" / "my.toml")
    (data / "tags.txt").write_text("python\n", encoding="utf-8")
    (data / "secrets").mkdir()
    (data / "secrets" / "key").write_text("s3cret", encoding="utf-8")
    (data / "secrets" / "key").chmod(0o600)
    (data / "secrets").chmod(0o700)
    wiki = data / "wikis" / "home"
    wiki.mkdir(parents=True)
    (wiki / "page.md").write_text("# Page\n", encoding="utf-8")
    (wiki / "same.md").symlink_to("page.md")
    (wiki / "gone.md").symlink_to("nowhere.md")
    (wiki / "outside").symlink_to(data / "dotfiles", target_is_directory=True)
    git(wiki, "init", "-q")
    git(wiki, "add", ".")
    git(wiki, "commit", "-q", "-m", "first")
    return data


@pytest.fixture
def plan(tmp_path, data):
    installer = tmp_path / "updates" / "installer"
    installer.mkdir(parents=True)
    (installer / "build.txt").write_text("26l30o11\n", encoding="utf-8")
    (installer / "install.sh").write_text("exit 0\n", encoding="utf-8")
    return {
        "version": 1, "to": "27a14p20",
        "from": {"spine": "26l30o11", "thalamus": "26l30o11", "colliculus": "26l30o11"},
        "updates": str(tmp_path / "updates"), "installer": str(tmp_path / "updates" / "new" / "x"),
        "programs": {"spine": "/bin/a", "thalamus": "/bin/b", "colliculus": "/bin/c"},
        "lists": {
            "spine": _listed([data / "spine.db"], [data / "dotfiles" / "my.toml", data / "tags.txt"],
                             [data / "secrets", data / "wikis"]),
            "thalamus": _listed([data / "thalamus" / "thalamus.db"]),
            "colliculus": _listed([data / "colliculus" / "colliculus.db"])}}


def _dump(path):
    with closing(sqlite3.connect(path)) as con:
        return tuple(con.iterdump())


def snapshot(folder):
    """{path: (what it holds, its mode)}; a link by where it points, a database by its dump."""
    found = {}
    for top, folders, files in os.walk(folder):
        for name in folders + files:
            path = Path(top, name)
            if name.endswith(SIDES):
                continue
            if path.is_symlink():
                held, mode = os.readlink(path), None
            else:
                held = None if path.is_dir() else _dump(path) if path.suffix == ".db" else path.read_bytes()
                mode = stat.S_IMODE(path.stat().st_mode)
            found[path.relative_to(folder).as_posix()] = (held, mode)
    return found


def spoil(data):
    """What a new version may do before it turns out not to work."""
    with closing(sqlite3.connect(data / "spine.db")) as con, con:
        con.execute("CREATE TABLE new_table (x)")
        con.execute("DELETE FROM chats")
    (data / "dotfiles" / "my.toml").write_text("changed = true\n", encoding="utf-8")
    update_data._remove(data / "wikis" / "home")
    (data / "wikis" / "other").mkdir()
    (data / "wikis" / "other" / "new.md").write_text("new", encoding="utf-8")
    (data / "secrets" / "new-key").write_text("new", encoding="utf-8")
    (data / "tags.txt").unlink()


def full_disk_at(call):
    """A _copy whose `call`-th call leaves half a file and fails."""
    real, calls = update_data._copy, []

    def copy(source, target, *args):
        calls.append(target)
        if len(calls) == call:
            Path(target).write_bytes(b"half")
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(target))
        return real(source, target, *args)
    return copy


def asides(data):
    return [path for path in data.rglob("*.update-*")]


def test_a_round_trip_brings_back_every_byte(tmp_path, data, plan):
    before = snapshot(data)
    back_up(plan, tmp_path / "backup")
    assert snapshot(data) == before
    spoil(data)
    assert snapshot(data) != before
    restore_data(tmp_path / "backup")
    assert snapshot(data) == before
    assert (data / "spine.toml").is_symlink()
    assert asides(data) == []


def test_the_backup_holds_the_installer_the_helper_and_what_a_restore_needs(tmp_path, plan):
    backup = tmp_path / "backup"
    back_up(plan, backup)
    assert (backup / "installer" / "build.txt").read_text(encoding="utf-8") == "26l30o11\n"
    for name in ("update_helper.py", "update_data.py"):
        source = Path(update_data.__file__).with_name(name)
        assert (backup / name).read_bytes() == source.read_bytes()
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    for key in ("version", "from", "programs", "updates"):
        assert manifest[key] == plan[key]
    assert {entry["kind"] for entry in manifest["entries"]} == {"database", "file", "folder"}
    for entry in manifest["entries"]:
        app, _, name = entry["copy"].partition("/")
        assert entry["path"] in [path for kind in ("databases", "files", "folders")
                                 for path in plan["lists"][app][kind]]
        assert name.partition("-")[0].isdigit() and name.partition("-")[2] == Path(entry["path"]).name
        assert (backup / entry["copy"]).exists()


def test_a_database_with_an_open_wal_is_copied_whole(tmp_path, data, plan):
    with closing(sqlite3.connect(data / "spine.db")) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO chats VALUES ('last')")
        con.commit()                            # still in the -wal, the connection stays open
        assert (data / "spine.db-wal").stat().st_size
        back_up(plan, tmp_path / "backup")
    [copy] = (tmp_path / "backup" / "spine").glob("*spine.db*")
    with closing(sqlite3.connect(copy)) as con:
        assert ("last",) in con.execute("SELECT * FROM chats").fetchall()


def test_the_wal_of_the_new_version_is_not_applied_to_the_former_database(tmp_path, data, plan):
    before = _dump(data / "spine.db")
    back_up(plan, tmp_path / "backup")
    for side in SIDES:
        (data / f"spine.db{side}").write_bytes(b"of the new version")
    restore_data(tmp_path / "backup")
    assert not any((data / f"spine.db{side}").exists() for side in SIDES)
    assert _dump(data / "spine.db") == before


def test_a_damaged_database_stops_the_backup(tmp_path, data, plan):
    path = data / "thalamus" / "thalamus.db"
    with closing(sqlite3.connect(path)) as con, con:
        con.executemany("INSERT INTO calls VALUES (?)", [("x" * 500,)] * 200)
    raw = bytearray(path.read_bytes())
    raw[8192:20480] = b"\xff" * 12288           # pages of the table, the header stays good
    path.write_bytes(raw)
    with pytest.raises(StepFailed, match="thalamus.db"):
        back_up(plan, tmp_path / "backup")
    assert not (tmp_path / "backup" / "manifest.json").exists()


def test_a_file_that_is_no_database_stops_the_backup(tmp_path, data, plan):
    (data / "spine.db").write_bytes(b"no database" * 500)
    with pytest.raises(StepFailed, match="spine.db"):
        back_up(plan, tmp_path / "backup")


def test_a_database_another_program_holds_stops_the_backup_instead_of_hanging(
        tmp_path, data, plan, monkeypatch):
    monkeypatch.setattr(update_data, "BUSY_WAIT", 0.1)
    with closing(sqlite3.connect(data / "spine.db")) as con:
        con.execute("BEGIN EXCLUSIVE")
        with pytest.raises(StepFailed, match="spine.db"):
            back_up(plan, tmp_path / "backup")


@pytest.mark.parametrize("gone", ["spine.db", "tags.txt", "secrets"])
def test_a_listed_path_that_is_gone_stops_the_backup(tmp_path, data, plan, gone):
    update_data._remove(data / gone)
    with pytest.raises(StepFailed, match=gone):
        back_up(plan, tmp_path / "backup")
    assert not (data / gone).exists()


def test_without_the_kept_installer_there_is_no_backup(tmp_path, plan):
    shutil.rmtree(tmp_path / "updates" / "installer")
    with pytest.raises(StepFailed, match="installer"):
        back_up(plan, tmp_path / "backup")


def test_a_full_disk_leaves_no_half_backup(tmp_path, data, plan, monkeypatch):
    before = snapshot(data)
    monkeypatch.setattr(update_data, "_copy", full_disk_at(3))
    with pytest.raises(StepFailed, match=os.strerror(errno.ENOSPC)):
        back_up(plan, tmp_path / "backup")
    assert not (tmp_path / "backup").exists()
    assert snapshot(data) == before


def test_a_backup_starts_with_an_empty_folder(tmp_path, plan):
    (tmp_path / "backup" / "spine").mkdir(parents=True)
    (tmp_path / "backup" / "spine" / "99-old").write_text("old", encoding="utf-8")
    back_up(plan, tmp_path / "backup")
    assert not (tmp_path / "backup" / "spine" / "99-old").exists()


@pytest.mark.parametrize("call", range(1, 8))
def test_a_copy_that_fails_leaves_the_data_as_they_were(tmp_path, data, plan, monkeypatch, call):
    back_up(plan, tmp_path / "backup")
    spoil(data)
    spoilt = snapshot(data)
    with monkeypatch.context() as patch:
        patch.setattr(update_data, "_copy", full_disk_at(call))
        with pytest.raises(StepFailed, match=os.strerror(errno.ENOSPC)):
            restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt
    assert asides(data) == []


def test_a_failed_restore_removes_the_folders_it_made(tmp_path, data, plan, monkeypatch):
    back_up(plan, tmp_path / "backup")
    shutil.rmtree(data / "colliculus")
    with monkeypatch.context() as patch:
        patch.setattr(update_data, "_copy", full_disk_at(7))
        with pytest.raises(StepFailed):
            restore_data(tmp_path / "backup")
    assert not (data / "colliculus").exists()
    restore_data(tmp_path / "backup")
    assert (data / "colliculus" / "colliculus.db").is_file()


def test_what_cannot_be_renamed_stays_where_it_is(tmp_path, data, plan, monkeypatch):
    back_up(plan, tmp_path / "backup")
    spoil(data)
    spoilt, real = snapshot(data), os.rename

    def rename(source, target):
        if Path(source).name == "thalamus.db":
            raise PermissionError(errno.EACCES, "in use", str(source))
        real(source, target)
    monkeypatch.setattr(update_data, "RENAME_WAIT", 0.0)
    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(StepFailed, match="thalamus.db"):
        restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt


def test_data_that_cannot_go_back_are_named_and_kept(tmp_path, data, plan, monkeypatch):
    back_up(plan, tmp_path / "backup")
    spoil(data)
    real = os.rename

    def rename(source, target):
        if Path(source).name == "my.toml.update-aside":
            raise PermissionError(errno.EACCES, "in use", str(source))
        real(source, target)
    monkeypatch.setattr(update_data, "RENAME_WAIT", 0.0)
    monkeypatch.setattr(os, "rename", rename)
    monkeypatch.setattr(update_data, "_copy", full_disk_at(7))
    with pytest.raises(StepFailed, match="my.toml.update-aside"):
        restore_data(tmp_path / "backup")
    kept = data / "dotfiles" / "my.toml.update-aside"
    assert kept.read_text(encoding="utf-8") == "changed = true\n"
    assert (data / "wikis" / "other" / "new.md").is_file()     # the others went back


def test_a_file_still_open_is_renamed_once_it_is_free(tmp_path, data, plan, monkeypatch):
    before = snapshot(data)
    back_up(plan, tmp_path / "backup")
    spoil(data)
    refusals, real = [1, 2, 3], os.rename

    def rename(source, target):
        if refusals:
            refusals.pop()
            raise PermissionError(errno.EACCES, "in use", str(source))
        real(source, target)
    monkeypatch.setattr(update_data, "RENAME_WAIT", 10.0)
    monkeypatch.setattr(os, "rename", rename)
    restore_data(tmp_path / "backup")
    assert snapshot(data) == before


class Killed(BaseException):
    """The power went."""


CHANGES = ("rename", "replace", "unlink", "rmdir", "mkdir", "chmod", "symlink")


@contextmanager
def power_cut(monkeypatch, step):
    """The process ends before its `step`-th change on the disk (a copied file ends half-written),
    and does nothing after it, no undoing either. Yields the list of the changes made."""
    made = []

    def dying(real, half=None):
        def call(*args, **kw):
            if len(made) >= step:
                if half and len(made) == step:
                    made.append("died")
                    half(*args)
                raise Killed
            made.append(real.__name__)
            return real(*args, **kw)
        return call

    def half(source, target, **_kw):
        Path(target).write_bytes(Path(source).read_bytes()[:3])
    with monkeypatch.context() as patch:
        for name in CHANGES:
            patch.setattr(os, name, dying(getattr(os, name)))
        patch.setattr(shutil, "copyfile", dying(shutil.copyfile, half))
        yield made


@contextmanager
def full_disk(monkeypatch, room=0):
    """No room for more than `room` copied files."""
    real, copied = shutil.copyfile, []

    def copyfile(source, target, **kw):
        if len(copied) >= room:
            Path(target).write_bytes(b"")
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(target))
        copied.append(target)
        return real(source, target, **kw)
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copyfile", copyfile)
        yield


class Restore:
    """A small instance before a restore, which can be set up again for each point of a cut: with
    a database in a listed folder, one with a WAL, and a file, a folder and a parent folder that
    are gone."""

    def __init__(self, tmp_path):
        self.data, self.backup = tmp_path / "small", tmp_path / "backup"
        self.kept = tmp_path / "kept"
        data = self.data
        _database(data / "a.db")
        _database(data / "wiki" / "inner.db")
        _database(data / "gone" / "c.db")
        for name in ("wiki/page.md", "secrets/key", "lost/page.md", "tags.txt", "a.toml"):
            (data / name).parent.mkdir(exist_ok=True)
            (data / name).write_text(f"former {name}", encoding="utf-8")
        (data / "wiki" / "link.md").symlink_to("page.md")
        (tmp_path / "updates" / "installer").mkdir(parents=True)
        self.plan = {
            "version": 1, "from": {}, "programs": {}, "updates": str(tmp_path / "updates"),
            "lists": {"spine": _listed(
                [data / "a.db", data / "wiki" / "inner.db", data / "gone" / "c.db"],
                [data / "tags.txt", data / "a.toml"],
                [data / "wiki", data / "secrets", data / "lost"])}}
        back_up(self.plan, self.backup)
        shutil.rmtree(data / "gone")
        shutil.rmtree(data / "lost")
        (data / "tags.txt").unlink()
        (data / "a.toml").write_text("new a.toml", encoding="utf-8")
        (data / "wiki" / "page.md").write_text("new page", encoding="utf-8")
        (data / "wiki" / "new.md").write_text("new", encoding="utf-8")
        (data / "secrets" / "key").write_text("new key", encoding="utf-8")
        _row_in_the_wal(data / "a.db", "new")
        shutil.copytree(data, self.kept, symlinks=True)
        self.originals = self.contents()
        restore_data(self.backup)
        self.restored = self.tree()
        assert self.restored["tags.txt"][0] == b"former tags.txt"
        assert "a.db-wal" not in self.restored

    def reset(self):
        update_data._remove(self.data)
        shutil.copytree(self.kept, self.data, symlinks=True)

    def tree(self):
        """{path: (content, mode)}, byte by byte, leftovers and side files included."""
        found = {}
        for path in self.data.rglob("*"):
            if path.is_symlink():       # without its mode: shutil sets none while os.chmod is patched
                found[path.relative_to(self.data).as_posix()] = (os.readlink(path), None)
                continue
            held = path.read_bytes() if path.is_file() else None
            found[path.relative_to(self.data).as_posix()] = (held, path.stat().st_mode)
        return found

    def contents(self):
        return {held for held, _ in self.tree().values() if isinstance(held, bytes)}

    def is_restored(self):
        """Whether the backup's state is there, with or without leftovers."""
        return self.restored.items() <= self.tree().items()


def _row_in_the_wal(path, title):
    """Commit a row that is only in the -wal, as an app leaves it that was killed."""
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO chats VALUES (?)", (title,))
        con.commit()
        kept = {side: path.with_name(path.name + side).read_bytes() for side in ("", "-wal")}
    for side, content in kept.items():
        path.with_name(path.name + side).write_bytes(content)


@pytest.fixture
def small(tmp_path, monkeypatch):
    monkeypatch.setattr(update_data, "_sync", lambda file: None)      # hundreds of restores
    return Restore(tmp_path)


def _cut(small, monkeypatch, step):
    """A restore cut off at `step`; False when it was through before."""
    with power_cut(monkeypatch, step):
        try:
            restore_data(small.backup)
        except Killed:
            return True
    return False


def _every_cut(small, monkeypatch):
    step = 0
    while small.reset() or _cut(small, monkeypatch, step):
        yield step
        step += 1
    assert step > 30                            # it did go through all of them


def test_a_restore_cut_off_anywhere_can_be_run_again(small, monkeypatch):
    for step in _every_cut(small, monkeypatch):
        assert restore_data(small.backup) == [], step
        assert small.tree() == small.restored, step


@pytest.mark.parametrize("room", [0, 1, 4, 7])
def test_a_failing_run_after_a_cut_changes_and_loses_nothing(small, monkeypatch, room):
    for step in _every_cut(small, monkeypatch):
        found = small.tree()
        with full_disk(monkeypatch, room), pytest.raises(StepFailed, match="space"):
            restore_data(small.backup)
        assert small.tree() == found, step
        assert small.is_restored() or small.originals <= small.contents(), step
        assert restore_data(small.backup) == [], step
        assert small.tree() == small.restored, step


def test_runs_cut_off_again_and_again_lose_nothing(small, monkeypatch):
    for step in range(0, 60, 7):
        for again in range(0, 60, 7):
            small.reset()
            kept = small.originals
            for each in (step, again, step):
                _cut(small, monkeypatch, each)
                if small.is_restored():     # the originals may go, this is what counts now
                    kept = {held for held, _ in small.restored.values() if isinstance(held, bytes)}
                assert kept <= small.contents(), (step, again)
            assert restore_data(small.backup) == [], (step, again)
            assert small.tree() == small.restored, (step, again)


def test_what_was_written_between_two_runs_survives_a_failing_one(small, monkeypatch):
    """The user goes on with the apps after a cut: none of that may go with a later failure."""
    for step in _every_cut(small, monkeypatch):
        database = small.data / "a.db"
        untouched = not list(small.data.glob("a.db*.update-aside"))
        if untouched:
            _row_in_the_wal(database, "since")
        for name in ("tags.txt", "lost/since.md", "gone/since.txt"):
            (small.data / name).parent.mkdir(exist_ok=True)
            (small.data / name).write_text("since", encoding="utf-8")
        found = small.tree()
        with full_disk(monkeypatch, 7), pytest.raises(StepFailed):
            restore_data(small.backup)
        assert small.tree() == found, step
        if untouched:
            with closing(sqlite3.connect(database)) as con:
                assert ("since",) in con.execute("SELECT * FROM chats").fetchall(), step


def test_a_second_failing_run_keeps_what_the_first_could_not_undo(small, monkeypatch):
    real = os.rename

    def rename(source, target):
        if Path(source).name == "a.db.update-aside":
            raise PermissionError(errno.EACCES, "in use", str(source))
        real(source, target)
    monkeypatch.setattr(update_data, "RENAME_WAIT", 0.0)
    small.reset()
    with monkeypatch.context() as patch, full_disk(monkeypatch, 7):
        patch.setattr(os, "rename", rename)
        with pytest.raises(StepFailed, match="a.db.update-aside"):
            restore_data(small.backup)
        found = small.tree()
        assert "a.db.update-aside" in found
        with pytest.raises(StepFailed):
            restore_data(small.backup)
    assert small.tree() == found
    assert small.originals <= small.contents()


def test_leftovers_of_a_restore_do_not_stop_a_backup(small, monkeypatch):
    small.reset()
    restore_data(small.backup)
    (small.data / "a.toml.update-aside").write_text("left", encoding="utf-8")
    (small.data / "a.toml.update-aside-2").write_text("left", encoding="utf-8")
    (small.data / "a.toml.update-aside-old").write_text("the user's", encoding="utf-8")
    back_up(small.plan, small.backup)
    assert restore_data(small.backup) == []
    assert [path.name for path in asides(small.data)] == ["a.toml.update-aside-old"]


def test_what_cannot_be_removed_at_the_end_is_returned(small, monkeypatch):
    small.reset()
    real = update_data._remove

    def remove(path):
        if path.name == "secrets.update-aside":
            raise PermissionError(errno.EACCES, "in use", str(path))
        real(path)
    with monkeypatch.context() as patch:
        patch.setattr(update_data, "_remove", remove)
        assert restore_data(small.backup) == [small.data / "secrets.update-aside"]
    assert small.is_restored()
    assert restore_data(small.backup) == []     # no obstacle to a later run, which removes it
    assert small.tree() == small.restored


def test_what_the_finder_leaves_in_a_backup_does_not_spoil_it(small):
    small.reset()
    for folder in [small.backup, *(path for path in small.backup.rglob("*") if path.is_dir())]:
        (folder / ".DS_Store").write_bytes(b"finder")
    assert restore_data(small.backup) == []
    assert small.is_restored()


def test_what_a_file_manager_rewrites_in_a_backup_does_not_spoil_it(tmp_path, data, plan):
    """Saved with a wiki, then changed or removed while someone looks into the backup."""
    junk = (".DS_Store", "Thumbs.db", "desktop.ini")
    for name in junk:
        (data / "wikis" / "home" / name).write_bytes(b"saved")
    back_up(plan, tmp_path / "backup")
    [copy] = (tmp_path / "backup" / "spine").glob("*-wikis")
    for name in junk[:2]:
        (copy / "home" / name).write_bytes(b"written anew, and longer")
    (copy / "home" / junk[2]).unlink()
    spoil(data)
    assert restore_data(tmp_path / "backup") == []
    assert (data / "wikis" / "home" / "page.md").is_file()


def _zero(path):
    path.write_bytes(bytes(path.stat().st_size))


def _truncate(path):
    path.write_bytes(path.read_bytes()[:-1])


@pytest.mark.parametrize("copy, harm", [
    ("*-spine.db", _zero), ("*-spine.db", _truncate), ("*-tags.txt", _truncate),
    ("*-wikis/home/page.md", _truncate), ("*-wikis/home/page.md", Path.unlink),
    ("*-wikis/home/same.md", Path.unlink)])
def test_a_harmed_copy_is_refused_before_anything_changes(tmp_path, data, plan, copy, harm):
    backup = tmp_path / "backup"
    back_up(plan, backup)
    [path] = (backup / "spine").glob(copy)
    harm(path)
    spoil(data)
    spoilt = snapshot(data)
    top = path.relative_to(backup / "spine").parts[0]
    with pytest.raises(StepFailed, match=top):
        restore_data(backup)
    assert snapshot(data) == spoilt
    assert asides(data) == []


def test_checking_a_backup_writes_nothing_into_it(tmp_path, data, plan):
    with closing(sqlite3.connect(data / "spine.db")) as con:
        con.execute("PRAGMA journal_mode=WAL")
    backup = tmp_path / "backup"
    back_up(plan, backup)
    names = sorted(backup.rglob("*"))
    restore_data(backup)
    assert sorted(backup.rglob("*")) == names


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="no file flags on this system")
def test_a_locked_file_blocks_no_later_run(tmp_path, data, plan):
    """Locked in the Finder: the copy is locked too, the original stays so."""
    page = data / "wikis" / "home" / "page.md"
    os.chflags(page, stat.UF_IMMUTABLE)
    try:
        for _ in range(2):
            back_up(plan, tmp_path / "backup")
            assert page.stat().st_flags & stat.UF_IMMUTABLE
            assert restore_data(tmp_path / "backup") == []
            assert page.stat().st_flags & stat.UF_IMMUTABLE
        assert asides(data) == []
    finally:
        for path in tmp_path.rglob("page.md"):
            os.chflags(path, 0)


def test_wiki_links_and_git_folders_come_back_as_they_were(tmp_path, data, plan):
    wiki = data / "wikis" / "home"
    head = git(wiki, "rev-parse", "HEAD").stdout
    back_up(plan, tmp_path / "backup")
    [copy] = (tmp_path / "backup" / "spine").glob("*-wikis")
    assert (copy / "home" / "outside").is_symlink()
    spoil(data)
    restore_data(tmp_path / "backup")
    assert os.readlink(wiki / "same.md") == "page.md"
    assert os.readlink(wiki / "gone.md") == "nowhere.md"
    assert (wiki / "outside").is_symlink()
    assert git(wiki, "status", "--porcelain").stdout == ""
    assert git(wiki, "rev-parse", "HEAD").stdout == head


def test_each_path_is_saved_once(tmp_path, data, plan):
    """A database within a listed folder is copied as a database; the rest comes with the folder."""
    wikis = data / "wikis"
    _database(wikis / "inner.db")
    plan["lists"]["spine"] = _listed(
        [wikis / "inner.db", data / "spine.db"], [wikis / "home" / "page.md", data / "tags.txt"],
        [wikis / "home", data / "secrets", wikis])
    plan["lists"]["thalamus"]["folders"] = [str(wikis)]
    before = snapshot(data)
    with closing(sqlite3.connect(wikis / "inner.db")) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO chats VALUES ('last')")
        con.commit()
        back_up(plan, tmp_path / "backup")
    entries = json.loads((tmp_path / "backup" / "manifest.json").read_text(encoding="utf-8"))["entries"]
    names = [Path(entry["path"]).name for entry in entries]
    assert sorted(names) == ["colliculus.db", "inner.db", "secrets", "spine.db", "tags.txt",
                             "thalamus.db", "wikis"]
    [copy] = (tmp_path / "backup" / "spine").glob("*-wikis")
    assert [path.name for path in copy.iterdir()] == ["home"]
    update_data._remove(wikis)
    restore_data(tmp_path / "backup")
    with closing(sqlite3.connect(wikis / "inner.db")) as con:
        assert con.execute("SELECT * FROM chats").fetchall() == [("first",), ("last",)]
    after = snapshot(data)
    del before["wikis/inner.db"], after["wikis/inner.db"]
    assert after == before


def test_a_failed_restore_puts_back_a_database_within_a_listed_folder(
        tmp_path, data, plan, monkeypatch):
    _database(data / "wikis" / "inner.db")
    plan["lists"]["spine"]["databases"].append(str(data / "wikis" / "inner.db"))
    back_up(plan, tmp_path / "backup")
    spoil(data)
    spoilt = snapshot(data)
    monkeypatch.setattr(update_data, "_copy", full_disk_at(8))
    with pytest.raises(StepFailed):
        restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt


def test_what_the_lists_did_not_name_is_never_touched(tmp_path, data, plan):
    back_up(plan, tmp_path / "backup")
    (data / "new.toml").write_text("of the new version", encoding="utf-8")
    (data / "dotfiles" / "other.toml").write_text("someone else's", encoding="utf-8")
    restore_data(tmp_path / "backup")
    assert (data / "new.toml").read_text(encoding="utf-8") == "of the new version"
    assert (data / "dotfiles" / "other.toml").read_text(encoding="utf-8") == "someone else's"


@pytest.mark.parametrize("folder", [".", "updates", "updates/installer"])
def test_a_listed_folder_that_overlaps_the_updates_is_refused(tmp_path, plan, folder):
    """A backup within the folder it copies would copy itself, and a restore move itself away."""
    plan["lists"]["spine"]["folders"].append(str(tmp_path / folder))
    with pytest.raises(StepFailed, match="updates"):
        back_up(plan, tmp_path / "updates" / "backup-new")
    assert (tmp_path / "updates" / "installer" / "build.txt").is_file()


@pytest.mark.parametrize("manifest", [None, "{", "[]", "{}", '{"entries": [{}]}'])
def test_a_backup_without_a_readable_manifest_is_refused(tmp_path, data, plan, manifest):
    back_up(plan, tmp_path / "backup")
    (tmp_path / "backup" / "manifest.json").unlink()
    if manifest is not None:
        (tmp_path / "backup" / "manifest.json").write_text(manifest, encoding="utf-8")
    spoil(data)
    spoilt = snapshot(data)
    with pytest.raises(StepFailed, match="manifest.json"):
        restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt


def test_a_backup_that_lost_a_copy_is_refused(tmp_path, data, plan):
    back_up(plan, tmp_path / "backup")
    [copy] = (tmp_path / "backup" / "colliculus").iterdir()
    copy.unlink()
    spoil(data)
    spoilt = snapshot(data)
    with pytest.raises(StepFailed, match="colliculus.db"):
        restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt


def test_the_backup_is_the_users_alone(tmp_path, data, plan):
    (data / "secrets" / "key").chmod(0o640)
    (data / "spine.db").chmod(0o600)
    backup = tmp_path / "backup"
    back_up(plan, backup)
    for folder in (backup, backup / "spine", backup / "thalamus", backup / "colliculus"):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    [secrets] = (backup / "spine").glob("*-secrets")
    [database] = (backup / "spine").glob("*-spine.db")
    assert stat.S_IMODE((secrets / "key").stat().st_mode) == 0o640
    assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_a_folder_that_may_not_be_written_comes_back(tmp_path, data, plan):
    locked = data / "wikis" / "locked"
    locked.mkdir()
    (locked / "page.md").write_text("kept", encoding="utf-8")
    locked.chmod(0o500)
    before = snapshot(data)
    try:
        back_up(plan, tmp_path / "backup")
        restore_data(tmp_path / "backup")
        assert snapshot(data) == before
        assert asides(data) == []
        back_up(plan, tmp_path / "backup")      # over the former one, locked folder included
    finally:
        for path in tmp_path.rglob("locked"):
            path.chmod(0o700)


def test_a_file_that_cannot_be_read_stops_the_backup_and_is_named(tmp_path, data, plan):
    page = data / "wikis" / "home" / "page.md"
    page.chmod(0)
    with pytest.raises(StepFailed, match="page.md"):
        back_up(plan, tmp_path / "backup")


def test_a_folder_copied_in_part_is_taken_back(tmp_path, data, plan):
    back_up(plan, tmp_path / "backup")
    spoil(data)
    spoilt = snapshot(data)
    [copy] = (tmp_path / "backup" / "spine").glob("*-wikis")
    (copy / "home" / "page.md").chmod(0)
    with pytest.raises(StepFailed, match="page.md"):
        restore_data(tmp_path / "backup")
    assert snapshot(data) == spoilt
    assert asides(data) == []


def test_a_pipe_in_a_folder_does_not_stop_the_backup(tmp_path, data, plan):
    """git's fsmonitor leaves a socket in .git: nothing to save, and reading one never ends."""
    os.mkfifo(data / "wikis" / "home" / ".git" / "pipe")
    back_up(plan, tmp_path / "backup")
    [copy] = (tmp_path / "backup" / "spine").glob("*-wikis")
    assert (copy / "home" / ".git" / "HEAD").is_file()
    assert not (copy / "home" / ".git" / "pipe").exists()


def test_the_helper_needs_nothing_but_the_standard_library():
    tree = ast.parse(Path(update_data.__file__).read_text(encoding="utf-8"))
    names = {(n.module or "") if isinstance(n, ast.ImportFrom) else a.name
             for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert {name.partition(".")[0] for name in names} <= sys.stdlib_module_names
