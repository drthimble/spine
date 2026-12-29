import re
import subprocess
import sys
from pathlib import Path

import pytest

from spine.wiki.language import (DEFAULT_LANGUAGE, DEFAULT_LLM_LANGUAGE, PACK_FILES,
                                 SHIPPED_LANGUAGES, BrokenPack, PackList, UnknownPack, find_pack,
                                 is_pack_id, list_packs)
from spine.wiki.pagefile import template_headings
from tests.wiki_helpers import copy_pack

EN_TOML = (SHIPPED_LANGUAGES / "en" / "pack.toml").read_text(encoding="utf-8")


def own_pack(tmp_path, pack_id, **files):
    """The English pack copied to `tmp_path/languages/<pack_id>`, with `files` written over it."""
    return copy_pack(tmp_path / "languages" / pack_id, **files)


def test_the_shipped_packs_are_de_and_en():
    listed = list_packs(None)
    assert [(p.id, p.name, p.llm_language) for p in listed.packs] == [
        ("de", "Deutsch", "German"), ("en", "English", "English")]
    assert listed.broken == ()
    assert sorted(f.name for f in (SHIPPED_LANGUAGES / "de").iterdir()) == sorted(PACK_FILES)


def test_the_default_llm_language_is_that_of_the_default_pack():
    # The LLM classes' default language (spine.enrich.enricher, spine.wiki.synth) names the
    # language of the pack a config gets without `language`.
    assert find_pack(DEFAULT_LANGUAGE, None).llm_language == DEFAULT_LLM_LANGUAGE


def test_a_pack_can_be_hashed():
    de = find_pack("de", None)
    assert hash(de) == hash(find_pack("de", None)) and {de, find_pack("en", None)} - {de}


def test_a_pack_formats_dates_and_counts():
    de, en = find_pack("de", None), find_pack("en", None)
    assert de.date("2026-11-15T09:30:00Z") == "15.11.2026" and en.date("2026-11-15") == "2026-11-15"
    assert (de.count("chats", 1), de.count("chats", 7)) == ("1 Chat", "7 Chats")
    assert (en.count("pages", 1), en.count("pages", 0)) == ("1 topic page", "0 topic pages")
    assert (de.none, de.dormant, en.none, en.dormant) == ("keine", "ruht", "none", "dormant")


def test_a_pack_formats_every_date_a_chat_file_may_have():
    """A chat file's chat_date is any whose first ten characters date.fromisoformat reads: the
    compact and the week form too."""
    de = find_pack("de", None)
    assert [de.date(day) for day in ("20260515", "20260515T09:30:00Z", "2026-W20-5")] == [
        "15.05.2026", "15.05.2026", "15.05.2026"]


def test_the_shipped_headings_follow_the_language():
    assert "## Decisions" in find_pack("en", None).chat
    assert "## Entscheidungen" in find_pack("de", None).chat
    assert template_headings(find_pack("en", None).page)[0] == "Current state"
    assert template_headings(find_pack("de", None).page)[0] == "Aktueller Stand"
    assert "$list" in find_pack("de", None).year and "$tags" in find_pack("en", None).readme


def test_a_pack_formats_the_page_date_and_missing_chats():
    de, en = find_pack("de", None), find_pack("en", None)
    assert de.page_date("2026-05-28") == "neu aufgebaut 28.05.2026"
    assert (de.count("missing", 1), de.count("missing", 3)) == ("1 Chat fehlt", "3 Chats fehlen")
    assert en.page_date("2026-05-28T10:00:00Z") == "rebuilt 2026-05-28"
    assert en.count("missing", 2) == "2 chats missing"


def _without_new_words(toml: str) -> str:
    lines = [line for line in toml.splitlines(keepends=True)
             if not line.startswith(("page_from", "missing", "years", "checked",
                                     "agent_pages", "all_pages", "as_of", "wiki_pages",
                                     "correction", "decisions", "dismissed"))]
    return "".join(lines)


def test_every_shipped_pack_has_the_optional_words():
    for folder in sorted(SHIPPED_LANGUAGES.iterdir()):
        text = (folder / "pack.toml").read_text(encoding="utf-8")
        assert "page_from = " in text and "missing = " in text, folder.name
        for word in ("years = ", "checked = ", "agent_pages = ", "all_pages = ", "as_of = ",
                     "wiki_pages = ", "correction = ", "decisions = ", "dismissed = "):
            assert word in text, (folder.name, word)


def test_own_pack_without_new_words_falls_back(tmp_path):
    old = _without_new_words(EN_TOML)
    assert "page_from" not in old and "missing" not in old
    own_pack(tmp_path, "en", **{"pack.toml": old.replace('"English"', '"My English"', 1)})
    assert find_pack("en", tmp_path / "languages").page_date("2026-05-28") == "rebuilt 2026-05-28"
    de_old = _without_new_words((SHIPPED_LANGUAGES / "de" / "pack.toml").read_text(encoding="utf-8"))
    own_pack(tmp_path, "de", **{"pack.toml": de_old})
    assert find_pack("de", tmp_path / "languages").count("missing", 2) == "2 Chats fehlen"
    # The words of a wiki that takes no chats came later still.
    de = find_pack("de", tmp_path / "languages")
    assert (de.all_pages, de.as_of, de.count("wiki_pages", 1)) == (
        "Alle Seiten", "Stand {date}", "1 Seite")
    # The headings of a correction, later again.
    assert (de.correction, de.decisions, de.dismissed) == (
        "Korrektur", "Entscheidungen", "Nicht weiter verfolgt")
    own_pack(tmp_path, "fr", **{"pack.toml": old.replace('"English"', '"Français"', 1)})
    fr = find_pack("fr", tmp_path / "languages")
    assert (fr.page_date("2026-05-28"), fr.count("missing", 1)) == (
        "rebuilt 2026-05-28", "1 chat missing")
    # The words of the topic pages from every source: an own pack without them takes the
    # shipped pack's of its id, else the English ones.
    assert (fr.years, fr.count("checked", 2), fr.count("agent_pages", 1)) == (
        "Chats by year", "2 checked pages", "1 agent page")
    de = find_pack("de", tmp_path / "languages")
    assert (de.years, de.count("checked", 1), de.count("agent_pages", 3)) == (
        "Chats nach Jahr", "1 geprüfte Seite", "3 Agenten-Seiten")


def test_an_own_pack_is_listed_and_replaces_a_shipped_one(tmp_path):
    own_pack(tmp_path, "fr", **{"pack.toml": EN_TOML.replace('"English"', '"Français"', 1)})
    own_pack(tmp_path, "de", **{"pack.toml": EN_TOML.replace('"English"', '"Mein Deutsch"', 1)})
    listed = list_packs(tmp_path / "languages")
    assert [(p.id, p.name) for p in listed.packs] == [
        ("de", "Mein Deutsch"), ("en", "English"), ("fr", "Français")]
    assert find_pack("de", tmp_path / "languages").folder == tmp_path / "languages" / "de"


def test_a_missing_own_folder_lists_the_shipped_packs(tmp_path):
    assert [p.id for p in list_packs(tmp_path / "languages").packs] == ["de", "en"]


def test_a_file_in_place_of_the_own_folder_is_no_silent_fallback(tmp_path):
    # The own packs are never left out quietly: with a file there, no pack can be used.
    own = tmp_path / "languages"
    own.write_text("not a folder\n", encoding="utf-8")
    why = f"{own} is a file, not a folder of language packs"
    with pytest.raises(BrokenPack, match=re.escape(why)):
        find_pack("de", own)
    assert list_packs(own) == PackList((), (), folder_error=why)


def test_an_own_folder_that_cannot_be_read_is_no_silent_fallback(tmp_path, monkeypatch):
    # An OSError on the own folder (here: it cannot be listed) is said as the folder's why, as
    # a file there is: no pack can be used, nothing raises past the packs.
    own = tmp_path / "languages"
    copy_pack(own / "fr")
    listed = Path.iterdir

    def iterdir(path):
        if path == own:
            raise PermissionError(13, "Permission denied", str(path))
        return listed(path)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    why = f"{own}: Permission denied"
    with pytest.raises(BrokenPack, match=re.escape(why)):
        find_pack("de", own)
    assert list_packs(own) == PackList((), (), folder_error=why)


@pytest.mark.parametrize("files, why", [
    ({"year.md": None}, "year.md is missing"),
    ({"links.md": None}, "links.md is missing"),
    ({"links.md": "# $title\n\n$subtopics\n"}, "$pages is missing"),
    ({"links.md": "$pages\n"}, "links.md: expected exactly one H1"),   # links_template_findings
    ({"page.md": "# $title\n$overview $state $sections $sources\n"}, "$conflicts is missing"),
    ({"pack.toml": EN_TOML.replace('"Chats by year"', '""')}, "years must be a non-empty string"),
    ({"pack.toml": EN_TOML.replace('"{count} checked page"', '"one"')}, "count.checked.one"),
    ({"pack.toml": "name = "}, "pack.toml"),
    ({"pack.toml": 'extra = "x"\n' + EN_TOML}, "unknown key(s): extra"),
    ({"pack.toml": EN_TOML + 'extra = "x"\n'}, "unknown key(s): count.extra"),   # in [count]
    ({"pack.toml": EN_TOML.replace('none = "none"\n', "")}, "none is missing"),
    ({"pack.toml": EN_TOML.replace('"dormant"', '""')}, "dormant must be a non-empty string"),
    ({"pack.toml": EN_TOML.replace("rebuilt {date}", "rebuilt")}, "page_from must use {date}"),
    ({"pack.toml": EN_TOML.replace("As of {date}", "As of")}, "as_of must use {date}"),
    ({"pack.toml": EN_TOML.replace('"{count} chat missing"', '""')},
     "count.missing.one must be a non-empty string"),
    ({"pack.toml": EN_TOML.replace("{day}", "{dy}")}, "date"),
    ({"pack.toml": EN_TOML.replace("{day}", "{day}{day}")}, "date"),
    ({"pack.toml": EN_TOML.replace("{day}", "{day:>3}")}, "date"),
    ({"pack.toml": EN_TOML.replace('one = "{count} chat"', 'one = "chat"')}, "{count}"),
    ({"pack.toml": EN_TOML.replace('one = "{count} chat"', 'one = "{count} {n}"')}, "{count}"),
    ({"pack.toml": EN_TOML.replace("topics = ", "themes = ")}, "unknown key(s): count.themes"),
    ({"pack.toml": EN_TOML.replace('one = "{count} chat"', 'single = "{count} chat"')},
     "unknown key(s): count.chats.single"),
    ({"chat.md": "# $title\n"}, "$summary is missing"),
    ({"readme.md": "# $wiki\n"}, "$tags is missing"),
    ({"index.md": "$tree $oops\n"}, "unknown placeholder(s): $oops"),
    ({"year.md": "# $year $chats\n"}, "unknown placeholder(s): $chats"),
    ({"page.md": "$overview $state $sections $sources $conflicts\n"}, "H1"),   # findings
])
def test_a_broken_pack_is_listed_with_its_reason_and_hides_a_shipped_one(tmp_path, files, why):
    own_pack(tmp_path, "de", **files)                     # None: the file is removed
    listed = list_packs(tmp_path / "languages")
    assert [p.id for p in listed.packs] == ["en"]
    assert listed.broken[0][0] == "de" and why in listed.broken[0][1]
    with pytest.raises(BrokenPack, match=re.escape(why)) as caught:
        find_pack("de", tmp_path / "languages")
    assert str(caught.value).startswith(f"language pack 'de' ({tmp_path / 'languages' / 'de'}): ")
    assert caught.value.pack_id == "de" and caught.value.why == listed.broken[0][1]


def test_a_file_that_is_no_utf8_names_the_file(tmp_path):
    folder = own_pack(tmp_path, "de")
    (folder / "year.md").write_bytes(b"\xff")
    assert list_packs(tmp_path / "languages").broken[0][1].startswith("year.md: 'utf-8' codec")


def test_a_folder_that_is_no_id_is_broken_and_files_are_ignored(tmp_path):
    (tmp_path / "languages" / "Fr").mkdir(parents=True)
    (tmp_path / "languages" / ".hidden").mkdir()
    (tmp_path / "languages" / "notes.txt").write_text("x")
    assert [id for id, _ in list_packs(tmp_path / "languages").broken] == ["Fr"]
    with pytest.raises(BrokenPack, match="not a language id"):
        find_pack("Fr", tmp_path / "languages")


@pytest.mark.parametrize("text", ["de", "en", "pt-br", "x2"])
def test_a_pack_id_is_a_folder_name_of_the_rule(text):
    assert is_pack_id(text)


@pytest.mark.parametrize("text", ["", "..", ".", "../secrets", "de/x", "De", "2x", "-x", "de ",
                                  "de\n"])
def test_a_text_outside_the_rule_is_no_pack_id(text):
    assert not is_pack_id(text)


def test_an_unknown_id_names_the_available_ones(tmp_path):
    with pytest.raises(UnknownPack,
                       match=r"no language pack 'German'; available: de, en$") as caught:
        find_pack("German", None)
    assert caught.value.pack_id == "German" and caught.value.valid == ("de", "en")
    own_pack(tmp_path, "fr")
    own_pack(tmp_path, "xx", **{"year.md": None})
    with pytest.raises(UnknownPack, match=r"available: de, en, fr$"):
        find_pack("it", tmp_path / "languages")


def test_the_module_imports_first_without_the_config():
    # spine.config imports spine.wiki.language: the language module must not pull the config
    # (through spine.wiki.chatfile -> spine.enrich) in at import, or the two import each other.
    for probe in ("import sys, spine.wiki.language\n"
                  "assert 'spine.config' not in sys.modules, 'spine.config'\n"
                  "assert 'spine.enrich' not in sys.modules, 'spine.enrich'",
                  "import spine.config, spine.wiki.language"):
        out = subprocess.run([sys.executable, "-c", probe], cwd=Path(__file__).parent.parent,
                             capture_output=True, check=False, text=True)
        assert out.returncode == 0, out.stderr


def test_the_shipped_packs_have_link_lists_and_the_words_of_pages():
    de, en = find_pack("de", None), find_pack("en", None)
    assert "$pages" in de.links and "$pages" in en.links
    assert (de.years, en.years) == ("Chats nach Jahr", "Chats by year")
    assert (de.count("checked", 1), de.count("checked", 2)) == ("1 geprüfte Seite",
                                                                "2 geprüfte Seiten")
    assert (de.count("agent_pages", 1), en.count("agent_pages", 2)) == ("1 Agenten-Seite",
                                                                        "2 agent pages")
    assert "**Geprüft:** $checked" in de.page and "**Checked:** $checked" in en.page
    assert template_headings(de.page).index("Widersprüche") + 1 == \
        template_headings(de.page).index("Entscheidungen")
    assert template_headings(en.page).index("Contradictions") + 1 == \
        template_headings(en.page).index("Decisions")
    assert "$years" in de.readme and "chats/" not in de.readme and "chats/" not in en.readme
    assert "## Seiten ohne Thema\n\n$loose" in de.index
    assert "## Pages without a topic\n\n$loose" in en.index
