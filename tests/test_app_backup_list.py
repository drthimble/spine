"""spine_app.backup_list: what `spine-app --backup-list` names, the paths a later helper copies
before an update and puts back when it fails, so a path missing from the list is lost data."""
import json
import os
import shutil
from pathlib import Path

import pytest

from spine.wiki.language import SHIPPED_LANGUAGES
from spine_app import backup_list as module
from spine_app import launcher
from spine_app.backup_list import LEFT, ListError, backup_list
from spine_app.instance import default_home, open_instance
from tests.helpers import AUTHOR_LINE

CONFIG = (
    'db = "spine.db"\n' + AUTHOR_LINE
    + '[enrich]\nbase_url = "http://127.0.0.1:9"\nmodel = "m"\ntags = "tags.txt"\n'
      'prompt = "prompt.md"\nlanguage = "xx"\n'
      '[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
      '[sinks.team]\nprovider = "wiki"\nrepo = "wikis/team"\n'
)


def fill(inst, config: str = CONFIG) -> None:
    """Everything an instance can hold, what an update must save and what it leaves."""
    inst.config_path.write_text(config, encoding="utf-8")
    for name in ("wikis/home/.git", "wikis/team", "secrets", "logs", "updates", "backup-tmp",
                 "restore", "archive", "knowledge"):
        (inst.home / name).mkdir(parents=True, exist_ok=True)
    shutil.copytree(SHIPPED_LANGUAGES / "en", inst.home / "languages" / "xx")
    for name in ("tags.txt", "prompt.md", "spine.db", "spine.db-wal", "spine.db-shm",
                 "secrets/app.secret", "app.json", "app.lock"):
        (inst.home / name).write_text("x\n", encoding="utf-8")


@pytest.fixture
def complete_instance(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    fill(inst)
    return inst


def test_the_list_names_what_an_instance_keeps(complete_instance, monkeypatch):
    monkeypatch.setattr(module, "installed_version", lambda: "2.1.0+26l30o11.dev")
    inst = complete_instance
    found = backup_list(inst)
    assert found["version"] == 1
    assert found["build"] == "26l30o11.dev"
    assert found["databases"] == [str(inst.home / "spine.db")]
    assert found["files"][0] == str(inst.config_path)
    assert {Path(p).name for p in found["files"]} >= {"spine.toml", "tags.txt", "prompt.md",
                                                      "chat.md"}
    assert found["folders"] == [str(inst.home / "secrets"), str(inst.home / "wikis")]


@pytest.mark.parametrize("version", [None, "2.1.0"])
def test_a_spine_without_a_build_has_none(complete_instance, monkeypatch, version):
    monkeypatch.setattr(module, "installed_version", lambda: version)
    assert backup_list(complete_instance)["build"] is None


def test_nothing_in_an_instance_is_forgotten(complete_instance):
    inst = complete_instance
    found = backup_list(inst)
    listed = [Path(p) for kind in ("databases", "files", "folders") for p in found[kind]]
    for entry in inst.home.iterdir():
        name = entry.name.removesuffix("-wal").removesuffix("-shm")
        known = name in LEFT or any(p == entry.with_name(name) or entry in p.parents
                                    for p in listed)
        assert known, f"{entry.name}: keep it (backup_list) or leave it out on purpose (LEFT)"


def test_the_tags_of_the_instance_are_listed_though_enrich_does_not_name_them(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    (inst.home / "tags.txt").write_text("a\n", encoding="utf-8")
    assert str(inst.home / "tags.txt") in backup_list(inst)["files"]


def test_a_home_wiki_and_a_database_elsewhere_are_listed(tmp_path):
    base = tmp_path.resolve()
    inst = open_instance(None, home=base / "inst")
    (base / "notes").mkdir()
    (base / "data").mkdir()
    (base / "data" / "ssot.db").write_text("x", encoding="utf-8")
    inst.config_path.write_text(
        f"db = '{base / 'data' / 'ssot.db'}'\n" + AUTHOR_LINE
        + f"[sinks.home]\nprovider = \"wiki\"\nrepo = '{base / 'notes'}'\n", encoding="utf-8")
    found = backup_list(inst)
    assert found["databases"] == [str(base / "data" / "ssot.db")]
    assert str(base / "notes") in found["folders"]


@pytest.mark.skipif(os.name == "nt", reason="a symlink needs a privilege on Windows")
def test_a_config_that_is_a_link_is_listed_by_its_target(tmp_path):
    base = tmp_path.resolve()
    inst = open_instance(None, home=base / "inst")
    target = base / "dotfiles" / "spine.toml"
    target.parent.mkdir()
    target.write_text('db = "spine.db"\n', encoding="utf-8")
    inst.config_path.unlink()
    inst.config_path.symlink_to(target)
    (inst.home / "tags.txt").write_text("a\n", encoding="utf-8")
    found = backup_list(inst)
    assert found["files"] == [str(target), str(inst.home / "tags.txt")]


def test_an_instance_without_a_config_lists_what_is_there(complete_instance):
    inst = complete_instance
    inst.config_path.unlink()
    (inst.home / "knowledge" / "spine.db").write_text("x", encoding="utf-8")
    found = backup_list(inst)
    assert found["databases"] == [str(inst.home / "spine.db"),
                                  str(inst.home / "knowledge" / "spine.db")]
    assert found["files"] == [str(inst.home / "tags.txt")]
    assert found["folders"] == [str(inst.home / "secrets"), str(inst.home / "wikis")]


def test_files_that_are_missing_are_not_listed(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    fill(inst)
    for name in ("spine.db", "tags.txt", "prompt.md"):
        (inst.home / name).unlink()
    shutil.rmtree(inst.home / "wikis")
    found = backup_list(inst)
    assert found["databases"] == []
    assert not {"tags.txt", "prompt.md"} & {Path(p).name for p in found["files"]}
    assert found["folders"] == [str(inst.home / "secrets")]


def test_a_named_file_outside_the_instance_goes_into_the_log(tmp_path, caplog):
    base = tmp_path.resolve()
    inst = open_instance(None, home=base / "inst")
    fill(inst, CONFIG.replace('"prompt.md"', f"'{base / 'own-prompt.md'}'"))
    (base / "own-prompt.md").write_text("x", encoding="utf-8")
    found = backup_list(inst)
    assert str(base / "own-prompt.md") not in found["files"]
    assert "own-prompt.md" in caplog.text


@pytest.mark.parametrize("config", [
    "db = [\n",                                                        # no TOML
    CONFIG.replace('"prompt.md"', '"secrets/key"')                     # names a key as a setting
    .replace("language", 'api_key_file = "secrets/key"\nlanguage'),
])
def test_an_unusable_config_is_an_error(complete_instance, config):
    inst = complete_instance
    (inst.home / "secrets" / "key").write_text("k", encoding="utf-8")
    inst.config_path.write_text(config, encoding="utf-8")
    with pytest.raises(ListError):
        backup_list(inst)


def test_the_command_prints_one_ascii_json_object_and_creates_nothing(monkeypatch, tmp_path,
                                                                      capsys):
    for name in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "Gärten"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "Gärten")
    assert launcher.main(["--backup-list"]) == 0
    out = capsys.readouterr().out
    found = json.loads(out)
    assert out.count("\n") == 1 and found["version"] == 1
    assert found["databases"] == found["files"] == found["folders"] == []
    assert not (tmp_path / "Gärten").exists()

    inst = open_instance(None, home=default_home())
    assert inst.home.is_relative_to(tmp_path)
    fill(inst)
    assert launcher.main(["--backup-list"]) == 0
    out = capsys.readouterr().out
    assert out.isascii()
    assert str(inst.config_path.resolve()) in json.loads(out)["files"]


def test_the_command_takes_a_config(complete_instance, capsys):
    config = str(complete_instance.config_path)
    assert launcher.main(["--backup-list", "--config", config]) == 0
    assert json.loads(capsys.readouterr().out)["files"][0] == config


@pytest.mark.parametrize("name, config", [("spine.toml", "db = [\n"), ("missing.toml", None)])
def test_the_command_ends_with_2_and_the_reason(tmp_path, capsys, name, config):
    path = tmp_path / name
    if config is not None:
        path.write_text(config, encoding="utf-8")
    assert launcher.main(["--backup-list", "--config", str(path)]) == 2
    out, err = capsys.readouterr()
    assert out == "" and name in err


def test_the_list_excludes_the_other_commands():
    with pytest.raises(SystemExit):
        launcher.main(["--backup-list", "--quit"])


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0,
                    reason="needs POSIX file modes that bind this user")
@pytest.mark.parametrize("what", ["database", "home wiki", "prompt", "instance"])
def test_a_path_that_may_not_be_looked_at_is_an_error(tmp_path, capsys, what):
    base = tmp_path.resolve()
    inst = open_instance(None, home=base / "inst")
    locked = inst.home if what == "instance" else inst.home / "locked"
    fill(inst, {
        "database": CONFIG.replace('"spine.db"', '"locked/spine.db"'),
        "home wiki": CONFIG.replace('"wikis/home"', '"locked/home"'),
        "prompt": CONFIG.replace('"prompt.md"', '"locked/prompt.md"'),
        "instance": CONFIG,
    }[what])
    config = str(inst.config_path)
    (inst.home / "locked" / "home").mkdir(parents=True)
    for name in ("spine.db", "prompt.md"):
        (inst.home / "locked" / name).write_text("x", encoding="utf-8")
    locked.chmod(0o600)                 # no x: nothing below can be looked at
    try:
        with pytest.raises(ListError):
            backup_list(inst)
        assert launcher.main(["--backup-list", "--config", config]) == 2
    finally:
        locked.chmod(0o700)
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("spine-app: ")


def side_wiki(inst, repo: str) -> None:
    """A spine.toml with a side wiki at `repo` that holds the tag list and both kinds of prompt."""
    for name in ("tags.txt", "prompt.md", "page.md"):
        (inst.home / repo).mkdir(parents=True, exist_ok=True)
        (inst.home / repo / name).write_text("x", encoding="utf-8")
    inst.config_path.write_text(
        CONFIG.replace('"tags.txt"', f'"{repo}/tags.txt"')
        .replace('"prompt.md"', f'"{repo}/prompt.md"').replace('language = "xx"\n', "")
        .replace('"wikis/team"', f'"{repo}"\npage_prompt = "{repo}/page.md"'), encoding="utf-8")


def test_settings_in_a_side_wiki_that_is_not_saved_whole_are_listed(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    side_wiki(inst, "knowledge/team")
    assert set(backup_list(inst)["files"]) >= {
        str(inst.home / "knowledge" / "team" / name)
        for name in ("tags.txt", "prompt.md", "page.md")}


@pytest.mark.skipif(os.name == "nt", reason="a symlink needs a privilege on Windows")
def test_settings_in_a_side_wiki_linked_out_of_wikis_are_listed(tmp_path):
    base = tmp_path.resolve()
    inst = open_instance(None, home=base / "inst")
    (base / "elsewhere").mkdir()
    (inst.home / "wikis").mkdir()
    (inst.home / "wikis" / "team").symlink_to(base / "elsewhere")
    side_wiki(inst, "wikis/team")
    assert set(backup_list(inst)["files"]) >= {
        str(base / "elsewhere" / name) for name in ("tags.txt", "prompt.md", "page.md")}


def test_settings_in_a_wiki_below_wikis_are_saved_with_its_folder(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    side_wiki(inst, "wikis/team")
    assert backup_list(inst)["files"] == [str(inst.config_path)]


def test_a_layout_like_the_example_config_is_listed(tmp_path):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    knowledge = inst.home / "knowledge"
    (knowledge / "wiki").mkdir(parents=True)
    for name in ("spine.db", "tags.txt", "enrich-prompt.md"):
        (knowledge / name).write_text("x", encoding="utf-8")
    inst.config_path.write_text(
        'db = "knowledge/spine.db"\n' + AUTHOR_LINE
        + '[enrich]\nbase_url = "http://127.0.0.1:9"\nmodel = "m"\n'
          'tags = "knowledge/tags.txt"\nprompt = "knowledge/enrich-prompt.md"\n'
          '[sinks.home]\nprovider = "wiki"\nrepo = "knowledge/wiki"\n', encoding="utf-8")
    found = backup_list(inst)
    assert found["databases"] == [str(knowledge / "spine.db")]
    assert found["files"] == [str(p) for p in (inst.config_path, knowledge / "tags.txt",
                                               knowledge / "enrich-prompt.md")]
    assert str(knowledge / "wiki") in found["folders"]


@pytest.mark.parametrize("path, make", [
    ("spine.db", "folder"), ("tags.txt", "folder"), ("prompt.md", "folder"),
    ("secrets", "file"), ("wikis", "file"), ("notes", "file"),
])
def test_a_path_of_the_wrong_kind_is_an_error(tmp_path, path, make):
    inst = open_instance(None, home=tmp_path.resolve() / "inst")
    fill(inst, CONFIG.replace('"wikis/home"', '"notes"') if path == "notes" else CONFIG)
    target = inst.home / path
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink(missing_ok=True)
    if make == "folder":
        target.mkdir()
    else:
        target.write_text("x", encoding="utf-8")
    with pytest.raises(ListError, match=path):
        backup_list(inst)
