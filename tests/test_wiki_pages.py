"""The page step of a wiki run (update_pages) on a plain folder: chat files written by a helper,
the state read back with read_state, and a scripted LLM that answers from the refs it is shown."""
import json
import os
import re
from dataclasses import dataclass, field

import pytest

from spine.enrich.llm import Completion, LLMTally
from spine.wiki.chatfile import body_fingerprint, parse_front_matter, replace_body
from spine.wiki.pagefile import (PageContent, data_path, parse_page_data, template_headings,
                                 validate_page)
from spine.wiki.pages import ALL, PageStatus, update_pages
from spine.wiki.plan import PageRules
from spine.wiki.report import render_index
from spine.wiki.state import read_state
from spine.wiki.topics import Rules
from tests.helpers import LENGTH_ERROR
from tests.wiki_helpers import (GERMAN, PAGE_TEMPLATE, UNREACHABLE, UnreachableLLM, page_file,
                                page_setup)

TODAY = "2026-03-01"
LATER = "2026-03-05"
RULES = Rules()                                # 3 chats over 14 days promote a topic
TEMPLATE = PAGE_TEMPLATE
HEADINGS = template_headings(TEMPLATE)
# A page of a topic in PageBot.big is about 1000 tokens (3 characters each), any other one
# below 100: with SPLIT, only the big ones are due for a split.
SPLIT = PageRules(split_tokens=500)


class Killed(BaseException):
    """The process ends (not an error a page could catch)."""


@dataclass
class Call:
    kind: str                     # "page" or "split"
    topic: str
    new: tuple[str, ...]          # the chats of the call
    current: dict | None          # the page sent (page calls)
    user: str


@dataclass
class PageBot:
    """A ChatClient that answers from the message: a page call gets a page that cites every
    chat on it (the overview) and one statement per chat, the statements of the current page
    kept; a split call gets `splits[topic]` (slug -> refs; {} if absent). `script[topic]` lists
    what the page calls of a topic get first, one entry per call: None (the normal answer), a
    reply text, a Completion (returned as it is), or an exception, which is raised."""
    big: set = field(default_factory=set)
    splits: dict = field(default_factory=dict)
    script: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)
    model: str = "page-bot"

    def probe(self) -> str:
        """The probe of the ChatClient Protocol, without an endpoint to check."""
        return "page bot (no endpoint)"

    def complete(self, messages, response_format):
        user = messages[1]["content"]
        topic = user.split("\n", 1)[0].removeprefix("Topic: ")
        kind = response_format["json_schema"]["name"].removeprefix("wiki_")
        new = tuple(re.findall(r"^### (\S+) · ", user, re.MULTILINE))
        if kind == "split":
            self.calls.append(Call(kind, topic, new, None, user))
            groups = self.splits.get(topic, {})
            if isinstance(groups, BaseException):
                raise groups
            return _reply({"subtopics": [{"slug": slug, "chats": list(refs)}
                                         for slug, refs in groups.items()]})
        current = user.split('"none" for a new page):\n', 1)[1].split("\n", 1)[0]
        current = None if current == "none" else json.loads(current)
        self.calls.append(Call(kind, topic, new, current, user))
        planned = self.script.get(topic)
        if planned:
            outcome = planned.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            if isinstance(outcome, str):
                return Completion(outcome, "stop", 100, 10)
            if isinstance(outcome, Completion):
                return outcome
        old = tuple(re.findall(r"^- (\d{4}/\S+) · \d{4}-", user, re.MULTILINE))
        state = list(current["state"]) if current else []
        state += [{"text": f"Fact {ref}", "sources": [ref]} for ref in new]
        pad = "x" * 3000 + " " if topic in self.big else ""
        return _reply({"title": f"Page {topic}", "description": f"About {topic}.",
                       "overview": pad + "Overview " + " ".join(f"[{r}]" for r in old + new),
                       "state": state, "sections": [], "decisions": [], "rejected": [],
                       "history": [], "conflicts": []})

    def did(self) -> list[tuple[str, str, tuple[str, ...]]]:
        """(kind, topic, chats) of every call so far."""
        return [(call.kind, call.topic, call.new) for call in self.calls]


def _reply(data: dict) -> Completion:
    return Completion(json.dumps(data), "stop", 100, 10)


def chat(root, name: str, day: str, *labels: str, body: str = "Summary.",
         crlf: bool = False, author: str = "spine:Ada Example") -> str:
    """Write the chat file chats/<year>/<name>.md (chat_id `c:<name>`, title `Chat <name>`,
    fingerprint `fp-<name>`, spine's unless `author` says otherwise); returns its ref."""
    front = {"author": author, "chat_id": f"c:{name}", "source": "c", "title": f"Chat {name}",
             "chat_date": f"{day}T10:00:00Z", "content_fingerprint": f"fp-{name}",
             "topics": list(labels)}
    text = ("---\n" + "".join(f"{key}: {json.dumps(value)}\n" for key, value in front.items())
            + f"---\n\n# Chat {name}\n\n{body}\n")
    if crlf:
        text = text.replace("\n", "\r\n")
    path = root / "chats" / day[:4] / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return f"{day[:4]}/{name}"


def chats(root, prefix: str, label: str, days=("2026-01-01", "2026-01-10", "2026-01-20")):
    """One chat per day with `label`, named prefix1, prefix2, …; their refs."""
    return [chat(root, f"{prefix}{i}", day, label) for i, day in enumerate(days, 1)]


def run(root, bot=None, *, today: str = TODAY, force=(), page_rules: PageRules = PageRules(),
        progress=None, template: str = TEMPLATE):
    """update_pages on the wiki at `root`, the LLM `bot` (None: UnreachableLLM)."""
    state = read_state(root, RULES, today)
    setup = page_setup(bot, page_rules=page_rules, template=template, chars_per_token=3.0,
                       progress=progress)
    return update_pages(root, state, RULES, setup, today=today, force=force)


def files(root) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def data(root, topic: str):
    return parse_page_data((root / data_path(topic)).read_text(encoding="utf-8"), topic)


def page(root, topic: str) -> str:
    return (root / page_file(topic)).read_text(encoding="utf-8")


def valid(root, topic: str) -> list[str]:
    return validate_page(page(root, topic), HEADINGS, lambda path: (root / path).is_file(),
                         page_file(topic))


def labels(root, ref: str) -> list[str]:
    return parse_front_matter((root / "chats" / f"{ref}.md").read_text(encoding="utf-8"))[
        "topics"]


def counts(report) -> tuple[int, int, int, int, int]:
    return report.new, report.folded, report.rebuilt, report.deleted, report.splits


# --- writing pages ---

def test_first_run_writes_page_and_data_for_every_promoted_topic(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    y = chats(tmp_path, "y", "homelab/y", ("2026-01-02", "2026-01-11", "2026-01-21"))
    chat(tmp_path, "c1", "2026-01-05", "web/c")          # a candidate: no page
    bot, seen = PageBot(), []
    report, state = run(tmp_path, bot, progress=seen.append)
    assert counts(report) == (2, 0, 0, 0, 0)
    assert (report.failures, report.problems) == ([], [])
    assert bot.did() == [("page", "ai/x", tuple(x)), ("page", "homelab/y", tuple(y))]
    assert seen == ["page ai/x: rebuild new (3 chats)", "page homelab/y: rebuild new (3 chats)"]
    assert report.tally == LLMTally(calls=2, repairs=0, input_tokens=200, output_tokens=20)
    for topic, refs in (("ai/x", x), ("homelab/y", y)):
        saved = data(tmp_path, topic)
        assert saved.sources == {
            ref: body_fingerprint((tmp_path / "chats" / f"{ref}.md").read_text(encoding="utf-8"))
            for ref in refs}
        assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 0)
        assert saved.content.title == f"Page {topic}"
        assert valid(tmp_path, topic) == []
        assert parse_front_matter(page(tmp_path, topic))["synthesized"] is True
    # The chats were sent with the body of their files, after the front matter.
    assert "Labels for this topic: ai/x\n# Chat x1\n\nSummary." in bot.calls[0].user
    assert not (tmp_path / "pages" / "web").exists()
    assert not (tmp_path / "_meta" / "pages" / "web").exists()
    assert report.statuses == {
        "ai/x": PageStatus(topic="ai/x", title="Page ai/x", description="About ai/x.",
                           path="pages/ai/x.md", regenerated=TODAY, reason="new",
                           split_on=None, split_into=(), tokens=None, split_checked=None,
                           behind=0, linkable=True),
        "homelab/y": PageStatus(topic="homelab/y", title="Page homelab/y",
                                description="About homelab/y.", path="pages/homelab/y.md",
                                regenerated=TODAY, reason="new", split_on=None,
                                split_into=(), tokens=None, split_checked=None, behind=0,
                                linkable=True)}
    assert state.model.topics["ai/x"].status == "topic"


def test_unchanged_wiki_needs_no_llm_call(tmp_path):
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    before = files(tmp_path)
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert bot.calls == []
    assert files(tmp_path) == before
    assert counts(report) == (0, 0, 0, 0, 0)
    assert report.tally == LLMTally()
    # Without an LLM client too: there is nothing to do.
    report, _ = run(tmp_path, None, today=LATER)
    assert (report.failures, files(tmp_path)) == ([], before)


def test_new_chat_is_folded_with_one_call(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    x4 = chat(tmp_path, "x4", "2026-02-01", "ai/x")
    bot, seen = PageBot(), []
    report, _ = run(tmp_path, bot, today=LATER, progress=seen.append)
    assert counts(report) == (0, 1, 0, 0, 0)
    assert bot.did() == [("page", "ai/x", (x4,))]
    assert seen == ["page ai/x: fold (1 chats)"]
    # The current page went with it, and the sources already on it.
    assert bot.calls[0].current["state"] == [{"text": f"Fact {ref}", "sources": [ref]}
                                             for ref in x]
    saved = data(tmp_path, "ai/x")
    assert list(saved.sources) == [*x, x4]
    # Folding is no rebuild: the date and reason stay, the chats since are counted.
    assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 1)
    assert valid(tmp_path, "ai/x") == []
    assert "4 Chats · 2026-01-01 – 2026-02-01" in page(tmp_path, "ai/x")


def test_late_chat_rebuilds_the_page(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    early = chat(tmp_path, "x0", "2025-12-20", "ai/x")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert counts(report) == (0, 0, 1, 0, 0)
    # From an empty page over all chats in date order, in one batch.
    assert bot.did() == [("page", "ai/x", (early, *x))]
    assert bot.calls[0].current is None
    saved = data(tmp_path, "ai/x")
    assert list(saved.sources) == [early, *x]
    assert (saved.regenerated, saved.reason, saved.since_regen) == (LATER, "late chat", 0)
    assert report.statuses["ai/x"].reason == "late chat"


def test_edited_summary_rebuilds_its_page(tmp_path):
    """A source corrected by hand (its body; the chat and its fingerprint did not change) makes
    the next run rebuild exactly its page, from all its chats, the LLM seeing the new text; the
    run after needs no call."""
    x = chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "y", "homelab/y")
    run(tmp_path, PageBot())
    other = files(tmp_path)
    file = tmp_path / "chats" / f"{x[1]}.md"
    file.write_text(replace_body(file.read_text(encoding="utf-8"),
                                 "# Chat x2\n\nEdited by hand."), encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert counts(report) == (0, 0, 1, 0, 0)
    assert bot.did() == [("page", "ai/x", tuple(x))]
    assert "# Chat x2\n\nEdited by hand." in bot.calls[0].user
    saved = data(tmp_path, "ai/x")
    assert (saved.regenerated, saved.reason) == (LATER, "changed chat")
    assert saved.sources[x[1]] == body_fingerprint(file.read_text(encoding="utf-8"))
    assert {path: content for path, content in files(tmp_path).items()
            if "homelab" in path} == {path: content for path, content in other.items()
                                      if "homelab" in path}
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (bot.calls, counts(report)) == ([], (0, 0, 0, 0, 0))


def test_force_rebuilds_the_named_pages(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "y", "homelab/y")
    run(tmp_path, PageBot())
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER, force=["ai/x", "ai/none"])
    assert counts(report) == (0, 0, 1, 0, 0)
    assert bot.did() == [("page", "ai/x", tuple(x))]
    assert (data(tmp_path, "ai/x").regenerated, data(tmp_path, "ai/x").reason) == (
        LATER, "command")
    # A topic without a generated page is not ignored silently.
    assert report.problems == ["ai/none: not regenerated, it has no generated page"]
    # ALL forces every page.
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER, force=ALL)
    assert [call.topic for call in bot.calls] == ["ai/x", "homelab/y"]
    assert (counts(report), report.problems) == ((0, 0, 2, 0, 0), [])


def test_failed_page_keeps_its_old_files_and_others_are_written(tmp_path):
    chats(tmp_path, "a", "ai/a")
    chats(tmp_path, "b", "ai/b")
    run(tmp_path, PageBot())
    chat(tmp_path, "a4", "2026-02-01", "ai/a")
    b4 = chat(tmp_path, "b4", "2026-02-01", "ai/b")
    old = files(tmp_path)
    # Twice a statement citing a chat that is not on the page: invalid after the repair round.
    foreign = json.dumps({"title": "A", "description": "A.", "overview": "", "sections": [],
                          "state": [{"text": "Wrong", "sources": ["2026/zz"]}],
                          "decisions": [], "rejected": [], "history": [],
                          "conflicts": []})
    bot = PageBot(script={"ai/a": [foreign, foreign]})
    report, _ = run(tmp_path, bot, today=LATER)
    assert report.failures == [
        ("ai/a", "invalid page after 2 attempts: state[0].sources: '2026/zz' is not a source "
                 "of this page (repaired: state[0].sources: '2026/zz' is not a source of this "
                 "page)")]
    for path in (page_file("ai/a"), data_path("ai/a")):
        assert files(tmp_path)[path] == old[path]
    assert counts(report) == (0, 1, 0, 0, 0)
    assert b4 in data(tmp_path, "ai/b").sources
    assert report.statuses["ai/a"].behind == 1 and report.statuses["ai/b"].behind == 0
    # The next run tries again.
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert [(call.topic, len(call.new)) for call in bot.calls] == [("ai/a", 1)]
    assert report.failures == []


def test_a_chat_reaches_the_llm_as_its_body_with_lf_line_ends(tmp_path):
    """The chat a page call gets is the body of its file as every reader of a summary takes it
    (chatfile.chat_file_body): without the front matter, trimmed, CRLF made LF."""
    chat(tmp_path, "x1", "2026-01-01", "ai/x", body="Line one.\nLine two.\n\n", crlf=True)
    chats(tmp_path, "y", "ai/x", days=("2026-01-10", "2026-01-20"))
    bot = PageBot()
    run(tmp_path, bot)
    (call,) = bot.calls
    assert "\r" not in call.user
    assert "# Chat x1\n\nLine one.\nLine two.\n" in call.user


def test_without_the_llm_a_page_with_work_fails(tmp_path):
    chats(tmp_path, "x", "ai/x")
    report, _ = run(tmp_path, UnreachableLLM())
    assert report.failures == [("ai/x", UNREACHABLE)]
    assert not (tmp_path / "pages").exists() and not (tmp_path / "_meta").exists()
    assert report.statuses["ai/x"].behind == 3


def test_a_page_not_spines_is_never_written(tmp_path):
    """A file at a topic's page that is not spine's (a human's `author`, none at all, a front
    matter that cannot be read) is never written: its topic is not folded (it pauses), and the
    report names the file. A page of spine's edited by hand is rendered anew from its data,
    without a call."""
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "o", "ai/x/own", ("2026-01-03", "2026-01-12", "2026-01-22"))
    chats(tmp_path, "u", "homelab/u")
    chats(tmp_path, "h", "web/h")
    mine = tmp_path / "pages" / "ai" / "x" / "own.md"
    mine.parent.mkdir(parents=True)
    mine.write_text('---\ntitle: "My notes"\n---\n# Mine\n', encoding="utf-8")
    broken = tmp_path / "pages" / "homelab" / "u.md"
    broken.parent.mkdir(parents=True)
    broken.write_text("Just text.\n", encoding="utf-8")
    human = tmp_path / "pages" / "web" / "h.md"
    human.parent.mkdir(parents=True)
    human.write_text('---\nauthor: "tcgoellnitz"\ntitle: "H"\n---\n# H\n', encoding="utf-8")
    theirs = {path: path.read_bytes() for path in (mine, broken, human)}
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert [call.topic for call in bot.calls] == ["ai/x"]
    assert (report.problems, report.failures) == ([], [])
    assert report.foreign == ("pages/ai/x/own.md", "pages/homelab/u.md", "pages/web/h.md")
    assert {path: path.read_bytes() for path in theirs} == theirs
    for topic in ("ai/x/own", "homelab/u", "web/h"):
        assert not (tmp_path / data_path(topic)).exists()
        assert report.statuses[topic].behind == 3
    # The next run: still paused, still named.
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert report.foreign == ("pages/ai/x/own.md", "pages/homelab/u.md", "pages/web/h.md")
    rendered = page(tmp_path, "ai/x")
    (tmp_path / page_file("ai/x")).write_text('---\nauthor: "spine"\ntitle: "X by hand"\n---\n'
                                              '# X\n', encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert bot.calls == [] and counts(report) == (0, 0, 0, 0, 0)
    assert page(tmp_path, "ai/x") == rendered


def test_source_that_cannot_be_read_keeps_the_page_until_it_is_fixed(tmp_path):
    x = chats(tmp_path, "x", "ai/x", ("2026-01-01", "2026-01-10", "2026-01-20", "2026-01-25"))
    run(tmp_path, PageBot())
    file = tmp_path / "chats" / f"{x[1]}.md"
    good = file.read_bytes()
    file.write_bytes(good.replace(b"chat_date:", b"chat_date", 1))    # a typo by hand
    kept = (tmp_path / data_path("ai/x")).read_bytes()
    x5 = chat(tmp_path, "x5", "2026-02-01", "ai/x")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    # No rebuild without the source: the page data stays, the new chat waits. The page is
    # rendered from it, the source without a record linked by its ref.
    assert bot.calls == []
    assert (tmp_path / data_path("ai/x")).read_bytes() == kept
    assert (report.failures, counts(report)) == ([], (0, 0, 0, 0, 0))
    assert report.statuses["ai/x"].behind == 1
    assert "\n- [2026/x2](../../chats/2026/x2.md)\n" in page(tmp_path, "ai/x")
    assert valid(tmp_path, "ai/x") == []
    # Fixed: the new chat is folded on, and no source was lost on the way.
    file.write_bytes(good)
    report, _ = run(tmp_path, bot, today=LATER)
    assert bot.did() == [("page", "ai/x", (x5,))]
    saved = data(tmp_path, "ai/x")
    assert (list(saved.sources), saved.reason, saved.regenerated) == ([*x, x5], "new", TODAY)


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a folder the user cannot change")
def test_page_that_cannot_be_deleted_keeps_its_data(tmp_path):
    chats(tmp_path, "w", "web/old")
    run(tmp_path, PageBot())
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/new"]\naliases = ["web/old"]\n', encoding="utf-8")
    folder = tmp_path / "pages" / "web"
    folder.chmod(0o555)                                   # its page cannot be removed
    try:
        report, _ = run(tmp_path, PageBot(), today=LATER)
    finally:
        folder.chmod(0o755)
    assert report.failures == [("web/old", "Permission denied")]
    # The data stays: the next run deletes the page.
    assert (tmp_path / data_path("web/old")).exists()
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert (report.failures, report.deleted) == ([], 1)
    assert not folder.exists() and not (tmp_path / "_meta" / "pages" / "web").exists()


def test_a_page_broken_by_hand_or_adopted_is_neither_written_nor_deleted(tmp_path):
    """A page of spine's whose front matter was broken by hand, or that a human adopted, is not
    spine's any more: it is not rendered anew nor folded, and when its topic loses its page it
    is not deleted, nor its data. The report names both."""
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "w", "web/old")
    run(tmp_path, PageBot())
    broken = page(tmp_path, "ai/x").replace('title: "Page ai/x"', "title Page ai/x", 1)
    (tmp_path / page_file("ai/x")).write_text(broken, encoding="utf-8")
    adopted = page(tmp_path, "web/old").replace('author: "spine"', 'author: "tcgoellnitz"', 1)
    assert adopted != page(tmp_path, "web/old")
    (tmp_path / page_file("web/old")).write_text(adopted, encoding="utf-8")
    kept = (tmp_path / data_path("ai/x")).read_bytes()
    chat(tmp_path, "x4", "2026-02-01", "ai/x")          # ai/x has work: it waits
    # web/old loses its page: topics.toml renames it.
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/new"]\naliases = ["web/old"]\n', encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert [call.topic for call in bot.calls] == ["ai/new"]
    assert (report.problems, report.failures, counts(report)) == ([], [], (1, 0, 0, 0, 0))
    assert report.foreign == ("pages/ai/x.md", "pages/web/old.md")
    assert page(tmp_path, "ai/x") == broken
    assert (tmp_path / data_path("ai/x")).read_bytes() == kept
    assert page(tmp_path, "web/old") == adopted
    assert (tmp_path / data_path("web/old")).exists()


def test_broken_page_data_rebuilds_the_page(tmp_path):
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "y", "homelab/y")
    run(tmp_path, PageBot())
    (tmp_path / data_path("ai/x")).write_text("{", encoding="utf-8")
    moved = json.loads((tmp_path / data_path("homelab/y")).read_text(encoding="utf-8"))
    moved["topic"] = "homelab/z"
    (tmp_path / data_path("homelab/y")).write_text(json.dumps(moved), encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert report.problems == [
        "_meta/pages/ai/x.json: not valid JSON (Expecting property name enclosed in double "
        "quotes: line 1 column 2 (char 1)); the page is rebuilt",
        "_meta/pages/homelab/y.json: topic: 'homelab/z' is not the topic of this file; the "
        "page is rebuilt"]
    assert [call.topic for call in bot.calls] == ["ai/x", "homelab/y"]
    assert counts(report) == (0, 0, 2, 0, 0)
    for topic in ("ai/x", "homelab/y"):
        assert (data(tmp_path, topic).reason, data(tmp_path, topic).regenerated) == (
            "invalid data", LATER)
        assert valid(tmp_path, topic) == []
    # Rebuilt and read again: no problem left.
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert report.problems == []


def test_renamed_topic_moves_its_page(tmp_path):
    chats(tmp_path, "w", "web/old")
    run(tmp_path, PageBot())
    assert (tmp_path / page_file("web/old")).exists()
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/new"]\naliases = ["web/old"]\n', encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert counts(report) == (1, 0, 0, 1, 0)
    assert [call.topic for call in bot.calls] == ["ai/new"]
    assert valid(tmp_path, "ai/new") == []
    # The old page and its data are gone, and the folders they were alone in.
    assert not (tmp_path / "pages" / "web").exists()
    assert not (tmp_path / "_meta" / "pages" / "web").exists()
    assert set(report.statuses) == {"ai/new"}


# --- splitting ---

def _split_wiki(root):
    """ai/x with six chats: a1–a3 stay, s1–s3 (s2 with CRLF line ends) are about skills."""
    refs = {}
    for name, day in (("a1", "2026-01-01"), ("s1", "2026-01-05"), ("a2", "2026-01-10"),
                      ("s2", "2026-01-15"), ("a3", "2026-01-20"), ("s3", "2026-01-25")):
        refs[name] = chat(root, name, day, "ai/x", crlf=name == "s2")
    return refs


def test_large_page_is_split_into_subpages(tmp_path):
    r = _split_wiki(tmp_path)
    skills = [r["s1"], r["s2"], r["s3"]]
    s2 = (tmp_path / "chats" / f"{r['s2']}.md").read_bytes()
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": skills}})
    seen = []
    report, state = run(tmp_path, bot, page_rules=SPLIT, progress=seen.append)
    assert (report.failures, report.problems) == ([], [])
    assert bot.did() == [
        ("page", "ai/x", tuple(r.values())),
        ("split", "ai/x", tuple(r.values())),
        ("page", "ai/x", (r["a1"], r["a2"], r["a3"])),
        ("page", "ai/x/skills", tuple(skills))]
    assert seen == ["page ai/x: rebuild new (6 chats)", "page ai/x: split check (6 chats)",
                    "page ai/x: rebuild split (3 chats)",
                    "page ai/x/skills: rebuild new (3 chats)"]
    # The labels are rewritten in place, every other byte stays (CRLF too).
    assert [labels(tmp_path, ref) for ref in skills] == [["ai/x/skills"]] * 3
    assert (tmp_path / "chats" / f"{r['s2']}.md").read_bytes() == s2.replace(
        b'topics: ["ai/x"]\r\n', b'topics: ["ai/x/skills"]\r\n')
    assert labels(tmp_path, r["a1"]) == ["ai/x"]
    assert counts(report) == (1, 0, 1, 0, 1)
    parent = data(tmp_path, "ai/x")
    assert list(parent.sources) == [r["a1"], r["a2"], r["a3"]]
    assert (parent.reason, parent.regenerated) == ("split", TODAY)
    assert (parent.split_checked, parent.split_on, parent.split_into) == (
        3, TODAY, ("ai/x/skills",))
    assert list(data(tmp_path, "ai/x/skills").sources) == skills
    assert "\n- [Page ai/x/skills](x/skills.md): About ai/x/skills. (3)\n" in page(
        tmp_path, "ai/x")
    assert valid(tmp_path, "ai/x") == [] and valid(tmp_path, "ai/x/skills") == []
    # The state after the split comes back.
    assert state.model.topics["ai/x/skills"].status == "topic"
    status = report.statuses["ai/x"]
    assert (status.split_on, status.split_into, status.split_checked) == (
        TODAY, ("ai/x/skills",), 3)
    assert status.tokens is not None and status.tokens > SPLIT.split_tokens
    assert report.statuses["ai/x/skills"].tokens is None          # not large
    # The next run has nothing to do.
    before, bot = files(tmp_path), PageBot(big={"ai/x"})
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)


def test_split_leaves_the_labels_of_a_chat_file_not_spines(tmp_path):
    """A chat file a human adopted is a human page, no chat of the page: a split leaves it byte
    for byte, and the report does not name it."""
    r = _split_wiki(tmp_path)
    r["s4"] = chat(tmp_path, "s4", "2026-01-28", "ai/x", author="tcgoellnitz")
    adopted = (tmp_path / "chats" / f"{r['s4']}.md").read_bytes()
    skills = [r["s1"], r["s2"], r["s3"]]
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": skills}})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert (report.failures, report.splits) == ([], 1)
    assert [labels(tmp_path, ref) for ref in skills] == [["ai/x/skills"]] * 3
    assert (tmp_path / "chats" / f"{r['s4']}.md").read_bytes() == adopted
    assert report.foreign == ()
    assert list(data(tmp_path, "ai/x").sources) == [r["a1"], r["a2"], r["a3"]]


def test_unusable_split_changes_no_chat_file_and_waits(tmp_path):
    r = _split_wiki(tmp_path)
    # One chat is no topic of its own (3 chats over 14 days promote one).
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": [r["s1"]]}})
    chats_before = {path: text for path, text in files(tmp_path).items()
                    if path.startswith("chats/")}
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert [call.kind for call in bot.calls] == ["page", "split"]
    assert {path: text for path, text in files(tmp_path).items()
            if path.startswith("chats/")} == chats_before
    assert (report.splits, report.failures) == (0, [])
    saved = data(tmp_path, "ai/x")
    assert (saved.split_checked, saved.split_on, saved.split_into, saved.reason) == (
        6, None, (), "new")
    status = report.statuses["ai/x"]
    assert (status.split_checked, status.tokens is not None) == (6, True)
    # Not again until the page has grown by promote_chats chats.
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert len(bot.calls) == 2
    chat(tmp_path, "n1", "2026-02-01", "ai/x")
    chat(tmp_path, "n2", "2026-02-02", "ai/x")
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert [call.kind for call in bot.calls[2:]] == ["page"]
    chat(tmp_path, "n3", "2026-02-03", "ai/x")
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert [call.kind for call in bot.calls[3:]] == ["page", "split"]
    assert data(tmp_path, "ai/x").split_checked == 9


def test_failed_split_is_a_failure_of_the_page_and_tried_again(tmp_path):
    _split_wiki(tmp_path)
    bot = PageBot(big={"ai/x"}, splits={"ai/x": RuntimeError("endpoint down")})
    chats_before = {path: text for path, text in files(tmp_path).items()
                    if path.startswith("chats/")}
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert report.failures == [("ai/x", "endpoint down")]
    assert {path: text for path, text in files(tmp_path).items()
            if path.startswith("chats/")} == chats_before
    assert data(tmp_path, "ai/x").split_checked is None
    assert valid(tmp_path, "ai/x") == []             # the page itself is written
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert [call.kind for call in bot.calls] == ["page", "split", "split"]


def test_split_pass_two_rebuilds_only_the_split_page_and_creates_subpages(tmp_path):
    r = _split_wiki(tmp_path)
    chats(tmp_path, "y", "homelab/y")
    run(tmp_path, PageBot(big={"ai/x"}))                          # no split at 4000 tokens
    skills = (r["s1"], r["s2"], r["s3"])
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": list(skills)}})
    report, _ = run(tmp_path, bot, page_rules=SPLIT, today=LATER, force=ALL)
    # `regen --all` rebuilds every page once; after the split, only the split page is rebuilt
    # again, and the subpage is new.
    assert [(kind, topic) for kind, topic, _ in bot.did()] == [
        ("page", "ai/x"), ("page", "homelab/y"), ("split", "ai/x"), ("page", "ai/x"),
        ("page", "ai/x/skills")]
    assert bot.did()[3][2] == (r["a1"], r["a2"], r["a3"])
    assert counts(report) == (1, 0, 2, 0, 1)
    assert [data(tmp_path, topic).reason for topic in ("ai/x", "ai/x/skills", "homelab/y")] == [
        "split", "new", "command"]


def test_two_pages_split_in_one_run_keep_both_moves(tmp_path):
    # s1–s3 are on ai/x and on homelab/y; each page moves them into a subpage of its own.
    refs = {}
    for name, day, *topics in (
            ("a1", "2026-01-01", "ai/x"), ("y1", "2026-01-02", "homelab/y"),
            ("s1", "2026-01-05", "ai/x", "homelab/y"), ("a2", "2026-01-10", "ai/x"),
            ("y2", "2026-01-11", "homelab/y"), ("s2", "2026-01-15", "ai/x", "homelab/y"),
            ("a3", "2026-01-20", "ai/x"), ("y3", "2026-01-21", "homelab/y"),
            ("s3", "2026-01-25", "ai/x", "homelab/y")):
        refs[name] = chat(tmp_path, name, day, *topics)
    shared = [refs["s1"], refs["s2"], refs["s3"]]
    bot = PageBot(big={"ai/x", "homelab/y"},
                  splits={"ai/x": {"skills": shared}, "homelab/y": {"tools": shared}})
    report, state = run(tmp_path, bot, page_rules=SPLIT)
    assert report.failures == []
    assert [labels(tmp_path, ref) for ref in shared] == [["ai/x/skills", "homelab/y/tools"]] * 3
    assert [(kind, topic) for kind, topic, _ in bot.did()] == [
        ("page", "ai/x"), ("page", "homelab/y"), ("split", "ai/x"), ("split", "homelab/y"),
        ("page", "ai/x"), ("page", "ai/x/skills"), ("page", "homelab/y"),
        ("page", "homelab/y/tools")]
    assert counts(report) == (2, 0, 2, 0, 2)
    assert list(data(tmp_path, "ai/x").sources) == [refs["a1"], refs["a2"], refs["a3"]]
    assert list(data(tmp_path, "homelab/y").sources) == [refs["y1"], refs["y2"], refs["y3"]]
    for topic, sub in (("ai/x", "ai/x/skills"), ("homelab/y", "homelab/y/tools")):
        saved = data(tmp_path, topic)
        assert (saved.reason, saved.split_checked, saved.split_into) == ("split", 3, (sub,))
        assert list(data(tmp_path, sub).sources) == shared
        assert state.model.topics[sub].status == "topic"
        assert valid(tmp_path, topic) == [] and valid(tmp_path, sub) == []


def test_page_failed_before_the_split_is_not_tried_again_in_the_run(tmp_path):
    _split_wiki(tmp_path)
    chats(tmp_path, "y", "homelab/y")
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": [
        "2026/s1", "2026/s2", "2026/s3"]}}, script={"homelab/y": [RuntimeError("down")]})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert [(kind, topic) for kind, topic, _ in bot.did()] == [
        ("page", "ai/x"), ("page", "homelab/y"), ("split", "ai/x"), ("page", "ai/x"),
        ("page", "ai/x/skills")]
    assert report.failures == [("homelab/y", "down")]


def test_split_checked_counts_the_sources_after_the_split(tmp_path):
    r = _split_wiki(tmp_path)
    # A chat of the subtopic ai/x/minor, which has no page, flows into ai/x as well. A split
    # never moves it sideways: its label stays, and so does the chat on ai/x.
    m1 = chat(tmp_path, "m1", "2026-01-27", "ai/x/minor")
    minor = (tmp_path / "chats" / f"{m1}.md").read_bytes()
    group = [r["s1"], r["s2"], r["s3"], m1]
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": group}})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert report.failures == []
    # The split saw the direct subtopics of the page, and the slug they would take.
    assert "Existing subtopics (slug · description):\n- minor\n" in bot.calls[1].user
    assert (tmp_path / "chats" / f"{m1}.md").read_bytes() == minor
    parent = data(tmp_path, "ai/x")
    assert list(parent.sources) == [r["a1"], r["a2"], r["a3"], m1]
    assert parent.split_checked == 4
    assert list(data(tmp_path, "ai/x/skills").sources) == group[:3]
    calls = len(bot.calls)
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert len(bot.calls) == calls


def test_split_into_an_existing_subtopic_counts_its_chats(tmp_path):
    r = _split_wiki(tmp_path)
    m1 = chat(tmp_path, "m1", "2026-01-02", "ai/x/minor")
    m2 = chat(tmp_path, "m2", "2026-01-03", "ai/x/minor")
    # The model reuses the slug of the subtopic without a page for one chat: with the two it
    # has, the subtopic is promoted, so the group is kept.
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"minor": [r["s3"]]}})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert (report.failures, report.splits) == ([], 1)
    assert labels(tmp_path, r["s3"]) == ["ai/x/minor"]
    assert list(data(tmp_path, "ai/x/minor").sources) == [m1, m2, r["s3"]]
    assert data(tmp_path, "ai/x").split_into == ("ai/x/minor",)


def test_split_undone_in_topics_toml_is_not_done_again(tmp_path):
    days = BIG_DAYS + ("2026-02-01", "2026-02-05")
    refs = [chat(tmp_path, f"big{i}", day, "ai/big") for i, day in enumerate(days, 1)]
    bot = PageBot(big={"ai/big"}, splits={"ai/big": {"alpha": refs[:4]}})
    run(tmp_path, bot, page_rules=SPLIT)
    assert labels(tmp_path, refs[0]) == ["ai/big/alpha"]
    assert data(tmp_path, "ai/big").split_checked == 4
    # The user undoes the split: the subtopic is an alias of the page's topic. Its chats come
    # back, so the page is due for a split check again, and the model names the same group anew.
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/big"]\naliases = ["ai/big/alpha"]\n', encoding="utf-8")
    chats_before = {path: text for path, text in files(tmp_path).items()
                    if path.startswith("chats/")}
    bot = PageBot(big={"ai/big"}, splits={"ai/big": {"first-steps": refs[:4]}})
    report, _ = run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert bot.did() == [("page", "ai/big", tuple(refs)), ("split", "ai/big", tuple(refs))]
    # topics.toml wins: an alias label of the page's topic below it is never moved.
    assert {path: text for path, text in files(tmp_path).items()
            if path.startswith("chats/")} == chats_before
    assert (report.failures, counts(report)) == ([], (0, 0, 1, 1, 0))
    saved = data(tmp_path, "ai/big")
    assert (list(saved.sources), saved.reason, saved.split_checked) == (refs, "late chat", 8)
    assert not (tmp_path / page_file("ai/big/alpha")).exists()
    assert not (tmp_path / data_path("ai/big/alpha")).exists()
    bot = PageBot(big={"ai/big"}, splits={"ai/big": {"first-steps": refs[:4]}})
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert bot.calls == []


def test_failed_rebuild_after_a_split_counts_the_chats_that_stay(tmp_path):
    r = _split_wiki(tmp_path)
    skills = [r["s1"], r["s2"], r["s3"]]
    bot = PageBot(big={"ai/x"}, splits={"ai/x": {"skills": skills}},
                  script={"ai/x": [None, RuntimeError("endpoint down")]})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert report.failures == [("ai/x", "endpoint down")]
    saved = data(tmp_path, "ai/x")
    # The data is still that of before the split, with all six sources; the split was checked
    # at the three chats that stay.
    assert (len(saved.sources), saved.split_checked, saved.split_into) == (
        6, 3, ("ai/x/skills",))
    # The next run rebuilds the page; it is not split again.
    bot = PageBot(big={"ai/x"})
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert bot.did() == [("page", "ai/x", (r["a1"], r["a2"], r["a3"]))]
    assert data(tmp_path, "ai/x").reason == "source removed"


# The answer of a page call cut off at the output limit.
CUT_OFF = Completion('{"title": "Page', "length", 100, 8192)
BIG_DAYS = ("2026-01-01", "2026-01-05", "2026-01-10", "2026-01-16", "2026-01-20", "2026-01-25")
MORE_DAYS = ("2026-02-01", "2026-02-05", "2026-02-10")


def _grown_big_page(root):
    """ai/big with six chats, split-checked without a split, then grown by promote_chats chats:
    (the first six refs, the three new ones)."""
    refs = [chat(root, f"big{i}", day, "ai/big") for i, day in enumerate(BIG_DAYS, 1)]
    run(root, PageBot(big={"ai/big"}), page_rules=SPLIT)
    assert data(root, "ai/big").split_checked == 6
    more = [chat(root, f"big{i}", day, "ai/big") for i, day in enumerate(MORE_DAYS, 7)]
    return refs, more


def test_page_cut_off_at_the_output_limit_is_split_not_folded_again(tmp_path):
    refs, more = _grown_big_page(tmp_path)
    # The fold's answer no longer fits the output limit; the split it is due for still runs, on
    # the page as stored, and pass 2 rebuilds the page from the chats that stay.
    bot = PageBot(big={"ai/big"}, splits={"ai/big": {"alpha": refs[:4]}},
                  script={"ai/big": [CUT_OFF]})
    report, _ = run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert bot.did() == [
        ("page", "ai/big", tuple(more)), ("split", "ai/big", tuple(refs + more)),
        ("page", "ai/big", tuple(refs[4:] + more)), ("page", "ai/big/alpha", tuple(refs[:4]))]
    # The cut-off fold is no failure any more: the rebuild after the split replaced it.
    assert report.failures == []
    assert counts(report) == (1, 0, 1, 0, 1)
    assert [labels(tmp_path, ref) for ref in refs[:4]] == [["ai/big/alpha"]] * 4
    saved = data(tmp_path, "ai/big")
    assert list(saved.sources) == refs[4:] + more
    assert (saved.reason, saved.regenerated) == ("split", LATER)
    assert (saved.split_checked, saved.split_on, saved.split_into) == (
        5, LATER, ("ai/big/alpha",))
    assert valid(tmp_path, "ai/big") == [] and valid(tmp_path, "ai/big/alpha") == []
    bot = PageBot(big={"ai/big"})
    run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert bot.calls == []


def test_page_cut_off_without_a_split_stays_a_failure(tmp_path):
    refs, more = _grown_big_page(tmp_path)
    written = page(tmp_path, "ai/big")
    # Without the LLM both the fold and the split fail; the page is listed once.
    report, _ = run(tmp_path, UnreachableLLM(), page_rules=SPLIT, today=LATER)
    assert report.failures == [("ai/big", UNREACHABLE)]
    bot = PageBot(big={"ai/big"}, script={"ai/big": [CUT_OFF]})
    report, _ = run(tmp_path, bot, page_rules=SPLIT, today=LATER)
    assert [(kind, topic) for kind, topic, _ in bot.did()] == [
        ("page", "ai/big"), ("split", "ai/big")]
    assert report.failures == [("ai/big", LENGTH_ERROR.format(limit=""))]
    assert page(tmp_path, "ai/big") == written
    saved = data(tmp_path, "ai/big")
    # Checked at the chats that flow into the page, not at the sources folded so far.
    assert (list(saved.sources), saved.split_checked) == (refs, 9)


# --- interruptions ---

def test_interrupted_run_continues_without_double_sources(tmp_path):
    a = chats(tmp_path, "a", "ai/a")
    b = chats(tmp_path, "b", "ai/b")
    with pytest.raises(Killed):
        run(tmp_path, PageBot(script={"ai/b": [Killed()]}))
    # The first page's data was written as soon as it was folded.
    done = (tmp_path / data_path("ai/a")).read_bytes()
    assert not (tmp_path / data_path("ai/b")).exists()
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert bot.did() == [("page", "ai/b", tuple(b))]
    assert (tmp_path / data_path("ai/a")).read_bytes() == done
    assert list(data(tmp_path, "ai/a").sources) == a
    assert list(data(tmp_path, "ai/b").sources) == b
    assert counts(report) == (1, 0, 0, 0, 0)
    assert valid(tmp_path, "ai/a") == [] and valid(tmp_path, "ai/b") == []


def test_failed_rebuild_keeps_the_batches_done_and_continues_as_fold(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    one_each = PageRules(batch_tokens=1)              # every chat is a batch of its own
    bot = PageBot(script={"ai/x": [None, None, RuntimeError("endpoint down")]})
    report, _ = run(tmp_path, bot, page_rules=one_each)
    assert bot.did() == [("page", "ai/x", (ref,)) for ref in x]
    assert report.failures == [("ai/x", "endpoint down")]
    assert counts(report) == (0, 0, 0, 0, 0)
    saved = data(tmp_path, "ai/x")
    assert list(saved.sources) == x[:2]
    assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 0)
    # The batches done are in the data; the page waits for a run that finishes it.
    assert not (tmp_path / page_file("ai/x")).exists()
    assert (report.statuses["ai/x"].behind, report.statuses["ai/x"].linkable) == (1, False)
    bot = PageBot()
    report, _ = run(tmp_path, bot, page_rules=one_each, today=LATER)
    assert bot.did() == [("page", "ai/x", (x[2],))]
    saved = data(tmp_path, "ai/x")
    assert list(saved.sources) == x
    assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 1)
    assert counts(report) == (0, 1, 0, 0, 0)
    assert valid(tmp_path, "ai/x") == []
    # A rebuild of the written page that fails after its first batch leaves the page as it was.
    early = chat(tmp_path, "x0", "2025-12-20", "ai/x")
    written = (tmp_path / page_file("ai/x")).read_bytes()
    bot = PageBot(script={"ai/x": [None, RuntimeError("endpoint down")]})
    report, _ = run(tmp_path, bot, page_rules=one_each, today=LATER)
    assert bot.did() == [("page", "ai/x", (early,)), ("page", "ai/x", (x[0],))]
    assert report.failures == [("ai/x", "endpoint down")]
    assert (tmp_path / page_file("ai/x")).read_bytes() == written
    assert list(data(tmp_path, "ai/x").sources) == [early]
    assert (report.statuses["ai/x"].behind, report.statuses["ai/x"].linkable) == (3, True)
    # The next run folds the rest onto it, and writes the page.
    bot = PageBot()
    report, _ = run(tmp_path, bot, page_rules=one_each, today=LATER)
    assert bot.did() == [("page", "ai/x", (ref,)) for ref in x]
    saved = data(tmp_path, "ai/x")
    assert list(saved.sources) == [early, *x]
    assert (saved.regenerated, saved.reason, saved.since_regen) == (LATER, "late chat", 3)
    assert "4 Chats · 2025-12-20 – 2026-01-20" in page(tmp_path, "ai/x")


# --- rendering ---

def test_parent_page_lists_subpages_with_their_description(tmp_path):
    # Every chat of ai/x is one of ai/x/y: the parent page has no chats of its own.
    y = chats(tmp_path, "y", "ai/x/y")
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert bot.did() == [("page", "ai/x/y", tuple(y))]
    assert counts(report) == (2, 0, 0, 0, 0)
    # An empty rebuild needs no call, but its page data is written all the same.
    saved = data(tmp_path, "ai/x")
    assert (saved.content, saved.sources) == (PageContent.empty("ai/x"), {})
    assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 0)
    text = page(tmp_path, "ai/x")
    assert "\n## Unterthemen\n\n- [Page ai/x/y](x/y.md): About ai/x/y. (3)\n" in text
    assert "\n## Aktueller Stand\n\n—\n" in text
    assert "↑ [X](../x.md)" in page(tmp_path, "ai/x/y")
    assert valid(tmp_path, "ai/x") == [] and valid(tmp_path, "ai/x/y") == []
    # It is not rebuilt again.
    before, bot = files(tmp_path), PageBot()
    run(tmp_path, bot, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)


def test_first_run_links_only_pages_that_exist_after_it(tmp_path):
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "y", "ai/x/y", ("2026-01-02", "2026-01-11", "2026-01-21"))
    chats(tmp_path, "z", "ai/x/z", ("2026-01-03", "2026-01-12", "2026-01-22"))
    bot = PageBot(script={"ai/x/z": [RuntimeError("endpoint down")]})
    report, _ = run(tmp_path, bot)
    assert report.failures == [("ai/x/z", "endpoint down")]
    # Parent and subpage are both new: each links the other; the page that failed is text.
    text = page(tmp_path, "ai/x")
    assert ("\n## Unterthemen\n\n- [Page ai/x/y](x/y.md): About ai/x/y. (3)\n"
            "- ai/x/z: (3)\n") in text
    assert "↑ [Page ai/x](../x.md)" in page(tmp_path, "ai/x/y")
    assert valid(tmp_path, "ai/x") == [] and valid(tmp_path, "ai/x/y") == []
    assert not (tmp_path / page_file("ai/x/z")).exists()


def test_failed_page_never_written_is_text_even_with_batches_done(tmp_path):
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "z", "ai/x/z", ("2026-01-03", "2026-01-12", "2026-01-22"))
    bot = PageBot(script={"ai/x/z": [None, RuntimeError("endpoint down")]})
    report, state = run(tmp_path, bot, page_rules=PageRules(batch_tokens=1))
    assert report.failures == [("ai/x/z", "endpoint down")]
    assert list(data(tmp_path, "ai/x/z").sources) == ["2026/z1"]
    assert not (tmp_path / page_file("ai/x/z")).exists()
    # Its title is known from the batch done, but there is no page to link.
    assert "\n## Unterthemen\n\n- Page ai/x/z: About ai/x/z. (3)\n" in page(tmp_path, "ai/x")
    assert valid(tmp_path, "ai/x") == []
    assert report.statuses["ai/x/z"].linkable is False
    index = render_index(state.model, state.chats, report.statuses, RULES, GERMAN)
    assert "\n  - ai/x/z · 3 Chats · 03.01.2026 – 22.01.2026\n" in index
    assert "pages/ai/x/z.md" not in index


def test_invalid_page_is_a_failure_and_the_old_page_stays(tmp_path):
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    old = files(tmp_path)
    # A template with a second H1 renders no valid page.
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER, template=TEMPLATE + "\n# Again\n")
    assert report.failures == [("ai/x", "invalid page: expected exactly one H1, found 2")]
    assert (bot.calls, files(tmp_path)) == ([], old)
    # A page never written stays unwritten; its data is there for the next run.
    chats(tmp_path, "y", "homelab/y")
    report, _ = run(tmp_path, PageBot(), template=TEMPLATE + "\n# Again\n")
    assert [topic for topic, _ in report.failures] == ["ai/x", "homelab/y"]
    assert not (tmp_path / page_file("homelab/y")).exists()
    assert (tmp_path / data_path("homelab/y")).exists()


def test_see_also_links_and_findings(tmp_path):
    (tmp_path / "_meta").mkdir()
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/x"]\nsee_also = ["notes/setup.md", "homelab/y", "notes/missing.md", '
        '"web/none"]\n', encoding="utf-8")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "setup.md").write_text('---\ntitle: "Setup notes"\n---\n# Setup\n',
                                                 encoding="utf-8")
    chat(tmp_path, "x1", "2026-01-01", "ai/x", "homelab/y", "garden/z")
    chat(tmp_path, "x2", "2026-01-10", "ai/x", "homelab/y")
    chat(tmp_path, "x3", "2026-01-20", "ai/x", "garden/z")
    chat(tmp_path, "y3", "2026-01-21", "homelab/y")
    chat(tmp_path, "z3", "2026-01-22", "garden/z")
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert [call.topic for call in bot.calls] == ["ai/x", "garden/z", "homelab/y"]
    # The see_also entries in their order, then the related pages; homelab/y is one of the
    # see_also entries and not listed twice.
    assert ("\n**Hängt zusammen mit:** [Setup notes](../../notes/setup.md) · "
            "[Page homelab/y](../homelab/y.md) · [Page garden/z](../garden/z.md) (2)\n"
            ) in page(tmp_path, "ai/x")
    assert report.problems == ["see_also 'notes/missing.md' of 'ai/x': no such file",
                               "see_also 'web/none' of 'ai/x': no page for this topic"]
    assert valid(tmp_path, "ai/x") == []


def test_chat_file_without_a_ref_is_a_problem(tmp_path):
    chats(tmp_path, "x", "ai/x")
    odd = chat(tmp_path, "x4", "2026-01-25", "ai/x")
    (tmp_path / "chats" / f"{odd}.md").rename(tmp_path / "chats" / "2026" / "Odd_Name.md")
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert report.problems == ["chats/2026/Odd_Name.md: the file name does not fit "
                               "chats/<year>/<name>.md; it is left out of the pages"]
    assert len(bot.calls[0].new) == 3
