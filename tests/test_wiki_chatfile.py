import dataclasses
import re
from pathlib import Path

import pytest

from spine.log import EventLog
from spine.template import TemplateFileError
from spine.wiki.chatfile import (
    NONE,
    ChatFile,
    FrontMatterError,
    body_fingerprint,
    chat_file_body,
    chat_labels,
    chat_paths,
    find_chat_file,
    keep_ticks,
    load_chat_template,
    parse_front_matter,
    read_front_matter,
    render_chat_file,
    replace_body,
    scan_chats,
    set_author,
    struck,
)
from spine.wiki.topics import ChatRecord
from tests.enrich_helpers import put_enrichment
from tests.helpers import ingest_copy
from tests.wiki_helpers import CHAT_TEMPLATE

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
ING = "2026-06-06T00:00:00+00:00"
DOC = "perplexity:bfaa551494dd34aa5b7b9c4364d8f952"


def _chat(tmp_path, **kwargs):
    """The fixture chat's id, its events and a stored enrichment with topics ("ai/x",) unless
    `kwargs` say otherwise."""
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_copy(FIX / BASE, source="perplexity", log=log, now=ING)
    (doc,) = log.document_ids()
    events = log.events_for_document(doc)
    enrichment = put_enrichment(db, log, doc, **{"topics": ("ai/x",), **kwargs})
    log.close()
    return doc, events, enrichment


def _default():
    return CHAT_TEMPLATE


def _front_matter(**values) -> str:
    lines = [f"{key}: {value}" for key, value in values.items()]
    return "---\n" + "\n".join(lines) + "\n---\n\nbody\n"


GOOD = dict(chat_id='"perplexity:abc"', chat_date='"2026-07-14T09:12:00Z"',
            content_fingerprint='"fp"', topics='["ai/x"]')


def test_chat_path_uses_the_first_event_year_and_eight_chars(tmp_path):
    assert chat_paths("claude-chat:2a21698805195c577c94d3598c245269", "2025-12-31T23:00:00Z")[0] \
        == "chats/2025/claude-chat-2a216988.md"
    doc, events, enrichment = _chat(tmp_path)
    # The year comes from the smallest ts, wherever that event stands.
    events = [dataclasses.replace(events[0], ts="2026-01-02T00:00:00+00:00"),
              dataclasses.replace(events[1], ts="2024-12-31T23:59:59+00:00"),
              *events[2:]]
    cf = render_chat_file(enrichment, events, _default())
    assert cf.path == "chats/2024/perplexity-bfaa5514.md"


def test_chat_paths_grow_8_12_full(tmp_path):
    doc = "claude-chat:2a21698805195c577c94d3598c245269"
    assert chat_paths(doc, "2026-03-01T10:00:00Z") == (
        "chats/2026/claude-chat-2a216988.md",
        "chats/2026/claude-chat-2a2169880519.md",
        "chats/2026/claude-chat-2a21698805195c577c94d3598c245269.md")
    assert chat_paths(doc, "2026-03-01T10:00:00Z")[0] == "chats/2026/claude-chat-2a216988.md"
    # A short rest gives each name once.
    assert chat_paths("src:abc", "2026-03-01T10:00:00Z") == ("chats/2026/src-abc.md",)
    assert chat_paths("src:abcdefghij", "2026-03-01T10:00:00Z") == (
        "chats/2026/src-abcdefgh.md", "chats/2026/src-abcdefghij.md")
    with pytest.raises(ValueError):
        chat_paths("no-source", "2026-03-01T10:00:00Z")
    # A rendered chat file carries the longer names as its fallbacks.
    doc, events, enrichment = _chat(tmp_path)
    cf = render_chat_file(enrichment, events, _default())
    assert (cf.path, cf.fallbacks) == (
        "chats/2026/perplexity-bfaa5514.md",
        ("chats/2026/perplexity-bfaa551494dd.md",
         "chats/2026/perplexity-bfaa551494dd34aa5b7b9c4364d8f952.md"))


def test_rendered_file_roundtrips_through_read_front_matter(tmp_path):
    doc, events, enrichment = _chat(tmp_path, title="Chats exportieren – Übersicht")
    cf = render_chat_file(enrichment, events, CHAT_TEMPLATE)
    assert isinstance(cf, ChatFile)
    assert (cf.path, cf.chat_id, cf.content_fp) == (
        "chats/2026/perplexity-bfaa5514.md", doc, enrichment.content_fp)
    assert cf.text.startswith(
        "---\n"
        'type: "chat"\n'
        f'chat_id: "{DOC}"\n'
        'source: "perplexity"\n'
        'title: "Chats exportieren – Übersicht"\n'
        'chat_date: "2026-06-06T00:00:00+00:00"\n'
        'updated: "2026-06-06"\n'
        f'content_fingerprint: "{enrichment.content_fp}"\n'
        'tags: ["ai"]\n'
        'topics: ["ai/x"]\n'
        "---\n\n# Chats exportieren – Übersicht\n")
    fm = read_front_matter(cf.text)
    assert (fm["chat_id"], fm["content_fingerprint"], fm["topics"]) == (
        doc, enrichment.content_fp, ["ai/x"])
    assert (fm["type"], fm["source"], fm["chat_date"], fm["updated"], fm["tags"]) == (
        "chat", "perplexity", "2026-06-06T00:00:00+00:00", "2026-06-06", ["ai"])
    # A title with line breaks (JSON keeps U+2028 as is) stays on its front matter line.
    odd = dataclasses.replace(
        enrichment, result={**enrichment.result, "title": "a\nb c: ---\r\n---"})
    assert read_front_matter(render_chat_file(odd, events, _default()).text)["title"] \
        == "a\nb c: ---\r\n---"
    # DEL and the C1 controls, which a YAML reader (Thalamus) refuses raw, are escaped there, and
    # so are those of set_author's line; JSON reads them back the same.
    odd = dataclasses.replace(enrichment, result={**enrichment.result, "title": "a\x7fb\x85c\x9f"})
    text = set_author(render_chat_file(odd, events, _default()).text, "A\x80")
    front = text[:text.index("\n---\n", 4)]
    assert not re.search("[\x7f-\x9f]", front)
    assert 'title: "a\\u007fb\\u0085c\\u009f"' in front
    fm = read_front_matter(text)
    assert (fm["title"], fm["author"]) == ("a\x7fb\x85c\x9f", "A\x80")


def test_primary_topics_come_first(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    topics = [{"raw": "ai/b", "role": "secondary", "known": False},
              {"raw": "ai/a", "role": "primary", "known": True},
              {"raw": "homelab/c", "role": "secondary", "known": False},
              {"raw": "ai/d", "role": "primary", "known": False}]
    enrichment = dataclasses.replace(enrichment, result={**enrichment.result, "topics": topics})
    fm = read_front_matter(render_chat_file(enrichment, events, _default()).text)
    assert fm["topics"] == ["ai/a", "ai/d", "ai/b", "homelab/c"]
    assert chat_labels(enrichment) == fm["topics"]


def test_body_lines_and_empty_lists(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    fact = {"topic": "ai/x", "kind": "port", "key": "llama.cpp reranker", "value": "30009",
            "scope": "", "status": "confirmed", "origin": "observed"}
    result = {**enrichment.result,
              "decisions": [{"topic": "ai/x", "text": "Summaries live in git",
                             "supersedes": "Own database"},
                            {"topic": "ai/x", "text": "Second", "supersedes": None}],
              "rejected": [],
              "hard_facts": [fact, {**fact, "value": "30010", "scope": "mini",
                                    "status": "discussed", "origin": "user"}]}
    cf = render_chat_file(dataclasses.replace(enrichment, result=result), events, _default())
    body = cf.text.split("\n---\n\n", 1)[1]
    assert body == (
        "# T\n"
        "\n"
        "perplexity · 2026-06-06\n"
        "\n"
        "## Zusammenfassung\n"
        "\n"
        "Prose, 150-400 words, chronological within the chat.\n"
        "\n"
        "## Entscheidungen\n"
        "\n"
        "- `ai/x` Summaries live in git (~~Own database~~)\n"
        "- `ai/x` Second\n"
        "\n"
        "## Zustandsänderungen\n"
        "\n"
        "- `ai/x` ~~Knowledge Pages planned~~ → replaced by the wiki\n"
        "\n"
        "## Verworfen\n"
        "\n"
        "—\n"
        "\n"
        "## Offene Fragen\n"
        "\n"
        "- How stable is topic normalisation?\n"
        "\n"
        "## Harte Fakten\n"
        "\n"
        "- [ ] **ai/x llama.cpp reranker**: `30009` (port; confirmed; observed)\n"
        "- [ ] **ai/x llama.cpp reranker**: `30010` (port; mini; discussed; user)\n")


def test_yaml_style_hand_edits_are_read():
    fm = read_front_matter(
        "---\n"
        "type: chat\n"
        'chat_id: "perplexity:abc"\n'
        "title: Plain text\n"
        "chat_date: 2026-07-14\n"
        'content_fingerprint: "fp"\n'
        "tags: [ai, homelab]\n"
        "topics: [ai/x, homelab/y]\n"
        "---\n"
        "\n"
        "# Plain text\n")
    assert fm == {"type": "chat", "chat_id": "perplexity:abc", "title": "Plain text",
                  "chat_date": "2026-07-14", "content_fingerprint": "fp",
                  "tags": ["ai", "homelab"], "topics": ["ai/x", "homelab/y"]}
    # Raw labels are kept as written; they only have to normalise to a topic path.
    fm = read_front_matter(_front_matter(**{**GOOD, "topics": "[Homelab/Reverse_Proxy, ai/x]"}))
    assert fm["topics"] == ["Homelab/Reverse_Proxy", "ai/x"]
    assert read_front_matter(_front_matter(**{**GOOD, "topics": "[]"}))["topics"] == []
    # A topic path may be of any depth.
    fm = read_front_matter(_front_matter(**{**GOOD, "topics": "[ai/x, ai/a/b/c/d]"}))
    assert fm["topics"] == ["ai/x", "ai/a/b/c/d"]
    assert read_front_matter(_front_matter(**{**GOOD, "topics": "[ ]"}))["topics"] == []


def test_front_matter_errors():
    # A front matter destroyed by hand fails with a reason, never silently.
    with pytest.raises(FrontMatterError, match="no front matter"):
        read_front_matter("# Only a body\n")
    with pytest.raises(FrontMatterError, match="no front matter"):
        read_front_matter('---\nchat_id: "perplexity:abc"\n')       # never closed
    with pytest.raises(FrontMatterError, match="no front matter"):
        read_front_matter('\n---\nchat_id: "perplexity:abc"\n---\n')  # not at the top
    for key in ("chat_id", "chat_date", "content_fingerprint", "topics"):
        values = {k: v for k, v in GOOD.items() if k != key}
        with pytest.raises(FrontMatterError, match=f"{key}: missing"):
            read_front_matter(_front_matter(**values))
    with pytest.raises(FrontMatterError, match="ai/a/c[+][+]"):
        read_front_matter(_front_matter(**{**GOOD, "topics": '["ai/x", "ai/a/c++"]'}))
    with pytest.raises(FrontMatterError, match="'ai'"):
        read_front_matter(_front_matter(**{**GOOD, "topics": "[ai]"}))   # one segment
    for topics in ('"ai/x"', "[1, 2]", "ai/x"):
        with pytest.raises(FrontMatterError, match="topics: must be a list of strings"):
            read_front_matter(_front_matter(**{**GOOD, "topics": topics}))
    with pytest.raises(FrontMatterError, match="chat_date: must be a string"):
        read_front_matter(_front_matter(**{**GOOD, "chat_date": "2026"}))
    # The topic model counts days between chat dates: a date it cannot read makes the file
    # unreadable here, never a ValueError later.
    for chat_date in ('"yesterday"', '"2026-13-01"', '"2026-07"', '""'):
        with pytest.raises(FrontMatterError) as exc:
            read_front_matter(_front_matter(**{**GOOD, "chat_date": chat_date}))
        assert str(exc.value) == "chat_date: not an ISO date"
    assert read_front_matter(_front_matter(**{**GOOD, "chat_date": "2026-07-14"}))["chat_date"] \
        == "2026-07-14"
    with pytest.raises(FrontMatterError, match="line 3"):
        read_front_matter('---\nchat_id: "perplexity:abc"\n  - ai/x\n---\n')


def test_scan_lists_records_and_unreadable_files(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    repo = tmp_path / "wiki"
    cf = render_chat_file(enrichment, events, _default())
    (repo / cf.path).parent.mkdir(parents=True)
    (repo / cf.path).write_text(cf.text, encoding="utf-8")
    (repo / "chats/2026/broken.md").write_text("# no front matter\n", encoding="utf-8")
    (repo / "chats/2025").mkdir()
    (repo / "chats/2025/bad.md").write_bytes(b"---\nchat_id: \xff\n---\n")
    (repo / "chats/2026/notes.txt").write_text("not a chat file", encoding="utf-8")
    (repo / "notes").mkdir()
    (repo / "notes/x.md").write_text("# by hand\n", encoding="utf-8")
    records, unreadable = scan_chats(repo)
    assert records == [ChatRecord(chat_id=doc, path="chats/2026/perplexity-bfaa5514.md",
                                  title="T", chat_date=ING, labels=("ai/x",),
                                  content_fp=enrichment.content_fp,
                                  body_fp=body_fingerprint(cf.text))]
    assert [path for path, _ in unreadable] == ["chats/2025/bad.md", "chats/2026/broken.md"]
    assert "utf-8" in unreadable[0][1]
    assert "no front matter" in unreadable[1][1]


def test_scan_lists_a_file_with_a_bad_chat_date_as_unreadable(tmp_path):
    chats = tmp_path / "chats" / "2026"
    chats.mkdir(parents=True)
    (chats / "a.md").write_text(_front_matter(**{**GOOD, "chat_date": '"not a date"'}),
                                encoding="utf-8")
    (chats / "b.md").write_text(
        _front_matter(**{**GOOD, "chat_id": '"perplexity:b"'}), encoding="utf-8")
    records, unreadable = scan_chats(tmp_path)
    assert [record.path for record in records] == ["chats/2026/b.md"]
    assert unreadable == [("chats/2026/a.md", "chat_date: not an ISO date")]


def test_scan_never_returns_a_label_that_is_no_topic_path(tmp_path):
    # The topic model indexes labels by their path without the tag; a one-segment label must
    # make its file unreadable, never reach a record. A label that normalises to a topic path is
    # kept as written. A missing title is "".
    chats = tmp_path / "chats" / "2026"
    chats.mkdir(parents=True)
    (chats / "a.md").write_text(_front_matter(**{**GOOD, "topics": "[ai]"}), encoding="utf-8")
    b = _front_matter(**{**GOOD, "topics": "[Homelab/Reverse_Proxy]"})
    (chats / "b.md").write_text(b, encoding="utf-8")
    (chats / "c.md").mkdir()       # an OSError: listed without the machine path in its reason
    records, unreadable = scan_chats(tmp_path)
    assert records == [ChatRecord(chat_id="perplexity:abc", path="chats/2026/b.md", title="",
                                  chat_date="2026-07-14T09:12:00Z",
                                  labels=("Homelab/Reverse_Proxy",), content_fp="fp",
                                  body_fp=body_fingerprint(b))]
    assert [path for path, _ in unreadable] == ["chats/2026/a.md", "chats/2026/c.md"]
    assert "'ai'" in unreadable[0][1]
    assert unreadable[1][1] == "Is a directory"
    assert scan_chats(tmp_path / "nothing-here") == ([], [])


def test_scan_skips_readme_files(tmp_path):
    # A README.md below chats/ (a year's list of chats) is no chat file: neither a record nor
    # unreadable.
    chats = tmp_path / "chats" / "2026"
    chats.mkdir(parents=True)
    (tmp_path / "chats" / "README.md").write_text("# Chats\n", encoding="utf-8")
    (chats / "README.md").write_text("# 2026\n\n- [a](a.md)\n", encoding="utf-8")
    (chats / "a.md").write_text(_front_matter(**GOOD), encoding="utf-8")
    records, unreadable = scan_chats(tmp_path)
    assert [record.path for record in records] == ["chats/2026/a.md"]
    assert unreadable == []


def test_records_carry_the_content_fingerprint(tmp_path):
    chats = tmp_path / "chats" / "2026"
    chats.mkdir(parents=True)
    (chats / "a.md").write_text(_front_matter(**GOOD), encoding="utf-8")
    (chats / "b.md").write_text(_front_matter(**{**GOOD, "chat_id": '"perplexity:b"',
                                                 "content_fingerprint": '"other-fp"'}),
                                encoding="utf-8")
    records, _ = scan_chats(tmp_path)
    assert [(record.path, record.content_fp) for record in records] == [
        ("chats/2026/a.md", "fp"), ("chats/2026/b.md", "other-fp")]


def test_scan_chats_sets_body_fp(tmp_path):
    chats = tmp_path / "chats" / "2026"
    chats.mkdir(parents=True)
    (chats / "a.md").write_text(_front_matter(**GOOD), encoding="utf-8")
    (chats / "b.md").write_bytes(_front_matter(**{**GOOD, "chat_id": '"perplexity:b"'})
                                 .replace("body", "other body").encode("utf-8"))
    records, _ = scan_chats(tmp_path)
    assert [record.body_fp for record in records] == [
        body_fingerprint((chats / name).read_text(encoding="utf-8")) for name in ("a.md", "b.md")]
    assert records[0].body_fp != records[1].body_fp


def test_parse_front_matter_has_no_chat_checks():
    # The reading a page shares with a chat file: no chat keys required.
    assert parse_front_matter('---\ntype: "topic"\n---\n') == {"type": "topic"}
    assert parse_front_matter("---\ntitle: Plain\nsee: [a, b]\n# note\n\n---\nbody\n") == {
        "title": "Plain", "see": ["a", "b"]}
    with pytest.raises(FrontMatterError, match="no front matter"):
        parse_front_matter("# Only a body\n")
    with pytest.raises(FrontMatterError, match="line 2"):
        parse_front_matter("---\n- x\n---\n")
    # read_front_matter still checks the chat keys.
    with pytest.raises(FrontMatterError, match="chat_id: missing"):
        read_front_matter('---\ntype: "topic"\n---\n')


def test_chat_template_errors(tmp_path):
    path = tmp_path / "chat.md"
    path.write_text("$summary $foo $bar\n", encoding="utf-8")
    allowed = ("$title, $source, $chat_date, $summary, $decisions, $state_changes, $rejected, "
               "$open_questions, $hard_facts")
    with pytest.raises(TemplateFileError, match=re.escape(
            f"{path}: unknown placeholder(s): $bar, $foo; allowed: {allowed}")):
        load_chat_template(path)
    path.write_text("# $title\n\n$decisions\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(f"{path}: $summary is missing")):
        load_chat_template(path)
    path.write_text("$summary costs $ 5\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(
            f"{path}: invalid placeholder (use $summary, $title, …; $$ for a literal $)")):
        load_chat_template(path)
    # ${name}, $$ and braces are fine; the text comes back as written.
    path.write_text("${summary} costs $$5 {x}\n", encoding="utf-8")
    assert load_chat_template(path) == "${summary} costs $$5 {x}\n"


def test_custom_template_is_used(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    path = tmp_path / "mine.md"
    path.write_text("$title|$source|$chat_date|$summary|$open_questions|$$\n", encoding="utf-8")
    cf = render_chat_file(enrichment, events, load_chat_template(path))
    assert cf.text.endswith(
        "\n---\n\nT|perplexity|2026-06-06|Prose, 150-400 words, chronological within the chat."
        "|- How stable is topic normalisation?|$\n")
    assert read_front_matter(cf.text)["chat_id"] == doc


def test_records_without_a_topic_have_no_topic_prefix(tmp_path):
    doc, events, enrichment = _chat(tmp_path, topics=())     # every record's topic is ""
    cf = render_chat_file(enrichment, events, _default())
    assert read_front_matter(cf.text)["topics"] == []
    assert "``" not in cf.text
    for line in ("- Summaries live in git, no own database\n",
                 "- ~~Knowledge Pages planned~~ → replaced by the wiki\n",
                 "- ~~Trust level 2~~: violates never-better-than-source\n",
                 "- [ ] **llama.cpp reranker**: `30009` (port; mini; confirmed; observed)\n"):
        assert line in cf.text


def test_list_items_stay_one_line(tmp_path):
    doc, events, enrichment = _chat(tmp_path)
    result = {**enrichment.result,
              "decisions": [{"topic": "ai/x", "text": "Summaries live\n  in git\t\tnow\n",
                             "supersedes": "Own\r\ndatabase"},
                            {"topic": "ai/x", "text": "Kept", "supersedes": " \n "}],
              "state_changes": [{"topic": "ai/x", "before": "a\nb", "after": "c\n\nd"}],
              "rejected": [{"topic": "ai/x", "option": "x\ny", "reason": "because\nof z"}],
              "open_questions": ["Why\nnot?"],
              "hard_facts": [{"topic": "ai/x", "kind": "command", "key": "run\nit",
                              "value": "a`b\n  c", "scope": "\n", "status": "confirmed",
                              "origin": "user"}]}
    cf = render_chat_file(dataclasses.replace(enrichment, result=result), events, _default())
    for line in ("\n- `ai/x` Summaries live in git now (~~Own database~~)\n- `ai/x` Kept\n",
                 "\n- `ai/x` ~~a b~~ → c d\n",
                 "\n- `ai/x` ~~x y~~: because of z\n",
                 "\n- Why not?\n",
                 # Backticks inside a value stay as they are; a blank scope is dropped.
                 "\n- [ ] **ai/x run it**: `a`b c` (command; confirmed; user)\n"):
        assert line in cf.text


# Thalamus' fact reader, the contract of a hard fact's line: copied from
# knowledge-proxy src/thalamus/sources/wiki/page.py (_FACT). The bold text is the key.
THALAMUS_FACT = re.compile(r"\s*[-*]\s+(?:\[[ xX]\]\s+)?\*\*(.+?)\*\*\s*:?\s*(.*)$")


@pytest.mark.parametrize("key, read", [
    ("port", "ai/x port"),
    ("a**b", "ai/x a&#42;&#42;b"),
    ("k*", "ai/x k&#42;"),
    ("*k", "ai/x &#42;k"),
])
def test_a_hard_fact_reads_as_one_fact_in_thalamus(tmp_path, key, read):
    # A `*` of the key would end or open the bold text early ("a**b" read as the key "ai/x a");
    # it is written as the entity &#42;, which Markdown shows as `*`. (`\*` is not enough: a key
    # ending in `*` gives `\***`, whose first two stars close the bold text.)
    doc, events, enrichment = _chat(tmp_path)
    fact = {"topic": "ai/x", "kind": "port", "key": key, "value": "1", "scope": "",
            "status": "confirmed", "origin": "user"}
    result = {**enrichment.result, "hard_facts": [fact]}
    text = render_chat_file(dataclasses.replace(enrichment, result=result), events,
                            _default()).text
    [line] = [line for line in text.splitlines() if line.startswith("- [ ] ")]
    assert THALAMUS_FACT.match(line).groups() == (read, "`1` (port; confirmed; user)")
    # A tick and its note survive the file written anew.
    old = _file(line.replace("- [ ] ", "- [x] ", 1) + " stimmt\n")
    assert keep_ticks(_file(line + "\n"), old) == old


def test_empty_struck_through_fields_render_a_dash(tmp_path):
    # `~~~~` would open a code fence in CommonMark (at the line start: without a topic) and
    # swallow the rest of the file; an empty field is `—`, not struck through.
    doc, events, enrichment = _chat(tmp_path)
    for topic, prefix in (("ai/x", "- `ai/x` "), ("", "- ")):
        result = {**enrichment.result,
                  "state_changes": [{"topic": topic, "before": " \n", "after": "now"}],
                  "rejected": [{"topic": topic, "option": "", "reason": "never offered"}]}
        cf = render_chat_file(dataclasses.replace(enrichment, result=result), events, _default())
        assert "~~~~" not in cf.text
        assert f"\n{prefix}— → now\n" in cf.text
        assert f"\n{prefix}—: never offered\n" in cf.text


def test_struck_takes_its_text_on_one_line():
    # A page's rejected option comes from its page data as written, newlines and all.
    assert struck(" Kubernetes \n auf  dem Mini ") == "~~Kubernetes auf dem Mini~~"
    assert struck(" \n ") == struck("") == NONE == "—"


def test_title_heading_stays_one_line(tmp_path):
    # The body's `# $title` takes the title on one line; the front matter keeps it verbatim.
    doc, events, enrichment = _chat(tmp_path, title="Two\nlines \r\n  here")
    cf = render_chat_file(enrichment, events, _default())
    assert "\n---\n\n# Two lines here\n\nperplexity · 2026-06-06\n" in cf.text
    assert read_front_matter(cf.text)["title"] == "Two\nlines \r\n  here"


def test_scan_keeps_the_first_file_of_a_chat_id(tmp_path):
    chats = tmp_path / "chats"
    for path, title in (("2025/a.md", '"First"'), ("2026/b.md", '"Copy"'),
                        ("2026/c.md", '"Another copy"')):
        (chats / path).parent.mkdir(parents=True, exist_ok=True)
        (chats / path).write_text(_front_matter(**GOOD, title=title), encoding="utf-8")
    (chats / "2024").mkdir()
    (chats / "2024/broken.md").write_text("---\nchat_id: \"perplexity:abc\"\n---\n",
                                          encoding="utf-8")     # unreadable: claims nothing
    records, unreadable = scan_chats(tmp_path)
    assert [(r.path, r.title) for r in records] == [("chats/2025/a.md", "First")]
    assert unreadable[1:] == [("chats/2026/b.md", "duplicate chat_id of chats/2025/a.md"),
                              ("chats/2026/c.md", "duplicate chat_id of chats/2025/a.md")]
    assert unreadable[0][0] == "chats/2024/broken.md"


TS = "2026-06-06T00:00:00+00:00"


def test_find_chat_file_by_name_and_chat_id(tmp_path):
    short, longer, full = chat_paths(DOC, TS)
    assert find_chat_file(tmp_path, DOC, TS) is None                  # no file at all
    (tmp_path / short).parent.mkdir(parents=True)
    (tmp_path / short).write_text(
        _front_matter(**{**GOOD, "chat_id": '"perplexity:other"'}), encoding="utf-8")
    assert find_chat_file(tmp_path, DOC, TS) is None                  # another chat's only
    # The chat's file under the 12-character name; read as bytes, so CRLF stays.
    own = _front_matter(**{**GOOD, "chat_id": f'"{DOC}"'}).replace("\n", "\r\n")
    (tmp_path / longer).write_bytes(own.encode("utf-8"))
    assert find_chat_file(tmp_path, DOC, TS) == (longer, own)
    # The names are tried in order: the first file of the chat wins.
    (tmp_path / full).write_bytes(own.encode("utf-8") + b"later\r\n")
    assert find_chat_file(tmp_path, DOC, TS) == (longer, own)
    (tmp_path / longer).unlink()
    assert find_chat_file(tmp_path, DOC, TS) == (full, own + "later\r\n")
    # Another year folder holds none of the chat's names.
    assert find_chat_file(tmp_path, DOC, "2025-12-31T00:00:00+00:00") is None


def test_find_chat_file_raises_on_an_unreadable_name(tmp_path):
    """An unreadable file under an earlier name may be the chat's own: it raises before the
    chat's file under a later name is found (as WikiSink.upsert does)."""
    short, longer, _ = chat_paths(DOC, TS)
    (tmp_path / longer).parent.mkdir(parents=True)
    (tmp_path / longer).write_text(_front_matter(**{**GOOD, "chat_id": f'"{DOC}"'}),
                                   encoding="utf-8")
    (tmp_path / short).write_text("no front matter here\n", encoding="utf-8")
    with pytest.raises(FrontMatterError, match="no front matter"):
        find_chat_file(tmp_path, DOC, TS)
    (tmp_path / short).write_bytes(b"---\nchat_id: \xff\n---\n")
    with pytest.raises(UnicodeDecodeError):
        find_chat_file(tmp_path, DOC, TS)
    (tmp_path / short).unlink()
    (tmp_path / short).mkdir()
    with pytest.raises(OSError):
        find_chat_file(tmp_path, DOC, TS)


def test_set_author_adds_or_replaces_and_keeps_bytes():
    # A hand-edited file with CRLF line ends: the line is added before the closing `---`, with
    # the front matter's line end; an `author:` in the body is not the front matter's.
    crlf = ('---\r\ntype: "chat"\r\n# a comment\r\ntopics: [ai/x]  \r\n---\r\n\r\n'
            "author: not this\r\n---\r\n")
    added = set_author(crlf, "Ada Example")
    assert added == crlf.replace("topics: [ai/x]  \r\n---\r\n",
                                 'topics: [ai/x]  \r\nauthor: "Ada Example"\r\n---\r\n', 1)
    assert parse_front_matter(added)["author"] == "Ada Example"
    assert set_author(added, "Ada Example") == added                  # idempotent
    assert set_author(added, "Zoë") == added.replace('"Ada Example"', '"Zoë"')
    # An existing line (YAML-style too) is replaced where it stands, every one of them.
    lf = "---\nauthor: Someone Else\ntopics: []\nauthor: \"x\"\n---\n\nbody\n"
    assert set_author(lf, "Ada") == '---\nauthor: "Ada"\ntopics: []\nauthor: "Ada"\n---\n\nbody\n'
    assert set_author("---\ntopics: []\n---\n", "Ada") == '---\ntopics: []\nauthor: "Ada"\n---\n'
    for broken in ("author: x\n\nbody\n", "---\ntopics: []\n"):
        with pytest.raises(FrontMatterError, match="^no front matter"):
            set_author(broken, "Ada")
    with pytest.raises(FrontMatterError, match="^line 2: 'not key value' is not key: value$"):
        set_author("---\nnot key value\n---\n", "Ada")


def test_author_must_be_a_string():
    for author in ("5", "null", '["Ada"]'):
        with pytest.raises(FrontMatterError, match="^author: must be a string$"):
            read_front_matter(_front_matter(**{**GOOD, "author": author}))
    assert read_front_matter(_front_matter(**{**GOOD, "author": '"Ada"'}))["author"] == "Ada"
    assert read_front_matter(_front_matter(**{**GOOD, "author": "Ada Example"}))["author"] \
        == "Ada Example"
    assert "author" not in read_front_matter(_front_matter(**GOOD))


# --- the body of a chat file: what a summary sink sends ---

def test_chat_file_body_is_the_text_after_the_front_matter_normalised():
    text = '---\r\nchat_id: "x:1"\r\n---\r\n\r\n# Titel\r\n\r\nText  \r\n\r\n'
    assert chat_file_body(text) == "# Titel\n\nText\n"


def test_chat_file_body_refuses_a_file_without_front_matter():
    with pytest.raises(FrontMatterError):
        chat_file_body("# no front matter\n")


def test_body_fingerprint_ignores_front_matter_and_line_ends():
    """The fingerprint a page keeps of a source: of its body (chat_file_body), so other labels,
    an author line or CRLF line ends change nothing; one changed word does."""
    lf = (_front_matter(**GOOD).replace("body\n", "") + "# Titel\n\nDer Text der Chat-Datei.\n")
    other = _front_matter(**{**GOOD, "topics": '["ai/y", "web/z"]', "author": '"Ada"'})
    crlf = (other.replace("body\n", "") + "# Titel\n\nDer Text der Chat-Datei.  \n\n").replace(
        "\n", "\r\n")
    assert body_fingerprint(lf) == body_fingerprint(crlf)
    assert re.fullmatch(r"[0-9a-f]{64}", body_fingerprint(lf))
    assert body_fingerprint(lf.replace("Text", "Wort")) != body_fingerprint(lf)


def test_replace_body_keeps_front_matter_and_lf():
    text = "---\nchat_id: \"c:1\"\n---\n\n# Alt\n\nalter Text\n"
    new = replace_body(text, "# Neu\r\n\r\nÄnderung über ein Textfeld\r\n")
    assert new == "---\nchat_id: \"c:1\"\n---\n\n# Neu\n\nÄnderung über ein Textfeld\n"


def test_replace_body_keeps_crlf_file_crlf():
    text = "---\r\nchat_id: \"c:1\"\r\n---\r\n\r\n# Alt\r\n"
    assert replace_body(text, "# Neu\nzwei") == (
        "---\r\nchat_id: \"c:1\"\r\n---\r\n\r\n# Neu\r\nzwei\r\n")


def test_replace_body_refuses_empty_and_missing_front_matter():
    with pytest.raises(ValueError, match="empty body"):
        replace_body("---\nchat_id: \"c:1\"\n---\n\nx\n", " \r\n ")
    with pytest.raises(FrontMatterError):
        replace_body("# kein Front Matter\n", "x")


def test_replace_body_of_its_own_body_gives_the_rendered_file_back(tmp_path):
    """A rendered chat file whose body is replaced by its own body (chat_file_body) stays byte
    for byte the same: the blank line after the front matter is render_chat_file's."""
    _, events, e = _chat(tmp_path)
    rendered = render_chat_file(e, events, _default())
    assert replace_body(rendered.text, chat_file_body(rendered.text)) == rendered.text


def _file(body: str, front: str = 'chat_id: "c:1"\n') -> str:
    """A file with the front matter lines `front` and the body `body`."""
    return f"---\n{front}---\n\n{body}"


def test_ticked_fact_with_note_keeps_tick_and_note():
    old = _file("## Fakten\n\n"
                "- [x] **homelab/x port**: `30009` (port; mini; confirmed; observed) stimmt\n")
    new = _file("## Fakten\n\n"
                "- [ ] **homelab/x port**: `30009` (port; mini; discussed; observed)\n")
    assert keep_ticks(new, old) == _file(
        "## Fakten\n\n"
        "- [x] **homelab/x port**: `30009` (port; mini; discussed; observed) stimmt\n")


def test_changed_value_loses_the_tick():
    old = _file("- [x] **homelab/x port**: `30009` (port; mini; confirmed; observed) stimmt\n")
    new = _file("- [ ] **homelab/x port**: `30010` (port; mini; confirmed; observed)\n")
    assert keep_ticks(new, old) == new


def test_tick_variants():
    """`[X]`, an old file with CRLF, a scope with parentheses, a fact without a
    topic and a new status at the same value keep tick and note; an old line not ticked sets
    nothing, a ticked one of another topic neither, and the front matter stays as it is."""
    old = ("---\r\nchat_id: \"c:1\"\r\n---\r\n\r\n"
           "- [X] **ai/a port**: `1` (port; mini (test); confirmed; observed) (siehe a)\r\n"
           "- [x] **key**: `v (2)` (path; confirmed; user)\r\n"
           "- [ ] **ai/c port**: `3` (port; confirmed; observed) offen\r\n"
           "- [x] **ai/other port**: `4` (port; confirmed; observed) fremd\r\n")
    new = _file("- [ ] **ai/a port**: `1` (port; mini (test); discussed; observed)\n"
                "- [ ] **key**: `v (2)` (path; confirmed; user)\n"
                "- [ ] **ai/c port**: `3` (port; confirmed; observed)\n"
                "- [ ] **ai/d port**: `4` (port; confirmed; observed)\n",
                front='chat_id: "c:1"\ntitle: "- [ ] **key**: `v (2)` (path; confirmed; user)"\n')
    assert keep_ticks(new, old) == _file(
        "- [x] **ai/a port**: `1` (port; mini (test); discussed; observed) (siehe a)\n"
        "- [x] **key**: `v (2)` (path; confirmed; user)\n"
        "- [ ] **ai/c port**: `3` (port; confirmed; observed)\n"
        "- [ ] **ai/d port**: `4` (port; confirmed; observed)\n",
        front='chat_id: "c:1"\ntitle: "- [ ] **key**: `v (2)` (path; confirmed; user)"\n')


def test_a_scope_with_an_unbalanced_paren_keeps_only_the_note():
    """The group a ticked line ends in is found by its last field, the origin: a scope with a
    `)` or a `(` of its own does not glue part of the group onto the note, and a note written
    right after the group, without a space, is kept too."""
    old = _file("- [x] **k**: `v` (port; a); confirmed; observed) stimmt\n"
                "- [x] **j**: `w` (port; (b; confirmed; user) auch\n"
                "- [x] **i**: `x` (port; confirmed; assistant)direkt\n"
                "- [x] **h**: `y` (port; mini (sys; user); confirmed; observed) passt\n")
    new = _file("- [ ] **k**: `v` (port; mini; confirmed; observed)\n"
                "- [ ] **j**: `w` (port; mini; confirmed; user)\n"
                "- [ ] **i**: `x` (port; mini; discussed; assistant)\n"
                "- [ ] **h**: `y` (port; mini; confirmed; observed)\n")
    assert keep_ticks(new, old) == _file(
        "- [x] **k**: `v` (port; mini; confirmed; observed) stimmt\n"
        "- [x] **j**: `w` (port; mini; confirmed; user) auch\n"
        "- [x] **i**: `x` (port; mini; discussed; assistant)direkt\n"
        "- [x] **h**: `y` (port; mini; confirmed; observed) passt\n")


@pytest.mark.parametrize("old, new, kept", [
    # a ticked group changed by hand, without `; <status>; <origin>)`: it ends where its
    # parentheses balance, so the note is what follows
    ("- [x] **k**: `v` (port; mini; ok) (a) stimmt",
     "- [ ] **k**: `v` (port; mini; confirmed; observed)",
     "- [x] **k**: `v` (port; mini; confirmed; observed) (a) stimmt"),
    ("- [x] **k**: `v` (port; (mini); ok)stimmt", "- [ ] **k**: `v` (port; confirmed; observed)",
     "- [x] **k**: `v` (port; confirmed; observed)stimmt"),
    # a ticked group that never closes gives no tick
    ("- [x] **k**: `v` (port; mini stimmt", "- [ ] **k**: `v` (port; confirmed; observed)", None),
    # a new line that ends in no group, has no space before it or never opens it is no fact
    ("- [x] **k**: `v` stimmt", "- [ ] **k**: `v`", None),
    ("- [x] **k**: `v`(port; confirmed; observed) stimmt",
     "- [ ] **k**: `v`(port; confirmed; observed)", None),
    ("- [x] **k**: `v` port; confirmed; observed) stimmt",
     "- [ ] **k**: `v` port; confirmed; observed)", None),
    # a new line that goes on after its group, or whose group has no space before it, is no
    # fact even where an old ticked line's group would match its head
    ("- [x] **k**: `v` (port; confirmed; observed) stimmt", "- [ ] **k**: `v` x", None),
    ("- [x] **k**: `v (port; confirmed; observed) stimmt",
     "- [ ] **k**: `v`(port; confirmed; observed)", None),
], ids=["group_without_end", "group_with_parens_without_end", "group_never_closes", "no_group",
        "no_space_before_group", "group_never_opens", "text_after_group",
        "no_space_before_group_head_matches"])
def test_ticks_of_lines_changed_by_hand(old, new, kept):
    """Lines edited by hand: a ticked fact keeps tick and note where its group can still be
    told apart, and nothing is ticked where it cannot."""
    assert keep_ticks(_file(new + "\n"), _file(old + "\n")) == _file((kept or new) + "\n")


def test_the_first_ticked_line_gives_the_note_and_both_need_front_matter():
    old = _file("- [x] **k**: `v` (port; confirmed; observed) eins\n"
                "- [x] **k**: `v` (port; confirmed; observed) zwei\n")
    new = _file("- [ ] **k**: `v` (port; confirmed; observed)\n")
    assert keep_ticks(new, old) == _file("- [x] **k**: `v` (port; confirmed; observed) eins\n")
    with pytest.raises(FrontMatterError):
        keep_ticks("- [ ] **k**: `v` (port; confirmed; observed)\n", old)
    with pytest.raises(FrontMatterError):
        keep_ticks(new, "- [x] **k**: `v` (port; confirmed; observed)\n")
