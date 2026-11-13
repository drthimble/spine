"""Another wiki copies its chat files from the home wiki (spec §5.5.5): the home wiki's text, with
the labels of the enrichment and the wiki's own author; a chat waits while the home wiki has no
file of it for its current state (HomeWikiCurrent). `with_author` gives the home wiki the author
line too."""
import shutil
from argparse import Namespace
from pathlib import Path

import pytest

from spine.enrich.store import EnrichStore
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink import AUTHOR_PROVIDERS, SINK_BUILDERS
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent
from spine.sink.runner import SinkRunner
from spine.sink.wiki import HomeWikiCurrent, WikiSink
from spine.wiki.chatfile import chat_paths, read_front_matter, rewrite_topics, set_author
from tests.enrich_helpers import put_enrichment
from tests.wiki_helpers import init_repo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
ING = "2026-06-06T00:00:00+00:00"
TODAY = "2026-11-12"
AUTHOR = "Ada Example"
HOME_WARNING = ("1 conversation(s) wait for the home wiki (no chat file there for their current "
                "state): run `spine sync` with the home wiki first.")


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
        self.use_team(author=AUTHOR)

    def use_home(self, **kw) -> None:
        self.home = WikiSink(self.home_repo, enrichment_of=self.store.get, today=lambda: TODAY,
                             **kw)
        self.home_runner = self._runner(self.home)

    def use_team(self, **kw) -> None:
        self.team = WikiSink(self.team_repo, enrichment_of=self.store.get, today=lambda: TODAY,
                             home=self.home_repo, **kw)
        self.team_runner = self._runner(self.team)

    def _runner(self, sink: WikiSink) -> SinkRunner:
        delivery = [HomeWikiCurrent(self.log, sink.home)] if sink.home is not None else []
        return SinkRunner(self.log, self.cursor, sink, sink_name="wiki",
                          areas_of=self.store.areas,
                          preconditions=[EnrichmentCurrent(self.log, self.store)],
                          delivery_preconditions=delivery)

    def ingest(self, name: str) -> str | None:
        """Ingest a fixture file; the id of the chat it adds, None if it only grows one."""
        before = set(self.log.document_ids())
        ingest_path(FIX / name, source="perplexity", log=self.log, now=ING)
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


def _text(file: Path) -> str:
    return file.read_bytes().decode("utf-8")


def test_another_wiki_copies_the_home_file_with_author(wikis):
    doc = wikis.chat("ai/x")
    assert wikis.home_runner.sync().n_items == 1
    path = wikis.names(doc)[0]
    # A hand edit in the home wiki, CRLF line ends included: the copy has it, byte for byte.
    home_file = wikis.home_repo / path
    edited = _text(home_file).replace("\n", "\r\n") + "My own note.\r\n"
    home_file.write_bytes(edited.encode("utf-8"))
    assert "author" not in read_front_matter(edited)

    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.n_deferred, summary.n_failed) == (1, 0, 0)
    copy = _text(wikis.team_repo / path)
    assert copy == set_author(edited, AUTHOR)
    assert f'author: "{AUTHOR}"\r\n---\r\n' in copy
    assert summary.finish_details["chats_new"] == 1
    item = wikis.render(wikis.team, doc)
    assert (item.path, item.chat_id, item.content_fp) == (
        path, doc, read_front_matter(edited)["content_fingerprint"])


def test_a_copy_takes_the_labels_of_the_enrichment(wikis):
    """Labels belong to each wiki: a split in the home wiki does not travel with the copy."""
    wikis.use_team()                                            # no author of its own
    doc = wikis.chat("ai/x", "ai/y")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    home_file = wikis.home_repo / path
    split = rewrite_topics(_text(home_file), ["ai/x/sub", "ai/y"])   # as a split rewrites it
    home_file.write_bytes(split.encode("utf-8"))

    wikis.team_runner.sync()
    copy = _text(wikis.team_repo / path)
    assert copy == rewrite_topics(split, ["ai/x", "ai/y"])
    assert read_front_matter(copy)["topics"] == ["ai/x", "ai/y"]
    assert "author" not in read_front_matter(copy)


def test_without_a_home_file_the_chat_fails_and_is_not_ready(wikis):
    """Review Focus 5: the home wiki has not run yet. Nothing is rendered from the SSOT; the chat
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
    assert wikis.cursor.failures_get("wiki", wikis.team.namespace) == {doc}

    wikis.home_runner.sync()
    assert home.ready(doc) is True
    summary = wikis.team_runner.sync()
    assert (summary.n_new_events, summary.n_deferred, summary.n_items) == (0, 0, 1)
    assert (wikis.team_repo / wikis.names(doc)[0]).exists()
    assert wikis.cursor.failures_get("wiki", wikis.team.namespace) == set()


def test_a_home_file_of_an_older_state_is_not_ready(wikis):
    """The chat grew and is enriched anew, but the home wiki has not rewritten its file yet: the
    copy stays as it is until it has."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    wikis.team_runner.sync()
    path = wikis.names(doc)[0]
    old = _text(wikis.team_repo / path)

    assert wikis.ingest(GROW) is None                           # the chat goes on
    grown = put_enrichment(wikis.db, wikis.log, doc, topics=("ai/x",))
    home = HomeWikiCurrent(wikis.log, wikis.home_repo)
    assert home.ready(doc) is False
    with pytest.raises(RuntimeError) as exc:
        wikis.render(wikis.team, doc)
    assert str(exc.value) == f"{doc}: the home wiki's chat file is of an older state of the chat"
    summary = wikis.team_runner.sync()
    assert (summary.n_deferred, summary.n_items, summary.n_failed) == (1, 0, 0)
    assert _text(wikis.team_repo / path) == old

    wikis.home_runner.sync()                                    # the home rewrites its file
    assert home.ready(doc) is True
    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.finish_details["chats_rewritten"]) == (1, 1)
    assert read_front_matter(_text(wikis.team_repo / path))["content_fingerprint"] \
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


def test_the_home_wiki_with_author_writes_the_author_line(wikis):
    wikis.use_home(author=AUTHOR)
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    path = wikis.names(doc)[0]
    plain = WikiSink(wikis.home_repo, enrichment_of=wikis.store.get)
    home_text = _text(wikis.home_repo / path)
    assert home_text == set_author(wikis.render(plain, doc).text, AUTHOR)
    assert read_front_matter(home_text)["author"] == AUTHOR

    # Another wiki without an author of its own keeps the home file's line as it is ...
    wikis.use_team()
    assert wikis.render(wikis.team, doc).text == home_text
    # ... and one with its own author names that one.
    wikis.use_team(author="Bea Other")
    assert wikis.render(wikis.team, doc).text == set_author(home_text, "Bea Other")


def test_a_copy_lands_under_a_longer_name_when_taken(wikis):
    """Another author's chat holds the 8-character name in the team wiki: the copy takes the
    12-character one, and the other file stays."""
    doc = wikis.chat("ai/x")
    wikis.home_runner.sync()
    short, longer, _ = wikis.names(doc)
    home_text = _text(wikis.home_repo / short)
    other = set_author(home_text.replace(f'chat_id: "{doc}"', 'chat_id: "perplexity:other"'),
                       "Bea Other")
    (wikis.team_repo / short).parent.mkdir(parents=True)
    (wikis.team_repo / short).write_bytes(other.encode("utf-8"))

    summary = wikis.team_runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert _text(wikis.team_repo / short) == other
    assert _text(wikis.team_repo / longer) == set_author(home_text, AUTHOR)


def test_the_builder_hands_home_and_author_to_the_wiki(wikis):
    """The CLI sets `wiki_home` and `author` on args (_WIKI_PREPARED); a wiki takes with_author."""
    assert "wiki" in AUTHOR_PROVIDERS
    doc = wikis.chat("ai/x")

    def build(**kw):
        return SINK_BUILDERS["wiki"](Namespace(repo=wikis.home_repo, wiki_rules={},
                                               page_rules={}, enrichment_of=wikis.store.get,
                                               **kw))

    home = build(author=AUTHOR)
    assert home.home is None
    assert read_front_matter(wikis.render(home, doc).text)["author"] == AUTHOR
    assert "author" not in read_front_matter(wikis.render(build(author=None), doc).text)
    assert build(wiki_home=wikis.team_repo, author=None).home == wikis.team_repo
