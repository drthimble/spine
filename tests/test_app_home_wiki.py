"""spine_app.home_wiki: once spine.toml has [enrich], the app sets up the home wiki, a local wiki
without forge and without pages, and its working copy (the real core's `spine wiki init`). None
of it needs Flask; tomlkit comes with the app extra."""
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

pytest.importorskip("tomlkit")

from spine.config import home_wiki, load_config
from spine.wiki.settings import read_settings
from spine_app.home_wiki import AUTHOR_MISSING, HOME_SINK, ensure_home_wiki

FAKE = (sys.executable, str(Path(__file__).resolve().parent / "app_fake_spine.py"))

ENRICH = """\
# My own spine.toml: keep this comment.
db = "spine.db"   # next to the file
author = "Ada Example"

[enrich]
base_url = "http://127.0.0.1:4000"
model = "m"
tags = "tags.txt"
"""
HOME = """
[sinks.home]
provider = "wiki"
repo = "wikis/home"
home = true
"""
FORGE_WIKI = """
[wikis.team]
forge = "forgejo"
web_url = "https://forge.example/team/wiki"

[sinks.team]
provider = "wiki"
wiki = "team"
repo = "wikis/team"
"""


def _config(tmp_path: Path, text: str) -> Path:
    config = tmp_path / "spine.toml"
    config.write_bytes(text.encode("utf-8"))
    return config


def _is_git_repo(path: Path) -> bool:
    done = subprocess.run(["git", "-C", str(path), "rev-parse", "--git-dir"],
                          capture_output=True, check=False, text=True)
    return done.returncode == 0 and done.stdout.strip() == ".git"


def _fake_calls(tmp_path: Path) -> int:
    """How often the fake spine ran (it counts its calls in fake.count next to spine.toml)."""
    count = tmp_path / "fake.count"
    return int(count.read_text()) if count.exists() else 0


def test_nothing_without_enrich(tmp_path):
    config = _config(tmp_path, 'db = "spine.db"\n')
    assert ensure_home_wiki(config, command=FAKE) is None
    assert config.read_text(encoding="utf-8") == 'db = "spine.db"\n'
    assert _fake_calls(tmp_path) == 0
    assert not (tmp_path / "wikis").exists()


def test_the_home_wiki_waits_for_an_author(tmp_path):
    """A wiki's chat files carry the author, so the core refuses a wiki without one: the home
    wiki waits for it (AUTHOR_MISSING, which the settings ask for; nothing written, no
    init)."""
    text = ENRICH.replace('author = "Ada Example"\n', "")
    config = _config(tmp_path, text)
    assert ensure_home_wiki(config, command=FAKE) is AUTHOR_MISSING
    assert config.read_bytes() == text.encode("utf-8")
    assert _fake_calls(tmp_path) == 0
    assert not (tmp_path / "wikis").exists()


def test_with_enrich_and_no_wiki_sets_up_the_home_wiki(tmp_path):
    config = _config(tmp_path, ENRICH)
    assert ensure_home_wiki(config) is None                 # the real core's `spine wiki init`
    text = config.read_text(encoding="utf-8")
    assert text.startswith(ENRICH)                          # the comments stay
    cfg = load_config(config)
    [sink] = cfg.sinks.values()
    assert sink is home_wiki(cfg)
    assert (sink.name, sink.provider, sink.home, sink.forge) == ("home", "wiki", True, None)
    assert sink.repo == str(tmp_path / "wikis" / "home")
    assert sink.approval == "auto" and sink.tags == ()
    assert _is_git_repo(tmp_path / "wikis" / "home")
    # Without pages: its _meta/wiki.toml (`spine wiki init --pages no`) says so.
    settings = read_settings(tmp_path / "wikis" / "home")
    assert (settings.maintainer, settings.pages) == (cfg.author, False)


def test_home_wiki_lands_in_sinks_home(tmp_path):
    # The sink's name is the key of its table: [sinks.home], without a `name` key.
    config = _config(tmp_path, ENRICH)
    assert ensure_home_wiki(config, command=FAKE) is None
    text = config.read_text(encoding="utf-8")
    assert "name" not in HOME_SINK
    assert tomllib.loads(text)["sinks"] == {"home": HOME_SINK}
    assert text == ENRICH + '\n[sinks.home]\nprovider = "wiki"\nrepo = "wikis/home"\n' \
        'home = true\n'


def test_a_second_call_changes_nothing(tmp_path):
    config = _config(tmp_path, ENRICH)
    assert ensure_home_wiki(config) is None
    before = config.read_bytes()
    assert ensure_home_wiki(config, command=FAKE) is None
    assert config.read_bytes() == before
    assert _fake_calls(tmp_path) == 0


def test_a_home_wiki_without_its_repo_only_gets_init(tmp_path):
    config = _config(tmp_path, ENRICH + HOME)
    before = config.read_bytes()
    assert ensure_home_wiki(config) is None
    assert config.read_bytes() == before
    assert _is_git_repo(tmp_path / "wikis" / "home")


def test_a_home_working_copy_without_settings_gets_them(tmp_path):
    # An instance from before _meta/wiki.toml: its working copy is there, its settings are not.
    # `spine wiki init --pages no` writes them (the CLI finds the repo present).
    config = _config(tmp_path, ENRICH + HOME)
    assert ensure_home_wiki(config) is None
    (tmp_path / "wikis" / "home" / "_meta" / "wiki.toml").unlink()
    (tmp_path / "fake.json").write_text('[{"lines": ["x"], "rc": 2}]', encoding="utf-8")
    message = ensure_home_wiki(config, command=FAKE)
    assert '"wiki", "init", "--sink", "home", "--pages", "no"' in message
    assert ensure_home_wiki(config) is None                 # the real core's `spine wiki init`
    settings = read_settings(tmp_path / "wikis" / "home")
    assert (settings.maintainer, settings.pages) == ("Ada Example", False)
    # Settings that cannot be read are left to `spine check`: no init.
    (tmp_path / "wikis" / "home" / "_meta" / "wiki.toml").write_text("maintainer = 3\n",
                                                                     encoding="utf-8")
    calls = _fake_calls(tmp_path)
    assert ensure_home_wiki(config, command=FAKE) is None
    assert _fake_calls(tmp_path) == calls


def test_a_home_working_copy_of_the_old_format_gets_no_settings(tmp_path):
    # An old-format home wiki (chat files with `type`, no `author`): the core's `spine wiki
    # init` refuses to turn it into a page-model wiki Spine would never touch again; its
    # message (delete the working copy, init again) is ensure_home_wiki's, nothing is written.
    config = _config(tmp_path, ENRICH + HOME)
    assert ensure_home_wiki(config) is None
    repo = tmp_path / "wikis" / "home"
    (repo / "_meta" / "wiki.toml").unlink()
    old = repo / "chats" / "2025" / "perplexity-abc.md"
    old.parent.mkdir(parents=True)
    old.write_text('---\ntype: chat\nchat_id: "perplexity:abc"\n---\n', encoding="utf-8")
    message = ensure_home_wiki(config)
    assert message.startswith("cannot create the home wiki's settings: ")
    assert ("holds files of the old format (chats/2025/perplexity-abc.md: a `type` line and "
            "no `author`); delete the working copy") in message
    assert not (repo / "_meta" / "wiki.toml").exists()


def test_the_init_runs_with_the_home_wikis_name(tmp_path):
    config = _config(tmp_path, ENRICH + HOME)
    assert ensure_home_wiki(config, command=FAKE) is None
    assert _fake_calls(tmp_path) == 1


def test_a_failed_init_is_the_message(tmp_path):
    config = _config(tmp_path, ENRICH + HOME)
    (tmp_path / "fake.json").write_text('[{"lines": ["boom"], "rc": 2}]', encoding="utf-8")
    message = ensure_home_wiki(config, command=FAKE)
    assert message.startswith("cannot create the home wiki's working copy: ")
    assert "boom" in message
    # The fake prints its argv.
    assert '"wiki", "init", "--sink", "home", "--pages", "no"' in message


def test_a_forge_wiki_without_home_becomes_a_further_wiki(tmp_path):
    config = _config(tmp_path, ENRICH + FORGE_WIKI)
    assert ensure_home_wiki(config) is None
    cfg = load_config(config)
    assert list(cfg.sinks) == ["team", "home"]
    assert home_wiki(cfg).name == "home"
    assert cfg.sinks["team"].home is None and cfg.sinks["team"].forge == "forgejo"
    assert _is_git_repo(tmp_path / "wikis" / "home")
    assert not (tmp_path / "wikis" / "team").exists()       # its clone is "Arbeitskopie anlegen"


def test_a_sink_named_home_is_the_message(tmp_path):
    text = ENRICH + ('\n[hindsight.home]\nurl = "http://127.0.0.1:8888"\n'
                     '[sinks.home]\nprovider = "hindsight"\nhindsight = "home"\nbank = "b"\n')
    config = _config(tmp_path, text)
    assert ensure_home_wiki(config, command=FAKE) == \
        "cannot set up the home wiki: a sink is already named 'home'"
    assert config.read_bytes() == text.encode("utf-8")
    assert _fake_calls(tmp_path) == 0


def test_a_change_the_core_refuses_is_the_message(tmp_path):
    # A further wiki on the repo the home wiki would get: two wikis on one repo, which the core
    # refuses.
    text = ENRICH + FORGE_WIKI.replace('repo = "wikis/team"', 'repo = "wikis/home"')
    config = _config(tmp_path, text)
    message = ensure_home_wiki(config, command=FAKE)
    assert message.startswith("cannot set up the home wiki: ")
    assert "same repo as 'team'" in message
    assert config.read_bytes() == text.encode("utf-8")
    assert _fake_calls(tmp_path) == 0


def test_an_unusable_spine_toml_is_left_alone(tmp_path):
    text = ENRICH + "[sinks\n"
    config = _config(tmp_path, text)
    assert ensure_home_wiki(config, command=FAKE) is None
    assert config.read_bytes() == text.encode("utf-8")
    assert _fake_calls(tmp_path) == 0


def test_a_home_wiki_with_a_forge_is_left_to_the_settings(tmp_path):
    # Its working copy is a clone: "Arbeitskopie anlegen" in the settings, not the start.
    config = _config(tmp_path, ENRICH + FORGE_WIKI + "home = true\n")
    before = config.read_bytes()
    assert ensure_home_wiki(config, command=FAKE) is None
    assert config.read_bytes() == before
    assert _fake_calls(tmp_path) == 0
