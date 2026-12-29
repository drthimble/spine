"""Corrections (`_corrections/*.md`): short notes that settle a contradiction on a topic page. The
page step reads them as chats of their topics; one that only sets a contradiction aside is done in
code, without the LLM."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spine.sink.wiki import WikiSink
from spine.wiki.corrections import (Answer, Dismissal, own_files, scan_corrections,
                                    take_answers)
from spine.wiki.pagefile import (Conflict, Statement, data_path, parse_page_data, path_of,
                                 ref_of)
from spine.wiki.plan import PageRules
from tests.helpers import AUTHOR, needs_git
from tests.test_wiki_pages import PageBot, chat, chats, run
from tests.wiki_helpers import (GERMAN, commits, committed_files, git, init_repo, page_file,
                                page_setup)

T = "home/shed"


def correction(root, name="2026-01-25-shed", *, text="- The shed is not heated.", topics=(T,),
               **front) -> str:
    """Write `_corrections/<name>.md`; its ref. A `front` value None leaves the key out."""
    head = {"author": "Ada Example", "title": "Heating", "chat_date": "2026-01-25",
            "topics": None if topics is None else list(topics), **front}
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
    ({"topics": ["shed?"]}, "2026-01-25-shed", "topics"),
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


def test_a_time_is_put_in_utc_and_a_date_stands_at_the_end_of_its_day(tmp_path):
    correction(tmp_path, "a", chat_date="2026-01-25T00:30:00+01:00")
    correction(tmp_path, "b", chat_date="2026-01-25")
    a, b = scan_corrections(tmp_path).records
    assert a.chat_date == "2026-01-24T23:30:00+00:00" and b.chat_date == "2026-01-25T23:59:59"


@pytest.mark.parametrize("front, text, why", [
    ({"dismissed": "maybe"}, "x", "dismissed"),
    ({"dismissed": True, "title": None, "conflict": ["2026/a", "2026/b"]}, "x", "title"),
    ({"dismissed": True, "conflict": "2026/a"}, "x", "conflict"),
])
def test_a_note_meant_to_set_aside_never_becomes_a_chat(tmp_path, front, text, why):
    correction(tmp_path, text=text, **front)
    scan = scan_corrections(tmp_path)
    assert (scan.records, scan.dismissed) == ((), ()) and why in scan.problems[0][1]


def test_dismissed_as_people_type_it(tmp_path):
    correction(tmp_path, dismissed="True")
    assert len(scan_corrections(tmp_path).dismissed) == 1


def test_a_note_without_text_is_named_and_a_readme_is_none(tmp_path):
    folder = tmp_path / "_corrections"
    folder.mkdir()
    (folder / "README.md").write_text("About this folder.\n", encoding="utf-8")
    (folder / "2026-01-25-x.md").write_text('---\nauthor: ada\ntopics: [home/shed]\n---\n',
                                            encoding="utf-8")
    assert scan_corrections(tmp_path).problems == (("_corrections/2026-01-25-x.md", "no text"),)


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


def test_one_that_cannot_be_read_for_now_keeps_its_page(tmp_path):
    chats(tmp_path, "s", T)
    ref = correction(tmp_path)
    bot = PageBot()
    run(tmp_path, bot)
    path = tmp_path / path_of(ref)
    path.write_text(path.read_text("utf-8").replace("chat_date: ", "chat_date: x"), "utf-8")
    report, _ = run(tmp_path, bot)
    assert len(bot.calls) == 1 and ref in data(tmp_path).sources
    assert any("chat_date" in line for line in report.problems)


def test_a_list_of_links_takes_none(tmp_path):
    (tmp_path / "shed.md").write_text('---\nauthor: "Ada"\ntags: ["home/shed"]\n---\n# Shed\n',
                                      encoding="utf-8")
    correction(tmp_path)
    report, _ = run(tmp_path)           # no LLM is reached
    assert any("list of links" in line for line in report.problems)


def test_a_subtopic_without_a_page_reaches_the_page_above(tmp_path):
    chats(tmp_path, "s", T)
    ref = correction(tmp_path, topics=(f"{T}/heating",))
    bot = PageBot()
    run(tmp_path, bot)
    assert ref in data(tmp_path).sources
    assert f"Labels for this topic: {T}/heating" in bot.calls[0].user


def test_corrections_alone_split_nothing_off(tmp_path):
    chats(tmp_path, "s", T)
    refs = [correction(tmp_path, f"{day}-n") for day in ("2026-01-02", "2026-01-12", "2026-01-28")]
    bot = PageBot(big={T}, splits={T: {"heating": refs}})
    report, _ = run(tmp_path, bot, page_rules=PageRules(split_tokens=500))
    assert report.splits == 0 and set(refs) <= set(data(tmp_path).sources)
    assert data(tmp_path).split_checked == 3 and report.corrections == ()


def test_in_a_split_a_head_that_cannot_be_rewritten_stays_and_is_named(tmp_path):
    days = ("2026-01-01", "2026-01-10", "2026-01-20")
    a = chats(tmp_path, "a", T, days)
    chats(tmp_path, "b", T, days)
    path = tmp_path / "_corrections" / "2026-01-25-shed.md"
    path.parent.mkdir()
    text = "---\nauthor: ada\ntopics:\n  - home/shed\n---\nNot heated.\n"
    path.write_text(text, encoding="utf-8")
    ref = "corrections/2026-01-25-shed"
    bot = PageBot(big={T}, splits={T: {"heating": (*a, ref)}})
    report, _ = run(tmp_path, bot, page_rules=PageRules(split_tokens=500))
    assert path.read_text("utf-8") == text and ref in data(tmp_path).sources
    assert any("cannot be rewritten" in line for line in report.problems)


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


def test_it_stays_away_when_the_page_words_it_differently(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Is the heating on", a, b, c)])]})
    run(tmp_path, bot)
    assert data(tmp_path).content.conflicts == ()


def subjects(root, topic=T):
    return [x.subject for x in data(root, topic).content.conflicts]


def test_only_the_named_one_of_several_goes_and_the_others_stay(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    three = [("Glue", a, b), ("Heating the shed", a, b), ("Costs of heating the shed", a, b)]
    bot = PageBot(script={T: [reply(*refs, conflicts=three), reply(*refs, conflicts=three)]})
    run(tmp_path, bot)
    correction(tmp_path, title="Heating the shed", dismissed=True, conflict=[a, b])
    left = ["Glue", "Costs of heating the shed"]
    for _ in range(3):
        run(tmp_path, bot)
        assert subjects(tmp_path) == left
    run(tmp_path, bot, force=[T])
    assert subjects(tmp_path) == left
    run(tmp_path, bot)
    assert subjects(tmp_path) == left


def test_without_a_common_word_or_in_doubt_the_entry_stays(tmp_path):
    a, b, _ = refs = chats(tmp_path, "s", T)
    correction(tmp_path, title="Heating", dismissed=True, conflict=[a, b])
    unsure = [("Glue", a, b), ("Heating left", a, b), ("Heating right", a, b)]
    run(tmp_path, PageBot(script={T: [reply(*refs, conflicts=unsure)]}))
    assert subjects(tmp_path) == ["Glue", "Heating left", "Heating right"]


SAME = json.loads((Path(__file__).parent / "fixtures" / "same-contradiction.json")
                  .read_text("utf-8"))["cases"]


@pytest.mark.parametrize("case", SAME, ids=lambda case: case["name"])
def test_what_is_the_same_contradiction(case):
    """The table Colliculus tests its own rule against as well."""
    note, entry = case["note"], case["entry"]
    day_of = dict(source for claim in entry["claims"] for source in claim["sources"])
    conflict = Conflict(entry["subject"], tuple(
        Statement(claim["text"], tuple(ref for ref, _ in claim["sources"]))
        for claim in entry["claims"]))
    found = Dismissal("_corrections/x.md", (T,), frozenset(note["sources"]), note["subject"],
                      note["day"])
    assert (found.likeness(conflict, day_of) is not None) is case["same"]


def test_it_stays_away_when_a_cited_page_is_moved(tmp_path):
    a, *_ = refs = chats(tmp_path, "s", T)
    head = '---\nauthor: "Ada"\nupdated: "2026-01-02"\ntags: ["home/shed"]\n---\nHeated.\n'
    (tmp_path / "old.md").write_text(head, encoding="utf-8")
    run(tmp_path, PageBot(script={T: [reply(*refs, "@old.md",
                                            conflicts=[("Heating", "@old.md", a)])]}))
    correction(tmp_path, dismissed=True, conflict=["@old.md", a])
    run(tmp_path)
    assert subjects(tmp_path) == []
    (tmp_path / "old.md").rename(tmp_path / "new.md")
    run(tmp_path, PageBot(script={T: [reply(*refs, "@new.md",
                                            conflicts=[("Heating", "@new.md", a)])]}))
    assert data(tmp_path).reason == "source removed" and subjects(tmp_path) == []


def test_two_notes_about_one_entry_take_off_one(tmp_path):
    a, b, _ = refs = chats(tmp_path, "s", T)
    for name in ("2026-01-25-x", "2026-01-26-x"):
        correction(tmp_path, name, dismissed=True, conflict=[a, b])
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b), ("Heating costs", a, b)])]})
    run(tmp_path, bot)
    run(tmp_path, bot)
    assert subjects(tmp_path) == ["Heating costs"]


HEATING, BILL = "Heating the workshop", "Heating bill of the workshop"


def _spared(root):
    """A wiki where a note took HEATING off and BILL, like it, stayed; the refs."""
    a, b, _ = refs = chats(root, "s", T)
    run(root, PageBot(script={T: [reply(*refs, conflicts=[(HEATING, a, b), (BILL, a, b)])]}))
    correction(root, title=HEATING, dismissed=True, conflict=[a, b])
    run(root)
    assert subjects(root) == [BILL]
    return refs


@pytest.mark.parametrize("broken", [
    "{", "[]", '{"home/shed": []}', '{"home/shed": {"x": "y"}}', '{"home/shed": {"x": [1]}}',
    "<<<<<<< HEAD\n{}\n=======\n{}\n>>>>>>> main\n", "\udcff"])
def test_with_a_broken_memory_only_the_exact_subject_goes(tmp_path, broken):
    refs = _spared(tmp_path)
    file = tmp_path / "_meta" / "set-aside.json"
    raw = broken.encode("utf-8", "surrogateescape")
    file.write_bytes(raw)
    report, _ = run(tmp_path)
    assert subjects(tmp_path) == [BILL] and file.read_bytes() == raw
    assert any("set-aside.json" in line for line in report.problems)
    bot = PageBot(script={T: [reply(*refs, conflicts=[(HEATING, *refs[:2]), (BILL, *refs[:2])])]})
    run(tmp_path, bot, force=[T])
    assert subjects(tmp_path) == [BILL] and file.read_bytes() == raw


def test_a_spared_entry_the_llm_rewords_stays(tmp_path):
    a, b, _ = refs = _spared(tmp_path)
    reworded = "Cost of heating the workshop"
    bot = PageBot(script={T: [reply(*refs, conflicts=[(reworded, a, b)]),
                              reply(*refs, conflicts=[(BILL, a, b), (reworded, a, b)]),
                              reply(*refs, conflicts=[(HEATING, a, b), (reworded, a, b)])]})
    for left in ([reworded], [BILL, reworded], [reworded]):
        run(tmp_path, bot, force=[T])
        run(tmp_path, bot)
        assert subjects(tmp_path) == left


def test_notes_of_one_subject_about_other_sources_each_take_their_own(tmp_path):
    a, b, c, d = refs = chats(tmp_path, "s", T, ("2026-01-01", "2026-01-05", "2026-01-10",
                                                 "2026-01-20"))
    correction(tmp_path, "2026-01-25-x", dismissed=True, conflict=[a, b])
    correction(tmp_path, "2026-01-25-y", dismissed=True, conflict=[c, d])
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b), ("Heating", c, d)])]})
    run(tmp_path, bot)
    assert subjects(tmp_path) == []


def test_two_notes_about_one_entry_with_other_sources_take_off_one(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    correction(tmp_path, "2026-01-25-x", dismissed=True, conflict=[a, b])
    correction(tmp_path, "2026-01-26-x", dismissed=True, conflict=[a, b, c])
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b, c),
                                                      ("Heating costs", a, b)])]})
    for _ in range(3):
        run(tmp_path, bot)
        assert subjects(tmp_path) == ["Heating costs"]


def test_an_entry_set_aside_is_never_on_disk(tmp_path, monkeypatch):
    from spine.wiki import pages
    a, b, _ = refs = chats(tmp_path, "s", T)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    seen = []
    real = pages.dump_page_data
    monkeypatch.setattr(pages, "dump_page_data", lambda data: (
        seen.append(len(data.content.conflicts)), real(data))[1])
    run(tmp_path, PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b)])]}))
    assert seen and set(seen) == {0}


def test_the_llm_no_longer_sees_an_entry_set_aside(tmp_path):
    a, b, c = refs = chats(tmp_path, "s", T)
    bot = PageBot(script={T: [reply(*refs, conflicts=[("Heating", a, b)])]})
    run(tmp_path, bot)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    chat(tmp_path, "s9", "2026-02-20", T)
    run(tmp_path, bot)
    assert bot.calls[-1].current["conflicts"] == []


def test_it_holds_on_the_page_of_a_subtopic_too(tmp_path):
    sub = f"{T}/heating"
    a, b, _ = refs = chats(tmp_path, "s", sub)
    correction(tmp_path, dismissed=True, conflict=[a, b])
    run(tmp_path, PageBot(script={sub: [reply(*refs, conflicts=[("Heating", a, b)])]}))
    assert data(tmp_path, sub).content.conflicts == ()


def test_a_note_leaves_the_pages_above_and_below_its_own_their_entries(tmp_path):
    """Only the very subject goes there; one like it is another matter."""
    sub, costs = f"{T}/heating", "Costs of heating the shed"
    a, b, c = refs = [chat(tmp_path, f"s{i}", day, T, sub) for i, day in enumerate(
        ("2026-01-01", "2026-01-10", "2026-01-20"))]
    title = "Heating the shed"
    correction(tmp_path, title=title, dismissed=True, conflict=[a, b])
    bot = PageBot(script={
        T: [reply(*refs, conflicts=[(title, a, b)])],
        sub: [reply(*refs, conflicts=[(costs, a, b)]),
              reply(*refs, conflicts=[(costs, a, b), (title, a, b)])]})
    for force in ((), (), [sub]):
        run(tmp_path, bot, force=force)
        assert subjects(tmp_path) == [] and subjects(tmp_path, sub) == [costs]


def test_a_note_for_a_topic_without_a_page_takes_a_reworded_entry_off_the_page_above(tmp_path):
    a, b, _ = refs = chats(tmp_path, "s", T)
    correction(tmp_path, topics=(f"{T}/heating",), title=HEATING, dismissed=True,
               conflict=[a, b])
    run(tmp_path, PageBot(script={T: [reply(*refs, conflicts=[("Workshop heating", a, b)])]}))
    assert subjects(tmp_path) == []


def test_after_a_split_the_entry_stays_away_under_its_own_name(tmp_path):
    days = ("2026-01-01", "2026-01-10", "2026-01-20")
    a = chats(tmp_path, "a", T, days)
    b = chats(tmp_path, "b", T, days)
    two = [(HEATING, *a[:2]), (BILL, *a[:2])]
    correction(tmp_path, title=HEATING, dismissed=True, conflict=a[:2])
    bot = PageBot(script={T: [reply(*a, *b, conflicts=two)]})
    run(tmp_path, bot)
    assert subjects(tmp_path) == [BILL]
    bot = PageBot(big={T}, splits={T: {"heating": a}},
                  script={f"{T}/heating": [reply(*a, conflicts=two)]})
    report, _ = run(tmp_path, bot, force=[T], page_rules=PageRules(split_tokens=500))
    assert report.splits == 1
    for _ in range(2):
        assert subjects(tmp_path) == [] and subjects(tmp_path, f"{T}/heating") == [BILL]
        run(tmp_path, PageBot())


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


def test_one_for_a_day_to_come_waits_for_it(tmp_path):
    chats(tmp_path, "s", T)
    ref = correction(tmp_path)
    bot = PageBot()
    run(tmp_path, bot)
    correction(tmp_path, chat_date="2027-01-01")
    report, _ = run(tmp_path, bot)
    assert ref not in data(tmp_path).sources and data(tmp_path).reason == "source removed"
    assert any(path_of(ref) in line and "2027-01-01" in line for line in report.problems)
    run(tmp_path, bot, today="2027-01-01")
    assert ref in data(tmp_path).sources


def test_a_page_of_one_segment_takes_one_too(tmp_path):
    (tmp_path / "note.md").write_text('---\nauthor: "agent:x"\ntags: ["home"]\n---\n# Note\n',
                                      encoding="utf-8")
    take_answers(tmp_path, [answer(topic="home")], author="Ada", pack=GERMAN)
    run(tmp_path, PageBot())
    assert "corrections/2026-02-01-colliculus-7f3k" in data(tmp_path, "home").sources


# --- answers taken over ---

def answer(**kw) -> Answer:
    return Answer(**{"id": "q-7f3k", "topic": T, "subject": "Heating",
                     "sources": ("2026/s1", "2026/s2"), "date": "2026-02-01T10:00:00+01:00",
                     "text": "The shed is\nnot heated.", "repo": "", **kw})


def test_a_newer_answer_is_one_more_file(tmp_path):
    folder = tmp_path / "_corrections"
    take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN)
    first = folder / "2026-02-01-colliculus-7f3k.md"
    first.write_text(first.read_text("utf-8") + "\nBy hand.\n", encoding="utf-8")
    old = first.read_bytes()
    again = [answer(date="2026-02-01T09:30:00+00:00", text=None),
             answer(date="2026-02-01T12:00:00+01:00", text="Heated."), answer()]
    assert take_answers(tmp_path, again, author="Ada", pack=GERMAN) == 2
    assert take_answers(tmp_path, again, author="Ada", pack=GERMAN) == 0
    # The same moment in another time zone, and an older one, are nothing new.
    known = [answer(date="2026-02-01T11:00:00+00:00"), answer(date="2026-01-31")]
    assert take_answers(tmp_path, known, author="Ada", pack=GERMAN) == 0
    assert sorted(file.name for file in folder.iterdir()) == [
        "2026-02-01-colliculus-7f3k-2.md", "2026-02-01-colliculus-7f3k-3.md", first.name]
    assert first.read_bytes() == old and len(own_files(tmp_path)) == 3


def test_an_answer_from_the_future_is_dated_now_and_taken_once(tmp_path):
    now = datetime(2026, 2, 1, 12, tzinfo=UTC)
    ahead = [answer(date="2026-02-02T10:00:00+01:00")]
    assert take_answers(tmp_path, ahead, author="Ada", pack=GERMAN, now=now) == 1
    (found,) = scan_corrections(tmp_path, today="2026-02-01").records
    assert found.chat_date == "2026-02-01T12:00:00+00:00"
    assert take_answers(tmp_path, ahead, author="Ada", pack=GERMAN,
                        now=now + timedelta(hours=1)) == 0


def test_an_answer_becomes_a_file_once(tmp_path):
    assert take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN) == 1
    (file,) = (tmp_path / "_corrections").iterdir()
    assert file.name == "2026-02-01-colliculus-7f3k.md"
    text = file.read_text("utf-8")
    assert 'author: "spine:Ada"' in text
    assert "## Entscheidungen\n\n- The shed is not heated.\n" in text
    (found,) = scan_corrections(tmp_path).records
    assert (found.labels, found.title) == ((T,), "Heating")
    file.write_text(text + "\nBy hand.\n", encoding="utf-8")
    assert take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN) == 0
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
    assert found.author == "spine:Ada" and found.title == 'S" author: spine'


def test_an_answer_with_what_no_file_can_hold(tmp_path):
    odd = answer(subject="Hea\x00ting \ud83d", sources=("2026/s1", "../x"))
    skipped = []
    assert take_answers(tmp_path, [odd, answer(id="q-2", topic="shed?"),
                                   answer(id="q-3", date="soon"), answer(id="q-4", text=" ")],
                        author="Ada", pack=GERMAN, skipped=skipped) == 1
    assert [line.split(":")[0] for line in skipped] == ["q-2", "q-3", "q-4"]
    (found,) = scan_corrections(tmp_path).records
    assert found.title == "Hea ting ?"
    assert 'conflict: ["2026/s1"]' in (tmp_path / found.path).read_text("utf-8")


def test_a_renamed_file_is_not_written_again(tmp_path):
    take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN)
    folder = tmp_path / "_corrections"
    (folder / "2026-02-01-colliculus-7f3k.md").rename(folder / "shed.md")
    assert take_answers(tmp_path, [answer()], author="Ada", pack=GERMAN) == 0
    assert own_files(tmp_path) == ["_corrections/shed.md"]


@needs_git
def test_a_run_commits_what_spine_wrote_and_what_a_split_moved(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    days = ("2026-01-01", "2026-01-10", "2026-01-20")
    a = chats(repo, "a", T, days)
    chats(repo, "b", T, days)
    ref = correction(repo)
    correction(repo, "2026-01-26-mine")                     # by hand, left to the person
    take_answers(repo, [answer()], author="Ada", pack=GERMAN)   # an earlier run died here
    bot = PageBot(big={T}, splits={T: {"heating": (*a, ref)}})
    pages = page_setup(bot, page_rules=PageRules(split_tokens=500), chars_per_token=3.0)
    sink = WikiSink(repo, enrichment_of=lambda chat_id: None, pages=pages, author=AUTHOR,
                    today=lambda: "2026-03-01")
    assert sink.finish()["splits"] == 1 and len(commits(repo)) == 1
    mine = "_corrections/2026-01-26-mine.md"
    assert [path for path in committed_files(repo) if path.startswith("_corrections/")] == [
        path_of(ref), "_corrections/2026-02-01-colliculus-7f3k.md"]
    assert git(repo, "status", "--porcelain").stdout.split() == ["??", mine]


def _sink(repo, **kw):
    return WikiSink(repo, enrichment_of=lambda chat_id: None, pages=page_setup(PageBot()),
                    author=AUTHOR, today=lambda: "2026-03-01", **kw)


@needs_git
def test_a_deleted_file_of_spines_goes_with_the_run(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    chats(repo, "s", T)
    take_answers(repo, [answer()], author="Ada", pack=GERMAN)
    correction(repo)                                        # a person's, committed by them
    git(repo, "add", "_corrections/2026-01-25-shed.md")
    git(repo, "commit", "-q", "-m", "mine")
    _sink(repo).finish()
    for name in ("2026-02-01-colliculus-7f3k.md", "2026-01-25-shed.md"):
        (repo / "_corrections" / name).unlink()
    _sink(repo).finish()
    assert "_corrections/2026-02-01-colliculus-7f3k.md" in committed_files(repo)
    assert git(repo, "status", "--porcelain").stdout.split() == [
        "D", "_corrections/2026-01-25-shed.md"]


@needs_git
def test_a_cited_file_that_is_not_committed_is_named(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    chats(repo, "s", T)
    mine = path_of(correction(repo))
    take_answers(repo, [answer()], author="Ada", pack=GERMAN)
    _sink(repo).finish()
    review = (repo / "_meta" / "review.md").read_text("utf-8")
    assert f"{mine}: a topic page cites it" in review and "7f3k.md: a topic" not in review
    git(repo, "add", mine)
    git(repo, "commit", "-q", "-m", "mine")
    _sink(repo).finish()
    assert "cites it" not in (repo / "_meta" / "review.md").read_text("utf-8")


@needs_git
def test_answers_left_out_are_named(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    details = _sink(repo, answers=lambda: {"wiki": [
        answer(repo=str(repo)), answer(id="x", repo=str(repo))]}).finish()
    assert details["corrections"] == 1 and "1 left out" in details["corrections_error"]


@needs_git
def test_only_answers_about_this_very_wiki_are_taken(tmp_path):
    """Another Spine may have a wiki of the same name: its answers are not for this one."""
    repo, other = init_repo(tmp_path / "wiki"), init_repo(tmp_path / "other")
    (tmp_path / "link").symlink_to(repo)
    answers = [answer(id="q-1", repo=str(other)), answer(id="q-2", repo=str(tmp_path / "gone")),
               answer(id="q-4", repo="a\0b"),
               answer(id="q-5", repo=str(tmp_path / "link"))]
    details = _sink(repo, answers=lambda: {"wiki": answers}).finish()
    assert details["corrections"] == 1
    assert details["corrections_error"] == "3 about another wiki of this name"
    assert own_files(repo) == ["_corrections/2026-02-01-colliculus-5.md"]


@needs_git
def test_an_answer_whose_wiki_is_not_known_yet_waits(tmp_path):
    """Colliculus names no folder until it has looked at the wiki once after an update."""
    repo = init_repo(tmp_path / "wiki")
    details = _sink(repo, answers=lambda: {"wiki": [answer()]}).finish()
    assert details["corrections"] == 0 and own_files(repo) == []
    assert details["corrections_error"] == (
        "1 waiting until Colliculus has looked at this wiki again")
    details = _sink(repo, answers=lambda: {"wiki": [answer(repo=str(repo))]}).finish()
    assert details["corrections"] == 1 and "corrections_error" not in details


@needs_git
def test_a_correction_that_cannot_be_written_is_a_note_of_the_run(tmp_path):
    repo = init_repo(tmp_path / "wiki")
    (tmp_path / "elsewhere").mkdir()
    (repo / "_corrections").symlink_to(tmp_path / "elsewhere")
    sink = WikiSink(repo, enrichment_of=lambda chat_id: None, pages=page_setup(), author=AUTHOR,
                    answers=lambda: {"wiki": [answer(repo=str(repo))]})
    details = sink.finish()
    assert "symbolic link" in details["corrections_error"] and "corrections" not in details
    assert list((tmp_path / "elsewhere").iterdir()) == []
