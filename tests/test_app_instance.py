# tests/test_app_instance.py
"""spine_app.instance and spine_app.app_table: where an instance lives, what opening one creates,
the app's secret, the lock per instance and the [app] table. None of it needs Flask."""
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from spine.config import load_config
from spine.messages import messages_of
from spine_app.app_table import (DEFAULT_ENRICH_BATCH, DEFAULT_SUMMARY_VERSIONS, AppSettings,
                                 read_app_settings)
from spine_app.i18n import KeyedText
from spine_app.instance import (Instance, InstanceError, default_home, load_or_create_secret,
                                locate_instance, open_instance, read_secret, try_lock)
from spine_app.names import MINIMAL_CONFIG

PORT_MESSAGE = "[app] port must be an integer from 1024 to 65535"
ROOT = Path(__file__).resolve().parent.parent


def test_default_home_per_platform(tmp_path):
    user = tmp_path / "user"
    assert (default_home(platform="darwin", env={}, user_home=user)
            == user / "Library" / "Application Support" / "spine")
    assert (default_home(platform="win32", env={"LOCALAPPDATA": "C:\\L"}, user_home=user)
            == Path("C:\\L") / "spine")
    assert (default_home(platform="win32", env={}, user_home=user)
            == user / "AppData" / "Local" / "spine")
    xdg = tmp_path / "xdg"
    assert (default_home(platform="linux", env={"XDG_DATA_HOME": str(xdg)}, user_home=user)
            == xdg / "spine")
    assert (default_home(platform="linux", env={}, user_home=user)
            == user / ".local" / "share" / "spine")


def test_open_instance_creates_home_and_minimal_config(tmp_path):
    home = tmp_path / "data" / "spine"
    inst = open_instance(None, home=home)
    assert inst.home == home and inst.config_path == home / "spine.toml"
    assert inst.secrets_dir.is_dir() and inst.logs_dir.is_dir()
    assert inst.app_json == home / "app.json" and not inst.app_json.exists()
    assert inst.config_path.read_text(encoding="utf-8") == MINIMAL_CONFIG
    assert load_config(inst.config_path).db == str(home / "spine.db")
    # Its comment names what a new user has: the app's settings page, not spine.toml.example
    # (which is not in the zip).
    comment = " ".join(line.lstrip("# ") for line in MINIMAL_CONFIG.splitlines()
                       if line.startswith("#"))
    assert "spine.toml.example" not in MINIMAL_CONFIG
    assert "its settings page edits this file and keeps your comments" in comment
    if os.name == "posix":
        assert stat.S_IMODE(inst.secrets_dir.stat().st_mode) == 0o700


def test_open_instance_keeps_an_existing_config(tmp_path):
    (tmp_path / "spine.toml").write_text('db = "mine.db"\n', encoding="utf-8")
    inst = open_instance(None, home=tmp_path)
    assert inst.config_path.read_text(encoding="utf-8") == 'db = "mine.db"\n'
    assert inst.secrets_dir.is_dir() and inst.logs_dir.is_dir()


def test_open_instance_with_config_uses_its_folder(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    config = repo / "spine.toml"
    config.write_text('db = "spine.db"\n', encoding="utf-8")
    inst = open_instance(str(config))
    assert inst.home == config.parent.resolve() and inst.config_path == config.resolve()
    assert inst.secrets_dir == repo.resolve() / "secrets" and inst.secrets_dir.is_dir()
    assert inst.logs_dir.is_dir()
    assert config.read_text(encoding="utf-8") == 'db = "spine.db"\n'
    with pytest.raises(InstanceError, match="^no spine.toml at "):
        open_instance(str(repo / "missing.toml"))
    with pytest.raises(InstanceError, match="^no spine.toml at "):
        open_instance(str(repo))                    # a folder is no spine.toml
    with pytest.raises(ValueError, match="config or home, not both"):
        open_instance(str(config), home=tmp_path / "other")


def test_instance_id_is_stable_and_differs_per_home(tmp_path):
    a = open_instance(None, home=tmp_path / "a")
    assert len(a.instance_id) == 12 and set(a.instance_id) <= set("0123456789abcdef")
    assert a.instance_id != open_instance(None, home=tmp_path / "b").instance_id
    assert a.instance_id == open_instance(None, home=tmp_path / "a").instance_id
    assert a.instance_id == open_instance(str(a.config_path)).instance_id
    assert a.instance_id == open_instance(None, home=tmp_path / "b" / ".." / "a").instance_id


def test_locate_instance_creates_nothing(tmp_path):
    home = tmp_path / "x"
    located = locate_instance(None, home=home)
    assert located == Instance(home=home, config_path=home / "spine.toml")
    assert not home.exists()
    opened = open_instance(None, home=home)
    assert (opened.home, opened.config_path) == (located.home, located.config_path)
    assert locate_instance(str(opened.config_path)) == open_instance(str(opened.config_path))
    with pytest.raises(InstanceError, match="^no spine.toml at "):
        locate_instance(str(tmp_path / "missing.toml"))
    assert not (tmp_path / "missing.toml").exists()
    with pytest.raises(ValueError, match="config or home, not both"):
        locate_instance(str(opened.config_path), home=home)


def test_a_config_whose_tilde_cannot_be_expanded_is_refused():
    with pytest.raises(InstanceError) as exc:
        locate_instance("~nosuchuser-spine-test/x")
    assert str(exc.value) == ("no spine.toml at '~nosuchuser-spine-test/x': the ~ cannot be "
                              "expanded (no such user or no home folder)")


def test_lock_is_exclusive_and_released(tmp_path):
    inst = open_instance(None, home=tmp_path)
    assert inst.app_lock == tmp_path / "app.lock"
    lock = try_lock(inst)
    assert lock is not None
    if os.name == "posix":
        assert stat.S_IMODE(inst.app_lock.stat().st_mode) == 0o600
    assert try_lock(inst) is None           # flock holds per open file, also in one process
    lock.release()
    lock.release()                          # a second release is no error
    with try_lock(inst) as again:
        assert again is not None and try_lock(inst) is None
    assert inst.app_lock.exists()           # never deleted: deleting it would lift a lock
    with try_lock(inst) as third:
        assert third is not None


def test_lock_of_a_crashed_holder_is_free(tmp_path):
    inst = open_instance(None, home=tmp_path)
    holder = ("import sys, time\n"
              "from pathlib import Path\n"
              "from spine_app.instance import Instance, try_lock\n"
              "home = Path(sys.argv[1])\n"
              "lock = try_lock(Instance(home=home, config_path=home / 'spine.toml'))\n"
              "print('locked' if lock is not None else 'busy', flush=True)\n"
              "time.sleep(60)\n")
    child = subprocess.Popen([sys.executable, "-c", holder, str(tmp_path)], cwd=ROOT,
                             stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline() == "locked\n"
        assert try_lock(inst) is None
    finally:
        child.kill()                        # a crash: the holder never releases
        child.wait(timeout=5)
        child.stdout.close()
    with try_lock(inst) as lock:
        assert lock is not None


def test_secret_is_created_once_and_private(tmp_path):
    inst = open_instance(None, home=tmp_path)
    secret = load_or_create_secret(inst)
    assert len(secret) >= 40
    assert load_or_create_secret(inst) == secret
    path = inst.secrets_dir / "app.secret"
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text(f"  {secret}\n\n", encoding="utf-8")
    assert load_or_create_secret(inst) == secret


def test_read_secret_creates_none(tmp_path):
    # What a start without the lock reads, and --quit and --url: a missing secret is None, and
    # nothing is created.
    inst = open_instance(None, home=tmp_path)
    assert read_secret(inst) is None
    assert list(inst.secrets_dir.iterdir()) == []
    secret = load_or_create_secret(inst)
    assert read_secret(inst) == secret
    assert [p.name for p in inst.secrets_dir.iterdir()] == ["app.secret"]   # no draft left


def test_a_draft_that_cannot_be_removed_does_not_fail_the_start(tmp_path, monkeypatch):
    # On Windows a virus scanner may hold the fresh draft open: the secret is published by then,
    # so removing the draft is best effort.
    inst = open_instance(None, home=tmp_path)
    real_unlink = Path.unlink

    def held_by_a_scanner(self, *args, **kwargs):
        if self.name.startswith(".app.secret."):
            raise PermissionError(13, "held by another process", str(self))
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", held_by_a_scanner)
    secret = load_or_create_secret(inst)
    assert (inst.secrets_dir / "app.secret").read_text(encoding="utf-8") == secret + "\n"


@pytest.mark.skipif(os.name == "nt", reason="a symlink needs a privilege on Windows")
def test_a_dangling_symlink_as_the_secret_file_is_refused(tmp_path):
    # It reads as missing, yet blocks the link into place, and it is never overwritten.
    inst = open_instance(None, home=tmp_path)
    path = inst.secrets_dir / "app.secret"
    path.symlink_to(tmp_path / "gone")
    with pytest.raises(InstanceError) as exc:
        load_or_create_secret(inst)
    assert str(path) in str(exc.value)


def test_an_empty_secret_file_is_refused(tmp_path):
    inst = open_instance(None, home=tmp_path)
    (inst.secrets_dir / "app.secret").write_text(" \n", encoding="utf-8")
    with pytest.raises(InstanceError, match="app.secret.* is empty"):
        load_or_create_secret(inst)


def test_a_secret_file_that_is_not_utf8_is_refused(tmp_path):
    inst = open_instance(None, home=tmp_path)
    path = inst.secrets_dir / "app.secret"
    path.write_bytes(b"\xc4\xff\n")
    with pytest.raises(InstanceError) as exc:
        load_or_create_secret(inst)
    assert str(exc.value) == f"{path} is not UTF-8 text"


BATCH_MESSAGE = "[app] enrich_batch must be an integer from 1 to 10000"


def _fallback(config) -> str:
    """The error of read_app_settings for `config`, which falls back to the defaults."""
    settings = read_app_settings(config)
    assert (settings.port, settings.enrich_batch, settings.summary_versions, settings.thalamus,
            settings.colliculus) \
        == (47117, DEFAULT_ENRICH_BATCH, DEFAULT_SUMMARY_VERSIONS, False, False)
    assert settings.error is not None
    return settings.error


def test_read_app_settings_falls_back_with_error(tmp_path):
    # A broken spine.toml no longer stops the app: the defaults, with the problem to show.
    config = tmp_path / "spine.toml"
    config.write_bytes(b'db = "\xc4.db"\n')
    assert _fallback(config) == f"{config} is not UTF-8 text"
    config.write_text("[app\nport = 8123\n", encoding="utf-8")
    assert _fallback(config).startswith(f"invalid TOML in {config}: ")
    config.write_text("[app]\nfoo = 1\n", encoding="utf-8")
    assert _fallback(config) \
        == ("[app]: unknown key(s): foo; valid: colliculus, enrich_batch, port, summary_versions, "
            "thalamus, update_check")
    config.write_text("app = 5\n", encoding="utf-8")
    assert _fallback(config) == "[app] must be a table"
    # A spine.toml that cannot be read (here a folder) as well, naming the path.
    config.unlink()
    config.mkdir()
    assert _fallback(config).startswith(f"cannot read {config}: ")


def test_the_check_for_new_versions_is_on_unless_switched_off(tmp_path):
    config = tmp_path / "spine.toml"
    config.write_text("", encoding="utf-8")
    assert read_app_settings(config).update_check is True
    config.write_text("[app]\nupdate_check = false\n", encoding="utf-8")
    settings = read_app_settings(config)
    assert settings.update_check is False and settings.error is None


def test_read_app_settings_errors_carry_their_codes_or_keys(tmp_path):
    # An error the core also knows holds its coded message, the app's own one its catalog key
    # (KeyedText): the pages show either in their language (language.core_text).
    config = tmp_path / "spine.toml"
    for text, code in (("app = 5\n", "config.app_not_table"),
                       ("[app]\nfoo = 1\n", "config.unknown_keys"),
                       ("[app\n", "config.invalid_toml")):
        config.write_text(text, encoding="utf-8")
        assert [message.code for message in messages_of(_fallback(config))] == [code]
    config.write_bytes(b'db = "\xc4.db"\n')
    assert [message.code for message in messages_of(_fallback(config))] == ["config.not_utf8"]
    # A number out of its range or a bool that is none: the core's codes, as in Thalamus.
    for text, code, params in (
            ("[app]\nport = 80\n", "config.integer_from_to",
             {"where": "[app]", "key": "port", "low": "1024", "high": "65535"}),
            ("[app]\nenrich_batch = 0\n", "config.integer_from_to",
             {"where": "[app]", "key": "enrich_batch", "low": "1", "high": "10000"}),
            ("[app]\nsummary_versions = 0\n", "config.integer_from_to",
             {"where": "[app]", "key": "summary_versions", "low": "1", "high": "100"}),
            ("[app]\nthalamus = 1\n", "config.not_a_boolean",
             {"where": "[app]", "key": "thalamus"}),
            ("[app]\ncolliculus = 1\n", "config.not_a_boolean",
             {"where": "[app]", "key": "colliculus"})):
        config.write_text(text, encoding="utf-8")
        assert [(m.code, m.params) for m in messages_of(_fallback(config))] == [(code, params)]


def test_read_app_settings_enrich_batch(tmp_path):
    config = tmp_path / "spine.toml"
    assert read_app_settings(config).enrich_batch == DEFAULT_ENRICH_BATCH == 25
    config.write_text("[app]\nenrich_batch = 10\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings(port=47117, enrich_batch=10)
    config.write_text("[app]\nenrich_batch = 10000\n", encoding="utf-8")
    assert read_app_settings(config).enrich_batch == 10000
    for bad in ("0", "-1", "true", '"5"', "5.0", "10001"):
        config.write_text(f"[app]\nenrich_batch = {bad}\n", encoding="utf-8")
        assert _fallback(config) == BATCH_MESSAGE
    # A good port next to a bad enrich_batch falls back as well: one default, not a mix.
    config.write_text("[app]\nport = 8123\nenrich_batch = 0\n", encoding="utf-8")
    assert _fallback(config) == BATCH_MESSAGE


VERSIONS_MESSAGE = "[app] summary_versions must be an integer from 1 to 100"


def test_summary_versions_default_and_bounds(tmp_path):
    config = tmp_path / "spine.toml"
    assert read_app_settings(config).summary_versions == DEFAULT_SUMMARY_VERSIONS == 10
    config.write_text("[app]\nsummary_versions = 3\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings(summary_versions=3)
    config.write_text("[app]\nsummary_versions = 100\n", encoding="utf-8")
    assert read_app_settings(config).summary_versions == 100
    for bad in ("0", "101", "-1", "true", '"5"', "5.0"):
        config.write_text(f"[app]\nsummary_versions = {bad}\n", encoding="utf-8")
        assert _fallback(config) == VERSIONS_MESSAGE
    # Good neighbours next to a bad summary_versions fall back as well: one default, not a mix.
    config.write_text("[app]\nport = 8123\nenrich_batch = 5\nsummary_versions = 0\n",
                      encoding="utf-8")
    assert _fallback(config) == VERSIONS_MESSAGE


def test_thalamus_must_be_a_bool(tmp_path):
    config = tmp_path / "spine.toml"
    assert read_app_settings(config).thalamus is False
    config.write_text("[app]\nthalamus = true\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings(thalamus=True)
    config.write_text("[app]\nthalamus = false\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings()
    for bad in ("1", "0", '"true"', '"yes"'):
        config.write_text(f"[app]\nport = 8123\nthalamus = {bad}\n", encoding="utf-8")
        assert _fallback(config) == "[app] thalamus must be a boolean"


def test_unlock_names_hidden_options_and_is_never_listed(tmp_path):
    # [app] unlock, a hidden key: a list of UNLOCKS, empty unless set, never named as valid.
    config = tmp_path / "spine.toml"
    assert read_app_settings(config).unlock == frozenset()
    config.write_text('[app]\nunlock = ["unsupported", "experimental"]\n', encoding="utf-8")
    assert read_app_settings(config) == AppSettings(
        unlock=frozenset({"unsupported", "experimental"}))
    config.write_text("[app]\nunlock = []\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings()
    for bad in ('"unsupported"', '["expert"]', "[1]", "true"):
        config.write_text(f"[app]\nport = 8123\nunlock = {bad}\n", encoding="utf-8")
        error = _fallback(config)
        assert isinstance(error, KeyedText) and error.key == "app_table.unlock"
        assert error == "[app] unlock must be a list of unsupported, experimental"
    config.write_text("[app]\nunlok = []\n", encoding="utf-8")
    assert "unlock" not in _fallback(config).split("valid:")[1]


def test_read_app_settings(tmp_path):
    config = tmp_path / "spine.toml"
    assert read_app_settings(config) == AppSettings(port=47117)          # no file
    config.write_text('db = "spine.db"\n', encoding="utf-8")
    assert read_app_settings(config) == AppSettings(port=47117)          # no [app]
    config.write_text("[app]\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings(port=47117)
    config.write_text("[app]\nport = 8123\n", encoding="utf-8")
    assert read_app_settings(config) == AppSettings(port=8123)
    assert read_app_settings(config).error is None
    for bad in ("80", '"x"', "true", "65536", "1023.0"):
        config.write_text(f"[app]\nport = {bad}\n", encoding="utf-8")
        assert _fallback(config) == PORT_MESSAGE
    # A top-level key written below [app] lands in that table: it is unknown there, not ignored.
    config.write_text('[app]\nport = 8123\ndb = "spine.db"\n', encoding="utf-8")
    assert _fallback(config).startswith("[app]: unknown key(s): db; ")


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_what_the_app_creates_is_the_users_alone(tmp_path):
    inst = open_instance(None, home=tmp_path / "home")
    chosen = tmp_path / "chosen"
    chosen.mkdir(mode=0o755)
    (chosen / "spine.toml").write_text("", encoding="utf-8")
    other = open_instance(str(chosen / "spine.toml"))
    folders = [inst.home, *(p for i in (inst, other) for p in i.home.iterdir() if p.is_dir())]
    assert {stat.S_IMODE(p.stat().st_mode) for p in folders} == {0o700}
    assert stat.S_IMODE(chosen.stat().st_mode) == 0o755  # the user's own folder


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_an_instance_of_an_earlier_version_is_made_private(tmp_path):
    """What is the app's own; a wiki in the folder may be shared on purpose, and the folder of --config is the
    user's."""
    for home, config in ((tmp_path / "home", None), (tmp_path / "chosen", "spine.toml")):
        for folder in ("secrets", "logs", "updates", "wikis"):
            (home / folder).mkdir(parents=True)
        for file in ("spine.toml", "spine.db", "spine.db-wal"):
            (home / file).write_text("", encoding="utf-8")
        for path in (home, *home.iterdir()):
            path.chmod(0o755 if path.is_dir() else 0o644)
        open_instance(None if config is None else str(home / config), home=home if config is None else None)
        private = {p.name for p in home.iterdir() if stat.S_IMODE(p.stat().st_mode) & 0o077 == 0} - {"data"}
        expected = {"secrets", "logs", "updates", "spine.db", "spine.db-wal"} if config is None else set()
        assert private == expected and stat.S_IMODE(home.stat().st_mode) == 0o755
