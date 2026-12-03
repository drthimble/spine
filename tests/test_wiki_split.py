"""Splitting a large page: the LLM proposes subtopics (Splitter), the code rewrites the labels of
the chat files (rewrite_topics, split_labels, keep_split_labels)."""
import dataclasses
import json
import re
from string import Template

import pytest

from spine.enrich.llm import Completion, LLMTally

from spine.wiki.chatfile import (FrontMatterError, keep_split_labels, parse_front_matter,
                                 rewrite_topics, split_labels)
from spine.wiki.pagefile import PageContent, path_of
from spine.wiki.repo import write_file
from spine.wiki.synth import (DEFAULT_SPLIT_PROMPT, SPLIT_PROMPT_REQUIRED, PageError, SourceChat,
                              Splitter, load_wiki_prompt)
from spine.wiki.topics import ChatRecord, normalize_label
from tests.fakes import FakeChatClient
from tests.helpers import LENGTH_ERROR, REPAIR
from tests.wiki_helpers import SPLIT_PROMPT

TOPIC = "ai/hermes-agent"
# The reply form: {"subtopics": [{"slug": "skills", "chats": ["2026/…"]}]}, strict.
SPLIT_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "wiki_split", "strict": True, "schema": {
        "type": "object",
        "properties": {"subtopics": {"type": "array", "items": {
            "type": "object",
            "properties": {"slug": {"type": "string"},
                           "chats": {"type": "array", "items": {"type": "string"}}},
            "required": ["slug", "chats"], "additionalProperties": False}}},
        "required": ["subtopics"], "additionalProperties": False}}}
NOT_A_SLUG = "is not one kebab-case segment (a-z, 0-9, single -)"


def _chat(ref: str, day: str, body: str = "# Chat\n\nSummary.\n", title: str = "") -> SourceChat:
    record = ChatRecord(chat_id=f"hermes:{ref[5:]}", path=path_of(ref), title=title or ref,
                        chat_date=f"{day}T10:00:00Z", labels=(TOPIC,), content_fp=f"fp-{ref[5:]}")
    return SourceChat(ref=ref, record=record, body=body, labels=(TOPIC,))


CHATS = [_chat("2026/a", "2026-01-01"), _chat("2026/b", "2026-02-01"),
         _chat("2026/c", "2026-03-01")]


def _reply(*groups: tuple[str, list[str]]) -> str:
    return json.dumps({"subtopics": [{"slug": slug, "chats": refs} for slug, refs in groups]})


def _content(overview: str = "Hermes läuft auf dem Mini [2026/a].") -> PageContent:
    return dataclasses.replace(PageContent.empty(TOPIC), overview=overview)


def _system(language: str = "German") -> str:
    return Template(DEFAULT_SPLIT_PROMPT.read_text(encoding="utf-8")).substitute(
        language=language)


# --- the call ---

def test_split_message_has_overview_existing_subtopics_and_excerpts():
    late = _chat("2026/hermes-9f00aa11", "2026-09-10", "\n# Update\n\nNeu.\n", "Update  der Skills")
    # "# Memory\n\n" is 10 characters: an excerpt of 60 ends after the x's.
    early = _chat("2026/hermes-c80d2500", "2026-08-31", "\n# Memory\n\n" + "x" * 50 + "y" * 10,
                  "Memory")
    reply = _reply(("skills", ["2026/hermes-9f00aa11"]),
                   ("memory-backend", ["2026/hermes-c80d2500"]))
    client = FakeChatClient([reply])
    tally = LLMTally()
    result = Splitter(client, SPLIT_PROMPT, excerpt_chars=60).propose(
        TOPIC, _content("Hermes läuft auf dem Mini [2026/hermes-c80d2500].\n\nZweiter Absatz."),
        [late, early],
        [("ai/hermes-agent/skills", "Was  der Agent\nkann."), ("ai/hermes-agent/memory", "")],
        tally)
    assert result == {"skills": ("2026/hermes-9f00aa11",),
                      "memory-backend": ("2026/hermes-c80d2500",)}
    assert tally == LLMTally(calls=1, repairs=0, input_tokens=100, output_tokens=10)
    (messages, response_format), = client.calls
    assert response_format == SPLIT_FORMAT
    assert messages[0] == {"role": "system", "content": _system()}
    assert messages[1] == {"role": "user", "content": (
        f"Topic: {TOPIC}\n"
        "Overview of the page:\n"
        "Hermes läuft auf dem Mini [2026/hermes-c80d2500].\n\nZweiter Absatz.\n"
        "Existing subtopics (slug · description):\n"
        "- skills · Was der Agent kann.\n"
        "- memory\n"
        "Chats of the page, oldest first (ref · date · title, then the start of the chat file):\n"
        "### 2026/hermes-c80d2500 · 2026-08-31 · Memory\n"
        "# Memory\n\n" + "x" * 50 + "\n"
        "\n"
        "### 2026/hermes-9f00aa11 · 2026-09-10 · Update der Skills\n"
        "# Update\n\nNeu.")}
    assert len(messages) == 2


def test_shipped_and_custom_split_prompts(tmp_path):
    shipped = load_wiki_prompt(DEFAULT_SPLIT_PROMPT, required=SPLIT_PROMPT_REQUIRED)
    assert shipped == DEFAULT_SPLIT_PROMPT.read_text(encoding="utf-8")
    assert SPLIT_PROMPT_REQUIRED == frozenset()
    prompt = tmp_path / "split.md"
    prompt.write_text("Group the ${language} chats; costs in $$.\n", encoding="utf-8")
    custom = load_wiki_prompt(prompt, required=SPLIT_PROMPT_REQUIRED)
    client = FakeChatClient([_reply(), _reply()])
    Splitter(client, custom, language="English").propose(
        TOPIC, _content(), CHATS, [], LLMTally())
    assert client.calls[0][0][0]["content"] == "Group the English chats; costs in $.\n"
    Splitter(client, SPLIT_PROMPT, language="French").propose(TOPIC, _content(), CHATS, [],
                                                               LLMTally())
    assert client.calls[1][0][0]["content"] == _system("French")


# --- the reply ---

@pytest.mark.parametrize("bad, error", [
    (_reply(("Skills", ["2026/a"])), f"subtopics[0].slug: 'Skills' {NOT_A_SLUG}"),
    (_reply(("skills", ["2026/a"]), ("hermes-agent/memory", ["2026/b"])),
     f"subtopics[1].slug: 'hermes-agent/memory' {NOT_A_SLUG}"),
    (_reply(("memory backend", ["2026/a"])), f"subtopics[0].slug: 'memory backend' {NOT_A_SLUG}"),
    (_reply(("skills-", ["2026/a"])), f"subtopics[0].slug: 'skills-' {NOT_A_SLUG}"),
    (_reply(("", ["2026/a"])), f"subtopics[0].slug: '' {NOT_A_SLUG}"),
    ('{"subtopics": [{"slug": 5, "chats": []}]}', f"subtopics[0].slug: 5 {NOT_A_SLUG}"),
    (_reply(("skills", ["2026/a"]), ("skills", ["2026/b"])),
     "subtopics[1].slug: 'skills' repeats subtopics[0].slug"),
    (_reply(("skills", ["2026/a"]), ("memory", ["2026/b", "2026/a"])),
     "subtopics[1].chats: '2026/a' is already in subtopics[0]"),
    (_reply(("skills", ["2026/zzz"])), "subtopics[0].chats: '2026/zzz' is not a chat of this page"),
    ('{"subtopics": [{"slug": "skills", "chats": [3]}]}',
     "subtopics[0].chats: 3 is not a chat of this page"),
    ('{"subtopics": [{"slug": "skills", "chats": "2026/a"}]}',
     "subtopics[0].chats: must be a list"),
    ('{"subtopics": [{"slug": "skills"}]}', "subtopics[0].chats: missing"),
    ('{"subtopics": [{"chats": []}]}', "subtopics[0].slug: missing"),
    ('{"subtopics": ["skills"]}', "subtopics[0]: must be an object"),
    ('{"subtopics": {}}', "subtopics: must be a list"),
    ('{"groups": []}', "subtopics: missing"),
    ("[]", "split: not a JSON object"),
])
def test_split_reply_is_validated_with_one_repair(bad, error):
    client = FakeChatClient([bad, bad])
    tally = LLMTally()
    with pytest.raises(PageError) as info:
        Splitter(client, SPLIT_PROMPT).propose(TOPIC, _content(), CHATS, [], tally)
    assert str(info.value) == f"invalid split after 2 attempts: {error} (repaired: {error})"
    assert (tally.calls, tally.repairs) == (2, 1)
    messages, _ = client.calls[1]
    assert messages[2:] == [{"role": "assistant", "content": bad},
                            {"role": "user", "content": REPAIR.format(error=error)}]
    # One repair can save the split; a fence around the reply is fine.
    good = _reply(("skills", ["2026/a", "2026/c"]))
    tally = LLMTally()
    result = Splitter(FakeChatClient([bad, f"```json\n{good}\n```"]), SPLIT_PROMPT).propose(
        TOPIC, _content(), CHATS, [], tally)
    assert result == {"skills": ("2026/a", "2026/c")}
    assert (tally.calls, tally.repairs) == (2, 1)


def test_valid_reply_drops_unknown_keys_and_repeated_refs_within_a_group():
    reply = json.dumps({"subtopics": [
        {"slug": "skills", "chats": ["2026/c", "2026/a", "2026/c"], "why": "Fähigkeiten"},
        {"slug": "memory-2", "chats": []}], "note": "x"})
    result = Splitter(FakeChatClient([reply]), SPLIT_PROMPT).propose(TOPIC, _content(), CHATS, [],
                                                                     LLMTally())
    # In the order of the reply; an empty group stays (keep_promotable drops it).
    assert result == {"skills": ("2026/c", "2026/a"), "memory-2": ()}
    assert list(result) == ["skills", "memory-2"]


def test_empty_split_is_valid():
    client = FakeChatClient(['{"subtopics": []}'])
    tally = LLMTally()
    assert Splitter(client, SPLIT_PROMPT).propose(TOPIC, PageContent.empty(TOPIC), CHATS[:1], [],
                                                  tally) == {}
    assert (tally.calls, tally.repairs) == (1, 0)
    assert client.calls[0][0][1]["content"] == (
        f"Topic: {TOPIC}\n"
        "Overview of the page:\nnone\n"
        "Existing subtopics (slug · description):\nnone\n"
        "Chats of the page, oldest first (ref · date · title, then the start of the chat file):\n"
        "### 2026/a · 2026-01-01 · 2026/a\n"
        "# Chat\n\nSummary.")
    # Without chats there is nothing to group: no call.
    assert Splitter(client, SPLIT_PROMPT).propose(TOPIC, _content(), [], [], tally) == {}
    assert tally.calls == 1


def test_split_call_errors_are_page_errors():
    tally = LLMTally()
    with pytest.raises(PageError, match=f"^{re.escape(LENGTH_ERROR.format(limit=''))}$"):
        Splitter(FakeChatClient([Completion('{"subtopics": [', "length", 50, 4096)]),
                 SPLIT_PROMPT).propose(
            TOPIC, _content(), CHATS, [], tally)
    assert tally == LLMTally(calls=1, repairs=0, input_tokens=50, output_tokens=4096)
    client = FakeChatClient([TimeoutError()])
    with pytest.raises(PageError, match="^TimeoutError$"):
        Splitter(client, SPLIT_PROMPT).propose(TOPIC, _content(), CHATS, [], tally)
    assert len(client.calls) == 1 and tally.calls == 2


# --- the labels in the chat files ---

def test_rewrite_topics_keeps_everything_else_byte_for_byte(tmp_path):
    # A hand-edited file: CRLF line ends, YAML-style lines, a comment, a blank line, and a body
    # with a line `---` and lines that look like front matter.
    original = ("---\r\n"
                'author: "spine:Ada Example"\r\n'
                "title: Plain text: hand edited  \r\n"
                "# a comment\r\n"
                "\r\n"
                "topics: [ai/hermes-agent, Homelab/Mini]\r\n"
                'chat_date: "2026-08-31T10:00:00Z"\r\n'
                "---\r\n"
                "\r\n"
                "# Hermes\r\n"
                "\r\n"
                "Von Hand bearbeitet; topics: [not, this]\r\n"
                "---\r\n"
                "topics: [nor, this]")
    path = tmp_path / "chats" / "2026" / "hermes-c80d2500.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(original.encode("utf-8"))
    labels = ["ai/hermes-agent/skills", "homelab/mini", "Übersicht/Ä"]
    assert write_file(path, rewrite_topics(path.read_bytes().decode("utf-8"), labels),
                      repo=tmp_path)
    expected = original.replace(
        "topics: [ai/hermes-agent, Homelab/Mini]\r\n",
        'topics: ["ai/hermes-agent/skills", "homelab/mini", "Übersicht/Ä"]\r\n')
    assert path.read_bytes() == expected.encode("utf-8")
    assert parse_front_matter(expected)["topics"] == labels
    # A file as spine writes it (LF, JSON lines); the same labels give the same text.
    written = ('---\nauthor: "spine:Ada Example"\ntopics: ["ai/hermes-agent"]\ntags: ["ai"]\n'
               '---\n\n# T\n')
    assert rewrite_topics(written, ("ai/hermes-agent/skills",)) == (
        '---\nauthor: "spine:Ada Example"\ntopics: ["ai/hermes-agent/skills"]\ntags: ["ai"]\n'
        '---\n\n# T\n')
    assert rewrite_topics(written, ["ai/hermes-agent"]) == written
    assert rewrite_topics(written, []) == written.replace('["ai/hermes-agent"]', "[]")
    # Two `topics` lines (the last one counts when read): both are rewritten.
    assert rewrite_topics("---\ntopics: [a/b]\n topics : [a/c]\n---\n", ["a/d"]) == (
        '---\ntopics: ["a/d"]\ntopics: ["a/d"]\n---\n')


def test_rewrite_topics_without_topics_line_is_an_error():
    with pytest.raises(FrontMatterError, match="^topics: missing$"):
        rewrite_topics('---\ntitle: "x"\n---\n\ntopics: [a/b]\n', ["a/b"])
    with pytest.raises(FrontMatterError, match="^topics: missing$"):
        rewrite_topics("---\n# topics: [a/b]\n---\n", ["a/b"])
    with pytest.raises(FrontMatterError, match="^no front matter"):
        rewrite_topics("topics: [a/b]\n\nbody\n", ["a/b"])
    with pytest.raises(FrontMatterError, match="^no front matter"):
        rewrite_topics("---\ntopics: [a/b]\n", ["a/b"])
    with pytest.raises(FrontMatterError, match="^line 2: 'not key value' is not key: value$"):
        rewrite_topics("---\nnot key value\ntopics: [a/b]\n---\n", ["a/b"])


def test_split_labels_replaces_in_place_without_duplicates():
    labels = ["homelab/mini", "AI/Hermes Agent", "ai/other", "ai/hermes-agent"]
    assert split_labels(labels, {"AI/Hermes Agent", "ai/hermes-agent"},
                        "ai/hermes-agent/skills") == [
        "homelab/mini", "ai/hermes-agent/skills", "ai/other"]
    # `new` already among the labels: once, at the place of the first replaced label.
    assert split_labels(["ai/x", "ai/x/skills", "ai/y"], ("ai/x",), "ai/x/skills") == [
        "ai/x/skills", "ai/y"]
    assert split_labels(["ai/y", "ai/y", "ai/x"], ["ai/x"], "ai/x/a") == ["ai/y", "ai/x/a"]
    # Nothing to replace: no place for `new`.
    assert split_labels(("ai/y",), (), "ai/x/a") == ["ai/y"]


def test_keep_split_labels_keeps_deeper_file_labels():
    aliases = {"ai/hermes": "ai/hermes-agent"}

    def topic_of(label: str) -> str:
        return aliases.get(normalize_label(label), normalize_label(label))

    assert keep_split_labels(["ai/hermes-agent", "ai/x"], ["ai/hermes-agent/skills", "ai/y"],
                             topic_of) == ["ai/hermes-agent/skills", "ai/x"]
    # The old label stays as written; its topic counts, through aliases too.
    assert keep_split_labels(["ai/hermes"], ["AI/Hermes Agent/Skills"], topic_of) == [
        "AI/Hermes Agent/Skills"]
    # Only a deeper topic, by whole segments; the same topic is no split.
    assert keep_split_labels(["ai/hermes"], ["ai/hermes-agent/skills"], lambda label: label) == [
        "ai/hermes"]
    assert keep_split_labels(["ai/hermes-agent"], ["AI/Hermes Agent"], topic_of) == [
        "ai/hermes-agent"]
    # Each old label once, in the order of `new`; every new label finds its own.
    assert keep_split_labels(["ai/a", "ai/b"], ["ai/b/y", "ai/a/x"], topic_of) == [
        "ai/a/x", "ai/b/y"]
    # Two labels of one topic (a split made them one label): both take the same split label.
    assert keep_split_labels(["ai/hermes-agent", "ai/hermes"], ["ai/hermes-agent/skills"],
                             topic_of) == ["ai/hermes-agent/skills"]
    # Where a file label may be the enrichment's own or a split's, the split wins.
    assert keep_split_labels(["ai/x", "ai/x/sub"], ["ai/x/sub"], topic_of) == ["ai/x/sub"]
    assert keep_split_labels(["ai/x", "ai/x"], [], topic_of) == ["ai/x"]


def test_keep_split_labels_with_a_topic_and_its_subtopic():
    def same(label: str) -> str:
        return label

    # Unchanged labels stay unchanged: a topic the file still has was moved by no split.
    for labels in (["ai/a", "ai/a/b"], ["ai/a/b", "ai/a"], ["ai/a", "ai/a/b", "ai/a/b/c"]):
        assert keep_split_labels(labels, labels, same) == labels
        # A file without splits below them changes nothing either.
        assert keep_split_labels(labels, [], same) == labels
        assert keep_split_labels(labels, ["homelab/mini"], same) == labels
    # The page ai/a/b was split: ai/a stays, ai/a/b takes its split label.
    assert keep_split_labels(["ai/a", "ai/a/b"], ["ai/a", "ai/a/b/c"], same) == [
        "ai/a", "ai/a/b/c"]
    # The page ai/a was split: a split label wins over a label the enrichment gives itself.
    assert keep_split_labels(["ai/a/b", "ai/a"], ["ai/a/b", "ai/a/x"], same) == [
        "ai/a/b", "ai/a/x"]
    assert keep_split_labels(["ai/a", "ai/a/b"], ["ai/a/b", "ai/a/x/y"], same) == [
        "ai/a/x/y", "ai/a/b"]
    # Both were split: the deeper topic takes its own first, the order of `new` stays.
    assert keep_split_labels(["ai/a", "ai/a/b"], ["ai/a/b/c", "ai/a/x"], same) == [
        "ai/a/x", "ai/a/b/c"]
    # Of several split labels below a topic, the nearest.
    assert keep_split_labels(["ai/a"], ["ai/a/b/c", "ai/a/x"], same) == ["ai/a/x"]
    # Equally near ones by topic, whatever their order in the file: a relabel keeps its result.
    new = ["ai/a", "ai/a/b"]
    for old in (["ai/a/b/y", "ai/a/b/c"], ["ai/a/b/c", "ai/a/b/y"]):
        once = keep_split_labels(new, old, same)
        assert once == ["ai/a/b/y", "ai/a/b/c"]
        assert keep_split_labels(new, once, same) == once


def test_relabel_with_the_same_enrichment_keeps_every_split():
    aliases = {"ai/hermes": "ai/hermes-agent"}

    def topic_of(label: str) -> str:
        return aliases.get(normalize_label(label), normalize_label(label))

    # (labels from the enrichment, splits in order: the labels into the page, the new label)
    histories = [
        (["ai/a", "ai/a/b"], [(["ai/a"], "ai/a/x"), (["ai/a/b"], "ai/a/b/c")]),
        (["ai/a", "ai/a/b"], [(["ai/a/b"], "ai/a/b/c"), (["ai/a"], "ai/a/x")]),
        (["ai/a/b", "ai/a"], [(["ai/a"], "ai/a/x")]),
        (["ai/a", "ai/a/b"], [(["ai/a/b"], "ai/a/b/c"), (["ai/a/b/c"], "ai/a/b/c/d")]),
        # A split may reuse an existing subtopic: ai/a goes into ai/a/b, which is split later.
        (["ai/a", "ai/a/b"], [(["ai/a"], "ai/a/b")]),
        (["ai/a", "ai/a/b"], [(["ai/a"], "ai/a/b"), (["ai/a/b"], "ai/a/b/c")]),
        # The deeper topic takes its own split label first, the parent the one of its chain.
        (["ai/a", "ai/a/b"], [(["ai/a"], "ai/a/x"), (["ai/a/x"], "ai/a/x/y"),
                              (["ai/a/x/y"], "ai/a/x/y/z"), (["ai/a/b"], "ai/a/b/c")]),
        (["homelab/mini", "ai/hermes-agent", "AI/Hermes"],
         [(["ai/hermes-agent", "AI/Hermes"], "ai/hermes-agent/skills")]),
    ]
    for new, splits in histories:
        labels = list(new)
        for replaced, label in splits:
            labels = split_labels(labels, replaced, label)
        assert keep_split_labels(new, labels, topic_of) == labels, (new, splits)
