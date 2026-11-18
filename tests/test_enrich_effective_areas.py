from spine.enrich.areas import AreaList, AreaSource, EffectiveAreas, read_effective_areas
from spine.messages import Message


def _own(tmp_path, text="homelab: servers\nai\n"):
    p = tmp_path / "areas.txt"
    p.write_text(text, encoding="utf-8")
    return p


def _wiki(tmp_path, name, text=None):
    """A working copy `name`; with `text`, its _meta/areas.txt."""
    repo = tmp_path / name
    (repo / "_meta").mkdir(parents=True)
    if text is not None:
        (repo / "_meta" / "areas.txt").write_text(text, encoding="utf-8")
    return repo


def test_effective_areas_reads_own_and_wikis(tmp_path):
    own = _own(tmp_path)
    home = _wiki(tmp_path, "home", "ai: models\n")
    plain = _wiki(tmp_path, "plain")                                 # no _meta/areas.txt
    empty = _wiki(tmp_path, "empty", "# none yet\n")                 # a list without names
    team = _wiki(tmp_path, "team", "kunden: customers\nhomelab: company servers\n")
    eff = read_effective_areas(own, [("home", home, True), ("plain", plain, False),
                                     ("empty", empty, False), ("team", team, False)])
    assert (eff.error, eff.warnings) == (None, ())
    assert eff.areas.names == ("homelab", "ai", "kunden")
    assert eff.areas.prompt_block == ("- homelab: servers; company servers\n- ai: models\n"
                                      "- kunden: customers")
    assert [s.label for s in eff.sources] == ["own", "home", "team"]
    assert eff.sources[0] == AreaSource("own", AreaList(("homelab", "ai"),
                                                        "- homelab: servers\n- ai",
                                                        (("servers",), ())))
    assert eff.sources[2].areas.names == ("kunden", "homelab")


def test_own_list_alone(tmp_path):
    eff = read_effective_areas(_own(tmp_path), [])
    assert eff.areas.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]


def test_side_wiki_invalid_file_is_a_warning(tmp_path):
    team = _wiki(tmp_path, "team", "Kunden\n")
    unreadable = _wiki(tmp_path, "bytes")
    (unreadable / "_meta" / "areas.txt").write_bytes(b"ai\n\xff\n")
    other = _wiki(tmp_path, "other", "kunden\n")
    eff = read_effective_areas(_own(tmp_path), [("team", team, False),
                                                ("bytes", unreadable, False),
                                                ("other", other, False)])
    assert eff.error is None
    assert eff.areas.names == ("homelab", "ai", "kunden")
    assert [s.label for s in eff.sources] == ["own", "other"]
    path = team / "_meta" / "areas.txt"
    why = f"{path}:1: area 'Kunden' is not a lowercase slug (a-z, 0-9, '-')"
    assert eff.warnings[0] == Message("areas.sink.invalid", {
        "name": "team", "file": "_meta/areas.txt", "why": why, "left_out": "1"})
    assert eff.warnings[0].text == (f"sink 'team': its area list _meta/areas.txt is invalid: "
                                    f"{why}; its areas are left out")
    assert (eff.warnings[1].code, eff.warnings[1].params["left_out"]) == (
        "areas.sink.unreadable", "1")
    assert eff.warnings[1].text.startswith("sink 'bytes': its area list _meta/areas.txt cannot "
                                           "be read (")
    assert eff.warnings[1].text.endswith("); its areas are left out")
    assert len(eff.warnings) == 2


def test_home_wiki_invalid_file_is_the_error(tmp_path):
    team = _wiki(tmp_path, "team", "Kunden\n")
    home = _wiki(tmp_path, "home", "ai\nai\n")
    eff = read_effective_areas(_own(tmp_path), [("team", team, False), ("home", home, True)])
    assert (eff.areas, eff.sources) == (None, ())
    (warning,) = eff.warnings                             # the side wiki's, read before the home
    assert warning.text.startswith("sink 'team': its area list _meta/areas.txt is invalid: ")
    why = f"{home / '_meta' / 'areas.txt'}:2: duplicate area 'ai'"
    assert eff.error == Message("areas.sink.invalid", {
        "name": "home", "file": "_meta/areas.txt", "why": why, "left_out": ""})
    assert eff.error.text == f"sink 'home': its area list _meta/areas.txt is invalid: {why}"
    (home / "_meta" / "areas.txt").unlink()
    (home / "_meta" / "areas.txt").mkdir()                            # unreadable: a directory
    eff = read_effective_areas(_own(tmp_path), [("home", home, True)])
    assert eff.areas is None
    assert (eff.error.code, eff.error.params["left_out"]) == ("areas.sink.unreadable", "")
    assert eff.error.text.startswith("sink 'home': its area list _meta/areas.txt cannot be "
                                     "read (")
    assert not eff.error.text.endswith("left out")


def test_missing_working_copy_is_a_warning(tmp_path):
    eff = read_effective_areas(_own(tmp_path), [("home", tmp_path / "gone-home", True),
                                                ("team", tmp_path / "gone-team", False)])
    assert eff.error is None
    assert eff.areas.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]
    assert eff.warnings == (Message("areas.sink.no_copy", {"name": "home"}),
                            Message("areas.sink.no_copy", {"name": "team"}))
    assert [warning.text for warning in eff.warnings] == [
        "sink 'home': no working copy (run spine wiki init); its areas are left out",
        "sink 'team': no working copy (run spine wiki init); its areas are left out"]


def test_own_list_error_is_the_error(tmp_path):
    missing = tmp_path / "missing.txt"
    team = _wiki(tmp_path, "team", "kunden\n")
    eff = read_effective_areas(missing, [("team", team, False)])
    assert (eff.areas, eff.warnings, eff.sources) == (None, (), ())
    assert eff.error == Message("areas.own.unreadable", {
        "file": str(missing), "why": "No such file or directory"})
    assert eff.error.text == (f"the [enrich] area list {str(missing)!r} cannot be read "
                              "(No such file or directory)")
    own = _own(tmp_path, "# nothing\n")
    eff = read_effective_areas(own, [("team", team, False)])
    assert eff.areas is None
    assert eff.error == Message("areas.own.invalid", {"why": f"{own}: no areas"})
    assert eff.error.text == f"the [enrich] area list is invalid: {own}: no areas"


def test_area_list_of_a_config(tmp_path):
    """area_list reads [enrich] areas and every wiki [[sink]] in the order of spine.toml,
    the home wiki's file as a must; nothing without a config or without [enrich]."""
    from spine.config import Config, EnrichConfig, SinkConfig
    from spine.enrich.areas import area_list
    empty = EffectiveAreas(None, None, (), ())
    assert area_list(None) == empty
    assert area_list(Config()) == empty
    own = _own(tmp_path)
    team = _wiki(tmp_path, "team", "kunden: customers\n")
    home = _wiki(tmp_path, "home", "ai\nai\n")
    sinks = {"main": SinkConfig(name="main", provider="hindsight"),
             "team": SinkConfig(name="team", provider="wiki", repo=str(team)),
             "home": SinkConfig(name="home", provider="wiki", repo=str(home), home=True)}
    cfg = Config(sinks=sinks, enrich=EnrichConfig(base_url="http://x", model="m",
                                                 areas=str(own)))
    assert area_list(cfg).error.text.startswith("sink 'home': its area list _meta/areas.txt "
                                                "is invalid: ")
    (home / "_meta" / "areas.txt").write_text("ai: models\n", encoding="utf-8")
    eff = area_list(cfg)
    assert eff.areas.names == ("homelab", "ai", "kunden")
    assert [s.label for s in eff.sources] == ["own", "team", "home"]
    (home / "_meta" / "areas.txt").write_text("Ai\n", encoding="utf-8")
    swapped = Config(sinks={"team": SinkConfig(name="team", provider="wiki", repo=str(team),
                                               home=True),
                            "home": SinkConfig(name="home", provider="wiki", repo=str(home))},
                     enrich=cfg.enrich)                           # "home" is not the home now
    eff = area_list(swapped)
    assert eff.error is None
    assert eff.warnings[0].text.startswith("sink 'home': its area list _meta/areas.txt is "
                                           "invalid: ")


def test_area_list_takes_a_single_wiki_as_the_home(tmp_path):
    """A single wiki [[sink]] without `home = true` is the home wiki: its invalid file is the
    error, not a warning."""
    from spine.config import Config, EnrichConfig, SinkConfig
    from spine.enrich.areas import area_list
    wiki = _wiki(tmp_path, "wiki", "Ai\n")
    cfg = Config(sinks={"wiki": SinkConfig(name="wiki", provider="wiki", repo=str(wiki))},
                 enrich=EnrichConfig(base_url="http://x", model="m", areas=str(_own(tmp_path))))
    eff = area_list(cfg)
    assert (eff.areas, eff.warnings) == (None, ())
    assert eff.error.text.startswith("sink 'wiki': its area list _meta/areas.txt is invalid: ")


def test_stale_tags_names_the_filter_areas_in_no_list():
    """stale_tags: the areas of a tags filter the effective list does not have, in the order of
    the filter; none without a list. stale_tags_warning names the sink and them."""
    from spine.enrich.areas import stale_tags, stale_tags_warning
    areas = AreaList(("homelab", "ai", "kunden"), "", ((), (), ()))
    assert stale_tags(("medical", "ai", "Kunden"), areas) == ("medical", "Kunden")
    assert stale_tags(("ai", "kunden"), areas) == ()
    assert stale_tags(("medical",), None) == ()
    assert stale_tags_warning("med", ("medical", "Kunden")) == (
        "sink 'med': tags filter names area(s) in no area list: medical, Kunden")


SECRET = "c0ffee0123456789abcdef"                       # a hex token: a valid slug


def _secret(tmp_path):
    """A file outside every working copy holding a token and a non-slug line."""
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    token = secrets / "wiki-token-team"
    token.write_text(f"{SECRET}\nSecret Passphrase\n", encoding="utf-8")
    return token


def _assert_no_secret(eff):
    assert SECRET not in repr(eff)
    assert "Passphrase" not in repr(eff)


def test_side_wiki_symlinked_area_list_is_refused(tmp_path):
    token = _secret(tmp_path)
    team = _wiki(tmp_path, "team")
    (team / "_meta" / "areas.txt").symlink_to(token)
    eff = read_effective_areas(_own(tmp_path), [("team", team, False)])
    assert eff.error is None
    assert eff.areas.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]
    assert [warning.text for warning in eff.warnings] == [
        "sink 'team': its area list _meta/areas.txt cannot be read (it is a symbolic link or "
        "lies outside the working copy); its areas are left out"]
    _assert_no_secret(eff)


def test_home_wiki_symlinked_area_list_is_the_error(tmp_path):
    token = _secret(tmp_path)
    home = _wiki(tmp_path, "home")
    (home / "_meta" / "areas.txt").symlink_to(token)
    eff = read_effective_areas(_own(tmp_path), [("home", home, True)])
    assert (eff.areas, eff.sources) == (None, ())
    assert eff.error.text == ("sink 'home': its area list _meta/areas.txt cannot be read (it "
                              "is a symbolic link or lies outside the working copy)")
    _assert_no_secret(eff)


def test_symlink_inside_the_working_copy_is_refused_too(tmp_path):
    team = _wiki(tmp_path, "team")
    (team / "areas-real.txt").write_text("kunden\n", encoding="utf-8")
    (team / "_meta" / "areas.txt").symlink_to(team / "areas-real.txt")
    eff = read_effective_areas(_own(tmp_path), [("team", team, False)])
    assert eff.areas.names == ("homelab", "ai")
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text


def test_symlinked_meta_dir_is_refused(tmp_path):
    token = _secret(tmp_path)
    (token.parent / "areas.txt").write_text(f"{SECRET}\n", encoding="utf-8")
    team = tmp_path / "team"
    team.mkdir()
    (team / "_meta").symlink_to(token.parent, target_is_directory=True)
    home = tmp_path / "home"
    home.mkdir()
    (home / "_meta").symlink_to(token.parent, target_is_directory=True)
    eff = read_effective_areas(_own(tmp_path), [("team", team, False)])
    assert eff.areas.names == ("homelab", "ai")
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text
    _assert_no_secret(eff)
    eff = read_effective_areas(_own(tmp_path), [("home", home, True)])
    assert eff.areas is None and "symbolic link" in eff.error.text
    _assert_no_secret(eff)


def test_dangling_symlink_is_refused_not_skipped(tmp_path):
    team = _wiki(tmp_path, "team")
    (team / "_meta" / "areas.txt").symlink_to(tmp_path / "nowhere")
    eff = read_effective_areas(_own(tmp_path), [("team", team, False)])
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text


def test_working_copy_reached_through_a_symlink_still_reads(tmp_path):
    real = _wiki(tmp_path, "real", "kunden\n")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    eff = read_effective_areas(_own(tmp_path), [("team", link, False)])
    assert (eff.error, eff.warnings) == (None, ())
    assert eff.areas.names == ("homelab", "ai", "kunden")
