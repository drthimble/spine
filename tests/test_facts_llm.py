from __future__ import annotations

import json

import pytest

from spine.enrich.llm import AnswerCutOff, Completion, LLMTally
from spine.facts.edits import Edit, PageInfo
from spine.facts.llm import ROUTE_BATCH, FactsLLMError, page_edits, route
from spine.facts.store import Fact
from tests.fakes import FakeChatClient

INDEX = [PageInfo("hosts/nas.md", "NAS", "host", "The NAS", ("## Ports",)),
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


TEXT = "# NAS\n\n| port | use |\n|---|---|\n| 22 | ssh |\n| 80 | web |\n"


def edit(kind="change", entries=(0,), old="| 22 | ssh |", new="| 2222 | ssh |", reason="r"):
    return {"kind": kind, "entries": list(entries), "old": old, "new": new, "reason": reason}


def test_page_edits_valid():
    client = FakeChatClient([reply(edits=[edit()])])
    got = page_edits(client, "hosts/nas.md", TEXT, [fact()], LLMTally())
    assert got == [Edit("change", (0,), "| 22 | ssh |", "| 2222 | ssh |", "r")]
    user = client.calls[0][0][-1]["content"]
    assert TEXT in user and "hosts/nas.md" in user and "value0" in user


def test_page_edits_not_unique_old_repaired():
    client = FakeChatClient([reply(edits=[edit(old="|")]), reply(edits=[edit()])])
    tally = LLMTally()
    got = page_edits(client, "hosts/nas.md", TEXT, [fact()], tally)
    assert got[0].old == "| 22 | ssh |" and tally.repairs == 1


def test_page_edits_missing_entry_is_invalid():
    client = FakeChatClient([reply(edits=[edit()]), reply(edits=[edit()])])
    with pytest.raises(FactsLLMError, match="entry 1"):
        page_edits(client, "p.md", TEXT, [fact(0), fact(1)], LLMTally())


def test_page_edits_twice_invalid_raises_FactsLLMError():
    client = FakeChatClient([reply(edits=[edit(old="nowhere")])] * 2)
    with pytest.raises(FactsLLMError, match="not found"):
        page_edits(client, "p.md", TEXT, [fact()], LLMTally())


def test_cut_off_raises_FactsLLMError():
    client = FakeChatClient([Completion("{", "length", 1, 1)])
    with pytest.raises(FactsLLMError):
        page_edits(client, "p.md", TEXT, [fact()], LLMTally())
    assert issubclass(AnswerCutOff, Exception)
