from spine.enrich.tags import EffectiveTags, TagList, TagSource, read_effective_tags
from spine.messages import Message


def _own(tmp_path, text="homelab: servers\nai\n"):
    p = tmp_path / "tags.txt"
    p.write_text(text, encoding="utf-8")
    return p


def _wiki(tmp_path, name, text=None):
    """A working copy `name`; with `text`, its _meta/tags.txt."""
    repo = tmp_path / name
    (repo / "_meta").mkdir(parents=True)
    if text is not None:
        (repo / "_meta" / "tags.txt").write_text(text, encoding="utf-8")
    return repo


def test_effective_tags_reads_own_and_wikis(tmp_path):
    own = _own(tmp_path)
    home = _wiki(tmp_path, "home", "ai: models\n")
    plain = _wiki(tmp_path, "plain")                                 # no _meta/tags.txt
    empty = _wiki(tmp_path, "empty", "# none yet\n")                 # a list without names
    team = _wiki(tmp_path, "team", "kunden: customers\nhomelab: company servers\n")
    eff = read_effective_tags(own, [("home", home, True), ("plain", plain, False),
                                    ("empty", empty, False), ("team", team, False)])
    assert (eff.error, eff.warnings) == (None, ())
    assert eff.tags.names == ("homelab", "ai", "kunden")
    assert eff.tags.prompt_block == ("- homelab: servers; company servers\n- ai: models\n"
                                     "- kunden: customers")
    assert [s.label for s in eff.sources] == ["own", "home", "team"]
    assert eff.sources[0] == TagSource("own", TagList(("homelab", "ai"),
                                                      "- homelab: servers\n- ai",
                                                      (("servers",), ())))
    assert eff.sources[2].tags.names == ("kunden", "homelab")


def test_a_wiki_brings_tags_only_in_its_tags_file(tmp_path):
    # Review Focus 6: only _meta/tags.txt is read; a wiki with a list under another name brings
    # no tags, home wiki or not, and nothing warns.
    home = _wiki(tmp_path, "home")
    team = _wiki(tmp_path, "team")
    for repo in (home, team):
        (repo / "_meta" / "areas.txt").write_text("kunden: customers\n", encoding="utf-8")
    eff = read_effective_tags(_own(tmp_path), [("home", home, True), ("team", team, False)])
    assert (eff.error, eff.warnings) == (None, ())
    assert eff.tags.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]


def test_own_list_alone(tmp_path):
    eff = read_effective_tags(_own(tmp_path), [])
    assert eff.tags.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]


def test_side_wiki_invalid_file_is_a_warning(tmp_path):
    team = _wiki(tmp_path, "team", "Kunden\n")
    unreadable = _wiki(tmp_path, "bytes")
    (unreadable / "_meta" / "tags.txt").write_bytes(b"ai\n\xff\n")
    other = _wiki(tmp_path, "other", "kunden\n")
    eff = read_effective_tags(_own(tmp_path), [("team", team, False),
                                               ("bytes", unreadable, False),
                                               ("other", other, False)])
    assert eff.error is None
    assert eff.tags.names == ("homelab", "ai", "kunden")
    assert [s.label for s in eff.sources] == ["own", "other"]
    path = team / "_meta" / "tags.txt"
    why = f"{path}:1: tag 'Kunden' is not a lowercase slug (a-z, 0-9, '-')"
    assert eff.warnings[0] == Message("tags.side.invalid", {
        "name": "team", "file": "_meta/tags.txt", "why": why})
    assert eff.warnings[0].text == (f"sink 'team': its tag list _meta/tags.txt is invalid: "
                                    f"{why}; its tags are left out")
    assert eff.warnings[1].code == "tags.side.unreadable"
    assert eff.warnings[1].text.startswith("sink 'bytes': its tag list _meta/tags.txt cannot "
                                           "be read (")
    assert eff.warnings[1].text.endswith("); its tags are left out")
    assert len(eff.warnings) == 2


def test_home_wiki_invalid_file_is_the_error(tmp_path):
    team = _wiki(tmp_path, "team", "Kunden\n")
    home = _wiki(tmp_path, "home", "ai\nai\n")
    eff = read_effective_tags(_own(tmp_path), [("team", team, False), ("home", home, True)])
    assert (eff.tags, eff.sources) == (None, ())
    (warning,) = eff.warnings                             # the side wiki's, read before the home
    assert warning.text.startswith("sink 'team': its tag list _meta/tags.txt is invalid: ")
    why = f"{home / '_meta' / 'tags.txt'}:2: duplicate tag 'ai'"
    assert eff.error == Message("tags.sink.invalid", {
        "name": "home", "file": "_meta/tags.txt", "why": why})
    assert eff.error.text == f"sink 'home': its tag list _meta/tags.txt is invalid: {why}"
    (home / "_meta" / "tags.txt").unlink()
    (home / "_meta" / "tags.txt").mkdir()                             # unreadable: a directory
    eff = read_effective_tags(_own(tmp_path), [("home", home, True)])
    assert eff.tags is None
    assert eff.error.code == "tags.sink.unreadable"
    assert eff.error.text.startswith("sink 'home': its tag list _meta/tags.txt cannot be "
                                     "read (")
    assert not eff.error.text.endswith("left out")


def test_missing_working_copy_is_a_warning(tmp_path):
    eff = read_effective_tags(_own(tmp_path), [("home", tmp_path / "gone-home", True),
                                               ("team", tmp_path / "gone-team", False)])
    assert eff.error is None
    assert eff.tags.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]
    assert eff.warnings == (Message("tags.sink.no_copy", {"name": "home"}),
                            Message("tags.sink.no_copy", {"name": "team"}))
    assert [warning.text for warning in eff.warnings] == [
        "sink 'home': no working copy (run spine wiki init); its tags are left out",
        "sink 'team': no working copy (run spine wiki init); its tags are left out"]


def test_own_list_error_is_the_error(tmp_path):
    missing = tmp_path / "missing.txt"
    team = _wiki(tmp_path, "team", "kunden\n")
    eff = read_effective_tags(missing, [("team", team, False)])
    assert (eff.tags, eff.warnings, eff.sources) == (None, (), ())
    assert eff.error == Message("tags.own.unreadable", {
        "file": str(missing), "why": "No such file or directory"})
    assert eff.error.text == (f"the [enrich] tag list {str(missing)!r} cannot be read "
                              "(No such file or directory)")
    own = _own(tmp_path, "# nothing\n")
    eff = read_effective_tags(own, [("team", team, False)])
    assert eff.tags is None
    assert eff.error == Message("tags.own.invalid", {"why": f"{own}: no tags"})
    assert eff.error.text == f"the [enrich] tag list is invalid: {own}: no tags"


def test_tag_list_of_a_config(tmp_path):
    """tag_list reads [enrich] tags and every wiki [[sink]] in the order of spine.toml,
    the home wiki's file as a must; nothing without a config or without [enrich]."""
    from spine.config import Config, EnrichConfig, SinkConfig
    from spine.enrich.tags import tag_list
    empty = EffectiveTags(None, None, (), ())
    assert tag_list(None) == empty
    assert tag_list(Config()) == empty
    own = _own(tmp_path)
    team = _wiki(tmp_path, "team", "kunden: customers\n")
    home = _wiki(tmp_path, "home", "ai\nai\n")
    sinks = {"main": SinkConfig(name="main", provider="hindsight"),
             "team": SinkConfig(name="team", provider="wiki", repo=str(team)),
             "home": SinkConfig(name="home", provider="wiki", repo=str(home), home=True)}
    cfg = Config(sinks=sinks, enrich=EnrichConfig(base_url="http://x", model="m",
                                                 tags=str(own)))
    assert tag_list(cfg).error.text.startswith("sink 'home': its tag list _meta/tags.txt "
                                               "is invalid: ")
    (home / "_meta" / "tags.txt").write_text("ai: models\n", encoding="utf-8")
    eff = tag_list(cfg)
    assert eff.tags.names == ("homelab", "ai", "kunden")
    assert [s.label for s in eff.sources] == ["own", "team", "home"]
    (home / "_meta" / "tags.txt").write_text("Ai\n", encoding="utf-8")
    swapped = Config(sinks={"team": SinkConfig(name="team", provider="wiki", repo=str(team),
                                               home=True),
                            "home": SinkConfig(name="home", provider="wiki", repo=str(home))},
                     enrich=cfg.enrich)                           # "home" is not the home now
    eff = tag_list(swapped)
    assert eff.error is None
    assert eff.warnings[0].text.startswith("sink 'home': its tag list _meta/tags.txt is "
                                           "invalid: ")


def test_tag_list_takes_a_single_wiki_as_the_home(tmp_path):
    """A single wiki [[sink]] without `home = true` is the home wiki: its invalid file is the
    error, not a warning."""
    from spine.config import Config, EnrichConfig, SinkConfig
    from spine.enrich.tags import tag_list
    wiki = _wiki(tmp_path, "wiki", "Ai\n")
    cfg = Config(sinks={"wiki": SinkConfig(name="wiki", provider="wiki", repo=str(wiki))},
                 enrich=EnrichConfig(base_url="http://x", model="m", tags=str(_own(tmp_path))))
    eff = tag_list(cfg)
    assert (eff.tags, eff.warnings) == (None, ())
    assert eff.error.text.startswith("sink 'wiki': its tag list _meta/tags.txt is invalid: ")


def test_stale_tags_names_the_filter_tags_in_no_list():
    """stale_tags: the tags of a tags filter the effective list does not have, in the order of
    the filter; none without a list. stale_tags_warning names the sink and them."""
    from spine.enrich.tags import stale_tags, stale_tags_warning
    tags = TagList(("homelab", "ai", "kunden"), "", ((), (), ()))
    assert stale_tags(("medical", "ai", "Kunden"), tags) == ("medical", "Kunden")
    assert stale_tags(("ai", "kunden"), tags) == ()
    assert stale_tags(("medical",), None) == ()
    assert stale_tags_warning("med", ("medical", "Kunden")) == (
        "sink 'med': tags filter names tag(s) in no tag list: medical, Kunden")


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


def test_side_wiki_symlinked_tag_list_is_refused(tmp_path):
    token = _secret(tmp_path)
    team = _wiki(tmp_path, "team")
    (team / "_meta" / "tags.txt").symlink_to(token)
    eff = read_effective_tags(_own(tmp_path), [("team", team, False)])
    assert eff.error is None
    assert eff.tags.names == ("homelab", "ai")
    assert [s.label for s in eff.sources] == ["own"]
    assert [warning.text for warning in eff.warnings] == [
        "sink 'team': its tag list _meta/tags.txt cannot be read (it is a symbolic link or "
        "lies outside the working copy); its tags are left out"]
    _assert_no_secret(eff)


def test_home_wiki_symlinked_tag_list_is_the_error(tmp_path):
    token = _secret(tmp_path)
    home = _wiki(tmp_path, "home")
    (home / "_meta" / "tags.txt").symlink_to(token)
    eff = read_effective_tags(_own(tmp_path), [("home", home, True)])
    assert (eff.tags, eff.sources) == (None, ())
    assert eff.error.text == ("sink 'home': its tag list _meta/tags.txt cannot be read (it "
                              "is a symbolic link or lies outside the working copy)")
    _assert_no_secret(eff)


def test_symlink_inside_the_working_copy_is_refused_too(tmp_path):
    team = _wiki(tmp_path, "team")
    (team / "tags-real.txt").write_text("kunden\n", encoding="utf-8")
    (team / "_meta" / "tags.txt").symlink_to(team / "tags-real.txt")
    eff = read_effective_tags(_own(tmp_path), [("team", team, False)])
    assert eff.tags.names == ("homelab", "ai")
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text


def test_symlinked_meta_dir_is_refused(tmp_path):
    token = _secret(tmp_path)
    (token.parent / "tags.txt").write_text(f"{SECRET}\n", encoding="utf-8")
    team = tmp_path / "team"
    team.mkdir()
    (team / "_meta").symlink_to(token.parent, target_is_directory=True)
    home = tmp_path / "home"
    home.mkdir()
    (home / "_meta").symlink_to(token.parent, target_is_directory=True)
    eff = read_effective_tags(_own(tmp_path), [("team", team, False)])
    assert eff.tags.names == ("homelab", "ai")
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text
    _assert_no_secret(eff)
    eff = read_effective_tags(_own(tmp_path), [("home", home, True)])
    assert eff.tags is None and "symbolic link" in eff.error.text
    _assert_no_secret(eff)


def test_dangling_symlink_is_refused_not_skipped(tmp_path):
    team = _wiki(tmp_path, "team")
    (team / "_meta" / "tags.txt").symlink_to(tmp_path / "nowhere")
    eff = read_effective_tags(_own(tmp_path), [("team", team, False)])
    assert len(eff.warnings) == 1 and "symbolic link" in eff.warnings[0].text


def test_working_copy_reached_through_a_symlink_still_reads(tmp_path):
    real = _wiki(tmp_path, "real", "kunden\n")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    eff = read_effective_tags(_own(tmp_path), [("team", link, False)])
    assert (eff.error, eff.warnings) == (None, ())
    assert eff.tags.names == ("homelab", "ai", "kunden")
