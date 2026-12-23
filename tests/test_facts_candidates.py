from __future__ import annotations

from spine.facts.candidates import candidates_of
from spine.facts.store import Fact


def _fact(**over) -> dict:
    base = {"topic": "homelab", "kind": "port", "key": "Grafana", "value": "3000",
            "scope": "nas", "status": "confirmed", "origin": "observed"}
    base.update(over)
    return base


def test_only_confirmed_scoped_observed_or_user():
    result = {"hard_facts": [
        _fact(key="a"),
        _fact(key="b", origin="user"),
        _fact(key="c", status="discussed"),
        _fact(key="d", scope=""),
        _fact(key="e", scope="  "),
        _fact(key="f", origin="assistant"),
    ]}
    got = candidates_of(result, document_id="doc1", chat_date="2026-11-30")
    assert [f.key for f in got] == ["a", "b"]
    assert got[0] == Fact("doc1", "2026-11-30", "homelab", "port", "a", "3000", "nas",
                          "confirmed", "observed")


def test_missing_or_malformed_hard_facts_give_nothing():
    assert candidates_of({}, document_id="d", chat_date="2026-01-01") == []
    assert candidates_of({"hard_facts": None}, document_id="d", chat_date="2026-01-01") == []
    assert candidates_of({"hard_facts": ["x", 3, {"key": "k"}]},
                         document_id="d", chat_date="2026-01-01") == []


def test_tags_and_title_go_with_each_fact():
    got = candidates_of({"hard_facts": [_fact()]}, document_id="doc1", chat_date="2026-11-30",
                        tags=["homelab", "ai"], title="Ports")
    assert got[0].tags == ("homelab", "ai") and got[0].title == "Ports"
    assert got[0].user == "" and got[0].chat_path is None
