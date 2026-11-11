# tests/test_enrich_areas.py
import pytest

from spine.enrich.areas import AreaListError, load_areas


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
