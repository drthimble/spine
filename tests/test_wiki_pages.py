"""The page step of a wiki run (update_pages) on a plain folder: chat files written by a helper,
the state read back with read_state, and a scripted LLM that answers from the refs it is shown."""
import json
import os
import re
from dataclasses import dataclass, field

import pytest

from spine.enrich.llm import Completion, LLMTally
from spine.wiki.chatfile import body_of, fingerprint, replace_body
from spine.wiki.frontmatter import parse_front_matter
from spine.wiki.pagefile import (data_path, parse_page_data, template_headings,
                                 validate_page)
from spine.wiki.pages import ALL, PageStatus, update_pages
from spine.wiki.paths import load_paths
from spine.wiki.plan import PageRules
from spine.wiki.report import render_index
from spine.wiki.sources import NOT_HERE, scan_pages
from spine.wiki.state import read_state
from spine.wiki.topics import Rules
from tests.helpers import LENGTH_ERROR
from tests.wiki_helpers import (GERMAN, PAGE_TEMPLATE, UNREACHABLE, UnreachableLLM, page_file,
                                page_setup, suffixes)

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


# The suffixes of new pages per wiki, over all its runs: aaaaaa, bbbbbb, …
_SUFFIXES: dict = {}


def run(root, bot=None, *, today: str = TODAY, force=(), page_rules: PageRules = PageRules(),
        progress=None, template: str = TEMPLATE, link_lists: bool = True):
    """update_pages on the wiki at `root`, the LLM `bot` (None: UnreachableLLM); new pages get
    the suffixes aaaaaa, bbbbbb, … in the order the runs on `root` make them."""
    state = read_state(root, RULES, today)
    setup = page_setup(bot, page_rules=page_rules, template=template, chars_per_token=3.0,
                       progress=progress, suffix=_SUFFIXES.setdefault(str(root), suffixes()))
    return update_pages(root, state, RULES, setup, today=today, force=force,
                        link_lists=link_lists)


def files(root) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def data(root, topic: str):
    return parse_page_data((root / data_path(topic)).read_text(encoding="utf-8"), topic)


def page(root, topic: str) -> str:
    return (root / page_file(root, topic)).read_text(encoding="utf-8")


def valid(root, topic: str) -> list[str]:
    return validate_page(page(root, topic), HEADINGS, lambda path: (root / path).is_file(),
                         page_file(root, topic))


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
            ref: fingerprint(body_of((tmp_path / "chats" / f"{ref}.md").read_text(
                encoding="utf-8")))
            for ref in refs}
        assert (saved.regenerated, saved.reason, saved.since_regen) == (TODAY, "new", 0)
        assert saved.content.title == f"Page {topic}"
        assert valid(tmp_path, topic) == []
        assert parse_front_matter(page(tmp_path, topic))["synthesized"] is True
    # The chats were sent with the body of their files, after the front matter.
    assert "Labels for this topic: ai/x\n# Chat x1\n\nSummary." in bot.calls[0].user
    # Each page in a folder named after the first segment of its topic.
    assert load_paths(tmp_path) == {"ai/x": "ai/x-aaaaaa.md", "homelab/y": "homelab/y-bbbbbb.md"}
    assert not (tmp_path / "_meta" / "pages" / "web").exists()
    assert report.statuses == {
        "ai/x": PageStatus(topic="ai/x", title="Page ai/x", description="About ai/x.",
                           path="ai/x-aaaaaa.md", regenerated=TODAY, reason="new",
                           split_on=None, split_into=(), tokens=None, split_checked=None,
                           behind=0, linkable=True),
        "homelab/y": PageStatus(topic="homelab/y", title="Page homelab/y",
                                description="About homelab/y.", path="homelab/y-bbbbbb.md",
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
    assert saved.sources[x[1]] == fingerprint(body_of(file.read_text(encoding="utf-8")))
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
    for path in (page_file(tmp_path, "ai/a"), data_path("ai/a")):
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
    # Only the path the page will get is kept.
    assert sorted(files(tmp_path)) == ["_meta/paths.toml", *(f"chats/2026/x{i}.md"
                                                             for i in (1, 2, 3))]
    assert report.statuses["ai/x"].behind == 3


def test_a_page_of_spines_edited_by_hand_is_rendered_anew(tmp_path):
    """A page of spine's edited by hand (its front matter still names spine and the topic) is
    rendered anew from its data, without a call."""
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    rendered = page(tmp_path, "ai/x")
    (tmp_path / page_file(tmp_path, "ai/x")).write_text(
        '---\nauthor: "spine"\ntopic_id: "ai/x"\ntitle: "X by hand"\n---\n# X\n',
        encoding="utf-8")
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
    assert "\n- [2026/x2](../chats/2026/x2.md)\n" in page(tmp_path, "ai/x")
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
    w = chats(tmp_path, "w", "web/old")
    run(tmp_path, PageBot())
    for ref in w:                                         # web/old loses its page
        (tmp_path / "chats" / f"{ref}.md").unlink()
    folder = tmp_path / "web"
    folder.chmod(0o555)                                   # its page cannot be removed
    try:
        report, _ = run(tmp_path, PageBot(), today=LATER)
    finally:
        folder.chmod(0o755)
    assert report.failures == [("web/old", "Permission denied")]
    # The data and the path stay: the next run deletes the page.
    assert (tmp_path / data_path("web/old")).exists()
    assert load_paths(tmp_path) == {"web/old": "web/old-aaaaaa.md"}
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert (report.failures, report.deleted, report.deleted_paths) == (
        [], 1, ("web/old-aaaaaa.md",))
    assert not folder.exists() and not (tmp_path / "_meta" / "pages" / "web").exists()
    assert load_paths(tmp_path) == {}


def test_a_page_broken_by_hand_or_adopted_stays_and_gets_a_new_page_beside_it(tmp_path):
    """A page of spine's whose front matter was broken by hand, or that a human adopted, is not
    spine's any more: it stays as it is, and its topic gets a new page next to it. The page
    data of a broken one stays (the fold goes on); an adopted one is a source of the topic of
    its tags, even when topics.toml renames that topic."""
    chats(tmp_path, "x", "ai/x")
    w = chats(tmp_path, "w", "web/old")
    run(tmp_path, PageBot())
    assert load_paths(tmp_path) == {"ai/x": "ai/x-aaaaaa.md", "web/old": "web/old-bbbbbb.md"}
    broken = page(tmp_path, "ai/x").replace('title: "Page ai/x"', "title Page ai/x", 1)
    (tmp_path / "ai" / "x-aaaaaa.md").write_text(broken, encoding="utf-8")
    adopted = page(tmp_path, "web/old").replace('author: "spine"', 'author: "tcgoellnitz"', 1)
    (tmp_path / "web" / "old-bbbbbb.md").write_text(adopted, encoding="utf-8")
    x4 = chat(tmp_path, "x4", "2026-02-01", "ai/x")
    # web/old is renamed: the adopted page's tag follows topics.toml.
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/new"]\naliases = ["web/old"]\n', encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert bot.did() == [("page", "ai/new", ("@web/old-bbbbbb.md", *w)),
                         ("page", "ai/x", (x4,))]
    assert (report.problems, report.failures, counts(report)) == ([], [], (1, 1, 0, 1, 0))
    assert [path for path, _ in report.unreadable_pages] == ["ai/x-aaaaaa.md"]
    assert report.foreign == ()
    assert (tmp_path / "ai" / "x-aaaaaa.md").read_text(encoding="utf-8") == broken
    assert (tmp_path / "web" / "old-bbbbbb.md").read_text(encoding="utf-8") == adopted
    assert load_paths(tmp_path) == {"ai/new": "web/new-cccccc.md", "ai/x": "ai/x-dddddd.md"}
    assert data(tmp_path, "ai/x").since_regen == 1
    assert not (tmp_path / data_path("web/old")).exists()
    assert valid(tmp_path, "ai/x") == [] and valid(tmp_path, "ai/new") == []


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a folder the user cannot change")
def test_a_page_that_cannot_be_written_fails_and_the_next_run_writes_it(tmp_path):
    """The page data is saved, but the page file cannot be written (a read-only folder): the
    page fails with the system's reason; the next run writes it from the saved data, without a
    call."""
    chats(tmp_path, "x", "ai/x")
    folder = tmp_path / "ai"
    folder.mkdir()
    folder.chmod(0o555)
    try:
        report, _ = run(tmp_path, PageBot())
    finally:
        folder.chmod(0o755)
    assert [topic for topic, _ in report.failures] == ["ai/x"]
    assert "ermission denied" in report.failures[0][1]
    assert data(tmp_path, "ai/x").reason == "new"
    assert not (tmp_path / "ai" / "x-aaaaaa.md").exists()
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (bot.calls, report.failures) == ([], [])
    assert valid(tmp_path, "ai/x") == []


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
    assert "\n- [Page ai/x/skills](skills-bbbbbb.md): About ai/x/skills. (3)\n" in page(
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
    assert "ai/big/alpha" not in load_paths(tmp_path)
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
    assert not (tmp_path / page_file(tmp_path, "ai/x")).exists()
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
    written = (tmp_path / page_file(tmp_path, "ai/x")).read_bytes()
    bot = PageBot(script={"ai/x": [None, RuntimeError("endpoint down")]})
    report, _ = run(tmp_path, bot, page_rules=one_each, today=LATER)
    assert bot.did() == [("page", "ai/x", (early,)), ("page", "ai/x", (x[0],))]
    assert report.failures == [("ai/x", "endpoint down")]
    assert (tmp_path / page_file(tmp_path, "ai/x")).read_bytes() == written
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
    assert counts(report) == (1, 0, 0, 0, 0)
    # A list of links, without a call and without page data.
    assert not (tmp_path / data_path("ai/x")).exists()
    text = page(tmp_path, "ai/x")
    assert parse_front_matter(text)["synthesized"] is False
    assert "\n## Unterthemen\n\n- [Page ai/x/y](y-bbbbbb.md): About ai/x/y. (3)\n" in text
    assert "\n## Seiten\n\n—\n" in text
    assert "↑ [X](x-aaaaaa.md)" in page(tmp_path, "ai/x/y")
    assert parse_front_matter(page(tmp_path, "ai/x/y"))["parent"] == "ai/x"
    assert valid(tmp_path, "ai/x/y") == []
    # It is not written again.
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
    assert ("\n## Unterthemen\n\n- [Page ai/x/y](y-bbbbbb.md): About ai/x/y. (3)\n"
            "- ai/x/z: (3)\n") in text
    assert "↑ [Page ai/x](x-aaaaaa.md)" in page(tmp_path, "ai/x/y")
    assert valid(tmp_path, "ai/x") == [] and valid(tmp_path, "ai/x/y") == []
    assert not (tmp_path / page_file(tmp_path, "ai/x/z")).exists()


def test_failed_page_never_written_is_text_even_with_batches_done(tmp_path):
    chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "z", "ai/x/z", ("2026-01-03", "2026-01-12", "2026-01-22"))
    bot = PageBot(script={"ai/x/z": [None, RuntimeError("endpoint down")]})
    report, state = run(tmp_path, bot, page_rules=PageRules(batch_tokens=1))
    assert report.failures == [("ai/x/z", "endpoint down")]
    assert list(data(tmp_path, "ai/x/z").sources) == ["2026/z1"]
    assert not (tmp_path / page_file(tmp_path, "ai/x/z")).exists()
    # Its title is known from the batch done, but there is no page to link.
    assert "\n## Unterthemen\n\n- Page ai/x/z: About ai/x/z. (3)\n" in page(tmp_path, "ai/x")
    assert valid(tmp_path, "ai/x") == []
    assert report.statuses["ai/x/z"].linkable is False
    index = render_index(state.model, state.chats, report.statuses, RULES, GERMAN)
    assert "\n  - ai/x/z · 3 Chats · 03.01.2026 – 22.01.2026\n" in index
    assert page_file(tmp_path, "ai/x/z") not in index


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
    assert not (tmp_path / page_file(tmp_path, "homelab/y")).exists()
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
    assert ("\n**Hängt zusammen mit:** [Setup notes](../notes/setup.md) · "
            "[Page homelab/y](../homelab/y-cccccc.md) · [Page garden/z](../garden/z-bbbbbb.md)"
            " (2)\n") in page(tmp_path, "ai/x")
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


# --- free folders: where a page lies, adopted pages, copies, link lists ---

def human(root, path: str, *tags: str, body: str = "Text.", title: str | None = None,
          author: str = "tcgoellnitz", description: str = "") -> str:
    """Write the human page `path` (`author`, `title` (else the file name), `tags`); its ref."""
    title = title or path.rsplit("/", 1)[-1].removesuffix(".md")
    front = {"author": author, "title": title, "description": description, "tags": list(tags)}
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("---\n" + "".join(f"{key}: {json.dumps(value)}\n"
                                      for key, value in front.items())
                    + f"---\n\n# {title}\n\n{body}\n", encoding="utf-8")
    return f"@{path}"


def _homelab(root) -> list[str]:
    """homelab/ports.md tagged homelab, three chats of homelab/backup-mac; their refs. The
    first run gives homelab the page homelab/homelab-aaaaaa.md, homelab/backup-mac
    homelab/backup-mac-bbbbbb.md."""
    human(root, "homelab/ports.md", "homelab", title="Ports", description="Alle Ports")
    return chats(root, "b", "homelab/backup-mac")


BACKUP = "homelab/backup-mac-bbbbbb.md"


def test_new_pages_beside_parent(tmp_path):
    b = _homelab(tmp_path)
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert (report.failures, report.problems) == ([], [])
    # The link list needs no call; the page of the chats does.
    assert bot.did() == [("page", "homelab/backup-mac", tuple(b))]
    assert load_paths(tmp_path) == {"homelab": "homelab/homelab-aaaaaa.md",
                                    "homelab/backup-mac": BACKUP}
    links = page(tmp_path, "homelab")
    front = parse_front_matter(links)
    assert (front["author"], front["topic_id"], front["synthesized"], front["parent"]) == (
        "spine", "homelab", False, None)
    assert "\n- [Ports](ports.md) — Alle Ports\n" in links
    assert "\n- [Page homelab/backup-mac](backup-mac-bbbbbb.md): About homelab/backup-mac. (3)\n" \
        in links
    assert not (tmp_path / data_path("homelab")).exists()
    text = page(tmp_path, "homelab/backup-mac")
    front = parse_front_matter(text)
    assert (front["synthesized"], front["parent"], front["updated"]) == (
        True, "homelab", "2026-01-20")
    assert "↑ [Homelab](homelab-aaaaaa.md)" in text
    assert valid(tmp_path, "homelab/backup-mac") == []
    assert validate_page(links, template_headings(GERMAN.links),
                         lambda path: (tmp_path / path).is_file(), "homelab/homelab-aaaaaa.md",
                         synthesized=False) == []
    status = report.statuses["homelab"]
    assert ([p.path for p in status.pages], status.linkable, status.title, status.path) == (
        ["homelab/ports.md"], True, "Homelab", "homelab/homelab-aaaaaa.md")
    status = report.statuses["homelab/backup-mac"]
    assert (status.pages, status.path) == ((), BACKUP)
    assert parse_front_matter(page(tmp_path, "homelab/backup-mac"))["synthesized"] is True
    # Nothing to do the next time.
    before, bot = files(tmp_path), PageBot()
    run(tmp_path, bot, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)


def test_moved_page_written_where_it_lies(tmp_path):
    """Review Focus: a person moves a topic page. The next run writes it where it lies now and
    makes none at the old place; the parent's page, the index and the registry name the new
    path."""
    _homelab(tmp_path)
    run(tmp_path, PageBot())
    (tmp_path / "infra").mkdir()
    (tmp_path / BACKUP).rename(tmp_path / "infra" / "backup.md")
    b4 = chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    bot = PageBot()
    report, state = run(tmp_path, bot, today=LATER)
    assert (report.failures, report.copies) == ([], ())
    assert bot.did() == [("page", "homelab/backup-mac", (b4,))]
    assert not (tmp_path / BACKUP).exists()
    assert sorted(path for path in files(tmp_path)
                  if "backup" in path and not path.startswith("_")) == ["infra/backup.md"]
    assert load_paths(tmp_path)["homelab/backup-mac"] == "infra/backup.md"
    moved = page(tmp_path, "homelab/backup-mac")
    assert f"Fact {b4}" in moved and "↑ [Homelab](../homelab/homelab-aaaaaa.md)" in moved
    assert "](../chats/2026/b4.md)" in moved
    assert valid(tmp_path, "homelab/backup-mac") == []
    assert "- [Page homelab/backup-mac](../infra/backup.md): " in page(tmp_path, "homelab")
    assert report.statuses["homelab/backup-mac"].path == "infra/backup.md"
    index = render_index(state.model, state.chats, report.statuses, RULES, GERMAN)
    assert "[Page homelab/backup-mac](infra/backup.md)" in index


def test_a_topic_page_moved_into_chats_is_no_page_of_its_topic(tmp_path):
    """A person moves a topic page into chats/, where no topic page may lie: three runs name it
    (unreadable), leave it as it is and write the page again at its kept path; paths.toml stays
    readable and never names chats/."""
    human(tmp_path, "kitchen/seitan.md", "kitchen", title="Seitan")
    run(tmp_path)
    kept = load_paths(tmp_path)["kitchen"]
    moved = tmp_path / "chats" / "2026" / "kitchen.md"
    moved.parent.mkdir(parents=True)
    (tmp_path / kept).rename(moved)
    text = moved.read_bytes()
    for _ in range(3):
        report, _ = run(tmp_path, today=LATER)
        assert (report.failures, report.problems, report.copies) == ([], [], ())
        assert report.unreadable_pages == (("chats/2026/kitchen.md", NOT_HERE),)
        assert load_paths(tmp_path) == {"kitchen": kept}
        assert moved.read_bytes() == text
        assert "[Seitan](seitan.md)" in page(tmp_path, "kitchen")


def test_a_tag_chats_gets_its_page_at_the_root(tmp_path):
    human(tmp_path, "notes/export.md", "chats", title="Export")
    report, _ = run(tmp_path)
    assert (report.failures, report.problems) == ([], [])
    assert load_paths(tmp_path) == {"chats": "chats-aaaaaa.md"}
    assert "[Export](notes/export.md)" in page(tmp_path, "chats")


def test_copy_left_and_reported(tmp_path):
    _homelab(tmp_path)
    run(tmp_path, PageBot())
    copy = tmp_path / "other" / "copy.md"
    copy.parent.mkdir()
    copy.write_bytes((tmp_path / BACKUP).read_bytes())
    copied = copy.read_bytes()
    b4 = chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert copy.read_bytes() == copied
    assert report.copies == (("other/copy.md", "homelab/backup-mac"),)
    assert page_file(tmp_path, "homelab/backup-mac") == BACKUP
    assert f"Fact {b4}" in page(tmp_path, "homelab/backup-mac")


def test_adopted_page_gets_new_page_beside_it(tmp_path):
    """Review Focus: a person adopts the topic page in the same run as a new chat. The adopted
    file stays byte for byte; the topic gets a new page next to it, which takes the adopted page
    as a source (its tags name the topic) and keeps the page data."""
    b = _homelab(tmp_path)
    run(tmp_path, PageBot())
    adopted = page(tmp_path, "homelab/backup-mac").replace('author: "spine"',
                                                           'author: "tcgoellnitz"', 1)
    (tmp_path / BACKUP).write_text(adopted, encoding="utf-8")
    b4 = chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (report.failures, report.copies, report.unreadable_pages) == ([], (), ())
    assert (tmp_path / BACKUP).read_text(encoding="utf-8") == adopted
    new = "homelab/backup-mac-cccccc.md"
    assert page_file(tmp_path, "homelab/backup-mac") == new
    assert bot.did() == [("page", "homelab/backup-mac", (f"@{BACKUP}", b4))]
    assert f"\n### @{BACKUP} · human · tcgoellnitz · 2026-01-20 · Page homelab/backup-mac\n" \
        in bot.calls[0].user
    saved = data(tmp_path, "homelab/backup-mac")
    assert (saved.reason, saved.regenerated, saved.since_regen) == ("new", TODAY, 2)
    assert list(saved.sources) == [*b, f"@{BACKUP}", b4]
    text = page(tmp_path, "homelab/backup-mac")
    assert "**Geprüft:** [Page homelab/backup-mac](backup-mac-bbbbbb.md)" in text
    assert valid(tmp_path, "homelab/backup-mac") == []
    assert "- [Page homelab/backup-mac](backup-mac-cccccc.md): " in page(tmp_path, "homelab")
    # The next run: nothing to do, the adopted file still as it is.
    before, bot = files(tmp_path), PageBot()
    run(tmp_path, bot, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)


def test_changed_human_pages_fold_once(tmp_path):
    a = human(tmp_path, "homelab/a.md", "homelab/backup-mac", body="A one.")
    c = human(tmp_path, "homelab/c.md", "homelab/backup-mac", body="C one.")
    b = chats(tmp_path, "b", "homelab/backup-mac")
    bot = PageBot()
    run(tmp_path, bot)
    assert bot.did() == [("page", "homelab/backup-mac", (a, c, *b))]
    human(tmp_path, "homelab/a.md", "homelab/backup-mac", body="A two.")
    human(tmp_path, "homelab/c.md", "homelab/backup-mac", body="C two.")
    b4 = chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    bot, seen = PageBot(), []
    report, _ = run(tmp_path, bot, today=LATER, progress=seen.append)
    assert bot.did() == [("page", "homelab/backup-mac", (a, c, b4))]
    assert seen == ["page homelab/backup-mac: fold (1 chats, 2 pages)"]
    assert counts(report) == (0, 1, 0, 0, 0)
    saved = data(tmp_path, "homelab/backup-mac")
    assert (saved.reason, saved.regenerated, saved.since_regen) == ("new", TODAY, 3)
    pages = scan_pages(tmp_path, ()).pages
    assert saved.sources[a] == pages["homelab/a.md"].body_fp
    assert saved.sources[c] == pages["homelab/c.md"].body_fp


def test_facts_wiki_without_chats(tmp_path):
    """Review Focus: a wiki of human pages only: no LLM call, a link list per tag, no page
    data."""
    human(tmp_path, "homelab/ports.md", "homelab", title="Ports")
    human(tmp_path, "homelab/hosts.md", "Homelab", title="Hosts")
    human(tmp_path, "kitchen/seitan.md", "kitchen", title="Seitan", description="Ein Rezept.")
    report, _ = run(tmp_path, None)
    assert (report.failures, report.problems, report.tally) == ([], [], LLMTally())
    assert load_paths(tmp_path) == {"homelab": "homelab/homelab-aaaaaa.md",
                                    "kitchen": "kitchen/kitchen-bbbbbb.md"}
    assert not (tmp_path / "_meta" / "pages").exists()
    assert "\n- [Hosts](hosts.md)\n- [Ports](ports.md)\n" in page(tmp_path, "homelab")
    assert "\n- [Seitan](seitan.md) — Ein Rezept.\n" in page(tmp_path, "kitchen")
    assert sorted(report.statuses) == ["homelab", "kitchen"]
    assert not any(parse_front_matter(page(tmp_path, topic))["synthesized"]
                   for topic in ("homelab", "kitchen"))
    assert counts(report) == (0, 0, 0, 0, 0)
    before = files(tmp_path)
    run(tmp_path, None, today=LATER)
    assert files(tmp_path) == before


@pytest.mark.parametrize("old, new, homelab, path", [
    ("web/old", "ai/new", False, "web/old-aaaaaa.md"),           # into another tag
    ("homelab/backup-mac", "homelab/backup", True, BACKUP),      # within its tag
])
def test_renamed_topic_keeps_its_page(tmp_path, old, new, homelab, path):
    """A topic renamed by an alias keeps its page where it lies; only its page data is made
    anew. The old page data is gone, and the folders it was alone in; nothing is deleted from
    the pages or left as a copy."""
    refs = _homelab(tmp_path) if homelab else chats(tmp_path, "w", old)
    run(tmp_path, PageBot())
    (tmp_path / "_meta" / "topics.toml").write_text(
        f'[topics."{new}"]\naliases = ["{old}"]\n', encoding="utf-8")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (report.failures, counts(report)) == ([], (1, 0, 0, 1, 0))
    assert bot.did() == [("page", new, tuple(refs))]
    assert load_paths(tmp_path)[new] == path and old not in load_paths(tmp_path)
    assert parse_front_matter(page(tmp_path, new))["topic_id"] == new
    assert valid(tmp_path, new) == []
    assert (report.deleted_paths, report.copies) == ((), ())
    assert not (tmp_path / data_path(old)).exists()
    assert not (tmp_path / "_meta" / "pages" / "web").exists()
    assert new in report.statuses and old not in report.statuses


def test_two_registry_keys_of_one_topic_keep_the_one_equal_to_it(tmp_path):
    """Two topics merged by an alias: the page of the topic that stays is kept, the other is a
    copy, left as it is."""
    x = chats(tmp_path, "x", "ai/x")
    chats(tmp_path, "y", "ai/y")
    run(tmp_path, PageBot())
    old = (tmp_path / "ai" / "y-bbbbbb.md").read_bytes()
    (tmp_path / "_meta" / "topics.toml").write_text(
        '[topics."ai/x"]\naliases = ["ai/y"]\n', encoding="utf-8")
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert load_paths(tmp_path) == {"ai/x": "ai/x-aaaaaa.md"}
    assert report.copies == (("ai/y-bbbbbb.md", "ai/x"),)
    assert (tmp_path / "ai" / "y-bbbbbb.md").read_bytes() == old
    assert set(x) <= set(data(tmp_path, "ai/x").sources)


def test_registered_missing_recreated(tmp_path):
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    path = page_file(tmp_path, "ai/x")
    written = (tmp_path / path).read_bytes()
    (tmp_path / path).unlink()
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (bot.calls, report.failures) == ([], [])
    assert (tmp_path / path).read_bytes() == written
    assert page_file(tmp_path, "ai/x") == path


def test_two_copies_none_registered_pause(tmp_path):
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    path = page_file(tmp_path, "ai/x")
    text = (tmp_path / path).read_bytes()
    for copy in ("a/one.md", "b/two.md"):
        (tmp_path / copy).parent.mkdir()
        (tmp_path / copy).write_bytes(text)
    (tmp_path / path).unlink()
    chat(tmp_path, "x4", "2026-02-01", "ai/x")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (bot.calls, report.failures) == ([], [])
    assert report.copies == (("a/one.md", "ai/x"), ("b/two.md", "ai/x"))
    assert not (tmp_path / path).exists()
    assert [(tmp_path / copy).read_bytes() for copy in ("a/one.md", "b/two.md")] == [text] * 2
    assert load_paths(tmp_path) == {"ai/x": path}
    assert (report.statuses["ai/x"].linkable, report.statuses["ai/x"].behind) == (False, 1)


def test_orphan_deleted_only_if_spines(tmp_path):
    x = chats(tmp_path, "x", "ai/x")
    y = chats(tmp_path, "y", "ai/y")
    run(tmp_path, PageBot())
    paths = load_paths(tmp_path)
    assert paths == {"ai/x": "ai/x-aaaaaa.md", "ai/y": "ai/y-bbbbbb.md"}
    adopted = (page(tmp_path, "ai/y").replace('author: "spine"', 'author: "tcgoellnitz"', 1)
               .replace('tags: ["ai/y"]', "tags: []", 1))
    (tmp_path / paths["ai/y"]).write_text(adopted, encoding="utf-8")
    for ref in (*x, *y):
        (tmp_path / "chats" / f"{ref}.md").unlink()
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert report.failures == []
    assert (report.deleted, report.deleted_paths) == (2, ("ai/x-aaaaaa.md",))
    assert not (tmp_path / "ai" / "x-aaaaaa.md").exists()
    assert (tmp_path / "ai" / "y-bbbbbb.md").read_text(encoding="utf-8") == adopted
    assert [page.path for page in report.loose] == ["ai/y-bbbbbb.md"]
    assert not (tmp_path / "_meta" / "pages" / "ai").exists()
    assert load_paths(tmp_path) == {}
    assert report.statuses == {}


def test_links_form_drops_page_data(tmp_path):
    human(tmp_path, "homelab/ports.md", "homelab/backup-mac", title="Ports")
    b = chats(tmp_path, "b", "homelab/backup-mac")
    run(tmp_path, PageBot())
    path = page_file(tmp_path, "homelab/backup-mac")
    assert parse_front_matter(page(tmp_path, "homelab/backup-mac"))["synthesized"] is True
    for ref in b:
        (tmp_path / "chats" / f"{ref}.md").unlink()
    report, _ = run(tmp_path, None, today=LATER)
    assert report.failures == []
    assert not (tmp_path / data_path("homelab/backup-mac")).exists()
    assert page_file(tmp_path, "homelab/backup-mac") == path
    text = page(tmp_path, "homelab/backup-mac")
    assert parse_front_matter(text)["synthesized"] is False
    assert "\n- [Ports](ports.md)\n" in text
    # A chat that comes back makes the page anew.
    chats(tmp_path, "c", "homelab/backup-mac")
    bot = PageBot()
    run(tmp_path, bot, today=LATER)
    assert [(call.topic, len(call.new)) for call in bot.calls] == [("homelab/backup-mac", 4)]
    assert data(tmp_path, "homelab/backup-mac").reason == "new"
    assert page_file(tmp_path, "homelab/backup-mac") == path


def test_tags_people_type_and_links_of_human_pages(tmp_path):
    """An invalid tag is a problem, a page without a valid tag is loose; the links of human
    pages are checked after the step; pages without an author and unreadable files are named."""
    human(tmp_path, "notes/a.md", "a/b?", body="[Gone](gone.md) and [Up](../../out.md)")
    (tmp_path / "notes" / "plain.md").write_text("# Plain\n", encoding="utf-8")
    (tmp_path / "notes" / "bad.md").write_text("---\nTwo lines\n---\n", encoding="utf-8")
    report, _ = run(tmp_path, None)
    assert report.problems == ["notes/a.md: tag 'a/b?' is no topic path"]
    assert [page.path for page in report.loose] == ["notes/a.md", "notes/plain.md"]
    assert report.broken_links == (("notes/a.md", "../../out.md"), ("notes/a.md", "gone.md"))
    assert report.without_author == ("notes/plain.md",)
    assert [path for path, _ in report.unreadable_pages] == ["notes/bad.md"]
    assert (report.statuses, load_paths(tmp_path)) == ({}, {})


def test_tag_topic_with_an_agent_page_is_written_by_the_llm_once(tmp_path):
    """A topic only tags make (one segment, not in the topic model) into which an agent page
    flows is written by the LLM from its pages, lists its subpages, and is kept the next run."""
    agent = human(tmp_path, "notes/agent.md", "homelab", author="agent:hermes", body="8888.")
    ports = human(tmp_path, "homelab/ports.md", "homelab", title="Ports")
    b = chats(tmp_path, "b", "homelab/backup-mac")
    bot = PageBot()
    report, _ = run(tmp_path, bot)
    assert report.failures == []
    assert bot.did() == [("page", "homelab", (ports, agent)),
                         ("page", "homelab/backup-mac", tuple(b))]
    saved = data(tmp_path, "homelab")
    assert (saved.topic, list(saved.sources), saved.reason) == ("homelab", [ports, agent], "new")
    text = page(tmp_path, "homelab")
    front = parse_front_matter(text)
    assert (front["status"], front["parent"], front["synthesized"]) == ("active", None, True)
    assert "- [Page homelab/backup-mac](backup-mac-bbbbbb.md): About homelab/backup-mac. (3)" \
        in text
    assert valid(tmp_path, "homelab") == []
    before, bot = files(tmp_path), PageBot()
    run(tmp_path, bot, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)
    # A forced rebuild of the tag topic carries its pages.
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER, force=["homelab"])
    assert (bot.did(), report.problems) == ([("page", "homelab", (ports, agent))], [])


def test_a_new_path_is_free_in_any_letter_case(tmp_path):
    """A suffix whose path a file has in another letter case is taken: a case-insensitive file
    system would write over that file."""
    theirs = tmp_path / "ai" / "X-AAAAAA.md"
    theirs.parent.mkdir()
    theirs.write_text("# Mine\n", encoding="utf-8")
    chats(tmp_path, "x", "ai/x")
    report, _ = run(tmp_path, PageBot())
    assert report.failures == []
    assert load_paths(tmp_path) == {"ai/x": "ai/x-bbbbbb.md"}
    assert theirs.read_text(encoding="utf-8") == "# Mine\n"


def test_a_run_that_ends_early_keeps_the_path_of_the_page_beside_an_adopted_one(tmp_path):
    """The run that makes a page next to an adopted one is killed before it writes the page:
    _meta/paths.toml names the new path already, so the next run writes the page there and
    makes no other."""
    _homelab(tmp_path)
    run(tmp_path, PageBot())
    adopted = page(tmp_path, "homelab/backup-mac").replace('author: "spine"',
                                                           'author: "tcgoellnitz"', 1)
    (tmp_path / BACKUP).write_text(adopted, encoding="utf-8")
    b4 = chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    beside = "homelab/backup-mac-cccccc.md"
    with pytest.raises(Killed):
        run(tmp_path, PageBot(script={"homelab/backup-mac": [Killed()]}), today=LATER)
    assert page_file(tmp_path, "homelab/backup-mac") == beside
    assert not (tmp_path / beside).exists()
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert (report.failures, report.copies) == ([], ())
    assert bot.did() == [("page", "homelab/backup-mac", (f"@{BACKUP}", b4))]
    assert sorted(path for path in files(tmp_path)
                  if path.startswith("homelab/backup-mac")) == [BACKUP, beside]
    assert page_file(tmp_path, "homelab/backup-mac") == beside
    assert (tmp_path / BACKUP).read_text(encoding="utf-8") == adopted
    # And again: the page is here now.
    before, bot = files(tmp_path), PageBot()
    run(tmp_path, bot, today=LATER)
    assert (bot.calls, files(tmp_path)) == ([], before)


def _adopt_with_copies(root, *copies: str, unreadable: bool = False) -> str:
    """After a first run of _homelab: Spine copies of the backup page at `copies`, then the
    page at its registered path adopted (or its front matter broken); the adopted text."""
    text = page(root, "homelab/backup-mac")
    for copy in copies:
        (root / copy).parent.mkdir(parents=True, exist_ok=True)
        (root / copy).write_text(text, encoding="utf-8")
    changed = (text.replace('title: "', "title ", 1) if unreadable
               else text.replace('author: "spine"', 'author: "tcgoellnitz"', 1))
    (root / BACKUP).write_text(changed, encoding="utf-8")
    return changed


@pytest.mark.parametrize("copies, unreadable", [
    (("other/copy.md",), False), (("other/copy.md",), True),
    (("other/copy.md", "else/two.md"), False)])
def test_an_adopted_page_never_hands_its_topic_to_a_copy(tmp_path, copies, unreadable):
    """The page at the registered path is adopted (or its front matter broken) and Spine copies
    of it lie elsewhere: the topic gets a new page next to the adopted one; the copies stay
    byte for byte and are named."""
    _homelab(tmp_path)
    run(tmp_path, PageBot())
    changed = _adopt_with_copies(tmp_path, *copies, unreadable=unreadable)
    kept = {copy: (tmp_path / copy).read_bytes() for copy in copies}
    chat(tmp_path, "b4", "2026-02-01", "homelab/backup-mac")
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert report.failures == []
    assert page_file(tmp_path, "homelab/backup-mac") == "homelab/backup-mac-cccccc.md"
    assert report.copies == tuple(sorted((copy, "homelab/backup-mac") for copy in copies))
    assert {copy: (tmp_path / copy).read_bytes() for copy in copies} == kept
    assert (tmp_path / BACKUP).read_text(encoding="utf-8") == changed


def test_an_adopted_orphan_never_deletes_a_copy(tmp_path):
    """The topic loses its page while its page at the registered path is adopted and a Spine
    copy lies elsewhere: neither is deleted; the copy is named."""
    b = _homelab(tmp_path)
    run(tmp_path, PageBot())
    changed = _adopt_with_copies(tmp_path, "copy.md")
    changed = changed.replace('tags: ["homelab/backup-mac"]', "tags: []", 1)
    (tmp_path / BACKUP).write_text(changed, encoding="utf-8")
    kept = (tmp_path / "copy.md").read_bytes()
    for ref in b:
        (tmp_path / "chats" / f"{ref}.md").unlink()
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert report.failures == []
    assert report.deleted_paths == ()
    assert report.copies == (("copy.md", "homelab/backup-mac"),)
    assert (tmp_path / "copy.md").read_bytes() == kept
    assert (tmp_path / BACKUP).read_text(encoding="utf-8") == changed
    assert "homelab/backup-mac" not in load_paths(tmp_path)


def test_no_new_page_while_its_path_cannot_be_kept(tmp_path):
    """_meta/paths.toml cannot be written: a page that would get a new path is neither folded
    nor written (no page Spine would not find again); a page found by its head goes on."""
    chats(tmp_path, "x", "ai/x")
    run(tmp_path, PageBot())
    (tmp_path / "_meta" / "paths.toml").unlink()
    (tmp_path / "_meta" / "paths.toml").mkdir()          # cannot be written (nor read)
    x4 = chat(tmp_path, "x4", "2026-02-01", "ai/x")
    chats(tmp_path, "y", "homelab/y")
    bot = PageBot()
    report, _ = run(tmp_path, bot, today=LATER)
    assert bot.did() == [("page", "ai/x", (x4,))]
    assert report.failures == [("homelab/y", "its path could not be kept in _meta/paths.toml")]
    assert not (tmp_path / "homelab").exists()
    assert not (tmp_path / data_path("homelab/y")).exists()
    assert f"Fact {x4}" in (tmp_path / "ai" / "x-aaaaaa.md").read_text(encoding="utf-8")
    assert report.statuses["homelab/y"].linkable is False


def test_regenerating_a_list_of_links_says_why_nothing_happens(tmp_path):
    human(tmp_path, "kitchen/seitan.md", "kitchen")
    seen = []
    report, _ = run(tmp_path, None, force=["kitchen"], progress=seen.append)
    assert (report.failures, counts(report)) == ([], (0, 0, 0, 0, 0))
    assert report.problems == ["kitchen: not regenerated, a list of links has nothing to rebuild"]
    assert seen == ["page kitchen: a list of links, nothing to rebuild"]
    # --all means the pages the LLM writes: no word on the lists.
    report, _ = run(tmp_path, None, force=ALL)
    assert report.problems == []


def test_a_page_without_chats_is_not_split(tmp_path):
    """A page fed by agent pages only has no chats to move: no split call."""
    agent = human(tmp_path, "notes/agent.md", "ai/x", author="agent:hermes")
    bot = PageBot(big={"ai/x"})
    report, _ = run(tmp_path, bot, page_rules=SPLIT)
    assert bot.did() == [("page", "ai/x", (agent,))]
    assert (report.failures, report.splits) == ([], 0)
    assert report.statuses["ai/x"].tokens is not None


def test_a_page_that_fails_is_linked_by_no_other(tmp_path):
    """A page whose rendering fails is not written: the pages written in the same run show it
    as text, not as a link to a missing file."""
    chats(tmp_path, "y", "ai/x/y")
    run(tmp_path, PageBot())
    for topic in ("ai/x", "ai/x/y"):
        (tmp_path / page_file(tmp_path, topic)).unlink()
    file = tmp_path / data_path("ai/x/y")
    raw = json.loads(file.read_text(encoding="utf-8"))
    raw["content"]["sections"] = [{"heading": "Aktueller Stand", "text": "Twice."}]
    file.write_text(json.dumps(raw), encoding="utf-8")
    report, _ = run(tmp_path, PageBot(), today=LATER)
    assert [topic for topic, _ in report.failures] == ["ai/x/y"]
    assert not (tmp_path / page_file(tmp_path, "ai/x/y")).exists()
    text = page(tmp_path, "ai/x")
    assert "\n## Unterthemen\n\n- Page ai/x/y: About ai/x/y. (3)\n" in text
    assert validate_page(text, template_headings(GERMAN.links),
                         lambda path: (tmp_path / path).is_file(), page_file(tmp_path, "ai/x"),
                         synthesized=False) == []


# --- a wiki that takes no chats: no link lists ---

def test_without_link_lists_a_topic_only_people_write_has_no_page(tmp_path):
    """update_pages(link_lists=False), a wiki that takes no chats: a topic into which no chat
    and no agent page flows gets no page (the README.md of its folder lists its pages), and the
    link list it had is deleted with its path. The report still names every page found."""
    human(tmp_path, "kitchen/seitan.md", "kitchen", title="Seitan")
    run(tmp_path)
    assert (tmp_path / "kitchen" / "kitchen-aaaaaa.md").is_file()
    report, _ = run(tmp_path, link_lists=False)
    assert (report.failures, report.problems, report.statuses) == ([], [], {})
    assert not (tmp_path / "kitchen" / "kitchen-aaaaaa.md").exists()
    assert load_paths(tmp_path) == {}
    assert report.deleted_paths == ("kitchen/kitchen-aaaaaa.md",)
    assert [found.path for found in report.pages] == ["kitchen/seitan.md"]
    before = files(tmp_path)
    run(tmp_path, link_lists=False)
    assert files(tmp_path) == before


def test_without_link_lists_a_topic_with_an_agent_page_keeps_its_page(tmp_path):
    """The LLM still writes the page of a topic an agent page flows into: only link lists
    go."""
    agent = human(tmp_path, "notes/agent.md", "homelab", author="agent:hermes", body="8888.")
    human(tmp_path, "kitchen/seitan.md", "kitchen", title="Seitan")
    bot = PageBot()
    report, _ = run(tmp_path, bot, link_lists=False)
    assert report.failures == []
    assert bot.did() == [("page", "homelab", (agent,))]
    assert sorted(report.statuses) == ["homelab"]
    assert sorted(load_paths(tmp_path)) == ["homelab"]


def test_the_report_names_the_folder_readmes_spine_wrote(tmp_path):
    human(tmp_path, "kitchen/seitan.md", "kitchen", title="Seitan")
    (tmp_path / "kitchen" / "README.md").write_text(
        '---\nauthor: "spine"\n---\n\n# kitchen\n', encoding="utf-8")
    report, _ = run(tmp_path, link_lists=False)
    assert (report.indexes, report.unreadable_pages) == (("kitchen/README.md",), ())
    assert [found.path for found in report.pages] == ["kitchen/seitan.md"]
