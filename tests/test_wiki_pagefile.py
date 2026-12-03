import dataclasses
import json
import re
import tomllib

import pytest

from spine.template import TemplateFileError
from spine.wiki.forges.gitlab import gitlab_slug
from spine.wiki.chatfile import parse_front_matter
from spine.wiki.pagefile import (
    CITE,
    SCHEMA_MD,
    Conflict,
    Dated,
    Link,
    PageContent,
    PageContext,
    PageData,
    PageDataError,
    Rejection,
    Section,
    Statement,
    content_chars,
    data_path,
    dump_page_data,
    is_date,
    load_page_template,
    page_path,
    page_template_findings,
    render_wiki_schema,
    parse_page_data,
    path_of,
    ref_of,
    render_page,
    slug,
    template_headings,
    validate_page,
)
from spine.wiki.topics import ChatRecord
from tests.wiki_helpers import PAGE_TEMPLATE

WHERE = "_meta/pages/ai/hermes-agent.json"


def _record(ref: str, day: str, title: str = "") -> ChatRecord:
    return ChatRecord(chat_id=f"hermes:{ref[5:]}", path=path_of(ref), title=title,
                      chat_date=f"{day}T10:00:00Z", labels=("ai/hermes-agent",),
                      content_fp=f"fp-{ref[5:]}")


A = _record("2026/a", "2026-08-31", "Hindsight Memory")
B = _record("2026/b", "2026-09-06", "Update")
CHATS = {"2026/a": A, "2026/b": B}

CONTENT = PageContent(
    title="Hermes Agent",
    description="Der Agent auf dem Mini.",
    overview="Hermes läuft auf dem Mini [2026/a] [2026/b].",
    state=(Statement("Läuft als Container", ("2026/a",)),),
    sections=(Section("Betrieb", "Docker Compose [2026/b]."),),
    decisions=(Dated("2026-07-14", "Compose statt Kubernetes", ("2026/a",)),),
    rejected=(Rejection("Kubernetes", "zu schwer", ("2026/a",)),),
    history=(Dated("2026-08-31", "Umzug auf den Mini", ("2026/a",)),
             Dated("2026-09-06", "Update auf 0.9", ("2026/b",))),
)


def _data(topic="ai/hermes-agent", content=CONTENT, **kwargs) -> PageData:
    fields = dict(topic=topic, content=content, sources={"2026/a": "fp-a", "2026/b": "fp-b"},
                  regenerated="2026-11-13", reason="new", since_regen=3)
    return PageData(**{**fields, **kwargs})


def _ctx(**kwargs) -> PageContext:
    fields = dict(status="topic", parent=None, see_also=(), related=(), subtopics=(),
                  chats=CHATS)
    return PageContext(**{**fields, **kwargs})


def _template() -> str:
    return PAGE_TEMPLATE


def _body(text: str) -> str:
    return text.split("\n---\n", 1)[1]


def test_paths_and_refs():
    assert ref_of("chats/2026/hermes-c80d2500.md") == "2026/hermes-c80d2500"
    assert path_of("2026/hermes-c80d2500") == "chats/2026/hermes-c80d2500.md"
    assert page_path("ai/hermes-agent") == "pages/ai/hermes-agent.md"
    assert data_path("ai/x/y") == "_meta/pages/ai/x/y.json"
    for path in ("notes/x.md", "chats/2026/sub/x.md", "chats/2026/X.md", "chats/2026/x.txt"):
        with pytest.raises(ValueError, match="not a chat file"):
            ref_of(path)
    assert CITE.findall("a [2026/a] b [2026/x-1][x] [26/a]") == ["2026/a", "2026/x-1"]


def test_empty_content_and_content_chars():
    empty = PageContent.empty("ai/hermes-agent/long-term-memory")
    assert empty == PageContent("Long Term Memory", "", "", (), (), (), (), ())
    assert content_chars(empty) == len("Long Term Memory")
    small = PageContent("ab", "c", "de", (Statement("fgh", ("2026/a",)),), (Section("i", "jk"),),
                        (Dated("2026-01-02", "l", ("2026/a",)),),
                        (Rejection("m", "no", ("2026/a",)),), ())
    # every text field counts, the source refs do not
    assert content_chars(small) == 2 + 1 + 2 + 3 + 1 + 2 + 10 + 1 + 1 + 2


def test_page_data_roundtrip():
    data = _data(split_checked=12, split_on="2026-11-12", split_into=("ai/hermes-agent/memory",))
    text = dump_page_data(data)
    assert text.startswith('{\n "topic": "ai/hermes-agent",\n "content": {\n  "title": ')
    assert text.endswith("}\n") and not text.endswith("\n\n")
    assert "läuft" in text
    parsed = json.loads(text)
    assert list(parsed) == ["topic", "content", "sources", "regenerated", "reason",
                            "since_regen", "split_checked", "split_on", "split_into"]
    assert list(parsed["content"]) == ["title", "description", "overview", "state", "sections",
                                       "decisions", "rejected", "history", "conflicts"]
    assert parsed["content"]["history"][0] == {
        "date": "2026-08-31", "text": "Umzug auf den Mini", "sources": ["2026/a"]}
    assert parsed["sources"] == {"2026/a": "fp-a", "2026/b": "fp-b"}
    assert parse_page_data(text, WHERE) == data
    plain = _data(content=PageContent.empty("ai/hermes-agent"), sources={})
    assert parse_page_data(dump_page_data(plain), WHERE) == plain


PORTS = "@homelab/ports.md"
CONFLICT = Conflict("Port von Hindsight", (Statement("Hindsight läuft auf Port 8888.", (PORTS,)),
                                           Statement("Hindsight nutzt Port 8889", ("2026/b",))))


def test_page_refs_and_conflicts_in_page_data():
    assert CITE.findall("a [@homelab/ports.md] b [2026/a][@x%20y.md] [@] [@a b]") == [
        "@homelab/ports.md", "2026/a", "@x%20y.md"]
    content = dataclasses.replace(
        CONTENT, state=(Statement("Hindsight läuft auf Port 8888.", (PORTS, "2026/a")),),
        conflicts=(CONFLICT,))
    data = _data(content=content, sources={"2026/a": "fp-a", "2026/b": "fp-b", PORTS: "fp-p"})
    text = dump_page_data(data)
    assert json.loads(text)["content"]["conflicts"] == [{
        "subject": "Port von Hindsight",
        "claims": [{"text": "Hindsight läuft auf Port 8888.", "sources": [PORTS]},
                   {"text": "Hindsight nutzt Port 8889", "sources": ["2026/b"]}]}]
    assert parse_page_data(text, WHERE) == data
    # A page data file from before contradictions reads with none.
    raw = json.loads(dump_page_data(_data()))
    del raw["content"]["conflicts"]
    assert parse_page_data(json.dumps(raw), WHERE) == _data()
    assert _data().content.conflicts == ()
    # A topic of one segment (a tag with human pages) is a topic of page data too.
    tag = _data(topic="homelab", content=PageContent.empty("homelab"), sources={PORTS: "fp-p"})
    assert parse_page_data(dump_page_data(tag), WHERE) == tag


def test_content_chars_counts_conflicts():
    small = PageContent("ab", "", "", (), (), (), (), (),
                        (Conflict("cd", (Statement("e", (PORTS,)), Statement("fg", ("2026/a",)))),))
    assert content_chars(small) == 2 + 2 + 1 + 2


def _broken(change) -> str:
    raw = json.loads(dump_page_data(_data()))
    change(raw)
    return json.dumps(raw)


@pytest.mark.parametrize("text, problem", [
    ("{", "not valid JSON"),
    ("[]", "a JSON object"),
    (_broken(lambda raw: raw.pop("reason")), "reason"),
    (_broken(lambda raw: raw.update(extra=1)), "extra"),
    (_broken(lambda raw: raw["sources"].update(x="fp")), "'x'"),
    (_broken(lambda raw: raw["content"]["state"][0].update(sources=["x"])), "'x'"),
    (_broken(lambda raw: raw["content"]["history"][1].update(date="2026-13-01")), "2026-13-01"),
    (_broken(lambda raw: raw.update(regenerated="20261113")), "20261113"),
    (_broken(lambda raw: raw.update(since_regen=True)), "since_regen"),
    (_broken(lambda raw: raw.update(topic="AI Hermes")), "topic"),
    (_broken(lambda raw: raw["content"].update(title=None)), "title"),
    (_broken(lambda raw: raw["content"]["sections"][0].pop("text")), "sections[0]"),
    (_broken(lambda raw: raw["sources"].update({"@": "fp"})), "'@'"),
    (_broken(lambda raw: raw["sources"].update({"@a b.md": "fp"})), "'@a b.md'"),
    (_broken(lambda raw: raw["content"]["state"][0].update(sources=["@"])), "'@'"),
    (_broken(lambda raw: raw.update(topic="Homelab")), "topic"),
    (_broken(lambda raw: raw.update(split_into=["homelab"])), "split_into[0]"),
    (_broken(lambda raw: raw["content"].update(conflicts={})), "content.conflicts"),
    (_broken(lambda raw: raw["content"].update(conflicts=[{"subject": "s"}])),
     "content.conflicts[0].claims: missing"),
    (_broken(lambda raw: raw["content"].update(
        conflicts=[{"subject": "s", "claims": [{"text": "t", "sources": ["x"]}]}])),
     "content.conflicts[0].claims[0].sources[0]: 'x'"),
])
def test_page_data_errors_name_the_file(text, problem):
    with pytest.raises(PageDataError) as caught:
        parse_page_data(text, WHERE)
    message = str(caught.value)
    assert message.startswith(f"{WHERE}: ")
    assert problem in message


def test_render_front_matter_and_template_order():
    text = render_page(_data(), _ctx(), _template())
    front = parse_front_matter(text)
    assert list(front.items()) == [
        ("author", "spine"), ("topic_id", "ai/hermes-agent"), ("title", "Hermes Agent"),
        ("description", "Der Agent auf dem Mini."), ("tags", ["ai"]), ("parent", None),
        ("status", "active"), ("updated", "2026-09-06"), ("synthesized", True), ("sources", 2),
        ("sources_since_regen", 3), ("regenerated", "2026-11-13"), ("regen_reason", "new")]
    assert text.startswith('---\nauthor: "spine"\ntopic_id: "ai/hermes-agent"\n')
    assert "type" not in front
    body = _body(text)
    assert body.startswith("\n# Hermes Agent\n\nHermes läuft auf dem Mini (")
    assert "\n\n2 Chats · 2026-08-31 – 2026-09-06\n\n" in body
    order = [body.index(f"\n## {heading}\n") for heading in (
        "Aktueller Stand", "Betrieb", "Unterthemen", "Entscheidungen", "Verworfen", "Verlauf",
        "Quellen")]
    assert order == sorted(order)
    assert "## Betrieb\n\nDocker Compose ([2026-09-06](../../chats/2026/b.md)).\n" in body
    assert "\n- 2026-07-14 Compose statt Kubernetes ([2026-08-31](../../chats/2026/a.md))\n" \
        in body
    assert "\n- ~~Kubernetes~~: zu schwer ([2026-08-31](../../chats/2026/a.md))\n" in body
    assert body.endswith("## Quellen\n\n- 2026-09-06 [Update](../../chats/2026/b.md)\n"
                         "- 2026-08-31 [Hindsight Memory](../../chats/2026/a.md)\n")
    assert "\n\n\n" not in text


def test_front_matter_of_a_dormant_subtopic():
    text = render_page(_data(topic="ai/hermes-agent/memory"), _ctx(status="dormant"),
                       _template())
    front = parse_front_matter(text)
    assert (front["tags"], front["parent"], front["status"]) == (["ai"], "ai/hermes-agent",
                                                                 "dormant")


def test_citations_become_links_relative_to_the_page():
    text = render_page(_data(topic="ai/x/y"), _ctx(), _template())
    assert ("Hermes läuft auf dem Mini ([2026-08-31](../../../chats/2026/a.md), "
            "[2026-09-06](../../../chats/2026/b.md)).") in text
    assert "\n- Läuft als Container ([2026-08-31](../../../chats/2026/a.md))\n" in text
    # A citation at the start of a line gets no leading blank; adjacent ones form one group.
    content = dataclasses.replace(CONTENT, overview="[2026/a][2026/b] am Anfang.")
    text = render_page(_data(content=content), _ctx(), _template())
    assert ("\n([2026-08-31](../../chats/2026/a.md), [2026-09-06](../../chats/2026/b.md)) "
            "am Anfang.\n") in text
    # A run of markers stays within its line: paragraphs are not joined.
    content = dataclasses.replace(CONTENT, overview="Eins [2026/a]\n\n[2026/b] zwei.")
    text = render_page(_data(content=content), _ctx(), _template())
    assert ("\nEins ([2026-08-31](../../chats/2026/a.md))\n\n"
            "([2026-09-06](../../chats/2026/b.md)) zwei.\n") in text


def test_empty_lists_render_a_dash_and_no_sections_render_nothing():
    data = _data(content=PageContent.empty("ai/hermes-agent"), sources={})
    text = render_page(data, _ctx(chats={}), _template())
    body = _body(text)
    assert body.startswith("\n# Hermes Agent\n\n")
    assert "\n0 Chats · — – —\n" in body
    assert "\n**Hängt zusammen mit:** —\n" in body
    assert "\n## Aktueller Stand\n\n—\n\n## Unterthemen\n\n—\n\n## Entscheidungen\n\n—\n\n" \
           "## Verworfen\n\n—\n\n## Verlauf\n\n—\n\n## Quellen\n\n—\n" in body
    assert body.endswith("## Quellen\n\n—\n")
    assert parse_front_matter(text)["updated"] is None


def test_history_is_newest_first():
    history = (Dated("2026-08-31", "erstens", ("2026/a",)),
               Dated("2026-09-06", "zweitens", ("2026/b",)),
               Dated("2026-08-31", "drittens", ("2026/a",)))
    content = dataclasses.replace(CONTENT, history=history)
    body = _body(render_page(_data(content=content), _ctx(), _template()))
    section = body.split("## Verlauf\n\n", 1)[1].split("\n\n", 1)[0]
    assert [line.split(" (")[0] for line in section.split("\n")] == [
        "- 2026-09-06 zweitens", "- 2026-08-31 erstens", "- 2026-08-31 drittens"]


def test_slug_like_forgejo():
    seen: dict[str, int] = {}
    assert slug("Aktueller Stand", seen) == "aktueller-stand"
    assert slug("Überblick: C++ & Co.", seen) == "überblick-c-co"
    assert slug("Aktueller  Stand!", seen) == "aktueller-stand-1"
    assert slug("aktueller stand", seen) == "aktueller-stand-2"


def test_forgejo_slug_unchanged():
    assert slug("Fragen & Antworten", {}) == "fragen-antworten"
    assert slug("Version 3.5", {}) == "version-3-5"


def test_gitlab_slug():
    assert gitlab_slug("Fragen & Antworten", {}) == "fragen--antworten"
    assert gitlab_slug("Version 3.5", {}) == "version-35"
    assert gitlab_slug("Ein/Aus", {}) == "einaus"
    assert gitlab_slug("Größe und Ü", {}) == "größe-und-ü"
    assert gitlab_slug("a - b", {}) == "a---b"
    seen: dict[str, int] = {}
    assert gitlab_slug("A b", seen) == "a-b"
    assert gitlab_slug("A b", seen) == "a-b-1"


def test_gitlab_contents_and_validation_agree():
    content = dataclasses.replace(
        CONTENT, sections=(Section("Fragen & Antworten", "Prosa."),
                           Section("Version 3.5", "Prosa.")))
    text = render_page(_data(content=content), _ctx(slug=gitlab_slug), _template())
    assert "[Fragen & Antworten](#fragen--antworten) · [Version 3.5](#version-35)" in text
    headings = template_headings(_template())

    def anchor_findings(rule):
        findings = validate_page(text, headings, lambda path: True, PAGE, slug=rule)
        return [finding for finding in findings if finding.startswith("anchor ")]

    assert anchor_findings(gitlab_slug) == []
    # The cross-check: the same page under Forgejo's rule has dead anchors.
    assert anchor_findings(slug) == ["anchor #fragen--antworten not found",
                                     "anchor #version-35 not found"]


def test_contents_lists_headings_with_counts_and_forgejo_anchors():
    content = dataclasses.replace(
        CONTENT, sections=(Section("Überblick", "Prosa.\n\n- keine Liste"),
                           Section("Hermes Agent", "Der Name wiederholt die H1.")))
    body = _body(render_page(_data(content=content), _ctx(), _template()))
    assert ("\n**Inhalt:** [Aktueller Stand](#aktueller-stand) (1) · [Überblick](#überblick) · "
            "[Hermes Agent](#hermes-agent-1) · [Unterthemen](#unterthemen) (0) · "
            "[Entscheidungen](#entscheidungen) (1) · [Verworfen](#verworfen) (1) · "
            "[Verlauf](#verlauf) (2) · [Quellen](#quellen) (2)\n") in body


def test_related_line_parent_see_also_related_and_subtopics():
    ctx = _ctx(parent=Link("X", "pages/ai/x.md"),
               see_also=(Link("Notiz", "notes/hermes.md"),
                         Link("LiteLLM", "pages/homelab/litellm.md")),
               related=(Link("Hindsight", "pages/ai/hindsight.md", "(14)"),
                        Link("Docker Hosts", "pages/homelab/docker hosts.md", "(2)")),
               subtopics=(Link("Gedächtnis", "pages/ai/x/y/memory.md",
                               "Wie Hermes sich erinnert. (5)"),
                          Link("Skills", "pages/ai/x/y/skills.md", "Fähigkeiten. (3)")))
    body = _body(render_page(_data(topic="ai/x/y"), ctx, _template()))
    assert ("\n**Hängt zusammen mit:** ↑ [X](../x.md) · [Notiz](../../../notes/hermes.md) · "
            "[LiteLLM](../../homelab/litellm.md) · [Hindsight](../hindsight.md) (14) · "
            "[Docker Hosts](../../homelab/docker%20hosts.md) (2)\n") in body
    assert ("\n## Unterthemen\n\n- [Gedächtnis](y/memory.md): Wie Hermes sich erinnert. (5)\n"
            "- [Skills](y/skills.md): Fähigkeiten. (3)\n") in body


def test_link_without_path_is_plain_text():
    ctx = _ctx(parent=Link("Elter", None), related=(Link("Fremd", None, "(3)"),),
               subtopics=(Link("Skills", None, "Fähigkeiten. (3)"),),
               see_also=(Link("A [b] <c> `d` \\e", "notes/x.md"),))
    body = _body(render_page(_data(), ctx, _template()))
    assert ("\n**Hängt zusammen mit:** ↑ Elter · [A \\[b\\] \\<c\\> \\`d\\` \\\\e]"
            "(../../notes/x.md) · Fremd (3)\n") in body
    assert "\n## Unterthemen\n\n- Skills: Fähigkeiten. (3)\n" in body


def test_dollar_signs_in_llm_text_survive_rendering():
    content = dataclasses.replace(
        CONTENT, overview="Kostet $5, siehe $title und ${sources} [2026/a].",
        sections=(Section("Kosten in $", "Mehr als $$10 $state."),))
    body = _body(render_page(_data(content=content), _ctx(), _template()))
    assert "\nKostet $5, siehe $title und ${sources} ([2026-08-31](../../chats/2026/a.md)).\n" \
        in body
    assert "\n## Kosten in $\n\nMehr als $$10 $state.\n" in body
    assert "[Kosten in $](#kosten-in) · " in body


def test_page_template_errors(tmp_path):
    path = tmp_path / "page.md"
    allowed = ("$title, $overview, $chat_count, $first, $last, $related, $contents, $state, "
               "$sections, $subtopics, $decisions, $rejected, $history, $sources")
    path.write_text("$overview $state $sections $sources $foo $bar\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(
            f"{path}: unknown placeholder(s): $bar, $foo; allowed: {allowed}")):
        load_page_template(path)
    path.write_text("$overview $state $sections\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(f"{path}: $sources is missing")):
        load_page_template(path)
    path.write_text("$overview $sources\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(f"{path}: $state is missing")):
        load_page_template(path)
    path.write_text("$overview $state $sections $sources costs $ 5\n", encoding="utf-8")
    with pytest.raises(TemplateFileError, match=re.escape(
            f"{path}: invalid placeholder (use $overview, $state, …; $$ for a literal $)")):
        load_page_template(path)
    path.write_text("${overview} $state $sections $sources $$5 {x}\n", encoding="utf-8")
    assert load_page_template(path) == "${overview} $state $sections $sources $$5 {x}\n"


def test_page_template_findings_check_anchors_by_the_forges_rule():
    """A template that links its own punctuated heading: GitLab's anchor passes under GitLab's
    rule and is refused under Forgejo's (the default), and the other way round."""
    shipped = _template()
    gitlab = shipped + "\n## FAQ & Hinweise\n\n[faq](#faq--hinweise)\n"
    forgejo = shipped + "\n## FAQ & Hinweise\n\n[faq](#faq-hinweise)\n"
    assert page_template_findings(gitlab, slug=gitlab_slug) == []
    assert page_template_findings(gitlab) == ["anchor #faq--hinweise not found"]
    assert page_template_findings(forgejo) == []
    assert page_template_findings(forgejo, slug=gitlab_slug) == ["anchor #faq-hinweise not found"]


def test_page_template_findings_check_the_structure_of_an_empty_page():
    shipped = _template()
    assert page_template_findings(shipped) == []
    # What would make every page invalid: no H1, a placeholder in a `## ` line (taken
    # literally), a fixed section twice, an anchor no heading makes.
    assert page_template_findings(shipped.replace("# $title\n", "$title\n", 1)) == [
        "expected exactly one H1, found 0"]
    assert page_template_findings(shipped + "\n## About $title\n") == [
        "heading '## About $title' occurs 0 times, want once"]
    assert page_template_findings(shipped + "\n## Quellen\n") == [
        "heading '## Quellen' occurs 2 times, want once"]
    assert page_template_findings(shipped + "\n[up](#nowhere)\n") == ["anchor #nowhere not found"]
    # Links are the template's own: only one that leaves the repository is a finding.
    assert page_template_findings(shipped + "\n[notes](../../notes/x.md)\n") == []
    assert page_template_findings(shipped + "\n[out](../../../x.md)\n") == [
        "link leaves the repository: ../../../x.md"]


def test_template_headings_are_the_literal_h2_lines():
    assert template_headings(_template()) == (
        "Aktueller Stand", "Unterthemen", "Entscheidungen", "Verworfen", "Verlauf", "Quellen")
    assert template_headings("# $title\n## A\n### B\n##C\n## Kosten in $$\n $sections\n") == (
        "A", "Kosten in $")


PAGE = "pages/ai/hermes-agent.md"
FRONT = '---\nauthor: "spine"\ntitle: "T"\nsynthesized: true\n---\n'


def test_validate_page_finds_missing_heading_dead_link_and_bad_anchor():
    text = FRONT + (
        "# T\n\n"
        "[ok](../../chats/2026/a.md) [dead](../../chats/2026/zzz.md) [web](https://x.y/z) "
        "`[code](nowhere.md)` [mail](mailto:a@b.c) [up](../../../outside.md)\n\n"
        "[top](#aktueller-stand) [repeat](#aktueller-stand-1) [bad](#nope) "
        "[file anchor](../../chats/2026/a.md#x)\n\n"
        "## Aktueller Stand\n\n- x\n\n## Aktueller Stand\n\n- y\n\n"
        "```\n## Quellen\n```\n")
    exists = {"chats/2026/a.md"}.__contains__
    findings = validate_page(text, ("Aktueller Stand", "Quellen"), exists, PAGE)
    assert findings == [
        "heading '## Aktueller Stand' occurs 2 times, want once",
        "heading '## Quellen' occurs 0 times, want once",
        "link target missing: chats/2026/zzz.md",
        "link leaves the repository: ../../../outside.md",
        "anchor #nope not found",
    ]


def test_validate_page_wants_one_h1_first():
    exists = {"x"}.__contains__
    assert validate_page(FRONT + "# T\n\n## A\n", ("A",), exists, PAGE) == []
    assert validate_page(FRONT + "## A\n\n# T\n", ("A",), exists, PAGE) == [
        "the H1 is not the first heading"]
    assert validate_page(FRONT + "# T\n\n# U\n\n## A\n", ("A",), exists, PAGE) == [
        "expected exactly one H1, found 2"]
    assert validate_page(FRONT + "## A\n", ("A",), exists, PAGE) == [
        "expected exactly one H1, found 0"]
    assert validate_page("# T\n", (), exists, PAGE) == [
        "no front matter (a line --- at the top, closed by another ---)"]
    other = '---\nauthor: "x"\nsynthesized: false\n---\n# T\n'
    assert validate_page(other, (), exists, PAGE) == [
        "author is 'x', want 'spine'", "synthesized is False, want true"]
    assert validate_page('---\nauthor: "spine:x"\nsynthesized: true\n---\n# T\n', (),
                         exists, PAGE) == ["author is 'spine:x', want 'spine'"]
    assert validate_page('---\ntitle: "T"\n---\n# T\n', (), exists, PAGE) == [
        "author is None, want 'spine'", "synthesized is None, want true"]


def _exists(*paths):
    return {*paths, A.path, B.path}.__contains__


def test_rendered_page_is_valid():
    content = dataclasses.replace(
        CONTENT, sections=(Section("Hermes Agent", "Wie die H1."), *CONTENT.sections))
    ctx = _ctx(parent=Link("X", "pages/ai/x.md"), see_also=(Link("Notiz", "notes/n.md"),),
               related=(Link("Hindsight", "pages/ai/hindsight.md", "(4)"),),
               subtopics=(Link("Gedächtnis", "pages/ai/x/y/memory.md", "Satz. (5)"),))
    template = _template()
    text = render_page(_data(topic="ai/x/y", content=content), ctx, template)
    exists = _exists("pages/ai/x.md", "notes/n.md", "pages/ai/hindsight.md",
                     "pages/ai/x/y/memory.md")
    assert validate_page(text, template_headings(template), exists, page_path("ai/x/y")) == []
    empty = _data(content=PageContent.empty("ai/hermes-agent"), sources={})
    text = render_page(empty, _ctx(chats={}), template)
    assert validate_page(text, template_headings(template), _exists(),
                         page_path("ai/hermes-agent")) == []


def test_cited_ref_without_record_renders_and_is_reported():
    content = dataclasses.replace(CONTENT, overview="Neu [2026/zzz] und alt [2026/a].")
    data = _data(content=content, sources={"2026/a": "fp-a", "2026/zzz": "fp-z"})
    text = render_page(data, _ctx(), _template())
    assert ("Neu ([2026/zzz](../../chats/2026/zzz.md)) und alt "
            "([2026-08-31](../../chats/2026/a.md)).") in text
    # The page counts the source without a record in the front matter, but has no date for it.
    front = parse_front_matter(text)
    assert (front["sources"], front["updated"]) == (2, "2026-08-31")
    assert "\n1 Chats · 2026-08-31 – 2026-08-31\n" in text
    assert text.endswith("- 2026-08-31 [Hindsight Memory](../../chats/2026/a.md)\n"
                         "- [2026/zzz](../../chats/2026/zzz.md)\n")
    findings = validate_page(text, template_headings(_template()), _exists(),
                             page_path("ai/hermes-agent"))
    assert findings == ["link target missing: chats/2026/zzz.md"]


def test_chat_title_falls_back_to_the_ref_in_sources():
    untitled = dataclasses.replace(A, title="  ")
    text = render_page(_data(), _ctx(chats={"2026/a": untitled, "2026/b": B}), _template())
    assert "\n- 2026-08-31 [2026/a](../../chats/2026/a.md)\n" in text


def test_sources_carry_no_edit_links():
    """A page links its sources' chat files and nothing else: no link to a forge's editor (a
    summary is corrected in the home wiki), and the page context has no editor to give one."""
    data = _data(sources={"2026/a": "fp-a", "2026/b": "fp-b", "2026/zzz": "fp-z"})
    body = _body(render_page(data, _ctx(), _template()))
    assert body.endswith(
        "## Quellen\n\n"
        "- 2026-09-06 [Update](../../chats/2026/b.md)\n"
        "- 2026-08-31 [Hindsight Memory](../../chats/2026/a.md)\n"
        "- [2026/zzz](../../chats/2026/zzz.md)\n")
    assert "✎" not in body
    assert "edit_url" not in {field.name for field in dataclasses.fields(PageContext)}


CHAT_KEYS = ["author", "chat_id", "source", "chat_date", "updated", "content_fingerprint",
             "tags", "topics"]


def test_shipped_schema_files_parse():
    schema = tomllib.loads(render_wiki_schema(None))
    assert schema["base"] == 1
    # INDEX.md is an index page like README.md for Thalamus' check: it is checked. A human page
    # may lie anywhere outside chats/, pages/ and _…: no notes/ any more.
    assert schema["ignore"] == ["_meta/**", "_templates/**", "_facts/**", "SCHEMA.md"]
    # The kind of a page comes from its author, not from its path: no types, no managed_by.
    assert "types" not in schema and "managed_by" not in schema
    assert schema["frontmatter"] == {
        "type": "object", "required": ["author"],
        "properties": {
            "author": {"type": "string"},
            "stale_after": {"oneOf": [{"type": "integer", "minimum": 1}, {"const": "never"}]},
            "template": {"type": "string"}}}
    assert schema["kinds"] == {
        # A chat file is a record of its chat: never reported as outdated (FRESH).
        "chat": {"frontmatter": {"required": CHAT_KEYS},
                 "skip_rules": ["PLACEHOLDER", "FRESH"]},
        "topic": {"frontmatter": {"required": ["author", "title"]}}}
    text = SCHEMA_MD.read_text(encoding="utf-8")
    assert text.startswith("# ")
    for word in ("author", "spine:", "topics.toml", "pages/", "chats/", "[2026/"):
        assert word in text
    for gone in ("notes/", "type: "):
        assert gone not in text


def test_render_wiki_schema_per_forge():
    assert [tomllib.loads(render_wiki_schema(forge))["anchors"]
            for forge in (None, "forgejo", "gitlab", "github")] == [
        "forgejo", "forgejo", "gitlab", "github"]


def test_schema_for_a_gitlab_wiki():
    data = tomllib.loads(render_wiki_schema("gitlab"))
    assert data["anchors"] == "gitlab"
    assert data["kinds"]["chat"]["frontmatter"]["required"] == CHAT_KEYS
    assert data["kinds"]["chat"]["skip_rules"] == ["PLACEHOLDER", "FRESH"]
    assert "skip_rules" not in data["kinds"]["topic"]
    assert "INDEX.md" not in data["ignore"]


@pytest.mark.parametrize("forge", [None, "forgejo"])
def test_local_and_forgejo_wikis_get_forgejo_anchors(forge):
    data = tomllib.loads(render_wiki_schema(forge))
    assert data["anchors"] == "forgejo"


def test_is_date_wants_ascii_digits_of_a_real_day():
    assert is_date("2026-02-28")
    assert not is_date("2026-02-30")                            # no such day
    assert not is_date("2026-2-28")
    # The basic format, which date.fromisoformat takes too: the regex guards it.
    assert not is_date("20260228")
    assert not is_date("２０２６-02-28")                          # digits of another script
    assert not is_date("2026-02-28T10:00:00Z")
    assert not is_date(20260228)
    assert not is_date(None)
