# tests/test_backup_run.py
"""`spine backup <out> [--only db,wiki,config]`: the zip of the database, the home wiki and the
config (spine.backup_run.make_backup, spine.cli._cmd_backup)."""
import json
import os
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from spine.backup_zip import open_backup
from spine.cli import main
from spine.log import EventLog
from spine.messages import MESSAGES_ENV
from spine.runlog import RunLog
from spine.wiki import git
from spine.wiki.init import init_local_wiki
from tests.cli_helpers import BASE, LORA, assert_said
from tests.helpers import ingest_copy

ING = "2026-06-06T00:00:00+00:00"
ENRICH = ('[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "m"\nareas = "areas.txt"\n'
          'api_key_file = "secrets/k"\n')
HOME = '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\n'


def _write(path: Path, data: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")
    return path


def _ssot(db: Path) -> Path:
    with closing(EventLog(db)) as log:
        for path in (BASE, LORA):
            ingest_copy(path, source="perplexity", log=log, now=ING)
    with closing(RunLog(db)) as runlog:
        runlog.finish(runlog.start("ingest", ING), ING, 0, {})
    return db


def _make_instance(tmp_path: Path, monkeypatch, *, wiki: bool) -> Path:
    """An instance in tmp_path, the current folder: spine.toml (db spine.db, [enrich] with
    areas.txt and the key secrets/k, the home wiki wikis/home when `wiki`), areas.txt,
    secrets/k, spine.db with 2 chats and the home wiki with one committed and one new file."""
    _write(tmp_path / "spine.toml", 'db = "spine.db"\n' + ENRICH + (HOME if wiki else ""))
    _write(tmp_path / "areas.txt", "Arbeit\n")
    _write(tmp_path / "secrets" / "k", "sk-secret\n")
    _ssot(tmp_path / "spine.db")
    if wiki:
        repo = tmp_path / "wikis" / "home"
        init_local_wiki(repo)
        _write(repo / "SCHEMA.md", "schema\n")
        git.output(repo, "add", "-A")
        git.output(repo, "commit", "-q", "-m", "start")
        _write(repo / "notes" / "n.md", "note\n")
    (tmp_path / "b").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def instance(tmp_path, monkeypatch) -> Path:
    return _make_instance(tmp_path, monkeypatch, wiki=True)


@pytest.fixture
def instance_without_wiki(tmp_path, monkeypatch) -> Path:
    return _make_instance(tmp_path, monkeypatch, wiki=False)


def _names(out: Path) -> list[str]:
    with zipfile.ZipFile(out) as zf:
        return zf.namelist()


def _run(capsys, *argv: str) -> tuple[int, list[str]]:
    capsys.readouterr()
    rc = main(["backup", *argv])
    return rc, capsys.readouterr().out.splitlines()


def _said(capsys, *argv: str) -> str:
    """The output of `spine backup <argv>` with SPINE_MESSAGES=json."""
    capsys.readouterr()
    os.environ[MESSAGES_ENV] = "json"
    try:
        main(["backup", *argv])
    finally:
        del os.environ[MESSAGES_ENV]
    return capsys.readouterr().out


def _backup_runs(db: Path) -> list:
    with closing(RunLog(db, readonly=True)) as runlog:
        return [run for run in runlog.last(10) if run.command == "backup"]


def test_cli_backup_writes_all_three_parts(instance, capsys):
    out = instance / "b" / "spine.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 0, lines
    with open_backup(out) as z:
        stamp = z.stamp
        assert {"SCHEMA.md", "notes/n.md"} <= set(z.names("wiki"))   # committed and new
        assert z.names("config") == ["areas.txt", "spine.toml"]
    assert stamp.parts == ("db", "wiki", "config")
    assert all("secrets/k" not in name for name in _names(out))
    assert "spine.db" in _names(out)
    assert lines[0].startswith(f"backup: {out} chats=2 events=")
    assert lines[0].endswith(f" bytes={out.stat().st_size}")
    assert lines[1:] == [f"home wiki: {stamp.files['wiki']} files",
                         "config: 2 files (spine.toml, areas.txt)"]
    assert (out.stat().st_mode & 0o777) == 0o600
    assert sorted(p.name for p in out.parent.iterdir()) == ["spine.zip"]   # no temp file left


def test_cli_backup_only_config_has_no_database_and_no_wiki(instance, capsys):
    out = instance / "b" / "colleague.zip"
    rc, lines = _run(capsys, str(out), "--only", "config")
    assert rc == 0, lines
    assert not any(n == "spine.db" or n.startswith("home/") for n in _names(out))
    with open_backup(out) as z:
        assert z.stamp.parts == ("config",)
    assert lines == [f"backup: {out} bytes={out.stat().st_size}",
                     "config: 2 files (spine.toml, areas.txt)"]
    assert _backup_runs(instance / "spine.db") == []          # no database, no run record


def test_cli_backup_only_db_and_wiki(instance, capsys):
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--only", "wiki,db")
    assert rc == 0, lines
    with open_backup(out) as z:
        assert z.stamp.parts == ("db", "wiki")
    assert not any(n.startswith("config/") for n in _names(out))


def test_cli_backup_without_home_wiki_says_why(instance_without_wiki, capsys):
    out = instance_without_wiki / "b" / "x.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 0, lines
    with open_backup(out) as z:
        assert z.stamp.parts == ("db", "config")
    assert "home wiki: not saved (there is no home wiki (a wiki sink with home = true, or the "\
           "only one))" in lines
    said = _said(capsys, str(out))
    assert_said(said, "backup.no_home_wiki",
                next(line for line in said.splitlines() if line.startswith("home wiki:")))


def test_cli_backup_without_working_copy_says_why(instance, capsys):
    import shutil
    shutil.rmtree(instance / "wikis")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--only", "wiki,db")
    assert rc == 0, lines
    assert any(line.startswith("home wiki: not saved (the home wiki home has no working copy")
               for line in lines)


def test_cli_backup_of_an_empty_home_wiki_says_why(instance, capsys):
    import shutil
    shutil.rmtree(instance / "wikis" / "home")
    (instance / "wikis" / "home").mkdir()
    git.output(instance / "wikis" / "home", "init", "-q")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 0, lines
    with open_backup(out) as z:
        assert z.stamp.parts == ("db", "config")
    line = "home wiki: not saved (the home wiki home has no files yet)"
    assert line in lines
    assert_said(_said(capsys, str(out)), "backup.home_wiki_empty", line)


def test_cli_backup_only_wiki_without_home_wiki_is_rc2(instance_without_wiki, capsys):
    out = instance_without_wiki / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--only", "wiki")
    assert rc == 2
    assert lines[-1].startswith("backup failed: nothing to back up")
    assert_said(_said(capsys, str(out), "--only", "wiki"), "backup.nothing", lines[-1])
    assert not out.exists() and list(out.parent.iterdir()) == []


def test_cli_backup_unknown_part_is_rc2(instance, capsys):
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--only", "db,chats")
    assert rc == 2
    line = "backup failed: unknown part 'chats' (the parts: db, wiki, config)"
    assert lines == [line]
    assert_said(_said(capsys, str(out), "--only", "db,chats"), "backup.unknown_part", line)
    assert not out.exists()


def test_backup_without_config_saves_the_database_only(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    db = _ssot(tmp_path / "x.db")
    out = tmp_path / "x.zip"
    rc, lines = _run(capsys, str(out), "--db", str(db))
    assert rc == 0, lines
    with open_backup(out) as z:
        assert z.stamp.parts == ("db",)
    assert lines[1:] == [
        "home wiki: not saved (there is no home wiki (a wiki sink with home = true, or the "
        "only one))",
        "config: not saved (there is no spine.toml: none in the current folder, no --config)"]
    said = _said(capsys, str(out), "--db", str(db))
    assert_said(said, "backup.no_config", lines[2])
    out.unlink()
    rc, lines = _run(capsys, str(out), "--db", str(db), "--only", "config")
    assert rc == 2
    line = ("backup failed: there is no spine.toml: none in the current folder, no --config")
    assert lines == [line]
    assert_said(_said(capsys, str(out), "--db", str(db), "--only", "config"),
                "backup.no_config", line)
    assert not out.exists()


def test_backup_without_database_skips_it_unless_chosen(instance, capsys):
    (instance / "spine.db").unlink()
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 0, lines
    with open_backup(out) as z:
        assert z.stamp.parts == ("wiki", "config")
    assert lines[:2] == [f"backup: {out} bytes={out.stat().st_size}",
                         f"database: not saved (no database at {instance / 'spine.db'})"]
    out.unlink()
    rc, lines = _run(capsys, str(out), "--only", "db,config")
    assert rc == 2
    assert lines == [f"backup failed: no database at {instance / 'spine.db'}"]
    assert not out.exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_backup_aborts_on_a_symlink_in_the_home_wiki(instance, capsys):
    out = instance / "b" / "x.zip"
    (instance / "wikis" / "home" / "notes" / "link.md").symlink_to(instance / "areas.txt")
    rc, lines = _run(capsys, str(out))
    assert rc == 2
    (line,) = lines
    assert line.startswith("backup failed: ") and "notes/link.md" in line
    assert_said(_said(capsys, str(out)), "backup.wiki_link", line)
    assert not out.exists() and list(out.parent.iterdir()) == []


def test_backup_aborts_on_a_key_in_a_part(instance, capsys):
    toml = instance / "spine.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('areas = "areas.txt"',
                                                             'areas = "secrets/k"'),
                    encoding="utf-8")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 2
    assert lines == ["backup failed: the part config would take 'secrets/k', which is a key, "
                     "the database or the archive; it never goes into a backup"]
    assert not out.exists() and list(out.parent.iterdir()) == []


def test_backup_names_config_files_it_leaves_out(instance, capsys, tmp_path_factory):
    elsewhere = _write(tmp_path_factory.mktemp("elsewhere") / "p.md", "prompt\n")
    _write(instance / "wikis" / "home" / "_meta" / "page.md", "# {title}\n")
    toml = instance / "spine.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace(
        'areas = "areas.txt"', f'areas = "areas.txt"\nprompt = "{elsewhere.as_posix()}"')
        + 'page_template = "wikis/home/_meta/page.md"\n', encoding="utf-8")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out))
    assert rc == 0, lines
    assert lines[2:] == ["config: 2 files (spine.toml, areas.txt)",
                         f"config: not saved (outside the folder): {elsewhere.as_posix()}",
                         "config: not saved (in wiki home): wikis/home/_meta/page.md"]
    with open_backup(out) as z:
        assert "_meta/page.md" in z.names("wiki")           # it comes with the wiki part


def test_backup_records_the_parts_in_the_run(instance, capsys):
    out = instance / "b" / "x.zip"
    assert main(["backup", str(out), "--only", "db,config"]) == 0
    (run,) = _backup_runs(instance / "spine.db")
    assert run.rc == 0
    details = run.details["backup"]
    assert details["out"] == str(out) and details["chats"] == 2
    assert details["parts"] == ["db", "config"]
    with zipfile.ZipFile(out) as zf:
        stamp = json.loads(zf.read("backup.json"))
    assert stamp["parts"] == ["db", "config"]


# --- out is never a file the backup reads ------------------------------------------------------

@pytest.mark.parametrize("through_a_link", [False, True])
@pytest.mark.parametrize("only", ["config", "wiki", "wiki,config"])
def test_backup_without_the_db_part_never_replaces_the_database(instance, capsys, only,
                                                                through_a_link):
    db = instance / "spine.db"
    out = db
    if through_a_link:
        out = instance / "b" / "latest.zip"
        out.symlink_to(db)
    before = db.read_bytes()
    rc, lines = _run(capsys, str(out), "--only", only)
    assert rc == 2
    line = f"backup failed: {out} is the database {db}"
    assert lines == [line]
    assert_said(_said(capsys, str(out), "--only", only), "database.is_output", line)
    assert db.read_bytes() == before


@pytest.mark.parametrize("name, only", [("spine.toml", "config"), ("areas.txt", "config"),
                                        ("wikis/home/SCHEMA.md", "wiki"),
                                        ("spine.toml", None)])
def test_backup_never_replaces_a_file_it_takes(instance, capsys, name, only):
    out = instance / name
    before = out.read_bytes()
    argv = [str(out)] + (["--only", only] if only else [])
    rc, lines = _run(capsys, *argv)
    assert rc == 2
    (line,) = lines
    assert line.startswith(f"backup failed: {out} is ")
    assert_said(_said(capsys, *argv), "backup.out_is_source", line)
    assert out.read_bytes() == before


def test_backup_never_replaces_the_wal_of_the_database(instance, capsys):
    wal = instance / "spine.db-wal"
    wal.write_bytes(b"wal")
    rc, lines = _run(capsys, str(wal), "--only", "config")
    assert rc == 2 and lines[0].startswith(f"backup failed: {wal} is ")
    assert wal.read_bytes() == b"wal"


def test_backup_never_takes_the_database_given_by_db_into_the_wiki(instance, capsys):
    """--db names the database the backup copies: a part must not take it (nor its -wal),
    whatever spine.toml's db says."""
    db = _ssot(instance / "wikis" / "home" / "data" / "x.db")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--db", str(db))
    assert rc == 2
    assert lines == ["backup failed: the part wiki would take 'data/x.db', which is a key, the "
                     "database or the archive; it never goes into a backup"]
    assert not out.exists()


def test_backup_never_takes_the_database_given_by_db_into_the_config(instance, capsys):
    toml = instance / "spine.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('areas = "areas.txt"',
                                                             'areas = "other.db"'),
                    encoding="utf-8")
    db = _ssot(instance / "other.db")
    out = instance / "b" / "x.zip"
    rc, lines = _run(capsys, str(out), "--db", str(db))
    assert rc == 2
    assert lines == ["backup failed: the part config would take 'other.db', which is a key, "
                     "the database or the archive; it never goes into a backup"]
    assert not out.exists()


# --- spine restore <zip> [--only …] [--yes] ----------------------------------------------------

ASK = "re-run with --yes to restore"
LATER_CHAT = BASE.with_name("Wie kann ich aus Perplexity meine Chats exportiere-2.md")


def _restore(capsys, *argv: str) -> tuple[int, list[str]]:
    capsys.readouterr()
    rc = main(["restore", *argv])
    return rc, capsys.readouterr().out.splitlines()


def _restore_said(capsys, *argv: str) -> str:
    """The output of `spine restore <argv>` with SPINE_MESSAGES=json."""
    capsys.readouterr()
    os.environ[MESSAGES_ENV] = "json"
    try:
        main(["restore", *argv])
    finally:
        del os.environ[MESSAGES_ENV]
    return capsys.readouterr().out


def _backup(capsys, instance: Path, *only: str, name: str = "all.zip") -> Path:
    out = instance / "b" / name
    rc, lines = _run(capsys, str(out), *(["--only", ",".join(only)] if only else []))
    assert rc == 0, lines
    return out


def _tree(root: Path) -> dict[str, bytes]:
    """Every file below `root` (but the backups in b/, what is inside a .git and the -wal and
    -shm a read-only look at a database leaves) with its content: what a refused restore must
    leave as it was."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and ".git" not in p.relative_to(root).parts
            and p.relative_to(root).parts[0] != "b" and not p.name.endswith(("-wal", "-shm"))}


def _events(db: Path) -> list[tuple]:
    import sqlite3
    with closing(sqlite3.connect(db)) as con:
        return con.execute("SELECT * FROM events ORDER BY 1, 2").fetchall()


def _head(repo: Path) -> str:
    return git.output(repo, "rev-parse", "HEAD").strip()


def _log(repo: Path) -> list[str]:
    return git.output(repo, "log", "--format=%s").splitlines()


def _change_everything(instance: Path) -> None:
    """After a backup: more events in the database, the home wiki and the config changed."""
    with closing(EventLog(instance / "spine.db")) as log:
        ingest_copy(LATER_CHAT, source="perplexity", log=log, now=ING)
    repo = instance / "wikis" / "home"
    _write(repo / "SCHEMA.md", "changed\n")
    _write(repo / "extra.md", "extra\n")
    (repo / "notes" / "n.md").unlink()
    _write(instance / "areas.txt", "Freizeit\n")


def test_restore_round_trip_all_parts(instance, capsys):
    out = _backup(capsys, instance)
    events = _events(instance / "spine.db")
    toml_before = (instance / "spine.toml").read_bytes()
    _change_everything(instance)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 0, lines
    assert _events(instance / "spine.db") == events
    repo = instance / "wikis" / "home"
    assert (repo / "SCHEMA.md").read_text(encoding="utf-8") == "schema\n"
    assert (repo / "notes" / "n.md").read_text(encoding="utf-8") == "note\n"
    assert not (repo / "extra.md").exists()
    assert (instance / "areas.txt").read_text(encoding="utf-8") == "Arbeit\n"
    assert (instance / "areas.txt.before-restore").read_text(encoding="utf-8") == "Freizeit\n"
    assert (instance / "spine.toml").read_bytes() == toml_before
    with open_backup(out) as z:
        created = z.stamp.created
    assert _log(repo)[:2] == [f"Restore from backup {created}", "State before restore"]
    assert git.output(repo, "status", "--porcelain").strip() == ""
    db = instance / "spine.db"
    assert lines[-3:] == [f"restored db, wiki, config from {out}",
                          f"the replaced database is {db}.before-restore",
                          f"the replaced config files are {instance / 'areas.txt'}"
                          f".before-restore"]
    assert lines[0] == "parts: db, wiki, config"
    with closing(RunLog(db, readonly=True)) as runlog:
        (run,) = [r for r in runlog.last(10) if r.command == "restore"]
    assert run.details == {"restore": {"from": str(out), "parts": ["db", "wiki", "config"],
                                       "chats": 2, "events": len(events), "deleted_again": 0,
                                       "wiki_files": 2, "config_files": 2}}


def test_restore_only_db_leaves_wiki_and_config(instance, capsys):
    out = _backup(capsys, instance)
    events = _events(instance / "spine.db")
    _change_everything(instance)
    repo = instance / "wikis" / "home"
    head = _head(repo)
    before = {name: data for name, data in _tree(instance).items() if name != "spine.db"}
    rc, lines = _restore(capsys, str(out), "--only", "db")
    assert rc == 2
    assert lines[:3] == ["parts: db", "not chosen: wiki, config", "--- db ---"]
    assert lines[-1] == ASK
    rc, lines = _restore(capsys, str(out), "--only", "db", "--yes")
    assert rc == 0, lines
    assert _events(instance / "spine.db") == events
    after = _tree(instance)
    assert {name: data for name, data in after.items()
            if name not in ("spine.db", "spine.db.before-restore")} == before
    assert _head(repo) == head


def test_restore_only_a_part_not_in_the_backup_is_rc2_and_changes_nothing(instance, capsys):
    out = _backup(capsys, instance, "config", name="config.zip")
    _change_everything(instance)
    before = _tree(instance)
    line = "restore failed: the backup has no part db"
    for yes in ([], ["--yes"]):
        rc, lines = _restore(capsys, str(out), "--only", "wiki,db", *yes)
        assert (rc, lines) == (2, [line])
        assert_said(_restore_said(capsys, str(out), "--only", "db", *yes),
                    "restore.part_not_in_backup", line)
    rc, lines = _restore(capsys, str(out), "--only", "db,chats")
    assert (rc, lines) == (2, ["restore failed: unknown part 'chats' (the parts: db, wiki, "
                               "config)"])
    assert _tree(instance) == before


def test_restore_refuses_a_bare_db(tmp_path, capsys, monkeypatch):
    from spine.backup import backup_database
    monkeypatch.chdir(tmp_path)
    db = _ssot(tmp_path / "spine.db")
    bare = tmp_path / "old-backup.db"
    backup_database(db, bare)
    before = db.read_bytes()
    line = (f"restore failed: {bare} is no Spine backup (a zip made by spine backup)")
    for yes in ([], ["--yes"]):
        rc, lines = _restore(capsys, str(bare), "--db", str(db), *yes)
        assert (rc, lines) == (2, [line])
        assert_said(_restore_said(capsys, str(bare), "--db", str(db), *yes),
                    "restore.not_a_backup", line)
    assert db.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()
                  if not p.name.endswith(("-wal", "-shm"))) == ["old-backup.db", "spine.db"]


def test_restore_uses_the_restored_config_for_db_and_wiki(tmp_path, monkeypatch, capsys):
    """Review Focus 3: the zip's spine.toml names other.db and wikis/other, which are not here.
    The preview reckons with them (no current database, a working copy to make), and nothing
    is written at the current config's db or home wiki."""
    instance = _make_instance(tmp_path, monkeypatch, wiki=True)
    toml = instance / "spine.toml"
    current_toml = toml.read_text(encoding="utf-8")
    toml.write_text(current_toml.replace('db = "spine.db"', 'db = "data/other.db"')
                    .replace('repo = "wikis/home"', 'repo = "wikis/other"'), encoding="utf-8")
    (instance / "data").mkdir()
    os.replace(instance / "spine.db", instance / "data" / "other.db")
    os.replace(instance / "wikis" / "home", instance / "wikis" / "other")
    out = _backup(capsys, instance)
    events = _events(instance / "data" / "other.db")
    # Back to the current instance: spine.db and wikis/home, other.db and wikis/other gone.
    toml.write_text(current_toml, encoding="utf-8")
    os.replace(instance / "data" / "other.db", instance / "spine.db")
    os.replace(instance / "wikis" / "other", instance / "wikis" / "home")
    (instance / "data").rmdir()
    with closing(EventLog(instance / "spine.db")) as log:
        ingest_copy(LATER_CHAT, source="perplexity", log=log, now=ING)
    current_db = (instance / "spine.db").read_bytes()
    head = _head(instance / "wikis" / "home")
    rc, lines = _restore(capsys, str(out))
    assert rc == 2
    other = instance / "data" / "other.db"
    assert (f"current: none (missing) — chats deleted since the backup are not known and come "
            f"back; delete them again by hand") in lines
    assert f"home wiki {(instance / 'wikis' / 'other').resolve()}: 2 new, 0 changed, " \
           f"0 removed" in lines
    assert "working copy missing: a new repo is made" in lines
    assert not (instance / "data").exists() and not (instance / "wikis" / "other").exists()
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 0, lines
    assert _events(other) == events
    repo = instance / "wikis" / "other"
    assert (repo / "notes" / "n.md").read_text(encoding="utf-8") == "note\n"
    with open_backup(out) as z:
        assert _log(repo) == [f"Restore from backup {z.stamp.created}"]
    assert (instance / "spine.db").read_bytes() == current_db
    assert _head(instance / "wikis" / "home") == head
    assert lines[-2:] == [f"restored db, wiki, config from {out}",
                          f"the replaced config files are {toml}.before-restore"]


def _assert_coded(out: str, code: str, line: str) -> None:
    """`out` (SPINE_MESSAGES=json) has `line`, and among the JSON lines right before it one of
    `code` (a refusal raised from another coded one carries both)."""
    from spine.messages import parse_line
    lines = out.splitlines()
    at = lines.index(line)
    codes = []
    while at > 0 and parse_line(lines[at - 1]) is not None:
        at -= 1
        codes.append(parse_line(lines[at]).code)
    assert code in codes, (code, lines)


def _zip_with(instance: Path, out: Path, *, toml: str, db: Path) -> Path:
    from spine.backup_zip import write_backup_zip
    bad = _write(instance / "b" / "zip-spine.toml", toml)
    write_backup_zip(out, created=ING, db_file=db, wiki=(),
                     config=[("spine.toml", bad), ("areas.txt", instance / "areas.txt")])
    return out


@pytest.mark.parametrize("broken", ["config", "db", "wiki"])
def test_restore_checks_every_part_before_changing_any(instance, capsys, broken):
    """A part that would be refused refuses the whole restore before the first part is
    written, also one restored later than another (config → db → wiki)."""
    import sqlite3
    out = _backup(capsys, instance)
    if broken == "config":
        from spine.backup import backup_database
        good = backup_database(instance / "spine.db", instance / "b" / "good.db")
        assert good.chats == 2
        out = _zip_with(instance, instance / "b" / "bad.zip", toml='db = ["not", "a", "path"]\n',
                        db=instance / "b" / "good.db")
        expected, code = "restore failed: the backup's spine.toml is no valid config here", \
            "restore.config_invalid"
    elif broken == "db":
        no_events = instance / "b" / "no-events.db"
        with closing(sqlite3.connect(no_events)) as con:
            con.execute("CREATE TABLE approvals (sink TEXT)")
        out = _zip_with(instance, instance / "b" / "bad.zip",
                        toml=(instance / "spine.toml").read_text(encoding="utf-8")
                        + "# changed\n", db=no_events)
        expected, code = f"restore failed: {out} has no events table", "restore.no_events"
    else:
        lock = instance / "wikis" / "home" / ".git" / "index.lock"
        lock.write_text("", encoding="utf-8")
        expected, code = "restore failed: the home wiki ", "restore.wiki_locked"
    _change_everything(instance)
    before = _tree(instance)
    head = _head(instance / "wikis" / "home") if broken != "wiki" else None
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 2
    (line,) = lines
    assert line.startswith(expected)
    _assert_coded(_restore_said(capsys, str(out), "--yes"), code, line)
    assert _tree(instance) == before
    if head is not None:
        assert _head(instance / "wikis" / "home") == head
    assert [p.name for p in instance.iterdir() if "restore" in p.name] == []


def test_partial_success_keeps_what_is_done(instance, capsys, monkeypatch):
    from spine import backup_wiki
    out = _backup(capsys, instance)
    events = _events(instance / "spine.db")
    _change_everything(instance)

    def failing(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup_wiki, "write_bytes_file", failing)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 2
    assert lines == ["restore stopped after config, db: [Errno 28] No space left on device"]
    assert _events(instance / "spine.db") == events
    assert (instance / "areas.txt").read_text(encoding="utf-8") == "Arbeit\n"


def test_cancel_after_config_names_the_finished_parts(instance, capsys, monkeypatch):
    """Review Focus 4: a SIGTERM (KeyboardInterrupt) after the config, before the database."""
    from spine import backup_run
    out = _backup(capsys, instance)
    _change_everything(instance)
    events = _events(instance / "spine.db")         # the run record is the only change

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_run, "restore_database", interrupted)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 130
    assert lines == ["restore cancelled after config"]
    assert (instance / "areas.txt").read_text(encoding="utf-8") == "Arbeit\n"
    assert (instance / "areas.txt.before-restore").read_text(encoding="utf-8") == "Freizeit\n"
    assert _events(instance / "spine.db") == events
    assert not (instance / "spine.db.before-restore").exists()
    assert [p.name for p in instance.iterdir() if ".restore-zip." in p.name] == []


def test_cancel_before_any_part_is_restore_cancelled(instance, capsys, monkeypatch):
    from spine import backup_run
    out = _backup(capsys, instance)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_run, "restore_config", interrupted)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert (rc, lines) == (130, ["restore cancelled"])


def test_restore_config_into_an_instance_without_one(instance, capsys, tmp_path_factory,
                                                      monkeypatch):
    out = _backup(capsys, instance)
    fresh = tmp_path_factory.mktemp("fresh")
    monkeypatch.chdir(fresh)
    rc, lines = _restore(capsys, str(out), "--only", "config", "--yes")
    assert rc == 0, lines
    assert (fresh / "spine.toml").read_bytes() == (instance / "spine.toml").read_bytes()
    assert (fresh / "areas.txt").read_text(encoding="utf-8") == "Arbeit\n"
    assert lines[-1] == f"restored config from {out}"
    assert sorted(p.name for p in fresh.iterdir()) == ["areas.txt", "spine.toml"]


def test_config_only_backup_into_a_fresh_instance(instance, capsys, tmp_path_factory,
                                                  monkeypatch):
    """Fall 4: a backup of only the config, passed on; the colleague's instance gets no
    database and no wiki, and the preview names the key he has to make."""
    toml = instance / "spine.toml"
    toml.write_text('author = "tcgoellnitz"\n' + toml.read_text(encoding="utf-8")
                    + '[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n',
                    encoding="utf-8")
    (instance / "chats").mkdir()
    out = _backup(capsys, instance, "config", name="colleague.zip")
    fresh = tmp_path_factory.mktemp("colleague")
    monkeypatch.chdir(fresh)
    rc, lines = _restore(capsys, str(out))
    assert rc == 2
    assert lines == ["parts: config", "--- config ---", "created: spine.toml, areas.txt",
                     "missing key: [enrich]: api_key_file secrets/k — create it before the next "
                     "run",
                     "missing source: chats", "author: tcgoellnitz", ASK]
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 0, lines
    assert sorted(p.name for p in fresh.iterdir()) == ["areas.txt", "spine.toml"]


def test_restore_config_repairs_a_broken_config(instance, capsys):
    out = _backup(capsys, instance)
    good = (instance / "spine.toml").read_bytes()
    (instance / "spine.toml").write_text("db = [\n", encoding="utf-8")
    rc, lines = _restore(capsys, str(out), "--config", "spine.toml", "--yes")
    assert rc == 0, lines
    assert (instance / "spine.toml").read_bytes() == good
    assert (instance / "spine.toml.before-restore").read_text(encoding="utf-8") == "db = [\n"
    (instance / "spine.toml").write_text("db = [\n", encoding="utf-8")
    rc, lines = _restore(capsys, str(out), "--yes")             # no --config: ./spine.toml
    assert rc == 0, lines
    assert (instance / "spine.toml").read_bytes() == good


def test_restore_without_the_db_part_records_in_the_database_there(instance, capsys,
                                                                   tmp_path_factory,
                                                                   monkeypatch):
    out = _backup(capsys, instance)
    rc, _ = _restore(capsys, str(out), "--only", "wiki,config", "--yes")
    assert rc == 0
    with closing(RunLog(instance / "spine.db", readonly=True)) as runlog:
        (run,) = [r for r in runlog.last(10) if r.command == "restore"]
    assert run.details == {"restore": {"from": str(out), "parts": ["wiki", "config"],
                                       "wiki_files": 2, "config_files": 2}}
    fresh = tmp_path_factory.mktemp("fresh")         # no database: none is made for the record
    monkeypatch.chdir(fresh)
    rc, _ = _restore(capsys, str(out), "--only", "config", "--yes")
    assert rc == 0
    assert sorted(p.name for p in fresh.iterdir()) == ["areas.txt", "spine.toml"]


def test_restore_config_with_a_config_path_that_does_not_exist(instance, capsys):
    out = _backup(capsys, instance)
    rc, lines = _restore(capsys, str(out), "--config", "new/spine.toml", "--only", "config",
                         "--yes")
    assert rc == 0, lines
    assert (instance / "new" / "spine.toml").read_bytes() == \
        (instance / "spine.toml").read_bytes()
    assert (instance / "new" / "areas.txt").read_text(encoding="utf-8") == "Arbeit\n"
    # Without the part config the missing --config is the error it always was.
    rc, lines = _restore(capsys, str(out), "--config", "other/spine.toml", "--only", "db")
    assert rc == 2
    assert lines == ["config error: config file not found: other/spine.toml"]


def test_broken_config_without_the_config_part_is_rc2(instance, capsys):
    out = _backup(capsys, instance)
    only_db = _backup(capsys, instance, "db", name="db.zip")
    (instance / "spine.toml").write_text("db = [\n", encoding="utf-8")
    before = _tree(instance)
    for argv in ((str(out), "--only", "db"), (str(only_db),), (str(only_db), "--yes")):
        rc, lines = _restore(capsys, *argv)
        assert rc == 2
        (line,) = lines
        assert line.startswith(f"config error: invalid TOML in spine.toml")
        assert_said(_restore_said(capsys, *argv), "config.invalid_toml", line)
    assert _tree(instance) == before


@pytest.mark.skipif(os.name != "posix", reason="no SIGTERM handler on Windows")
def test_cancel_during_the_wiki_step_is_ignored(instance, capsys, monkeypatch):
    """From the replacement of the wiki's tree on, a SIGTERM is ignored: git is not killed in
    the middle of a commit, and the restore ends as a success."""
    import signal

    from spine import backup_wiki
    out = _backup(capsys, instance)
    _change_everything(instance)
    real = backup_wiki.write_bytes_file
    calls = []

    def write_bytes_file(*args, **kwargs):
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler), f"a SIGTERM now would end the command ({handler})"
        try:
            handler(signal.SIGTERM, None)
        except KeyboardInterrupt:
            pytest.fail("a SIGTERM while the wiki is replaced cancels the restore")
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(backup_wiki, "write_bytes_file", write_bytes_file)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 0, lines
    assert calls
    assert (instance / "wikis" / "home" / "SCHEMA.md").read_text(encoding="utf-8") == "schema\n"


def test_the_unzipped_db_is_removed_and_errors_name_the_zip(instance, capsys, monkeypatch):
    import sqlite3
    out = _backup(capsys, instance)

    def unzipped() -> list[str]:
        return [p.name for p in instance.iterdir() if p.name.startswith(".spine.db.restore-zip.")]

    seen = []
    from spine import backup_run
    real = backup_run.check_backup

    def check_backup(src, db, **kwargs):
        seen.append(Path(src).name)
        return real(src, db, **kwargs)

    monkeypatch.setattr(backup_run, "check_backup", check_backup)
    rc, _ = _restore(capsys, str(out))
    assert rc == 2
    assert seen and seen[0].startswith(".spine.db.restore-zip.") and seen[0].endswith(".tmp")
    assert unzipped() == []
    rc, _ = _restore(capsys, str(out), "--yes", "--only", "db")
    assert rc == 0
    assert unzipped() == []
    # A database in the zip the restore refuses: the line names the zip, not the temp file.
    garbage = _write(instance / "b" / "garbage.db", "not a database\n" * 100)
    bad = _zip_with(instance, instance / "b" / "garbage.zip",
                    toml=(instance / "spine.toml").read_text(encoding="utf-8"), db=garbage)
    for yes in ([], ["--yes"]):
        rc, lines = _restore(capsys, str(bad), "--only", "db", *yes)
        assert (rc, lines) == (2, [f"restore failed: {bad} is not a SQLite database"])
        assert unzipped() == []
    # A database missing below a folder that is not there yet: the preview leaves no folder.
    toml = instance / "spine.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace('db = "spine.db"',
                                                             'db = "data/x/spine.db"'),
                    encoding="utf-8")
    rc, lines = _restore(capsys, str(out), "--only", "db")
    assert rc == 2 and lines[-1] == ASK
    assert not (instance / "data").exists()


def test_app_start_removes_an_unzipped_db_left_behind(tmp_path):
    pytest.importorskip("tomlkit")
    from spine_app.instance import open_instance, remove_ssot_copies
    inst = open_instance(None, home=tmp_path / "inst")
    inst.config_path.write_text('db = "spine.db"\n', encoding="utf-8")
    _ssot(inst.home / "spine.db")
    stale = inst.home / ".spine.db.restore-zip.x1y2.tmp"
    stale.write_bytes(b"SQLite format 3\x00")
    unrelated = inst.home / ".spine.db.restore-zip-old.tmp"
    unrelated.write_text("unrelated", encoding="utf-8")
    remove_ssot_copies(inst)
    assert not stale.exists()
    assert unrelated.read_text(encoding="utf-8") == "unrelated"
    assert (inst.home / "spine.db").exists()


def test_restore_preview_ends_with_the_ask(instance, capsys, monkeypatch):
    out = _backup(capsys, instance)
    _change_everything(instance)
    (instance / "secrets" / "k").unlink()
    _write(instance / "wikis" / "home" / "SCHEMA.md", "uncommitted\n")
    monkeypatch.delenv(MESSAGES_ENV, raising=False)
    before = _tree(instance)
    rc, lines = _restore(capsys, str(out))
    assert rc == 2
    db = instance / "spine.db"
    repo = (instance / "wikis" / "home").resolve()
    assert lines[:5] == ["parts: db, wiki, config", "--- config ---", "replaced: areas.txt",
                         "missing key: [enrich]: api_key_file secrets/k — create it before the "
                         "next run", "--- db ---"]
    assert lines[5].startswith("backup: chats=2 ")
    assert lines[6].startswith("current: chats=")
    assert lines[-4:] == ["--- wiki ---", f"home wiki {repo}: 1 new, 1 changed, 1 removed",
                          'uncommitted changes are committed first ("State before restore")',
                          ASK]
    assert _tree(instance) == before
    assert not Path(f"{db}.before-restore").exists()
    said = _restore_said(capsys, str(out)).splitlines()
    assert said[-1] == ASK
    assert said[-2] == 'spine-message: {"code":"restore.ask","params":{}}'


@pytest.mark.parametrize("only", [None, "wiki", "db,wiki"])
def test_restore_leaves_out_the_chat_file_of_a_chat_deleted_since(instance, capsys, only):
    """Review Focus 1 through the CLI: the chat deleted after the backup is on the delete list
    the home wiki is restored against, the current one's or the restored database's."""
    repo = instance / "wikis" / "home"
    with closing(EventLog(instance / "spine.db")) as log:
        gone, kept = log.document_ids()
    _write(repo / "chats" / "2026" / "gone.md", f"---\nchat_id: {gone}\ntitle: g\n---\nx\n")
    _write(repo / "chats" / "2026" / "kept.md", f"---\nchat_id: {kept}\ntitle: k\n---\ny\n")
    out = _backup(capsys, instance)
    with closing(EventLog(instance / "spine.db")) as log:
        log.mark_deleted(gone, [gone], ING)
        log.purge_document(gone)
    (repo / "chats" / "2026" / "gone.md").unlink()
    argv = (str(out),) + (("--only", only) if only else ())
    rc, lines = _restore(capsys, *argv)
    assert rc == 2 and "deleted chats left out: 1" in lines
    rc, lines = _restore(capsys, *argv, "--yes")
    assert rc == 0, lines
    assert not (repo / "chats" / "2026" / "gone.md").exists()
    assert (repo / "chats" / "2026" / "kept.md").exists()
    assert "chats/2026/gone.md" not in git.output(repo, "log", "--all", "--name-only",
                                                   "--format=")


def test_the_preview_leaves_out_what_the_restored_database_lists_as_deleted(instance, capsys):
    """A chat on the backup's delete list only (the current database is gone) whose chat file
    the zip still holds: the part db brings the list back, so the preview counts the file as
    left out, as the restore then does."""
    repo = instance / "wikis" / "home"
    with closing(EventLog(instance / "spine.db")) as log:
        gone = log.document_ids()[0]
        log.mark_deleted(gone, [gone], ING)
        log.purge_document(gone)
    _write(repo / "chats" / "2026" / "gone.md", f"---\nchat_id: {gone}\ntitle: g\n---\nx\n")
    out = _backup(capsys, instance)
    (instance / "spine.db").unlink()
    rc, lines = _restore(capsys, str(out))
    assert rc == 2 and "deleted chats left out: 1" in lines
    rc, lines = _restore(capsys, str(out), "--only", "wiki")
    assert rc == 2 and not any(line.startswith("deleted chats") for line in lines)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 0, lines
    assert not (repo / "chats" / "2026" / "gone.md").exists()


def _restore_runs(db: Path) -> list:
    with closing(RunLog(db, readonly=True)) as runlog:
        return [run for run in runlog.last(10) if run.command == "restore"]


def test_a_partial_restore_records_the_parts_done(instance, capsys, monkeypatch):
    from spine import backup_wiki
    out = _backup(capsys, instance)
    _change_everything(instance)

    def failing(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup_wiki, "write_bytes_file", failing)
    rc, lines = _restore(capsys, str(out), "--yes")
    assert rc == 2
    (run,) = _restore_runs(instance / "spine.db")
    assert run.rc == 2
    assert run.details["restore"]["parts"] == ["db", "config"]      # in the order of PARTS
    assert run.details["restore"]["config_files"] == 2 and run.details["restore"]["chats"] == 2
    assert "wiki_files" not in run.details["restore"]
    assert run.details["error"] == lines[0]


def test_a_cancelled_restore_records_the_parts_done(instance, capsys, monkeypatch):
    from spine import backup_run
    out = _backup(capsys, instance)

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup_run, "restore_database", interrupted)
    rc, _ = _restore(capsys, str(out), "--yes")
    assert rc == 130
    (run,) = _restore_runs(instance / "spine.db")
    assert (run.rc, run.details) == (130, {"restore": {"from": str(out), "parts": ["config"],
                                                       "config_files": 2},
                                           "error": "restore cancelled after config"})


def test_an_unexpected_error_after_a_part_names_the_parts_done(instance, capsys, monkeypatch):
    from spine import backup_wiki
    out = _backup(capsys, instance)

    def bug(*args, **kwargs):
        raise ValueError("a bug")

    monkeypatch.setattr(backup_wiki, "write_bytes_file", bug)
    capsys.readouterr()
    with pytest.raises(ValueError):
        main(["restore", str(out), "--yes"])
    assert capsys.readouterr().out.splitlines() == ["restore stopped after config, db: a bug"]
    (run,) = _restore_runs(instance / "spine.db")
    assert run.rc == 2 and run.details["restore"]["parts"] == ["db", "config"]


@pytest.mark.parametrize("only", ["config", "db"])
def test_a_database_whose_delete_list_cannot_be_read_refuses_only_the_wiki(instance, capsys,
                                                                          monkeypatch, only):
    """The current delete list is read for the part wiki alone: a database that cannot be read
    for it (locked) does not refuse a restore without that part."""
    from spine import backup_run
    from spine.backup import RestoreRefused
    out = _backup(capsys, instance)

    def locked(db, **kwargs):
        raise RestoreRefused("restore.in_use", db=db, why="database is locked")

    monkeypatch.setattr(backup_run, "deleted_ids", locked)
    rc, lines = _restore(capsys, str(out), "--only", only)
    assert rc == 2 and lines[-1] == ASK, lines
    rc, lines = _restore(capsys, str(out), "--only", f"{only},wiki")
    assert rc == 2 and lines[0].startswith("restore failed: the database "), lines


def test_a_wiki_only_restore_over_an_unreadable_database_is_refused(instance, capsys):
    """Without the part db the home wiki is restored against the current delete list: a
    database there that cannot be read (malformed) refuses the restore, preview and --yes alike,
    and changes nothing (it would bring deleted chats back as files); restore_all checks again
    before the wiki step. A missing database (a new PC) has no delete list and is no refusal."""
    from spine import backup_run
    from spine.backup_zip import BackupError
    from spine.config import load_config
    out = _backup(capsys, instance)
    toml = instance / "spine.toml"
    plan = backup_run.restore_preview_all(out, parts=("wiki",), config_path=toml,
                                          db_override=None, cfg=load_config(toml))
    db = Path(plan.db_path)
    db.write_bytes(b"not a database\n" * 100)
    before = _tree(instance)
    head = _head(instance / "wikis" / "home")
    line = (f"restore failed: the delete list of {db} cannot be read (file is not a "
            "database); restore the part db too, or repair the database")
    for yes in ([], ["--yes"]):
        rc, lines = _restore(capsys, str(out), "--only", "wiki", *yes)
        assert (rc, lines) == (2, [line])
    _assert_coded(_restore_said(capsys, str(out), "--only", "wiki"), "restore.no_delete_list",
                  line)
    with pytest.raises(BackupError) as caught:
        backup_run.restore_all(out, plan, done=[], on_wiki_start=lambda: None)
    assert caught.value.message.code == "restore.no_delete_list"
    assert _tree(instance) == before
    assert _head(instance / "wikis" / "home") == head
    # With the part db the restored database's delete list is read instead.
    rc, lines = _restore(capsys, str(out), "--only", "db,wiki")
    assert rc == 2 and lines[-1] == ASK, lines
    # No database at all: nothing to read, no refusal.
    db.unlink()
    rc, lines = _restore(capsys, str(out), "--only", "wiki")
    assert rc == 2 and lines[-1] == ASK, lines
