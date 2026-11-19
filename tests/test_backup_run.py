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
