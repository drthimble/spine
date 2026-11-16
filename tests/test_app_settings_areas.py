"""spine_app.queries.settings: what the settings page knows of the areas the wikis bring along
(their _meta/areas.txt, merged with the instance's areas.txt by the core's read_effective_areas):
the effective list, each wiki's areas, hints that differ, and per sink the areas its filter lacks
or names in no list."""
import sys
from pathlib import Path

import pytest

flask = pytest.importorskip("flask")
pytest.importorskip("tomlkit")

from spine.config import load_config                            # noqa: E402
from spine_app.actions import Runner                            # noqa: E402
from spine_app.instance import load_or_create_secret, open_instance  # noqa: E402
from spine_app.queries.settings import area_names, read_settings  # noqa: E402
from spine_app.web import create_app                            # noqa: E402

FAKE = Path(__file__).parent / "app_fake_spine.py"
PORT = 47117
BASE = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": BASE}
SOURCE = 'db = "spine.db"\n[[knowledge]]\npath = "chats"\nformat = "claude-chat"\n'
HOME = ('[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'
        'maintain_pages = false\n')
TEAM = '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "wikis/team"\n'
BANK = '[[sink]]\nname = "bank"\nprovider = "hindsight"\nbase_url = "http://h:1"\nbank = "b"\n'


@pytest.fixture
def inst(tmp_path):
    return open_instance(None, home=tmp_path / "inst")


@pytest.fixture
def client(inst):
    secret = load_or_create_secret(inst)
    runner = Runner(inst.config_path, inst.logs_dir, command=(sys.executable, str(FAKE)))
    app = create_app(inst, secret=secret, port=PORT, shutdown=lambda: None, runner=runner)
    client = app.test_client()
    assert client.get(f"{BASE}/start", query_string={"key": secret}).status_code == 303
    yield client
    runner.shutdown()


def _setup(inst, config: str, own: str | None = "homelab: servers, network\nai\n",
           **wikis: str | None) -> None:
    """Write spine.toml (`config`), the instance's areas.txt (`own`; None: none) and, per wiki
    name, its working copy (wikis/<name>) with `_meta/areas.txt` holding the text given (None:
    a working copy without the file)."""
    inst.config_path.write_text(config, encoding="utf-8")
    if own is not None:
        (inst.home / "areas.txt").write_text(own, encoding="utf-8")
    for name, text in wikis.items():
        meta = inst.home / "wikis" / name / "_meta"
        meta.mkdir(parents=True)
        if text is not None:
            (meta / "areas.txt").write_text(text, encoding="utf-8")


def _form(view, name: str):
    """The wiki form of the sink `name` (the home wiki's or another's)."""
    return next(w for w in (view.wiki, *view.other_wikis) if w is not None and w.name == name)


def test_settings_lists_the_areas_of_each_wiki(inst):
    _setup(inst, SOURCE + HOME + TEAM, home="garden\n", team="kunden\nai\n")
    view = read_settings(inst)
    assert view.wiki_areas == (("home", ("garden",)), ("team", ("kunden", "ai")))
    # The effective list: the own one first, then each wiki in the order of spine.toml.
    assert view.area_names == ("homelab", "ai", "garden", "kunden")
    assert view.area_count == 4
    assert view.area_warnings == () and view.hint_conflicts == ()
    # A wiki whose working copy has no _meta/areas.txt brings nothing along, and is no warning.
    (inst.home / "wikis" / "team" / "_meta" / "areas.txt").unlink()
    view = read_settings(inst)
    assert view.wiki_areas == (("home", ("garden",)),) and view.area_warnings == ()
    assert view.area_names == ("homelab", "ai", "garden")


def test_settings_names_differing_hints(inst):
    _setup(inst, SOURCE + HOME + TEAM, own="homelab: servers, network\nai: models\n",
           home="homelab\n", team="homelab: company servers, VPN\nai:  models \nkunden\n")
    view = read_settings(inst)
    # homelab: two hints (home's area without a hint counts for none); ai: one, written twice.
    assert view.hint_conflicts == (
        ("homelab", (("own", "servers, network"), ("team", "company servers, VPN"))),)


def test_settings_wiki_row_lists_missing_areas(inst):
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]\n', home="homelab\n",
           team="ai\nkunden\n")
    view = read_settings(inst)
    assert _form(view, "team").missing_areas == ("kunden",)
    assert _form(view, "home").missing_areas == ()           # no filter: it takes every area


def test_settings_marks_stale_tags_of_any_sink(inst):
    config = (SOURCE + HOME + TEAM + 'tags = ["kunden", "alt"]\n' + BANK
              + 'tags = ["alt", "homelab"]\n')
    _setup(inst, config, team="kunden\n")
    view = read_settings(inst)
    assert view.hindsight[0].stale_areas == ("alt",)
    assert _form(view, "team").stale_areas == ("alt",)       # kunden: in the team's list
    assert _form(view, "home").stale_areas == ()
    # Without a valid effective list nothing is known to be stale.
    (inst.home / "areas.txt").unlink()
    view = read_settings(inst)
    assert view.area_names is None and view.area_count is None
    assert view.hindsight[0].stale_areas == () and _form(view, "team").stale_areas == ()


def test_settings_without_working_copy_shows_no_wiki_areas(inst):
    _setup(inst, SOURCE + HOME + TEAM + 'tags = ["ai"]\n', home=None)     # no wikis/team
    view = read_settings(inst)
    assert view.wiki_areas == () and _form(view, "team").missing_areas == ()
    assert view.area_names == ("homelab", "ai")
    assert view.area_warnings == (
        "sink 'team': no working copy (run spine wiki init); its areas are left out",)


def test_settings_an_invalid_list_of_the_home_wiki_is_the_core_s_error(inst):
    # Another wiki's invalid list is left out with a warning; the home wiki's leaves no list.
    _setup(inst, SOURCE + HOME + TEAM, home="garden\n", team="Not A Slug\n")
    view = read_settings(inst)
    assert view.area_names == ("homelab", "ai", "garden") and len(view.area_warnings) == 1
    assert "sink 'team'" in view.area_warnings[0]
    (inst.home / "wikis" / "home" / "_meta" / "areas.txt").write_text("Not A Slug\n")
    view = read_settings(inst)
    assert view.area_names is None and view.area_count is None and view.wiki_areas == ()


def test_settings_wiki_without_filter_has_no_missing(inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="ai\nkunden\n")
    assert _form(read_settings(inst), "team").missing_areas == ()


def test_area_names_reads_the_wikis_of_spine_toml(inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="kunden\n")
    assert area_names(inst.config_path) == ("homelab", "ai", "kunden")
    # A spine.toml that is no TOML names no wiki: the own list alone.
    inst.config_path.write_text(SOURCE + HOME + TEAM + "[[\n", encoding="utf-8")
    assert area_names(inst.config_path) == ("homelab", "ai")
    (inst.home / "areas.txt").unlink()
    assert area_names(inst.config_path) is None


def test_sink_form_accepts_a_team_area(client, inst):
    _setup(inst, SOURCE + HOME + TEAM, home=None, team="kunden\n")
    response = client.post(f"{BASE}/settings/hindsight", headers=OWN, data={
        "name": "bank", "original_name": "", "base_url": "http://hindsight:8888", "bank": "b",
        "content": "chat", "approval": "auto", "api_key": "", "areas_editable": "1",
        "tags": ["kunden"]})
    assert response.status_code == 303
    assert load_config(inst.config_path).sinks["bank"].tags == ("kunden",)
