# tests/test_backup_zip.py
import json
import os
import stat
import zipfile
from pathlib import Path

import pytest

import spine.backup_zip
from spine.backup_zip import (PARTS, BackupError, Stamp, open_backup, parse_parts,
                              write_backup_zip)

CREATED = "2026-11-19T10:00:00+00:00"


def _file(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _zip(path: Path, entries: dict[str, bytes], stamp: dict | None = None) -> Path:
    """A zip with `entries` and, unless `stamp` is None, backup.json first."""
    with zipfile.ZipFile(path, "w") as zf:
        if stamp is not None:
            zf.writestr("backup.json", json.dumps(stamp))
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def _stamp(parts=("db", "wiki", "config"), wiki=1, config=1) -> dict:
    return {"format": 1, "created": CREATED, "parts": list(parts),
            "files": {"wiki": wiki, "config": config}}


def _code(exc_info) -> str:
    return exc_info.value.message.code


def test_parse_parts_orders_and_dedups():
    assert parse_parts("config,db,db") == ("db", "config")
    assert parse_parts("wiki") == ("wiki",)
    assert parse_parts(None) == PARTS == ("db", "wiki", "config")


@pytest.mark.parametrize("value", ["", "db,", "wikis", "DB"])
def test_parse_parts_refuses_unknown(value):
    with pytest.raises(BackupError) as exc:
        parse_parts(value)
    assert _code(exc) == "backup.unknown_part"


def test_round_trip(tmp_path):
    db = _file(tmp_path / "src" / "spine.db", b"SQLite format 3\0 and more")
    a = _file(tmp_path / "wiki" / "chats" / "a.md", b"# A\n")
    s = _file(tmp_path / "wiki" / "SCHEMA.md", b"schema\n")
    t = _file(tmp_path / "cfg" / "spine.toml", b'db = "spine.db"\n')
    r = _file(tmp_path / "cfg" / "areas.txt", b"Arbeit\n")
    out = tmp_path / "spine-2026-11-19.zip"
    stamp = write_backup_zip(out, created=CREATED, db_file=db,
                             wiki=[("chats/a.md", a), ("SCHEMA.md", s)],
                             config=[("spine.toml", t), ("areas.txt", r)])
    assert stamp == Stamp(format=1, created=CREATED, parts=("db", "wiki", "config"),
                          files={"wiki": 2, "config": 2})
    with zipfile.ZipFile(out) as zf:
        assert zf.namelist()[0] == "backup.json"
    with open_backup(out) as z:
        assert z.stamp == stamp
        assert z.names("wiki") == ["SCHEMA.md", "chats/a.md"]
        assert z.names("config") == ["areas.txt", "spine.toml"]
        assert z.names("db") == ["spine.db"]
        assert z.read("config", "areas.txt") == r.read_bytes()
        assert z.read("wiki", "chats/a.md") == a.read_bytes()
        dest = tmp_path / "restored.db"
        z.extract_db(dest)
        assert dest.read_bytes() == db.read_bytes()


def test_read_refuses_a_name_not_in_the_part(tmp_path):
    t = _file(tmp_path / "spine.toml", b"")
    out = tmp_path / "b.zip"
    write_backup_zip(out, created=CREATED, db_file=None, wiki=[], config=[("spine.toml", t)])
    with open_backup(out) as z:
        with pytest.raises(BackupError) as exc:
            z.read("config", "areas.txt")
        assert _code(exc) == "restore.no_entry"
        with pytest.raises(BackupError) as exc:
            z.read("wiki", "spine.toml")
        assert _code(exc) == "restore.no_entry"
        with pytest.raises(BackupError) as exc:
            z.extract_db(tmp_path / "x.db")
        assert _code(exc) == "restore.no_entry"


def test_parts_follow_what_is_given(tmp_path):
    t = _file(tmp_path / "spine.toml", b"x = 1\n")
    out = tmp_path / "b.zip"
    stamp = write_backup_zip(out, created=CREATED, db_file=None, wiki=[],
                             config=[("spine.toml", t)])
    assert stamp.parts == ("config",)
    assert stamp.files == {"wiki": 0, "config": 1}
    with open_backup(out) as z:
        assert z.stamp == stamp
        assert z.names("wiki") == []
        assert z.names("config") == ["spine.toml"]


def test_write_refuses_a_config_without_spine_toml(tmp_path):
    r = _file(tmp_path / "areas.txt", b"")
    out = tmp_path / "b.zip"
    with pytest.raises(ValueError):
        write_backup_zip(out, created=CREATED, db_file=None, wiki=[],
                         config=[("areas.txt", r)])
    assert not out.exists()


def test_write_refuses_a_name_open_backup_would_refuse(tmp_path):
    a = _file(tmp_path / "a.md", b"")
    out = tmp_path / "b.zip"
    with pytest.raises(ValueError):
        write_backup_zip(out, created=CREATED, db_file=None, wiki=[("a:b.md", a)], config=[])
    assert not out.exists()


def test_open_backup_refuses_a_bare_database(tmp_path):
    db = _file(tmp_path / "old.db", b"SQLite format 3\0" + b"\0" * 100)
    with pytest.raises(BackupError) as exc:
        open_backup(db)
    assert _code(exc) == "restore.not_a_backup"
    assert str(db) in str(exc.value)


def test_open_backup_refuses_a_zip_without_stamp(tmp_path):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x"})
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.not_a_backup"


def test_open_backup_refuses_an_unknown_format(tmp_path):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x"},
               {"format": 2, "created": CREATED, "parts": ["db"], "files": {}})
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unknown_format"


@pytest.mark.parametrize("stamp", [
    "not json",
    ["format", 1],
    {"format": 1, "created": CREATED, "parts": ["db", "db"],
     "files": {"wiki": 0, "config": 0}},
    {"format": 1, "created": CREATED, "parts": ["db", "secrets"],
     "files": {"wiki": 0, "config": 0}},
    {"format": 1, "created": 7, "parts": ["db"], "files": {"wiki": 0, "config": 0}},
    {"format": 1, "created": CREATED, "parts": ["db"], "files": {"wiki": 3, "config": 0}},
    {"format": 1, "created": CREATED, "parts": ["db"]},
])
def test_open_backup_refuses_a_broken_stamp(tmp_path, stamp):
    with zipfile.ZipFile(tmp_path / "b.zip", "w") as zf:
        zf.writestr("backup.json", stamp if isinstance(stamp, str) else json.dumps(stamp))
        zf.writestr("spine.db", b"x")
    with pytest.raises(BackupError) as exc:
        open_backup(tmp_path / "b.zip")
    assert _code(exc) == "restore.bad_stamp"


@pytest.mark.parametrize("name", ["../x", "/etc/x", "C:/x", "home/../../x", "home/.git/config",
                                  "home/.GIT/config", "home/sub/.git/x", "home/.git./x",
                                  "home/GIT~1/config", "config/../x", "home/a\\..\\..\\x",
                                  "elsewhere/x", "home/", "home/a//b", "home/./a",
                                  "config/C:x", ""])
def test_open_backup_refuses_unsafe_entries(tmp_path, name):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x", "home/ok.md": b"", name: b"evil",
                                    "config/spine.toml": b""},
               _stamp(wiki=2 if name.startswith("home/") else 1,
                      config=2 if name.startswith("config/") else 1))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"
    assert exc.value.message.params["name"] == name


def test_open_backup_refuses_a_symlink_entry(tmp_path):
    out = tmp_path / "b.zip"
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("backup.json", json.dumps(_stamp(parts=("wiki",), wiki=1, config=0)))
        link = zipfile.ZipInfo("home/link.md")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(link, "/etc/passwd")
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"
    assert exc.value.message.params["name"] == "home/link.md"


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_backup_zip_is_private(tmp_path):
    t = _file(tmp_path / "spine.toml", b"")
    out = tmp_path / "b.zip"
    write_backup_zip(out, created=CREATED, db_file=None, wiki=[], config=[("spine.toml", t)])
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    out.chmod(0o644)                    # an earlier file's mode is not kept
    write_backup_zip(out, created=CREATED, db_file=None, wiki=[], config=[("spine.toml", t)])
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_open_backup_refuses_entries_the_stamp_does_not_list(tmp_path):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x", "home/x.md": b""},
               _stamp(parts=("db",), wiki=0, config=0))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.bad_stamp"


@pytest.mark.parametrize("missing", ["spine.db", "config/spine.toml", "home/x.md"])
def test_open_backup_refuses_a_stamp_part_without_entries(tmp_path, missing):
    entries = {"spine.db": b"x", "home/x.md": b"", "config/spine.toml": b""}
    del entries[missing]
    out = _zip(tmp_path / "b.zip", entries,
               _stamp(wiki=0 if missing == "home/x.md" else 1, config=1))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.bad_stamp"


@pytest.mark.parametrize("parts", [("db", "config"), ("db",)])
def test_open_backup_refuses_config_without_spine_toml(tmp_path, parts):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x", "config/areas.txt": b""},
               _stamp(parts=parts, wiki=0, config=1))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.bad_stamp"


def test_open_backup_refuses_names_equal_but_for_case(tmp_path):
    out = _zip(tmp_path / "b.zip", {"home/A.md": b"1", "home/a.md": b"2"},
               _stamp(parts=("wiki",), wiki=2, config=0))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"
    assert exc.value.message.params["name"] == "home/a.md"


def test_open_backup_refuses_a_name_twice(tmp_path):
    out = tmp_path / "b.zip"
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("backup.json", json.dumps(_stamp(parts=("db",), wiki=0, config=0)))
        zf.writestr("spine.db", b"1")
        with pytest.warns(UserWarning, match="Duplicate name"):
            zf.writestr("spine.db", b"2")
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"


def test_open_backup_refuses_too_much_unpacked(tmp_path, monkeypatch):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x" * 60, "home/a.md": b"y" * 60},
               _stamp(parts=("db", "wiki"), wiki=1, config=0))
    monkeypatch.setattr(spine.backup_zip, "MAX_UNPACKED", 100)
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.too_large"
    with zipfile.ZipFile(out) as zf:
        total = sum(info.file_size for info in zf.infolist())
    monkeypatch.setattr(spine.backup_zip, "MAX_UNPACKED", total)      # at most: not refused
    with open_backup(out) as z:
        assert z.names("wiki") == ["a.md"]


def test_open_backup_closes_the_zip_it_refuses(tmp_path, monkeypatch):
    opened = []
    real = zipfile.ZipFile

    def spy(*args, **kwargs):
        zf = real(*args, **kwargs)
        opened.append(zf)
        return zf

    monkeypatch.setattr(spine.backup_zip.zipfile, "ZipFile", spy)
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x"})
    with pytest.raises(BackupError):
        open_backup(out)
    assert opened and all(zf.fp is None for zf in opened)


def _corrupt(path: Path, data: bytes) -> None:
    """Change the last byte of `data`, stored uncompressed in the zip `path`: its CRC fails."""
    raw = path.read_bytes()
    assert raw.count(data) == 1
    at = raw.index(data) + len(data) - 1
    path.write_bytes(raw[:at] + bytes([raw[at] ^ 1]) + raw[at + 1:])


def test_open_backup_refuses_a_stamp_it_cannot_read(tmp_path):
    out = tmp_path / "b.zip"
    stamp = json.dumps(_stamp(parts=("db",), wiki=0, config=0)).encode()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("backup.json", stamp)
        zf.writestr("spine.db", b"x")
    _corrupt(out, stamp[:-1])           # the closing brace stays: still JSON-shaped
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unreadable"


def test_read_and_extract_db_refuse_a_damaged_entry(tmp_path):
    db_data, page = b"SQLite data of the backup", b"# a damaged page"
    out = tmp_path / "b.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("backup.json", json.dumps(_stamp(parts=("db", "wiki"), wiki=1, config=0)))
        zf.writestr("spine.db", db_data)
        zf.writestr("home/a.md", page)
    _corrupt(out, db_data)
    _corrupt(out, page)
    with open_backup(out) as z:         # the central directory is intact
        with pytest.raises(BackupError) as exc:
            z.read("wiki", "a.md")
        assert _code(exc) == "restore.unreadable"
        with pytest.raises(BackupError) as exc:
            z.extract_db(tmp_path / "x.db")
        assert _code(exc) == "restore.unreadable"


def test_open_backup_refuses_an_encrypted_entry(tmp_path):
    out = _zip(tmp_path / "b.zip", {"spine.db": b"x"}, _stamp(parts=("db",), wiki=0, config=0))
    raw = bytearray(out.read_bytes())
    # The general purpose flag of spine.db, in its local header and its central directory
    # entry: bit 0 marks it encrypted.
    with zipfile.ZipFile(out) as zf:
        local = zf.getinfo("spine.db").header_offset
    central = raw.rindex(b"spine.db") - 46          # the name follows a 46-byte header
    assert raw[central:central + 4] == b"PK\x01\x02"
    raw[local + 6] |= 1
    raw[central + 8] |= 1
    out.write_bytes(bytes(raw))
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"
    assert exc.value.message.params["name"] == "spine.db"


@pytest.mark.parametrize("name", ["backup.json", "home/a.md"])
def test_open_backup_refuses_another_compression(tmp_path, name):
    out = tmp_path / "b.zip"
    with zipfile.ZipFile(out, "w") as zf:
        for entry, data in (("backup.json",
                             json.dumps(_stamp(parts=("wiki",), wiki=1, config=0))),
                            ("home/a.md", "a")):
            zf.writestr(entry, data, compress_type=zipfile.ZIP_BZIP2 if entry == name
                        else zipfile.ZIP_DEFLATED)
    with pytest.raises(BackupError) as exc:
        open_backup(out)
    assert _code(exc) == "restore.unsafe_entry"
    assert exc.value.message.params["name"] == name


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_extract_db_makes_a_private_file(tmp_path):
    db = _file(tmp_path / "spine.db", b"data")
    out = tmp_path / "b.zip"
    write_backup_zip(out, created=CREATED, db_file=db, wiki=[], config=[])
    with open_backup(out) as z:
        z.extract_db(tmp_path / "x.db")
    assert stat.S_IMODE((tmp_path / "x.db").stat().st_mode) == 0o600
