from __future__ import annotations

import json

import pytest

from spine.enrich.llm import AnswerCutOff, Completion, LLMTally
from spine.facts.edits import Edit, PageInfo
from spine.facts.llm import ROUTE_BATCH, FactsLLMError, page_edits, route, route_by_tags
from spine.facts.store import Fact
from tests.fakes import FakeChatClient

INDEX = [PageInfo("hosts/nas.md", "NAS", "fact", "The NAS", ("## Ports",)),
         PageInfo("plants/ficus.md", "Ficus", "plant", "", ())]


def fact(n: int = 0) -> Fact:
    return Fact(f"doc{n}", "2026-01-02", "nas", "setting", f"key{n}", f"value{n}", "home", "new",
                "chat")


def reply(**data) -> str:
    return json.dumps(data)


def test_route_maps_and_none():
    client = FakeChatClient([reply(routes=[{"index": 0, "path": "hosts/nas.md"},
                                           {"index": 1, "path": None}])])
    tally = LLMTally()
    assert route(client, INDEX, [fact(0), fact(1)], tally) == ["hosts/nas.md", None]
    assert tally.calls == 1
    user = client.calls[0][0][-1]["content"]
    assert "hosts/nas.md" in user and "value1" in user and "2026-01-02" in user
    assert "  template: fact" in user and "type:" not in user


def test_route_unknown_path_gets_repair_then_ok():
    client = FakeChatClient([reply(routes=[{"index": 0, "path": "nope.md"}]),
                             reply(routes=[{"index": 0, "path": "plants/ficus.md"}])])
    tally = LLMTally()
    assert route(client, INDEX, [fact()], tally) == ["plants/ficus.md"]
    assert len(client.calls) == 2 and tally.repairs == 1


def test_route_missing_index_is_invalid():
    client = FakeChatClient([reply(routes=[{"index": 0, "path": None}])] * 2)
    with pytest.raises(FactsLLMError, match="1"):
        route(client, INDEX, [fact(0), fact(1)], LLMTally())


def test_route_item_without_path_gets_repair():
    """A route without a `path` key is invalid (a repair round), not read as "no page"."""
    client = FakeChatClient([reply(routes=[{"index": 0}]),
                             reply(routes=[{"index": 0, "path": "hosts/nas.md"}])])
    tally = LLMTally()
    assert route(client, INDEX, [fact()], tally) == ["hosts/nas.md"]
    assert tally.repairs == 1
    assert "path" in client.calls[1][0][-1]["content"]          # the repair names the problem
    client = FakeChatClient([reply(routes=[{"index": 0}])] * 2)
    with pytest.raises(FactsLLMError, match="path"):
        route(client, INDEX, [fact()], LLMTally())


def test_route_batches_over_60_facts():
    n = ROUTE_BATCH + 5
    facts = [fact(i) for i in range(n)]

    def batch(count):
        return reply(routes=[{"index": i, "path": "hosts/nas.md"} for i in range(count)])

    client = FakeChatClient([batch(ROUTE_BATCH), batch(5)])
    result = route(client, INDEX, facts, LLMTally())
    assert result == ["hosts/nas.md"] * n
    assert len(client.calls) == 2



def tagged(n: int, *tags: str) -> Fact:
    return Fact(f"doc{n}", "2026-01-02", "nas", "setting", f"key{n}", f"value{n}", "home", "new",
                "chat", tags=tags)


def test_index_text_names_tags():
    page = PageInfo("hosts/nas.md", "NAS", "", "", (), ("homelab", "Homelab/NAS"))
    client = FakeChatClient([reply(routes=[{"index": 0, "path": "hosts/nas.md"}])])
    route(client, [page], [fact()], LLMTally())
    assert "  tags: homelab, Homelab/NAS" in client.calls[0][0][-1]["content"]


def test_route_by_tags_no_call_without_page():
    """Facts whose tags are on no human page cost no call and get None; the one call's index
    names only the pages with matching tags."""
    index = [PageInfo("homelab/ports.md", "Ports", "", "", (), ("homelab",)),
             PageInfo("misc.md", "Misc", "", "", ())]
    facts = [tagged(0, "kitchen"), tagged(1, "homelab"), tagged(2, "kitchen")]
    client = FakeChatClient([reply(routes=[{"index": 0, "path": "homelab/ports.md"}])])
    tally = LLMTally()
    assert route_by_tags(client, index, facts, tally) == [None, "homelab/ports.md", None]
    assert tally.calls == 1 and len(client.calls) == 1
    user = client.calls[0][0][-1]["content"]
    assert "homelab/ports.md" in user and "misc.md" not in user
    assert "value1" in user and "value0" not in user and "value2" not in user


def test_route_by_tags_groups():
    """One call per set of matching pages, each with only those pages; the answers in the order
    of the facts."""
    index = [PageInfo("homelab/ports.md", "Ports", "", "", (), ("homelab",)),
             PageInfo("kitchen/pasta.md", "Pasta", "", "", (), ("kitchen",)),
             PageInfo("all.md", "All", "", "", (), ("homelab", "kitchen"))]
    facts = [tagged(0, "kitchen"), tagged(1, "homelab"), tagged(2, "kitchen"),
             tagged(3, "garden")]
    client = FakeChatClient([
        reply(routes=[{"index": 0, "path": "kitchen/pasta.md"}, {"index": 1, "path": None}]),
        reply(routes=[{"index": 0, "path": "all.md"}])])
    assert route_by_tags(client, index, facts, LLMTally()) == [
        "kitchen/pasta.md", "all.md", None, None]
    first, second = (call[0][-1]["content"] for call in client.calls)
    assert "value0" in first and "value2" in first and "value1" not in first
    assert "kitchen/pasta.md" in first and "all.md" in first and "homelab/ports.md" not in first
    assert "value1" in second and "value0" not in second
    assert "homelab/ports.md" in second and "all.md" in second and "kitchen/pasta.md" not in second


def test_route_by_tags_without_facts_makes_no_call():
    assert route_by_tags(FakeChatClient([]), INDEX, [], LLMTally()) == []

TEXT = "# NAS\n\n| port | use |\n|---|---|\n| 22 | ssh |\n| 80 | web |\n"


def edit(kind="change", entries=(0,), old="| 22 | ssh |", new="| 2222 | ssh |", reason="r"):
    return {"kind": kind, "entries": list(entries), "old": old, "new": new, "reason": reason}


def test_page_edits_valid():
    client = FakeChatClient([reply(edits=[edit()])])
    got, _ = page_edits(client, "hosts/nas.md", TEXT, [valued("value")], LLMTally())
    assert got == [Edit("change", (0,), "| 22 | ssh |", "| 2222 | ssh |", "r")]
    user = client.calls[0][0][-1]["content"]
    assert TEXT in user and "hosts/nas.md" in user and "value" in user


def test_page_edits_not_unique_old_repaired():
    client = FakeChatClient([reply(edits=[edit(old="|")]), reply(edits=[edit()])])
    tally = LLMTally()
    got, _ = page_edits(client, "hosts/nas.md", TEXT, [valued("value")], tally)
    assert got[0].old == "| 22 | ssh |" and tally.repairs == 1


def test_page_edits_missing_entry_keeps_the_others():
    """An entry no edit names, after the repair round: the edits are kept, the entry waits."""
    client = FakeChatClient([reply(edits=[edit()]), reply(edits=[edit()])])
    got = page_edits(client, "p.md", TEXT, [valued("value"), fact(1)], LLMTally())
    assert got == ([Edit("change", (0,), "| 22 | ssh |", "| 2222 | ssh |", "r")], [])
    assert "entry 1" in client.calls[1][0][-1]["content"]


def test_page_edits_twice_invalid_raises_FactsLLMError():
    client = FakeChatClient([reply(edits=[edit(old="nowhere")])] * 2)
    with pytest.raises(FactsLLMError, match="not found"):
        page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())


def test_cut_off_raises_FactsLLMError():
    client = FakeChatClient([Completion("{", "length", 1, 1)])
    with pytest.raises(FactsLLMError):
        page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())
    assert issubclass(AnswerCutOff, Exception)


def test_page_edits_invalid_kind_gets_repair_then_change():
    """A kind other than change and same is invalid: a repair round; the schema offers only
    change and same."""
    added = edit(kind="add", old="| 22 | ssh |", new="| 443 | https |")
    fixed = edit(old="| 22 | ssh |", new="| 22 | ssh |\n| 443 | https |")
    client = FakeChatClient([reply(edits=[added]), reply(edits=[fixed])])
    tally = LLMTally()
    got, _ = page_edits(client, "hosts/nas.md", TEXT, [valued("value")], tally)
    assert got == [Edit("change", (0,), "| 22 | ssh |", "| 22 | ssh |\n| 443 | https |", "r")]
    assert tally.repairs == 1
    assert "kind 'add'" in client.calls[1][0][-1]["content"]
    schema = client.calls[0][1]["json_schema"]["schema"]
    assert schema["properties"]["edits"]["items"]["properties"]["kind"]["enum"] == [
        "change", "same"]


def test_page_prompt_keeps_the_page_language_tables_and_anchor():
    """The page prompt: only change and same; write as the page writes; extend its table, list
    or section, never a second heading; an addition replaces its anchor with anchor + new, line
    breaks kept, and a new section is a change of the line(s) it follows."""
    client = FakeChatClient([reply(edits=[edit()])])
    page_edits(client, "hosts/nas.md", TEXT, [valued("value")], LLMTally())
    prompt = client.calls[0][0][0]["content"]
    assert "`add`" not in prompt
    for rule in ("language", "English page", "verbatim", "existing table", "new heading",
                 "the anchor", "exactly once", "ends with a line break, `new` ends with one too",
                 "the line(s) the new section follows as `old`",
                 "one sentence of at most 200 characters", "no deliberation"):
        assert rule in prompt, rule


def valued(value: str) -> Fact:
    return Fact("doc", "2026-01-02", "nas", "setting", "ssh port", value, "home", "new", "chat")


def test_page_edits_invented_number_gets_repair_then_ok():
    """A table row with 30012 for a fact that says 30010: invalid, a repair round."""
    wrong = edit(old="| 22 | ssh |", new="| 22 | ssh |\n| 30012 | app |")
    right = edit(old="| 22 | ssh |", new="| 22 | ssh |\n| 30010 | app |")
    client = FakeChatClient([reply(edits=[wrong]), reply(edits=[right])])
    tally = LLMTally()
    got, _ = page_edits(client, "p.md", TEXT, [valued("30010")], tally)
    assert got[0].new.endswith("| 30010 | app |") and tally.repairs == 1
    message = client.calls[1][0][-1]["content"]
    assert "30010" in message and "exactly" in message and "fact 0" in message


def test_page_edits_invented_number_twice_raises():
    wrong = edit(new="| 30012 | ssh |")
    client = FakeChatClient([reply(edits=[wrong])] * 2)
    with pytest.raises(FactsLLMError, match="30010"):
        page_edits(client, "p.md", TEXT, [valued("30010")], LLMTally())


def test_page_edits_translated_text_around_number_passes():
    ok = edit(new="| 22 | 256 MB (typisch für ssh) |")
    client = FakeChatClient([reply(edits=[ok])])
    got, _ = page_edits(client, "p.md", TEXT, [valued("256 MB (typically)")], LLMTally())
    assert got[0].new == "| 22 | 256 MB (typisch für ssh) |"


def test_page_edits_version_must_appear_whole():
    part = edit(new="| 22 | Version 1 |")
    whole = edit(new="| 22 | Version 1.7.1 |")
    client = FakeChatClient([reply(edits=[part]), reply(edits=[whole])])
    tally = LLMTally()
    page_edits(client, "p.md", TEXT, [valued("1.7.1")], tally)
    assert tally.repairs == 1 and "1.7.1" in client.calls[1][0][-1]["content"]


@pytest.mark.parametrize("value, embedded", [("1.7.1", "11.7.10"), ("30010", "130010")])
def test_page_edits_number_inside_a_longer_number_is_rejected(value, embedded):
    client = FakeChatClient([reply(edits=[edit(new=f"| {embedded} | ssh |")])] * 2)
    with pytest.raises(FactsLLMError, match="copied exactly"):
        page_edits(client, "p.md", TEXT, [valued(value)], LLMTally())


def test_page_edits_decimal_comma_and_point_are_the_same_number():
    """A German "1,5" stands as "1.5" on an English page (and the other way round): no repair;
    the digits themselves must still match."""
    client = FakeChatClient([reply(edits=[edit(new="| 22 | 1.5 GB |")])])
    tally = LLMTally()
    page_edits(client, "p.md", TEXT, [valued("1,5 GB")], tally)
    assert tally.repairs == 0
    client = FakeChatClient([reply(edits=[edit(new="| 22 | 15 GB |")])] * 2)
    with pytest.raises(FactsLLMError, match="1,5"):
        page_edits(client, "p.md", TEXT, [valued("1,5 GB")], LLMTally())


def test_page_edits_date_in_another_notation_passes():
    client = FakeChatClient([reply(edits=[edit(new="| 28.11.2026 | ssh |")])])
    page_edits(client, "p.md", TEXT, [valued("28.11.2026")], LLMTally())


def test_page_edits_fact_without_digits_is_not_checked():
    client = FakeChatClient([reply(edits=[edit(new="| 22 | ssh, 7 users |")])])
    tally = LLMTally()
    page_edits(client, "p.md", TEXT, [valued("enabled")], tally)
    assert tally.repairs == 0


def test_page_edits_spaces_at_line_ends_need_no_repair():
    text = "# NAS\n\n| port | use |  \n|---|---|\n| 22 | ssh |\n"
    client = FakeChatClient([reply(edits=[edit(old="| port | use |\n|---|---|  ",
                                                new="| port | use |\n|---|---|\n| 1 | x |")])])
    tally = LLMTally()
    got, _ = page_edits(client, "p.md", text, [valued("1")], tally)
    assert got[0].old == "| port | use |  \n|---|---|" and tally.repairs == 0


def test_page_edits_still_invalid_after_the_repair_keeps_the_valid_edits():
    """After the repair round the edits that hold on their own are kept; dropped_edits says why
    the others went (their facts stay in the inbox for the next run)."""
    bad = [edit(entries=(0,)), edit(entries=(1,), old="nowhere", new="| 1 | value1 |")]
    client = FakeChatClient([reply(edits=bad)] * 2)
    got, dropped = page_edits(client, "p.md", TEXT, [valued("value"), fact(1)], LLMTally())
    assert got == [Edit("change", (0,), "| 22 | ssh |", "| 2222 | ssh |", "r")]
    assert len(dropped) == 1 and "edit 1 (change): old text not found" in dropped[0]


def test_page_edits_nothing_valid_still_raises():
    client = FakeChatClient([reply(edits=[edit(old="nowhere")])] * 2)
    with pytest.raises(FactsLLMError, match="not found"):
        page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())


def test_page_edits_number_only_in_an_unchanged_line_is_rejected():
    """The real case: the fact says 30010, the page has 30010 for another service; the edit
    keeps that row and adds one with 30012. 30010 is in `new`, but only in the line it keeps:
    invalid. A row the edit changes may keep the number (a service renamed on its port)."""
    text = "| port | use |\n|---|---|\n| 30010 | Thalamus |\n"
    kept = edit(old="| 30010 | Thalamus |", new="| 30010 | Thalamus |\n| 30012 | proxy |")
    client = FakeChatClient([reply(edits=[kept])] * 2)
    with pytest.raises(FactsLLMError, match="30010"):
        page_edits(client, "p.md", text, [valued("30010")], LLMTally())
    # A kept row whose spaces at its end the LLM dropped is still the row it keeps.
    spaced = "| port | use |\n|---|---|\n| 30010 | Thalamus |  \n"
    stripped = edit(old="| 30010 | Thalamus |  ", new="| 30010 | Thalamus |\n| 30012 | proxy |")
    client = FakeChatClient([reply(edits=[stripped])] * 2)
    with pytest.raises(FactsLLMError, match="30010"):
        page_edits(client, "p.md", spaced, [valued("30010")], LLMTally())
    renamed = edit(old="| 30010 | Thalamus |", new="| 30010 | proxy |")
    client = FakeChatClient([reply(edits=[renamed])])
    assert page_edits(client, "p.md", text, [valued("30010")], LLMTally())[0][0].new == (
        "| 30010 | proxy |")


def test_page_edits_reason_is_one_short_line():
    """A reason the LLM thinks aloud in is cut at a sentence end within 300 characters, its
    line breaks and runs of spaces made one space; a short one stays as it is."""
    rambling = ("Fact 0 states port 30010, but the page assigns 30010 to Thalamus.  To avoid a "
                "conflict I add a row.\n\nWait, let's look closer. " + "Hmm, maybe not. " * 40)
    client = FakeChatClient([reply(edits=[edit(reason=rambling)])])
    got = page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())[0][0].reason
    assert len(got) <= 301 and got.endswith("…") and "\n" not in got and "  " not in got
    assert got.startswith("Fact 0 states port 30010, but the page assigns 30010 to Thalamus. "
                          "To avoid a conflict I add a row.")
    assert got[:-1].rstrip().endswith(".")                      # cut at a sentence end
    no_end = "x" * 400
    client = FakeChatClient([reply(edits=[edit(reason=no_end)])])
    got = page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())[0][0].reason
    assert got == "x" * 300 + "…"
    client = FakeChatClient([reply(edits=[edit(reason="Port changed.")])])
    assert page_edits(client, "p.md", TEXT, [valued("value")], LLMTally())[0][0].reason == (
        "Port changed.")
