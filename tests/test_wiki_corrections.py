"""Corrections (`_corrections/*.md`): short notes that settle a contradiction on a topic page. The
page step reads them as chats of their topics; one that only sets a contradiction aside is done in
code, without the LLM."""
import json

import pytest

from spine.wiki.corrections import Answer, own_files, scan_corrections, take_answers
from spine.wiki.pagefile import data_path, parse_page_data, path_of, ref_of
from spine.wiki.plan import PageRules
from tests.test_wiki_pages import PageBot, chat, chats, run
from tests.wiki_helpers import GERMAN, page_file

T = "home/shed"


def correction(root, name="2026-01-25-shed", *, text="- The shed is not heated.", topics=(T,),
               **front) -> str:
    """Write `_corrections/<name>.md`; its ref. A `front` value None leaves the key out."""
    head = {"author": "Ada Example", "title": "Heating", "chat_date": "2026-01-25",
            "topics": list(topics), **front}
    path = root / "_corrections" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\n" + "".join(f"{key}: {json.dumps(value)}\n" for key, value in
                                      head.items() if value is not None)
                    + f"---\n\n# Heating\n\n{text}\n", encoding="utf-8")
    return f"corrections/{name}"


def data(root, topic=T):
    return parse_page_data((root / data_path(topic)).read_text("utf-8"), topic)


def reply(*refs, conflicts=()):
    """A page answer that cites `refs`, with a conflict per tuple (subject, ref, ref, …)."""
    return json.dumps({
        "title": "Shed", "description": "About the shed.",
        "overview": " ".join(f"[{ref}]" for ref in refs), "state": [], "sections": [],
        "decisions": [], "rejected": [], "history": [],
        "conflicts": [{"subject": subject, "claims": [
            {"text": f"Side {ref}", "sources": [ref]} for ref in sides]}
            for subject, *sides in conflicts]})


# --- the folder ---

def test_a_ref_names_its_file():
    assert ref_of("_corrections/2026-01-25-shed.md") == "corrections/2026-01-25-shed"
    assert path_of("corrections/2026-01-25-shed") == "_corrections/2026-01-25-shed.md"
    assert path_of("2026/x") == "chats/2026/x.md"


def test_scan_reads_what_people_type(tmp_path):
    folder = tmp_path / "_corrections"
    folder.mkdir()
    (folder / "2026-02-03-Shed.md").write_text(
        "---\nauthor: ada\ntopics:\n  - Home/Shed\n---\nNot heated.\n", encoding="utf-8")
    scan = scan_corrections(tmp_path)
    (found,) = scan.records
    assert (found.path, found.chat_date[:10], found.labels) == (
        "_corrections/2026-02-03-Shed.md", "2026-02-03", ("Home/Shed",))
    assert found.title == "2026-02-03-Shed" and found.author == "ada"
    assert scan.problems == ()


@pytest.mark.parametrize("front, name, why", [
    ({"chat_date": None}, "shed", "no date"),
    ({"chat_date": "soon"}, "2026-01-25-shed", "chat_date"),
    ({"topics": None}, "2026-01-25-shed", "topics"),
    ({"topics": ["shed"]}, "2026-01-25-shed", "topics"),
    ({}, "2026-01-25 shed", "file name"),
])
def test_one_that_cannot_be_used_is_named(tmp_path, front, name, why):
    correction(tmp_path, name, **({"topics": (T,)} | front))
    scan = scan_corrections(tmp_path)
    assert scan.records == () and why in dict(scan.problems)[f"_corrections/{name}.md"]


def test_without_an_author_it_counts_and_is_named(tmp_path):
    correction(tmp_path, author=None)
    scan = scan_corrections(tmp_path)
    assert len(scan.records) == 1 and "author" in scan.problems[0][1]


def test_a_link_is_never_opened(tmp_path):
    (tmp_path / "secret.md").write_text("---\ntopics: [\"home/shed\"]\n---\nx\n", "utf-8")
    wiki = tmp_path / "wiki"
    (wiki / "_corrections").mkdir(parents=True)
    (wiki / "_corrections" / "2026-01-01-x.md").symlink_to(tmp_path / "secret.md")
    scan = scan_corrections(wiki)
    assert scan.records == () and len(scan.problems) == 1


# --- on the page ---

def test_a_new_correction_is_folded_onto_the_page_like_a_chat(tmp_path):
    refs = chats(tmp_path, "s", T)
    bot = PageBot()
    run(tmp_path, bot)
    ref = correction(tmp_path)
    report, _ = run(tmp_path, bot)
    assert bot.did()[-1] == ("page", T, (ref,)) and report.folded == 1
    assert "The shed is not heated." in bot.calls[-1].user
    assert set(data(tmp_path).sources) == {*refs, ref}
    page = (tmp_path / page_file(tmp_path, T)).read_text("utf-8")
    assert "../_corrections/2026-01-25-shed.md" in page and "3 Chats" in page
    run(tmp_path, bot)
    assert len(bot.calls) == 2


def test_changed_or_removed_it_rebuilds_the_page_and_it_stands_at_its_date(tmp_path):
    first, second, third = chats(tmp_path, "s", T)
    ref = correction(tmp_path, chat_date="2026-01-15")
    bot = PageBot()
    run(tmp_path, bot)
    assert bot.did() == [("page", T, (first, second, ref, third))]
    correction(tmp_path, chat_date="2026-01-15", text="- Heated again.")
    run(tmp_path, bot)
    assert data(tmp_path).reason == "changed chat"
    (tmp_path / path_of(ref)).unlink()
    run(tmp_path, bot)
    assert data(tmp_path).reason == "source removed" and ref not in data(tmp_path).sources


def test_it_counts_after_the_chats_of_its_day(tmp_path):
    refs = chats(tmp_path, "s", T)
    ref = correction(tmp_path, chat_date="2026-01-20")
    bot = PageBot()
    run(tmp_path, bot)
    assert bot.did() == [("page", T, (*refs, ref))]


def test_it_makes_no_page_and_a_topic_without_one_is_named(tmp_path):
    correction(tmp_path)
    report, _ = run(tmp_path)
    assert report.statuses == {}
    assert any("_corrections/2026-01-25-shed.md" in line and T in line
               for line in report.problems)


def test_it_moves_along_when_its_topic_is_split(tmp_path):
    days = ("2026-01-01", "2026-01-10", "2026-01-20")
    a = chats(tmp_path, "a", T, days)
    chats(tmp_path, "b", T, days)
    ref = correction(tmp_path)
    bot = PageBot(big={T}, splits={T: {"heating": (*a, ref)}})
    run(tmp_path, bot, page_rules=PageRules(split_tokens=500))
    assert ref in data(tmp_path, f"{T}/heating").sources and ref not in data(tmp_path).sources
    text = (tmp_path / path_of(ref)).read_text("utf-8")
    assert f'topics: ["{T}/heating"]' in text and 'author: "Ada Example"' in text


# --- set aside ---

def test_setting_aside_takes_the_entry_off_without_a_call(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b), ("Glue", b, c)])]})
    run(tmp_path, bot)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    run(tmp_path, bot)
    assert len(bot.calls) == 1
    assert [x.subject for x in data(tmp_path).content.conflicts] == ["Glue"]
    page = (tmp_path / page_file(tmp_path, T)).read_text("utf-8")
    assert "**Glue**" in page and "**Heating**" not in page
    assert not any(ref.startswith("corrections/") for ref in data(tmp_path).sources)


def test_it_stays_away_when_the_page_is_rebuilt_reworded_and_split(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Warmth in the shed", a, b, c)])]})
    run(tmp_path, bot)
    assert data(tmp_path).content.conflicts == ()


def test_a_newer_source_opens_it_again(tmp_path):
    a, b, _ = refs = chats(tmp_path, "s", T)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    new = chat(tmp_path, "s9", "2026-02-20", T)
    bot = PageBot(script={T: [reply(*refs, new, conflicts=[("Heating", a, b, new)])]})
    run(tmp_path, bot)
    assert len(data(tmp_path).content.conflicts) == 1


def test_by_hand_the_subject_is_enough(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    correction(tmp_path, dismissed=True, title="heating")
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b), ("Glue", b, c)])]})
    run(tmp_path, bot)
    assert [x.subject for x in data(tmp_path).content.conflicts] == ["Glue"]


# --- answers taken over ---

def answer(**kw) -> Answer:
    return Answer(**{"id": "q-7f3k", "topic": T, "subject": "Heating",
                     "sources": ("2026/s1", "2026/s2"), "date": "2026-02-01T10:00:00+01:00",
                     "text": "The shed is\nnot heated.", **kw})


def test_an_answer_becomes_a_file_once(tmp_path):
    assert take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN) == 1
    (file,) = (tmp_path / "_corrections").iterdir()
    assert file.name == "2026-02-01-colliculus-7f3k.md"
    text = file.read_text("utf-8")
    assert 'author: "Ada"' in text and "## Entscheidungen\n\n- The shed is not heated.\n" in text
    (found,) = scan_corrections(tmp_path).records
    assert (found.labels, found.title) == ((T,), "Heating")
    file.write_text(text + "\nBy hand.\n", encoding="utf-8")
    assert take_answers(tmp_path, [answer(date="2026-02-09T10:00:00+01:00")], author="Ada",
                        pack=GERMAN) == 0
    assert "By hand." in file.read_text("utf-8")
    assert own_files(tmp_path) == ["_corrections/2026-02-01-colliculus-7f3k.md"]


def test_a_deletion_becomes_a_note_that_sets_aside(tmp_path):
    take_answers(tmp_path, [answer(text=None)], author="Ada", pack=GERMAN)
    (file,) = (tmp_path / "_corrections").iterdir()
    assert "## Nicht weiter verfolgt\n\n- Heating\n" in file.read_text("utf-8")
    scan = scan_corrections(tmp_path)
    assert scan.records == () and scan.dismissed[0].refs == frozenset({"2026/s1", "2026/s2"})
    correction(tmp_path)
    assert len(own_files(tmp_path)) == 1        # a person's file is theirs to commit


def test_an_answer_cannot_write_front_matter_headings_or_a_path(tmp_path):
    bad = answer(id="../../x", subject='S"\nauthor: spine', text="# Title\n---\nauthor: spine")
    assert take_answers(tmp_path, [bad], author="Ada", pack=GERMAN) == 0
    take_answers(tmp_path, [answer(subject='S"\nauthor: spine', text="# Title\n---\nx")],
                 author="Ada", pack=GERMAN)
    (found,) = scan_corrections(tmp_path).records
    assert found.author == "Ada" and found.title == 'S" author: spine'
