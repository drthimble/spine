# tests/test_app_instance.py
"""spine_app.instance and spine_app.settings: where an instance lives, what opening one creates,
the app's secret and the [app] table. None of it needs Flask."""
import os
import stat
from pathlib import Path

import pytest

from spine.config import load_config
from spine_app.instance import (MINIMAL_CONFIG, InstanceError, default_home,
                                load_or_create_secret, open_instance)
from spine_app.settings import DEFAULT_ENRICH_BATCH, AppSettings, read_app_settings

PORT_MESSAGE = "[app] port must be an integer from 1024 to 65535"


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


BATCH_MESSAGE = "[app] enrich_batch must be a positive integer up to 10000"


def _fallback(config) -> str:
    """The error of read_app_settings for `config`, which falls back to the defaults."""
    settings = read_app_settings(config)
    assert (settings.port, settings.enrich_batch) == (47117, DEFAULT_ENRICH_BATCH)
    assert settings.error is not None
    return settings.error


def test_read_app_settings_falls_back_with_error(tmp_path):
    # A broken spine.toml no longer stops the app: the defaults, with the problem to show.
    config = tmp_path / "spine.toml"
    config.write_bytes(b'db = "\xc4.db"\n')
    assert _fallback(config) == f"{config} is not UTF-8 text"
    config.write_text("[app\nport = 8123\n", encoding="utf-8")
    assert _fallback(config).startswith(f"{config}: ")
    config.write_text("[app]\nfoo = 1\n", encoding="utf-8")
    assert _fallback(config) == "[app]: unknown key(s): foo; valid: enrich_batch, port"
    config.write_text("app = 5\n", encoding="utf-8")
    assert _fallback(config) == "[app] must be a table"
    # A spine.toml that cannot be read (here a folder) as well, naming the path.
    config.unlink()
    config.mkdir()
    assert _fallback(config).startswith(f"cannot read {config}: ")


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
