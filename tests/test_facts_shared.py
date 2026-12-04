from __future__ import annotations

import json
from dataclasses import replace
from datetime import date

import pytest

from spine.facts.shared import (
    FactsFileError,
    FactsSetup,
    facts_path,
    newest,
    own_facts,
    parse_facts_file,
    read_facts_files,
    render_facts_file,
)
from spine.facts.store import Fact
from spine.wiki.repo import LINKED_FILE


def fact(key="port", value="8888", *, chat="perplexity:a", chat_date="2026-11-10",
         scope="nas", user="", chat_path=None, tags=("homelab",), title="Ports") -> Fact:
    return Fact(chat, chat_date, "homelab/hindsight", "port", key, value, scope, "confirmed",
                "observed", tags, user, title, chat_path)


def test_render_parse_roundtrip():
    facts = [fact(chat_path="chats/2026/a.md"),
             fact("api", "8889", chat="perplexity:b", chat_date="2026-11-12", tags=())]
    text = render_facts_file(facts)
    assert text.endswith("\n")
    assert '"chat_path": null' in text and '"user"' not in text
    got = parse_facts_file(text, "otto")
    assert sorted(got, key=lambda f: f.key) == sorted(
        (replace(f, user="otto") for f in facts), key=lambda f: f.key)
    assert json.loads(text)["facts"][0]["chat_id"] == "perplexity:b"   # sorted by key


def test_render_is_stable():
    a, b, c = fact("b"), fact("a"), fact("a", scope="lan")
    assert render_facts_file([a, b, c]) == render_facts_file([c, a, b])
    assert render_facts_file([]) == '{\n  "facts": []\n}\n'


def _entry(**over) -> dict:
    entry = json.loads(render_facts_file([fact()]))["facts"][0]
    entry.update(over)
    return entry


@pytest.mark.parametrize("text", [
    "not json",
    "[]",
    '{"facts": {}}',
    json.dumps({"facts": [], "more": 1}),
    json.dumps({"facts": ["x"]}),
    json.dumps({"facts": [_entry(tags="homelab")]}),
    json.dumps({"facts": [_entry(tags=["homelab", 3])]}),
    json.dumps({"facts": [_entry(chat_path=3)]}),
    json.dumps({"facts": [_entry(key=None)]}),
    json.dumps({"facts": [{k: v for k, v in _entry().items() if k != "value"}]}),
    json.dumps({"facts": [_entry(extra="x")]}),
])
def test_parse_refuses(text):
    with pytest.raises(FactsFileError):
        parse_facts_file(text, "otto")


def test_read_facts_files(tmp_path):
    assert read_facts_files(tmp_path) == ([], [])
    folder = tmp_path / "_facts"
    folder.mkdir()
    (folder / "otto.json").write_text(render_facts_file([fact()]), encoding="utf-8")
    (folder / "karl.json").write_text('{"facts": [', encoding="utf-8")
    (folder / "x:y.json").write_text(render_facts_file([fact("other")]), encoding="utf-8")
    (tmp_path / "elsewhere.json").write_text(render_facts_file([fact("t")]), encoding="utf-8")
    (folder / "link.json").symlink_to(tmp_path / "elsewhere.json")
    (folder / "latin.json").write_bytes(b'{"facts": []}\xff')
    (folder / "notes.txt").write_text("not a facts file", encoding="utf-8")
    (folder / "sub").mkdir()
    (folder / "sub" / "eve.json").write_text(render_facts_file([fact("e")]), encoding="utf-8")

    facts, problems = read_facts_files(tmp_path)
    assert facts == [fact(user="otto")]
    assert [path for path, _ in problems] == [
        "_facts/karl.json", "_facts/latin.json", "_facts/link.json", "_facts/x:y.json"]
    reasons = dict(problems)
    assert reasons["_facts/link.json"] == LINKED_FILE
    assert "UTF-8" in reasons["_facts/latin.json"]
    assert "colon" in reasons["_facts/x:y.json"]


def test_read_facts_files_refuses_a_linked_folder(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "otto.json").write_text(render_facts_file([fact()]),
                                                      encoding="utf-8")
    (tmp_path / "_facts").symlink_to(tmp_path / "elsewhere")
    assert read_facts_files(tmp_path) == ([], [("_facts", LINKED_FILE)])


def test_facts_path_refuses():
    for name in ("a/b", "a\\b", "..x", ".otto", "a:b", "", "spine", " otto"):
        with pytest.raises(ValueError, match="_facts"):
            facts_path(name)
    assert facts_path("tcgoellnitz") == "_facts/tcgoellnitz.json"


def test_newest_across_users():
    otto = fact("Port", "8888", chat="perplexity:o", chat_date="2026-11-10", user="otto")
    karl = fact(" port ", "9999", chat="perplexity:k", chat_date="2026-11-20", user="karl")
    other = fact("api", "1", user="otto")
    assert newest([karl, other, otto]) == [other, karl]
    same_day = replace(karl, chat_date="2026-11-10")
    assert newest([otto, same_day]) == [otto]                   # "otto" > "karl"
    assert newest([replace(otto, user="karl", document_id="perplexity:z"), same_day]) == [
        replace(otto, user="karl", document_id="perplexity:z")]


def test_own_facts_verdicts():
    """Review focus: a chat that waits keeps its entries from the previous file; one that is
    not shared any more, or deleted, leaves the file; one too old leaves it too."""
    oldest = "2026-11-01"
    kinds = {"perplexity:a": "deliver", "perplexity:b": "deferred", "perplexity:c": "excluded",
             "perplexity:d": "unapproved", "perplexity:e": "deleted", "perplexity:f": "deliver"}
    dates = {"perplexity:f": "2026-10-20"}

    def old(chat):
        return fact(chat[-1], "old", chat=chat, chat_date=dates.get(chat, "2026-11-10"),
                    user="otto")

    previous = [old(chat) for chat in ("perplexity:b", "perplexity:c", "perplexity:d",
                                       "perplexity:e", "perplexity:f")]
    asked: list[str] = []

    def verdict(chat):
        asked.append(chat)
        return kinds[chat]

    def facts_of(chat):
        return [fact(chat[-1], "new", chat=chat, chat_date=dates.get(chat, "2026-11-15"),
                     user="otto")]

    got = own_facts(previous, ["perplexity:a", "perplexity:c"], verdict, facts_of, oldest)
    assert got == [facts_of("perplexity:a")[0], old("perplexity:b")]
    assert sorted(asked) == sorted(kinds)                       # one verdict per chat


def test_own_facts_newest_per_key():
    """Two chats with the same key: the newer chat's value stays."""
    older = fact(chat="perplexity:a", chat_date="2026-11-10", value="1")
    newer = fact(chat="perplexity:b", chat_date="2026-11-20", value="2")
    got = own_facts([], ["perplexity:a", "perplexity:b"], lambda chat: "deliver",
                    {"perplexity:a": [older], "perplexity:b": [newer]}.get, "2026-11-01")
    assert got == [newer]


def test_facts_setup_oldest():
    setup = FactsSetup(user="otto", recent=lambda oldest: [], max_chat_age_days=30,
                       today=lambda: date(2026, 12, 4))
    assert setup.oldest() == "2026-11-04"
