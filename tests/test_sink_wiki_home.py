"""Another wiki copies its chat files from the home wiki (spec §5.5.5): the home wiki's text, its
`author: "spine:<author>"` line included, with the labels of the enrichment; a chat waits while
the home wiki has no file of it for its current state (HomeWikiCurrent). At the end of every run
another wiki makes its copies equal to the home wiki's files of the same state (_sync_from_home),
with its own `topics` line; a file of another author it leaves alone."""
from pathlib import Path

import pytest

from spine.approvals import ApprovalGate, ApprovalStore
from spine.config import SinkConfig
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.messages import messages_of
from spine.sink import SINK_BUILDERS, ResolvedSink
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent, HomeWikiCurrent
from spine.sink.runner import Gate, SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.authors import chat_author
from spine.wiki.chatfile import body_fingerprint, chat_paths, read_front_matter, rewrite_topics
from spine.wiki.pagefile import data_path, parse_page_data, ref_of
from tests.enrich_helpers import put_enrichment
from tests.fakes import FakeChatClient
from tests.helpers import ingest_copy, needs_git, text
from tests.wiki_helpers import (AUTHOR, CHAT_TEMPLATE, LORA, PROMOTE, commits, committed_files,
                                git, init_repo, page_file, page_reply, page_setup, section,
                                user_messages)

pytestmark = needs_git

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
ING = "2026-06-06T00:00:00+00:00"
TODAY = "2026-11-12"
# The author line of the chat files of AUTHOR, and of another person's.
OURS = f'author: "{chat_author(AUTHOR)}"'
THEIRS = f'author: "{chat_author("Bea Other")}"'
HOME_WARNING = ("1 conversation(s) wait for the home wiki (no chat file there for their current "
                "state): run `spine sync` with the home wiki first.")
# A hand correction of the summary of a chat file: (the text as rendered, the corrected text).
CORRECTION = ("Prose, 150-400 words, chronological within the chat.",
              "Corrected by hand: the export runs over the API.")


class _Wikis:
    """A log, an enrichment store, the home wiki and another wiki ("team") that copies from it,
    each a WikiSink with a SinkRunner wired as the CLI wires them: both wait for a current
    enrichment, the team wiki past its filter for the home wiki's chat file too."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "t.db"
        self.log = EventLog(self.db)
        self.store = EnrichStore(self.db)
        self.cursor = CursorStore(self.db)
        self.home_repo = init_repo(tmp_path / "home")
        self.team_repo = init_repo(tmp_path / "team")
        self.use_home()
        self.use_team()

    def use_home(self, client=None, *, pages: bool = True, **kw) -> None:
        """The home wiki with the shipped chat template, with `pages` the page setup
        with the LLM `client` (page_setup), and the WikiSink arguments `kw` (the author AUTHOR
        unless they name one)."""
        self.home = WikiSink(self.home_repo, enrichment_of=self.store.get, today=lambda: TODAY,
                             chat_template=CHAT_TEMPLATE,
                             pages=page_setup(client) if pages else None,
                             **{"author": AUTHOR, **kw})
        self.home_runner = self._runner(self.home)

    def use_team(self, approvals: ApprovalGate | None = None, client=None, *,
                 pages: bool = True, **kw) -> None:
        """The team wiki (no chat template: it copies the home wiki's files), with
        `pages` the page setup with the LLM `client` (page_setup), and the WikiSink
        arguments `kw` (the author AUTHOR unless they name one); its runner with `approvals`
        (None: approval = "auto")."""
        self.team = WikiSink(self.team_repo, enrichment_of=self.store.get, today=lambda: TODAY,
                             home=self.home_repo,
                             pages=page_setup(client) if pages else None,
                             **{"author": AUTHOR, **kw})
        self.team_runner = self._runner(self.team, approvals)

    def _runner(self, sink: WikiSink, approvals: ApprovalGate | None = None) -> SinkRunner:
        delivery = [HomeWikiCurrent(self.log, sink.home)] if sink.home is not None else []
        return SinkRunner(self.log, self.cursor, sink, provider="wiki",
                          gate=Gate(self.log, tags_of=self.store.tags,
                                    preconditions=[EnrichmentCurrent(self.log, self.store)],
                                    delivery_preconditions=delivery, approvals=approvals))

    def ingest(self, name: str) -> str | None:
        """Ingest a fixture file; the id of the chat it adds, None if it only grows one."""
        before = set(self.log.document_ids())
        ingest_copy(FIX / name, source="perplexity", log=self.log, now=ING)
        added = set(self.log.document_ids()) - before
        return added.pop() if added else None

    def chat(self, *topics: str) -> str:
        """The fixture chat, enriched with the raw labels `topics`."""
        doc = self.ingest(BASE)
        put_enrichment(self.db, self.log, doc, topics=topics)
        return doc

    def names(self, doc: str) -> tuple[str, ...]:
        """The names of the chat file of `doc` (chat_paths)."""
        return chat_paths(doc, min(e.ts for e in self.log.events_for_document(doc)))

    def render(self, sink: WikiSink, doc: str):
        (item,) = sink.render_chat(doc, self.log.events_for_document(doc))
        return item

    def close(self):
        self.log.close(); self.store.close(); self.cursor.close()


@pytest.fixture
def wikis(tmp_path):
    w = _Wikis(tmp_path)
    yield w
    w.close()


def _correct(file: Path) -> str:
    """Correct the summary in the chat file `file` by hand (CORRECTION), CRLF line ends kept;
    returns its new text."""
    before = text(file)
    corrected = before.replace(*CORRECTION)
    assert corrected != before
    file.write_bytes(corrected.encode("utf-8"))
    return corrected


def test_another_wiki_copies_the_home_file_as_it_is(wikis):
    doc = wikis.chat("ai/x")
    assert wikis.home_runner.sync().n_items == 1
    path = wikis.names(doc)[0]
    # A hand edit in the home wiki, CRLF line ends included: the copy has it, byte for byte.
    home_file = wikis.home_repo / path
    edited = text(home_file).replace("\n", "\r\n") + "My own note.\r\n"
    home_file.write_bytes(edited.encode("utf-8"))

    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.n_deferred, summary.n_failed) == (1, 0, 0)
    copy = text(wikis.team_repo / path)
    assert copy == edited
    assert copy.startswith(f"---\r\n{OURS}\r\n")
    assert summary.finish["chats_new"] == 1
    item = wikis.render(wikis.team, doc)
    assert (item.path, item.chat_id, item.content_fp) == (
        path, doc, read_front_matter(edited)["content_fingerprint"])


def test_a_copy_takes_the_labels_of_the_enrichment(wikis):
    """Labels belong to each wiki: a split in the home wiki does not travel with the copy."""
    doc = wikis.chat("ai/x", "ai/y")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    home_file = wikis.home_repo / path
    split = rewrite_topics(text(home_file), ["ai/x/sub", "ai/y"])   # as a split rewrites it
    home_file.write_bytes(split.encode("utf-8"))

    wikis.team_runner.sync()
    copy = text(wikis.team_repo / path)
    assert copy == rewrite_topics(split, ["ai/x", "ai/y"])
    assert read_front_matter(copy)["topics"] == ["ai/x", "ai/y"]
    assert read_front_matter(copy)["author"] == chat_author(AUTHOR)


def test_without_a_home_file_the_chat_fails_and_is_not_ready(wikis):
    """The home wiki has not run yet. Nothing is rendered from the SSOT; the chat
    waits on the retry list and goes out once the home wiki has its file."""
    doc = wikis.chat("ai/x")
    home = HomeWikiCurrent(wikis.log, wikis.home_repo)
    assert home.name == "home wiki"
    assert home.ready(doc) is False
    with pytest.raises(RuntimeError) as exc:
        wikis.render(wikis.team, doc)
    assert str(exc.value) == f"{doc}: no chat file in the home wiki yet"

    summary = wikis.team_runner.sync()
    assert (summary.n_deferred, summary.n_items, summary.n_failed) == (1, 0, 0)
    assert summary.warnings == [HOME_WARNING]
    assert list(wikis.team_repo.glob("chats/**/*.md")) == []
    assert wikis.cursor.pending_get("wiki", wikis.team.namespace) == {doc}

    wikis.home_runner.sync()
    assert home.ready(doc) is True
    summary = wikis.team_runner.sync()
    assert (summary.n_new_events, summary.n_deferred, summary.n_items) == (0, 0, 1)
    assert (wikis.team_repo / wikis.names(doc)[0]).exists()
    assert wikis.cursor.pending_get("wiki", wikis.team.namespace) == set()


def test_a_home_file_of_an_older_state_is_not_ready(wikis):
    """The chat grew and is enriched anew, but the home wiki has not rewritten its file yet: the
    copy stays as it is until it has."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    old = text(wikis.team_repo / path)

    assert wikis.ingest(GROW) is None                           # the chat goes on
    grown = put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
    home = HomeWikiCurrent(wikis.log, wikis.home_repo)
    assert home.ready(doc) is False
    with pytest.raises(RuntimeError) as exc:
        wikis.render(wikis.team, doc)
    assert str(exc.value) == f"{doc}: the home wiki's chat file is of an older state of the chat"
    summary = wikis.team_runner.sync()
    assert (summary.n_deferred, summary.n_items, summary.n_failed) == (1, 0, 0)
    assert text(wikis.team_repo / path) == old

    wikis.home_runner.sync()                                    # the home rewrites its file
    assert home.ready(doc) is True
    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.finish["chats_rewritten"]) == (1, 1)
    assert read_front_matter(text(wikis.team_repo / path))["content_fingerprint"] \
        == grown.content_fp


def test_an_unreadable_home_file_is_not_ready(wikis):
    doc = wikis.chat("ai/x")
    path = wikis.names(doc)[0]
    home_file = wikis.home_repo / path
    home_file.parent.mkdir(parents=True)
    home = HomeWikiCurrent(wikis.log, wikis.home_repo)
    for broken, reason in ((b"no front matter here\n",
                            "no front matter (a line --- at the top, closed by another ---)"),
                           (b"---\nchat_id: \xff\n---\n", "'utf-8' codec can't decode")):
        home_file.write_bytes(broken)
        assert home.ready(doc) is False                         # not ready, no exception
        with pytest.raises(RuntimeError) as exc:
            wikis.render(wikis.team, doc)
        assert str(exc.value).startswith(
            f"{doc}: the home wiki's chat file cannot be read ({reason}")
    home_file.unlink()
    home_file.mkdir()                                           # OSError on reading
    assert home.ready(doc) is False
    summary = wikis.team_runner.sync()
    assert (summary.n_deferred, summary.n_items, summary.n_failed) == (1, 0, 0)
    assert summary.warnings == [HOME_WARNING]


def _not_spines(text: str, how: str) -> str:
    """The home wiki's chat file `text` as a person left it (`how`): "adopted" (their name in
    the author line), "trimmed" (adopted, the head cut to author and tags) or "old" (the old
    format: no author, a `type` line)."""
    head, body = text.split("\n---\n", 1)
    if how == "adopted":
        return text.replace(OURS, 'author: "Ada Example"', 1)
    if how == "trimmed":
        return f'---\nauthor: "Ada Example"\ntags: ["ai"]\n---\n{body}'
    return head.replace(OURS, "type: chat", 1) + "\n---\n" + body


@pytest.mark.parametrize("how", ["adopted", "trimmed", "old"])
def test_a_home_file_that_is_not_spines_is_never_copied(wikis, how):
    """The home wiki's chat file is a person's (adopted, trimmed by hand, or of the old format
    without `author`): no other wiki takes it, as no person's text goes out under Spine's name.
    The chat does not wait for it either (it never becomes current): the run names it once,
    with the reason, and does not retry it."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    home_file = wikis.home_repo / path
    home_file.write_bytes(_not_spines(text(home_file), how).encode("utf-8"))

    assert HomeWikiCurrent(wikis.log, wikis.home_repo).ready(doc) is True
    summary = wikis.team_runner.sync()
    assert (summary.n_deferred, summary.n_items, summary.n_failed, summary.warnings) == (
        0, 0, 0, [])
    [(skipped, reason)] = summary.skipped
    assert skipped == doc
    assert reason == (f"the home wiki's chat file {path} is not Spine's (a person adopted it, or "
                      f"it has no author line): Spine passes it on to no other wiki or summary "
                      f"bank")
    assert [m.code for m in messages_of(reason)] == ["chat_file.not_spines"]
    assert list(wikis.team_repo.glob("chats/**/*.md")) == []
    assert wikis.cursor.pending_get("wiki", wikis.team.namespace) == set()
    assert wikis.team_runner.sync().skipped == []             # named once


def test_a_copy_stays_when_the_home_file_is_adopted(wikis):
    """The copy was made while the home file was spine's; then a person adopts the home file:
    the copy is not made equal to the person's text, and the grown chat is not copied."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    copy = text(wikis.team_repo / path)
    home_file = wikis.home_repo / path
    home_file.write_bytes(_not_spines(text(home_file), "adopted").encode("utf-8"))
    assert wikis.team_runner.sync().skipped == []             # nothing delivered: no new events
    assert text(wikis.team_repo / path) == copy
    assert wikis.ingest(GROW) is None                         # the chat goes on
    put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
    wikis.home_runner.sync()                                  # leaves the person's file
    summary = wikis.team_runner.sync()
    assert ([d for d, _ in summary.skipped], summary.n_failed) == ([doc], 0)
    assert text(wikis.team_repo / path) == copy


@pytest.mark.parametrize("state", ["missing", "unreadable", "older", "current"])
def test_ready_and_the_copy_agree_on_the_home_file(wikis, state):
    """HomeWikiCurrent and the copy of render_chat judge the home wiki's file alike: a chat is
    ready exactly when its copy can be made; a copy that cannot be made says why."""
    doc = wikis.chat("ai/x")
    if state != "missing":
        wikis.home_runner.sync()
    if state == "unreadable":
        (wikis.home_repo / wikis.names(doc)[0]).write_bytes(b"no front matter here\n")
    elif state == "older":
        assert wikis.ingest(GROW) is None                       # the chat goes on
        put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
    ready = HomeWikiCurrent(wikis.log, wikis.home_repo).ready(doc)
    try:
        wikis.render(wikis.team, doc)
    except RuntimeError as exc:
        copied, why, error = False, str(exc), exc
    else:
        copied, why, error = True, None, None
    assert ready == copied == (state == "current")
    if state != "current":                                  # the reason's code kept (messages_of)
        assert [m.code for m in messages_of(error)] == [
            {"missing": "chat_file.missing", "unreadable": "chat_file.unreadable",
             "older": "chat_file.stale"}[state]]
    reasons = {"missing": "no chat file in the home wiki yet",
               "unreadable": "the home wiki's chat file cannot be read (",
               "older": "the home wiki's chat file is of an older state of the chat"}
    if state == "current":
        assert why is None
    elif state == "unreadable":
        assert why.startswith(f"{doc}: {reasons[state]}"), why
    else:
        assert why == f"{doc}: {reasons[state]}"


def test_the_home_wiki_writes_the_author_line_and_a_copy_keeps_it(wikis):
    """The home wiki's chat file names its user first (`author: "spine:<author>"`); another
    wiki's copy keeps the home file's line, whatever author that wiki's sink has."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    home_text = text(wikis.home_repo / path)
    assert home_text.startswith(f'---\nauthor: "spine:{AUTHOR}"\nchat_id: ')
    assert read_front_matter(home_text)["author"] == chat_author(AUTHOR)

    wikis.use_team(author="Bea Other")
    assert wikis.render(wikis.team, doc).text == home_text
    wikis.team_runner.sync()
    assert text(wikis.team_repo / path) == home_text


def test_a_copy_lands_under_a_longer_name_when_taken(wikis):
    """Another author's chat holds the 8-character name in the team wiki: the copy takes the
    12-character one, and the other file stays."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    short, longer, _ = wikis.names(doc)
    home_text = text(wikis.home_repo / short)
    other = home_text.replace(f'chat_id: "{doc}"', 'chat_id: "perplexity:other"').replace(
        OURS, THEIRS)
    (wikis.team_repo / short).parent.mkdir(parents=True)
    (wikis.team_repo / short).write_bytes(other.encode("utf-8"))

    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert text(wikis.team_repo / short) == other
    assert text(wikis.team_repo / longer) == home_text


def test_the_builder_hands_home_and_author_to_the_wiki(wikis):
    """The CLI resolves `home` (the home wiki's sink) and `author` for every sink, and the
    builder hands the home wiki's repo and the author to the wiki, the enrichment lookup from
    `prepared`."""
    doc = wikis.chat("ai/x")

    def build(**kw):
        resolved = ResolvedSink(SinkConfig(name="wiki", provider="wiki",
                                           repo=str(wikis.home_repo)), **kw)
        return SINK_BUILDERS["wiki"](resolved, {"enrichment_of": wikis.store.get,
                                                "chat_template": CHAT_TEMPLATE})

    home = build(author=AUTHOR)
    assert home.home is None
    assert read_front_matter(wikis.render(home, doc).text)["author"] == chat_author(AUTHOR)
    own = SinkConfig(name="own", provider="wiki", repo=str(wikis.team_repo))
    assert build(home=own, author=AUTHOR).home == wikis.team_repo


# --- the sync at the end of a run (_sync_from_home) ---------------------------------------------

def _head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout


def test_a_correction_in_the_home_is_synced_and_rebuilds_the_page(wikis):
    """You correct a shared summary in your home wiki, the chat does not change.
    The team wiki's next run takes the correction over, author line and all, and rebuilds the
    page the chat is on (its body changed): one call, which sees the correction. A second run
    changes nothing and calls no LLM."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    ref = ref_of(path)
    wikis.use_team(rules=PROMOTE,
                   client=FakeChatClient([page_reply("ai/x", ref)]))
    details = wikis.team_runner.sync().finish
    assert (details["chats_new"], details["chats_synced"], details["pages_new"],
            details["page_failures"]) == (1, 0, 1, [])
    data = parse_page_data(text(wikis.team_repo / data_path("ai/x")), "ai/x")
    assert data.sources == {ref: body_fingerprint(text(wikis.team_repo / path))}

    corrected = _correct(wikis.home_repo / path)
    llm = FakeChatClient([page_reply("ai/x", ref)])
    wikis.use_team(rules=PROMOTE, client=llm)
    summary = wikis.team_runner.sync()
    assert (summary.n_conversations, summary.finish_error) == (0, None)
    details = summary.finish
    assert (details["chats_synced"], details["chats_new"], details["chats_rewritten"],
            details["chats_unchanged"], details["committed"]) == (1, 0, 0, 0, True)
    assert (details["page_calls"], details["pages_folded"], details["pages_rebuilt"],
            details["pages_failed"], details["page_failures"]) == (1, 0, 1, 0, [])
    assert list(details)[:4] == ["chats_new", "chats_rewritten", "chats_unchanged",
                                 "chats_synced"]
    (user,) = user_messages(llm)
    assert CORRECTION[1] in user
    assert text(wikis.team_repo / path) == corrected
    data = parse_page_data(text(wikis.team_repo / data_path("ai/x")), "ai/x")
    assert (data.reason, data.sources) == (
        "changed chat", {ref: body_fingerprint(text(wikis.team_repo / path))})
    assert commits(wikis.team_repo)[0] == (
        "spine: 0 new, 0 rewritten, 1 synced chats; 1 pages written; 1 topics, 0 candidates")
    assert {path, page_file(wikis.team_repo, "ai/x"), data_path("ai/x")} <= set(committed_files(wikis.team_repo))
    head = _head(wikis.team_repo)

    llm = FakeChatClient([])                                    # raises on any call
    wikis.use_team(rules=PROMOTE, client=llm)
    details = wikis.team_runner.sync().finish
    assert (details["chats_synced"], details["committed"], details["page_calls"],
            details["page_failures"]) == (0, False, 0, [])
    assert _head(wikis.team_repo) == head
    assert llm.calls == []


def test_copy_sync_does_not_rebuild_pages(wikis):
    """The sync writes a copy whose body did not change: the home file got other labels,
    another title and CRLF line ends; the copy takes the title and the line ends, its labels
    stay its own. The team wiki maintains pages, and its page is not
    rebuilt: no call (the LLM fails any), the page data stays, the page shows the new title."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    ref = ref_of(path)
    wikis.use_team(rules=PROMOTE,
                   client=FakeChatClient([page_reply("ai/x", ref)]))
    assert wikis.team_runner.sync().finish["pages_new"] == 1
    data = (wikis.team_repo / data_path("ai/x")).read_bytes()
    home_file = wikis.home_repo / path
    title = read_front_matter(text(home_file))["title"]
    home_text = rewrite_topics(text(home_file), ["ai/x", "web/y"])
    home_text = home_text.replace(f'title: "{title}"', 'title: "Retitled by hand"')
    home_file.write_bytes(home_text.replace("\n", "\r\n").encode("utf-8"))

    llm = FakeChatClient([])
    wikis.use_team(rules=PROMOTE, client=llm)
    details = wikis.team_runner.sync().finish
    assert (details["chats_synced"], details["page_calls"], details["pages_rebuilt"],
            details["page_failures"]) == (1, 0, 0, [])
    assert llm.calls == []
    copy = text(wikis.team_repo / path)
    assert copy.endswith("\r\n")
    assert (read_front_matter(copy)["title"], read_front_matter(copy)["topics"],
            read_front_matter(copy)["author"]) == ("Retitled by hand", ["ai/x"],
                                                   chat_author(AUTHOR))
    assert (wikis.team_repo / data_path("ai/x")).read_bytes() == data
    assert "Retitled by hand" in text(wikis.team_repo / page_file(wikis.team_repo, "ai/x"))


def test_a_colleagues_edit_of_the_copy_is_overwritten(wikis):
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    copy = wikis.team_repo / wikis.names(doc)[0]
    ours = text(copy)
    _correct(copy)                                  # a colleague edits the copy in the forge
    git(wikis.team_repo, "commit", "-qam", "a colleague's edit")

    details = wikis.team.finish()
    assert (details["chats_synced"], details["committed"]) == (1, True)
    assert text(copy) == ours
    assert commits(wikis.team_repo)[0] == (
        "spine: 0 new, 0 rewritten, 1 synced chats; 0 pages written; 0 topics, 1 candidates")


def test_a_grown_chat_is_not_synced(wikis):
    """The shared chat grows, the team wiki has approval = "manual". The home wiki
    rewrites its file; the team wiki's copy stays the old one (another fingerprint: the sync
    leaves it) until the chat is approved again and delivered."""
    store = ApprovalStore(wikis.db)
    try:
        gate = ApprovalGate(wikis.log, store, "team")
        wikis.use_team(approvals=gate)
        doc = wikis.chat("ai/x")
        gate.decide(doc, "approved", ING)
        wikis.home_runner.sync()
        assert wikis.team_runner.sync().n_items == 1
        path = wikis.names(doc)[0]
        old = text(wikis.team_repo / path)

        assert wikis.ingest(GROW) is None                       # the chat goes on
        grown = put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
        assert wikis.home_runner.sync().finish["chats_rewritten"] == 1
        home_text = text(wikis.home_repo / path)
        assert read_front_matter(home_text)["content_fingerprint"] == grown.content_fp
        summary = wikis.team_runner.sync()
        assert (summary.n_unapproved, summary.n_items) == (1, 0)
        assert (summary.finish["chats_synced"],
                summary.finish["committed"]) == (0, False)
        assert text(wikis.team_repo / path) == old

        gate.decide(doc, "approved", ING)                       # approved again
        wikis.team_runner.enqueue(doc)                          # as spine approve does
        details = wikis.team_runner.sync().finish
        assert (details["chats_rewritten"], details["chats_synced"]) == (1, 0)
        assert text(wikis.team_repo / path) == home_text
    finally:
        store.close()


def test_the_copys_topics_line_is_kept(wikis):
    """The maintaining instance splits a team page and rewrites the labels of your
    copy; the home wiki split the topic its own way. The sync takes the home file's text (its
    CRLF line ends too) with the copy's labels, and the next sync keeps them: no flip-flop."""
    doc = wikis.chat("ai/x", "ai/y")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    home_file, copy = wikis.home_repo / path, wikis.team_repo / path
    home_text = rewrite_topics(text(home_file), ["ai/x/home-split", "ai/y"])
    home_text = home_text.replace(*CORRECTION).replace("\n", "\r\n")
    home_file.write_bytes(home_text.encode("utf-8"))
    split = rewrite_topics(text(copy), ["ai/x/team-split", "ai/y"])
    copy.write_bytes(split.encode("utf-8"))
    git(wikis.team_repo, "commit", "-qam", "the maintaining instance's split")

    assert wikis.team.finish()["chats_synced"] == 1
    synced = text(copy)
    assert synced == rewrite_topics(home_text, ["ai/x/team-split", "ai/y"])
    assert 'topics: ["ai/x/team-split", "ai/y"]\r\n' in synced
    assert synced.startswith(f"---\r\n{OURS}\r\n")
    head = _head(wikis.team_repo)
    details = wikis.team.finish()
    assert (details["chats_synced"], details["committed"]) == (0, False)
    assert (text(copy), _head(wikis.team_repo)) == (synced, head)


def test_another_authors_file_is_left_alone(wikis):
    """A file whose author is not the home file's is another person's chat file (or no copy),
    and the sync leaves it: another `spine:<name>`, or no author line at all."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    copy = wikis.team_repo / path
    ours = text(copy)
    _correct(wikis.home_repo / path)
    no_author = ours.replace(f"{OURS}\n", "")
    assert "author" not in read_front_matter(no_author)
    for content in (ours.replace(OURS, THEIRS), no_author):
        copy.write_bytes(content.encode("utf-8"))
        assert wikis.team.finish()["chats_synced"] == 0
        assert text(copy) == content


def test_a_copy_a_human_adopted_is_left_alone(wikis):
    """A copy whose author is a human is not spine's: the sync leaves it, also when the home
    file has the same author (adopted in both wikis). It is a human page, not read as a chat
    file: neither the run's `foreign` nor the team wiki's review.md name it, with or without a
    page setup."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    for repo in (wikis.home_repo, wikis.team_repo):
        file = repo / path
        file.write_bytes(text(file).replace(OURS, 'author: "tcgoellnitz"').encode("utf-8"))
    adopted = text(wikis.team_repo / path)
    _correct(wikis.home_repo / path)                  # synced if the copy were spine's
    details = wikis.team.finish()
    assert (details["chats_synced"], details["foreign"]) == (0, [])
    assert text(wikis.team_repo / path) == adopted
    review = text(wikis.team_repo / "_meta" / "review.md")
    assert section(review, "Not written: not spine's") == ["- none"]
    wikis.use_team(pages=False)
    details = wikis.team.finish()
    assert (details["chats_synced"], details["foreign"]) == (0, [])
    assert text(wikis.team_repo / path) == adopted


def test_sync_runs_without_pages(wikis):
    """Without a page setup the sync still runs and its copy is committed. It reads no
    topics.toml or mapping.toml (broken ones, in both wikis, fail nothing) and calls no LLM."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    for repo in (wikis.home_repo, wikis.team_repo):
        for name in ("topics.toml", "mapping.toml"):
            (repo / "_meta" / name).write_text('[topics."ai/x"\n', encoding="utf-8")
    git(wikis.team_repo, "commit", "-qam", "broken by hand")    # the run commits the copy only
    corrected = _correct(wikis.home_repo / path)
    llm = FakeChatClient([])
    wikis.use_team(rules=PROMOTE, client=llm, pages=False)
    summary = wikis.team_runner.sync()
    assert summary.finish_error is None
    assert summary.finish == {"chats_new": 0, "chats_rewritten": 0,
                                      "chats_unchanged": 0, "chats_synced": 1,
                                      "committed": True, "foreign": []}
    assert text(wikis.team_repo / path) == corrected
    assert commits(wikis.team_repo)[0] == "spine: 0 new, 0 rewritten, 1 synced chats"
    assert committed_files(wikis.team_repo) == [path]

    assert wikis.team_runner.sync().finish == {
        "chats_new": 0, "chats_rewritten": 0, "chats_unchanged": 0, "chats_synced": 0,
        "committed": False, "foreign": []}
    assert llm.calls == []


def test_unreadable_files_are_skipped(wikis):
    """An unreadable chat file on either side is skipped (the review.md of its wiki names it).
    The sync never creates a file, nor removes one."""
    a = wikis.chat("ai/x")
    b = wikis.ingest(LORA)
    put_enrichment(wikis.db, wikis.log, b, topics=("ai/y",))
    wikis.home_runner.sync()
    assert wikis.team_runner.sync().n_items == 2
    path_a, path_b = wikis.names(a)[0], wikis.names(b)[0]
    no_front_matter, not_utf8 = b"no front matter here\n", b"---\nchat_id: \xff\n---\n"
    _correct(wikis.home_repo / path_a)                          # synced if the copy were read
    (wikis.team_repo / path_a).write_bytes(no_front_matter)
    edited_b = _correct(wikis.team_repo / path_b)               # reverted if the home were read
    (wikis.home_repo / path_b).write_bytes(not_utf8)

    details = wikis.team.finish()
    assert (details["chats_synced"], details["unreadable"]) == (0, 1)
    assert (wikis.team_repo / path_a).read_bytes() == no_front_matter
    assert text(wikis.team_repo / path_b) == edited_b

    (wikis.team_repo / path_a).unlink()                         # the home file is readable now
    (wikis.home_repo / path_b).unlink()
    assert wikis.team.finish()["chats_synced"] == 0
    assert not (wikis.team_repo / path_a).exists()
    assert text(wikis.team_repo / path_b) == edited_b


def test_the_home_itself_does_not_sync(wikis):
    """The home wiki has nothing to sync from: no chats_synced, the commit message as before,
    without a page setup too."""
    doc = wikis.chat("ai/x")
    details = wikis.home_runner.sync().finish
    assert "chats_synced" not in details
    assert commits(wikis.home_repo) == [
        "spine: 1 new, 0 rewritten chats; 0 pages written; 0 topics, 1 candidates"]

    wikis.use_home(pages=False)
    _correct(wikis.home_repo / wikis.names(doc)[0])
    assert wikis.home.finish() == {"chats_new": 0, "chats_rewritten": 0, "chats_unchanged": 0,
                                   "committed": True, "foreign": []}
    assert commits(wikis.home_repo)[0] == "spine: 0 new, 0 rewritten chats"


def test_regenerate_and_relabel_sync_first(wikis):
    """regenerate and relabel end with finish, so they sync too, before the page step: the page
    regenerated is written from the corrected copy, and so is the one relabel rebuilds for it."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    ref = ref_of(path)
    wikis.use_team(rules=PROMOTE,
                   client=FakeChatClient([page_reply("ai/x", ref)]))
    wikis.team_runner.sync()

    corrected = _correct(wikis.home_repo / path)
    llm = FakeChatClient([page_reply("ai/x", ref)])
    wikis.use_team(rules=PROMOTE, client=llm)
    details = wikis.team.regenerate(["ai/x"])
    assert (details["chats_synced"], details["pages_rebuilt"], details["page_failures"]) == (
        1, 1, [])
    (user,) = user_messages(llm)
    assert CORRECTION[1] in user
    assert text(wikis.team_repo / path) == corrected

    again = corrected.replace(CORRECTION[1], "Corrected once more.")
    (wikis.home_repo / path).write_bytes(again.encode("utf-8"))
    llm = FakeChatClient([page_reply("ai/x", ref)])
    wikis.use_team(rules=PROMOTE, client=llm)
    details = wikis.team.relabel()
    assert (details["chats_synced"], details["relabel_unchanged"], details["pages_rebuilt"]) == (
        1, 1, 1)
    (user,) = user_messages(llm)
    assert "Corrected once more." in user
    assert text(wikis.team_repo / path) == again


def test_a_copy_wiki_takes_the_home_file_when_the_chat_grows(wikis):
    """A hand edit in another wiki's copy does not survive: when the chat grows, the copy written
    anew is the home file's."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    copy = wikis.team_repo / wikis.names(doc)[0]
    copy.write_text(text(copy) + "\nA note by the team.\n", encoding="utf-8")

    assert wikis.ingest(GROW) is None
    put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
    assert wikis.home_runner.sync().finish["chats_rewritten"] == 1
    item = wikis.render(wikis.team, doc)
    assert "A note by the team." not in item.text
    wikis.team.upsert(item)        # before finish, which would make the copy equal to home's
    assert text(copy) == item.text


def test_forced_upsert_commits_an_uncommitted_edit_first(wikis):
    """A correction by hand in the home wiki, not committed yet, and the chat
    enriched anew from the same content: the forced upsert commits the correction alone first
    (the keep commit), then writes the new text."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    corrected = _correct(wikis.home_repo / path)
    put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",), title="Redone")

    item = wikis.render(wikis.home, doc)
    wikis.home.upsert(item, force=True)
    assert text(wikis.home_repo / path) == item.text
    assert read_front_matter(item.text)["title"] == "Redone"
    assert commits(wikis.home_repo)[0] == f"spine: keep {path} as it was before rewriting it"
    assert committed_files(wikis.home_repo) == [path]
    assert git(wikis.home_repo, "show", f"HEAD:{path}").stdout == corrected
