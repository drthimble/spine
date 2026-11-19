# tests/test_enrich_areas.py
import pytest

from spine.enrich.areas import AreaList, AreaListError, load_areas, merge_area_lists


def _write(tmp_path, text):
    p = tmp_path / "areas.txt"
    p.write_text(text, encoding="utf-8")
    return p


def test_load_areas_reads_names_hints_and_skips_comments(tmp_path):
    p = tmp_path / "areas.txt"
    p.write_text("# areas\nhomelab: servers, network\n\nai\n", encoding="utf-8")
    a = load_areas(p)
    assert a.names == ("homelab", "ai")
    assert a.prompt_block == "- homelab: servers, network\n- ai"


def test_area_must_be_a_lowercase_slug(tmp_path):
    p = _write(tmp_path, "Medical: health\n")
    with pytest.raises(AreaListError) as exc:
        load_areas(p)
    assert str(exc.value) == f"{p}:1: area 'Medical' is not a lowercase slug (a-z, 0-9, '-')"
    for bad in ("home lab", "home_lab", "-ai", "ai-", "ai--x", "äi"):
        with pytest.raises(AreaListError, match="lowercase slug"):
            load_areas(_write(tmp_path, f"{bad}\n"))
    assert load_areas(_write(tmp_path, "knowledge-pipe\nweb3\n")).names == ("knowledge-pipe",
                                                                          "web3")


def test_duplicate_area_is_an_error(tmp_path):
    p = _write(tmp_path, "ai\nai\n")
    with pytest.raises(AreaListError) as exc:
        load_areas(p)
    assert str(exc.value) == f"{p}:2: duplicate area 'ai'"


def test_empty_area_list_is_an_error(tmp_path):
    p = _write(tmp_path, "# only comments\n\n# here\n")
    with pytest.raises(AreaListError) as exc:
        load_areas(p)
    assert str(exc.value) == f"{p}: no areas"


def test_unreadable_area_file_errors_pass_through_unwrapped(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_areas(tmp_path / "missing.txt")
    p = tmp_path / "areas.txt"
    p.write_bytes(b"homelab\n\xff\n")
    with pytest.raises(UnicodeDecodeError) as exc:     # a ValueError, but no AreaListError
        load_areas(p)
    assert not isinstance(exc.value, AreaListError)


def test_load_areas_keeps_hints(tmp_path):
    a = load_areas(_write(tmp_path, "ai: models\nhomelab\n"))
    assert a.hints == (("models",), ())


def test_empty_list_allowed_on_request(tmp_path):
    a = load_areas(_write(tmp_path, "# nothing\n\n"), allow_empty=True)
    assert (a.names, a.prompt_block, a.hints) == ((), "", ())


def test_merge_joins_distinct_hints_in_order():
    own = AreaList(("homelab", "ai"), "", (("servers, network",), ()))
    team = AreaList(("kunden", "homelab"), "", (("customers",), ("company servers, VPN",)))
    other = AreaList(("homelab",), "", (("servers, network",),))
    m = merge_area_lists([own, team, other])
    assert m.names == ("homelab", "ai", "kunden")
    assert m.hints == (("servers, network", "company servers, VPN"), (), ("customers",))
    assert m.prompt_block == ("- homelab: servers, network; company servers, VPN\n"
                              "- ai\n- kunden: customers")


def test_merge_of_loaded_lists_matches_load_areas(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = load_areas(_write(tmp_path / "a", "homelab: servers\nai\n"))
    b = load_areas(_write(tmp_path / "b", "ai: models\n"))
    assert merge_area_lists([a]) == a
    assert merge_area_lists([a, b]).prompt_block == "- homelab: servers\n- ai: models"


def test_merge_of_a_list_without_hints_and_of_none():
    assert merge_area_lists([AreaList(("ai",), "- ai")]) == AreaList(("ai",), "- ai", ((),))
    assert merge_area_lists([]) == AreaList((), "", ())


def test_merge_refuses_hints_that_do_not_match_the_names():
    with pytest.raises(ValueError):
        merge_area_lists([AreaList(("ai", "homelab"), "", (("models",),))])


def test_stale_tags_warning_is_coded_and_reads_as_before():
    from spine.enrich.areas import stale_tags_warning
    from spine.messages import messages_of
    w = stale_tags_warning("x", ["a", "b"])
    assert w == "sink 'x': tags filter names area(s) in no area list: a, b"
    assert messages_of(w)[0].code == "areas.sink.stale_tags"
    assert messages_of(w)[0].params == {"name": "x", "areas": "a, b"}
