# tests/test_backup_config.py
import os
import zipfile
from pathlib import Path

import pytest

import spine.backup_config
from spine.backup_config import (allowed_config_names, config_files, config_restore_preview,
                                 forbidden_paths, restore_config)
from spine.backup_zip import BackupError, BackupZip, Stamp, open_backup, write_backup_zip
from spine.config import config_from_text, load_config
from spine.wiki.language import PACK_FILES
from tests.wiki_helpers import copy_pack

CREATED = "2026-11-19T10:00:00+00:00"
ENRICH = '[enrich]\nbase_url = "http://llm:4000/v1"\nmodel = "m"\n'
HOME = '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\n'


def _write(path: Path, data: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)
    return path


def _code(exc_info) -> str:
    return exc_info.value.message.code


def _backup(tmp_path: Path, config: dict[str, str | bytes]) -> BackupZip:
    """A backup with the part config only (name -> content), made and opened as Spine does."""
    entries = [(name, _write(tmp_path / "src" / name, data)) for name, data in config.items()]
    out = tmp_path / "backup.zip"
    write_backup_zip(out, created=CREATED, db_file=None, wiki=[], config=entries)
    return open_backup(out)


def _unchecked(tmp_path: Path, config: dict[str, str | bytes]) -> BackupZip:
    """A backup open_backup would refuse (a `.git` entry), opened without its checks: what the
    config part must refuse on its own."""
    out = tmp_path / "raw.zip"
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in config.items():
            zf.writestr("config/" + name, data)
    stamp = Stamp(format=1, created=CREATED, parts=("config",),
                  files={"wiki": 0, "config": len(config)})
    return BackupZip(zipfile.ZipFile(out), out, stamp)


def _pack_names(pack_id: str) -> list[str]:
    return [f"languages/{pack_id}/{name}" for name in PACK_FILES]


def _files_in(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


# --- config_from_text -------------------------------------------------------------------------

def test_config_from_text_anchors_to_the_given_path(tmp_path):
    cfg = config_from_text('db = "x.db"\n', tmp_path / "sub" / "spine.toml")
    assert cfg.db == str(tmp_path / "sub" / "x.db")


def test_load_config_still_names_a_missing_file(tmp_path):
    from spine.config import ConfigError
    with pytest.raises(ConfigError) as exc:
        load_config(tmp_path / "spine.toml")
    assert _code(exc) == "config.not_found"


# --- config_files and forbidden_paths -----------------------------------------------------------

def _config_with_files(tmp_path: Path) -> tuple[Path, Path, Path]:
    """spine.toml in cfg/ naming areas.txt (there), a prompt outside the folder, a missing merge
    prompt, a key file and a page template in the home wiki: (toml, folder, outside prompt)."""
    folder = tmp_path / "cfg"
    elsewhere = _write(tmp_path / "elsewhere.md", "prompt\n")
    toml = _write(folder / "spine.toml",
                  ENRICH + 'areas = "areas.txt"\napi_key_file = "secrets/k"\n'
                  f'prompt = "{elsewhere.as_posix()}"\nmerge_prompt = "missing.md"\n'
                  + HOME + 'page_template = "wikis/home/_meta/page.md"\n')
    _write(folder / "areas.txt", "Arbeit\n")
    _write(folder / "secrets" / "k", "sk-secret\n")
    _write(folder / "wikis" / "home" / "_meta" / "page.md", "# {title}\n")
    return toml, folder, elsewhere


def test_config_files_takes_named_files_below_the_folder_and_never_secrets(tmp_path):
    toml, folder, elsewhere = _config_with_files(tmp_path)
    files = config_files(load_config(toml), toml)
    assert files.files == (("spine.toml", toml), ("areas.txt", folder / "areas.txt"))
    assert files.outside == (str(elsewhere),)          # the missing merge prompt is in neither
    assert files.in_wiki == (("home", "wikis/home/_meta/page.md"),)


def test_config_files_never_takes_a_file_in_any_wiki_folder(tmp_path):
    # The home wiki's template and a forge wiki's prompt are that wiki's content, versioned
    # there: the part wiki carries the one, a clone brings the other.
    toml = _write(tmp_path / "spine.toml",
                  ENRICH + 'areas = "areas.txt"\n' + HOME + 'home = true\n'
                  'page_template = "wikis/home/_meta/page.md"\n'
                  '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "wikis/team"\n'
                  'forge = "forgejo"\nweb_url = "https://git.example/Karl/wiki"\n'
                  'page_prompt = "wikis/team/_meta/prompt.md"\n')
    _write(tmp_path / "areas.txt", "Arbeit\n")
    _write(tmp_path / "wikis" / "home" / "_meta" / "page.md", "# {title}\n")
    _write(tmp_path / "wikis" / "team" / "_meta" / "prompt.md", "Write.\n")
    files = config_files(load_config(toml), toml)
    assert [name for name, _ in files.files] == ["spine.toml", "areas.txt"]
    assert files.in_wiki == (("home", "wikis/home/_meta/page.md"),
                             ("team", "wikis/team/_meta/prompt.md"))
    assert files.outside == ()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_config_files_names_a_linked_file_without_taking_it(tmp_path):
    folder = tmp_path / "cfg"
    _write(tmp_path / "shared" / "p.md", "prompt\n")
    folder.mkdir()
    (folder / "prompts").symlink_to(tmp_path / "shared")
    toml = _write(folder / "spine.toml",
                  ENRICH + 'areas = "areas.txt"\nprompt = "prompts/p.md"\n')
    _write(folder / "areas.txt", "Arbeit\n")
    files = config_files(load_config(toml), toml)
    assert [name for name, _ in files.files] == ["spine.toml", "areas.txt"]
    assert files.outside == ("prompts/p.md",)


def test_config_files_takes_two_spellings_of_one_file_once(tmp_path):
    toml = _write(tmp_path / "spine.toml", ENRICH + 'areas = "areas.txt"\nprompt = "Areas.txt"\n'
                  'merge_prompt = "./areas.txt"\n')
    _write(tmp_path / "areas.txt", "Arbeit\n")      # Areas.txt: the same file, or none at all
    files = config_files(load_config(toml), toml)
    assert files.files == (("spine.toml", toml), ("areas.txt", tmp_path / "areas.txt"))
    assert files.outside == ()


@pytest.mark.parametrize("value", ["spine.toml", "a:b.txt", "back\\\\slash.txt"])
def test_config_files_names_a_file_a_backup_cannot_hold_without_taking_it(tmp_path, value):
    toml = _write(tmp_path / "spine.toml", ENRICH + f'areas = "{value}"\n')
    named = value.replace("\\\\", "\\")
    if named != "spine.toml":
        _write(tmp_path / named, "Arbeit\n")
    files = config_files(load_config(toml), toml)
    assert files.files == (("spine.toml", toml),)
    assert files.outside == (named,)


@pytest.mark.parametrize("toml, named", [
    (ENRICH + 'api_key_file = "secrets/k"\nareas = "secrets/k"\n', "secrets/k"),
    ('db = "data/spine.db"\n' + ENRICH + 'areas = "data/spine.db-wal"\n', "data/spine.db-wal"),
    ('[archive]\npath = "raw"\n' + ENRICH + 'areas = "raw/x.txt"\n', "raw/x.txt"),
])
def test_config_files_refuses_a_named_file_that_is_a_secret(tmp_path, toml, named):
    path = _write(tmp_path / "spine.toml", toml)
    _write(tmp_path / named, "secret\n")
    with pytest.raises(BackupError) as exc:
        config_files(load_config(path), path)
    assert _code(exc) == "backup.secret_in_part"
    assert exc.value.message.params == {"part": "config", "name": named}


def test_forbidden_paths_are_the_keys_the_database_and_the_archive(tmp_path):
    path = _write(tmp_path / "spine.toml",
                  'db = "d/spine.db"\n[archive]\npath = "raw"\n' + ENRICH
                  + 'areas = "a.txt"\napi_key_file = "k1"\n'
                  '[[sink]]\nname = "h"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                  'bank = "b"\napi_key_file = "k2"\n'
                  '[[sink]]\nname = "w"\nprovider = "wiki"\nrepo = "w"\nforge = "forgejo"\n'
                  'web_url = "https://git.example/Karl/wiki"\ntoken_file = "t"\n')
    d = tmp_path / "d"
    assert forbidden_paths(load_config(path)) == {
        tmp_path / "k1", tmp_path / "k2", tmp_path / "t", tmp_path / "raw",
        d / "spine.db", d / "spine.db-wal", d / "spine.db-shm", d / "spine.db-journal"}


def test_allowed_config_names_are_spine_toml_and_the_named_files_below_the_folder(tmp_path):
    path = tmp_path / "spine.toml"
    cfg = config_from_text(ENRICH + 'areas = "areas.txt"\nprompt = "/elsewhere/p.md"\n'
                           'thinking_off = "sub/../t.toml"\napi_key_file = "secrets/k"\n'
                           + HOME + 'split_prompt = "wikis/home/_meta/split.md"\n', path)
    assert allowed_config_names(cfg, path) == {"spine.toml", "areas.txt", "t.toml",
                                               *_pack_names("de")}


# --- config_restore_preview ---------------------------------------------------------------------

@pytest.mark.parametrize("text", [b'db = 5\n', b'db = "\xff"\n', b'[enrich\n'])
def test_restore_preview_refuses_a_config_the_core_rejects(tmp_path, text):
    with _backup(tmp_path, {"spine.toml": text}) as z, pytest.raises(BackupError) as exc:
        config_restore_preview(z, tmp_path / "here" / "spine.toml")
    assert _code(exc) == "restore.config_invalid"


@pytest.mark.parametrize("name", ["secrets/k", "spine.db", "wikis/home/.git/hooks/post-commit",
                                  "unnamed.txt"])
def test_restore_preview_refuses_config_entries_the_toml_does_not_name(tmp_path, name):
    here = tmp_path / "here"
    toml = ENRICH + 'areas = "areas.txt"\napi_key_file = "secrets/k"\n' + HOME
    with _unchecked(tmp_path, {"spine.toml": toml, "areas.txt": "Arbeit\n", name: "x"}) as z:
        with pytest.raises(BackupError) as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        assert exc.value.message.params == {"name": name}
        with pytest.raises(BackupError):
            restore_config(z, here / "spine.toml")
    assert not here.exists()                                    # nothing written


@pytest.mark.parametrize("toml, name", [
    (ENRICH + 'api_key_file = "secrets/k"\nareas = "secrets/k"\n', "secrets/k"),
    ('db = "spine.db"\n' + ENRICH + 'areas = "spine.db"\n', "spine.db"),
    (ENRICH + 'areas = "a.txt"\n' + HOME + 'page_template = "wikis/home/.git/hooks/x"\n',
     "wikis/home/.git/hooks/x"),
])
def test_restore_preview_refuses_named_entries_that_are_secrets_or_in_git(tmp_path, toml, name):
    with _unchecked(tmp_path, {"spine.toml": toml, name: "x"}) as z, \
            pytest.raises(BackupError) as exc:
        config_restore_preview(z, tmp_path / "here" / "spine.toml")
    assert _code(exc) == "restore.config_entry"
    assert exc.value.message.params == {"name": name}


def test_restore_preview_refuses_a_file_in_a_wiki_folder(tmp_path):
    here = tmp_path / "here"
    toml = ENRICH + 'areas = "areas.txt"\n' + HOME + 'page_template = "wikis/home/_meta/p.md"\n'
    with _backup(tmp_path, {"spine.toml": toml, "areas.txt": "A\n",
                            "wikis/home/_meta/p.md": "# {title}\n"}) as z:
        with pytest.raises(BackupError) as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        assert exc.value.message.params == {"name": "wikis/home/_meta/p.md"}
        with pytest.raises(BackupError):
            restore_config(z, here / "spine.toml")
    assert not here.exists()                                    # nothing written


def test_restore_preview_refuses_a_file_in_a_wiki_folder_of_the_local_config(tmp_path):
    """The zip's spine.toml names no wiki there, the config here has one: a restore still never
    writes into it (Entscheidung 9)."""
    here = tmp_path / "here"
    _write(here / "spine.toml", HOME)
    toml = ENRICH + 'areas = "wikis/home/areas.txt"\n'
    with _backup(tmp_path, {"spine.toml": toml, "wikis/home/areas.txt": "A\n"}) as z:
        with pytest.raises(BackupError) as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        assert exc.value.message.params == {"name": "wikis/home/areas.txt"}
    assert not (here / "wikis").exists()


def test_the_refused_config_entry_text_names_the_wiki_folder():
    from spine.messages import Message
    assert "nor into a wiki folder" in Message("restore.config_entry", {"name": "x"}).text


def test_restore_preview_refuses_a_local_key_the_zip_does_not_name(tmp_path):
    here = tmp_path / "here"
    _write(here / "spine.toml", ENRICH + 'areas = "areas.txt"\napi_key_file = "secrets/k"\n')
    _write(here / "secrets" / "k", "sk-local\n")
    toml = ENRICH + 'areas = "secrets/k"\n'
    with _backup(tmp_path, {"spine.toml": toml, "secrets/k": "not a key\n"}) as z:
        with pytest.raises(BackupError) as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        assert exc.value.message.params == {"name": "secrets/k"}
        with pytest.raises(BackupError):
            restore_config(z, here / "spine.toml")
    assert (here / "secrets" / "k").read_text() == "sk-local\n"


def test_restore_preview_takes_only_the_zips_keys_beside_a_broken_config(tmp_path):
    here = tmp_path / "here"
    _write(here / "spine.toml", "db = 5\n")
    with _backup(tmp_path, {"spine.toml": OLD_TOML, "areas.txt": "A\n"}) as z:
        preview = config_restore_preview(z, here / "spine.toml")
    assert (preview.replaced, preview.created) == (("spine.toml",), ("areas.txt",))


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_restore_preview_refuses_a_named_file_in_a_linked_folder(tmp_path):
    here, elsewhere = tmp_path / "here", tmp_path / "elsewhere"
    here.mkdir()
    elsewhere.mkdir()
    (here / "prompts").symlink_to(elsewhere)
    toml = ENRICH + 'areas = "areas.txt"\nprompt = "prompts/p.md"\n'
    with _backup(tmp_path, {"spine.toml": toml, "areas.txt": "A\n", "prompts/p.md": "P\n"}) as z:
        with pytest.raises(BackupError) as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        assert exc.value.message.params == {"name": "prompts/p.md"}
        with pytest.raises(BackupError):
            restore_config(z, here / "spine.toml")
    assert _files_in(elsewhere) == []
    assert not (here / "spine.toml").exists()


def test_restore_preview_names_missing_secrets_sources_and_author(tmp_path, monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    monkeypatch.setenv("THERE", "set")
    here = tmp_path / "here"
    _write(here / "secrets" / "present", "k\n")
    toml = ('author = "someone"\n[[knowledge]]\npath = "/no/such"\nformat = "claude-code"\n'
            f'[[knowledge]]\npath = "{tmp_path.as_posix()}"\nformat = "hermes-legacy"\n'
            + ENRICH + 'areas = "areas.txt"\napi_key_env = "NOPE"\n'
            '[[sink]]\nname = "h"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
            'bank = "b"\napi_key_file = "secrets/present"\n'
            '[[sink]]\nname = "r"\nprovider = "radar"\nbase_url = "http://r:1"\n'
            'bank = "b"\napi_key_env = "THERE"\n'
            '[[sink]]\nname = "w"\nprovider = "wiki"\nrepo = "w"\nforge = "forgejo"\n'
            'web_url = "https://git.example/Karl/wiki"\ntoken_file = "secrets/t"\n')
    with _backup(tmp_path, {"spine.toml": toml}) as z:
        p = config_restore_preview(z, here / "spine.toml")
    assert p.missing_secrets == ("[enrich]: api_key_env NOPE", "[[sink]] w: token_file secrets/t")
    assert p.missing_sources == ("/no/such",)
    assert p.author == "someone"
    assert p.config.sinks["w"].token_file == str(here / "secrets" / "t")   # anchored here
    assert (p.replaced, p.created) == ((), ("spine.toml",))


# --- restore_config -----------------------------------------------------------------------------

OLD_TOML = ENRICH + 'areas = "areas.txt"\n'
NEW_TOML = ENRICH + 'areas = "areas.txt"\nprompt = "prompts/p.md"\nthinking_off = "t.toml"\n'


def test_restore_config_keeps_before_restore_copies(tmp_path):
    here = tmp_path / "here"
    _write(here / "spine.toml", OLD_TOML)
    _write(here / "areas.txt", "old areas\n")
    _write(here / "t.toml", "same\n")
    _write(here / "spine.toml.before-restore", "an earlier copy\n")
    with _backup(tmp_path, {"spine.toml": NEW_TOML, "areas.txt": "zip areas\n",
                            "prompts/p.md": "P\n", "t.toml": "same\n"}) as z:
        preview = config_restore_preview(z, here / "spine.toml")
        assert (preview.replaced, preview.created) == (("spine.toml", "areas.txt"),
                                                       ("prompts/p.md",))
        assert restore_config(z, here / "spine.toml") == ("spine.toml", "areas.txt",
                                                          "prompts/p.md")
    assert (here / "spine.toml.before-restore").read_text() == OLD_TOML
    assert (here / "areas.txt.before-restore").read_text() == "old areas\n"
    assert (here / "spine.toml").read_text() == NEW_TOML
    assert (here / "areas.txt").read_text() == "zip areas\n"
    assert (here / "prompts" / "p.md").read_text() == "P\n"
    assert not (here / "t.toml.before-restore").exists()      # the same: not written


@pytest.mark.parametrize("exc", [OSError("disk full"), KeyboardInterrupt()])
def test_restore_config_writes_spine_toml_last_and_rolls_back(tmp_path, monkeypatch, exc):
    here = tmp_path / "here"
    _write(here / "spine.toml", OLD_TOML)
    _write(here / "areas.txt", "old areas\n")
    real = spine.backup_config.replace_atomically
    written, failed = [], []

    def replace(path, fill, **kwargs):
        if Path(path).name == "spine.toml" and not failed:     # once: the rollback writes it
            failed.append(path)
            raise exc
        real(path, fill, **kwargs)
        written.append(Path(path).relative_to(here).as_posix())

    monkeypatch.setattr(spine.backup_config, "replace_atomically", replace)
    with _backup(tmp_path, {"spine.toml": NEW_TOML, "areas.txt": "zip areas\n",
                            "prompts/p.md": "P\n"}) as z, pytest.raises(type(exc)):
        restore_config(z, here / "spine.toml")
    assert "areas.txt" in written and "prompts/p.md" in written   # spine.toml came last
    assert (here / "spine.toml").read_text() == OLD_TOML
    assert (here / "areas.txt").read_text() == "old areas\n"
    assert not (here / "prompts").exists()               # the folder it made is gone too
    assert (here / "areas.txt.before-restore").read_text() == "old areas\n"


def test_restore_config_names_the_copy_when_it_cannot_undo(tmp_path, monkeypatch):
    here = tmp_path / "here"
    _write(here / "spine.toml", OLD_TOML)
    _write(here / "areas.txt", "old areas\n")
    real = spine.backup_config.replace_atomically
    failed = []

    def replace(path, fill, **kwargs):
        if Path(path).name == "spine.toml" and not failed:
            failed.append(OSError("disk full"))
            raise failed[0]
        if Path(path).name == "areas.txt" and failed:        # putting the old one back
            raise OSError("disk gone")
        real(path, fill, **kwargs)

    monkeypatch.setattr(spine.backup_config, "replace_atomically", replace)
    with _backup(tmp_path, {"spine.toml": NEW_TOML, "areas.txt": "zip areas\n"}) as z, \
            pytest.raises(BackupError) as exc:
        restore_config(z, here / "spine.toml")
    assert _code(exc) == "restore.config_not_undone"
    assert exc.value.message.params["copies"] == str(here / "areas.txt.before-restore")
    assert exc.value.__cause__ is failed[0]
    assert (here / "areas.txt.before-restore").read_text() == "old areas\n"


def test_restore_config_into_a_folder_without_one(tmp_path):
    here = tmp_path / "fresh"
    with _backup(tmp_path, {"spine.toml": OLD_TOML, "areas.txt": "A\n"}) as z:
        preview = config_restore_preview(z, here / "spine.toml")
        assert (preview.replaced, preview.created) == ((), ("spine.toml", "areas.txt"))
        assert restore_config(z, here / "spine.toml") == ("spine.toml", "areas.txt")
    assert _files_in(here) == ["areas.txt", "spine.toml"]
    assert load_config(here / "spine.toml").enrich.areas == str(here / "areas.txt")


# --- own language packs -------------------------------------------------------------------------

def test_the_config_part_takes_the_chosen_own_pack(tmp_path):
    copy_pack(tmp_path / "languages" / "fr")
    copy_pack(tmp_path / "languages" / "xx")                    # an own pack nothing chooses
    toml = _write(tmp_path / "spine.toml", ENRICH + 'areas = "areas.txt"\nlanguage = "fr"\n')
    _write(tmp_path / "areas.txt", "Arbeit\n")
    names = [name for name, _ in config_files(load_config(toml), toml).files]
    assert sorted(n for n in names if n.startswith("languages/")) == sorted(_pack_names("fr"))
    assert names[:2] == ["spine.toml", "areas.txt"]


def test_a_shipped_pack_brings_no_file(tmp_path):
    toml = _write(tmp_path / "spine.toml", ENRICH + 'areas = "areas.txt"\nlanguage = "en"\n')
    _write(tmp_path / "areas.txt", "Arbeit\n")
    assert [n for n, _ in config_files(load_config(toml), toml).files] == ["spine.toml",
                                                                         "areas.txt"]


def test_allowed_config_names_take_each_chosen_pack_whether_it_exists_or_not(tmp_path):
    # [enrich] chooses en, the home wiki fr, the team wiki none: [enrich]'s; without [enrich] a
    # wiki without language gets de.
    path = tmp_path / "spine.toml"
    cfg = config_from_text(ENRICH + 'areas = "a.txt"\nlanguage = "en"\n'
                           + HOME + 'home = true\nlanguage = "fr"\n'
                           '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "wikis/team"\n',
                           path)
    assert allowed_config_names(cfg, path) == {"spine.toml", "a.txt", *_pack_names("en"),
                                               *_pack_names("fr")}
    assert allowed_config_names(config_from_text(HOME, path), path) == {"spine.toml",
                                                                        *_pack_names("de")}


@pytest.mark.parametrize("enrich, wiki, packs", [('language = ".."\n', "", ()),
                                                ("", 'language = "../secrets"\n', ("de",))])
def test_a_chosen_language_that_is_no_pack_id_names_no_file(tmp_path, enrich, wiki, packs):
    # config_from_text does not check the packs (a backup's spine.toml is read so): a language
    # that is no pack id names no file, none outside the folder languages/.
    path = tmp_path / "spine.toml"
    _write(path, ENRICH + 'areas = "a.txt"\n' + enrich + HOME + wiki)
    _write(tmp_path / "a.txt", "A\n")
    for name in PACK_FILES:
        _write(tmp_path / name, "x")
        _write(tmp_path / "secrets" / name, "x")
    cfg = config_from_text(path.read_text(), path)
    assert allowed_config_names(cfg, path) == {"spine.toml", "a.txt",
                                               *(n for p in packs for n in _pack_names(p))}
    assert [n for n, _ in config_files(cfg, path).files] == ["spine.toml", "a.txt"]
    assert config_files(cfg, path).outside == ()


def test_restore_writes_the_chosen_pack_and_the_config_loads(tmp_path):
    source = tmp_path / "src"
    copy_pack(source / "languages" / "fr")
    toml = _write(source / "spine.toml", ENRICH + 'areas = "areas.txt"\nlanguage = "fr"\n')
    _write(source / "areas.txt", "Arbeit\n")
    out = tmp_path / "backup.zip"
    write_backup_zip(out, created=CREATED, db_file=None, wiki=[],
                     config=list(config_files(load_config(toml), toml).files))
    here = tmp_path / "here"
    with open_backup(out) as z:
        restore_config(z, here / "spine.toml")
    assert load_config(here / "spine.toml").enrich.language == "fr"
    assert _files_in(here / "languages") == sorted(f"fr/{name}" for name in PACK_FILES)
    assert all((here / "languages" / "fr" / name).read_bytes()
               == (source / "languages" / "fr" / name).read_bytes() for name in PACK_FILES)


def test_restore_refuses_a_pack_file_the_config_does_not_choose(tmp_path):
    here = tmp_path / "here"
    toml = ENRICH + 'areas = "areas.txt"\nlanguage = "en"\n'
    with _backup(tmp_path, {"spine.toml": toml, "areas.txt": "A\n",
                            "languages/fr/pack.toml": "x"}) as z:
        with pytest.raises(BackupError, match="languages/fr/pack.toml") as exc:
            config_restore_preview(z, here / "spine.toml")
        assert _code(exc) == "restore.config_entry"
        with pytest.raises(BackupError):
            restore_config(z, here / "spine.toml")
    assert not here.exists()                                    # nothing written
