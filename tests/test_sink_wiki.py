"""The wiki sink over a real log: chat files per chat, then index, mapping and review and one
commit per run (spec §5.5)."""
import os
import shutil
from pathlib import Path

import pytest

from spine.enrich.store import EnrichStore
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent
from spine.sink.runner import SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.chatfile import read_front_matter
from spine.wiki.repo import WikiRepoError
from spine.wiki.state import load_vocabulary
from spine.wiki.topics import Rules
from tests.enrich_helpers import put_enrichment
from tests.wiki_helpers import commits, committed_files, git, init_repo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

FIX = Path("tests/fixtures/perplexity")
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
TODAY = "2026-11-12"
DERIVED = ("README.md", "_meta/mapping.toml", "_meta/review.md")


class _Wiki:
    """A log, an enrichment store, a wiki repo and a SinkRunner wired as the CLI wires a sink
    that requires the enrichment: it waits until the chat's enrichment is current."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "t.db"
        self.log = EventLog(self.db)
        self.store = EnrichStore(self.db)
        self.repo = init_repo(tmp_path / "wiki")
        self.today_calls = 0
        self.sink = WikiSink(self.repo, enrichment_of=self.store.get, today=self._today)
        self.cursor = CursorStore(self.db)
        self.runner = SinkRunner(self.log, self.cursor, self.sink, sink_name="wiki",
                                 areas_of=self.store.areas,
                                 preconditions=[EnrichmentCurrent(self.log, self.store)])

    def _today(self) -> str:
        self.today_calls += 1
        return TODAY

    def ingest(self, name: str) -> str | None:
        """Ingest a fixture file; the id of the chat it adds, None if it only grows one."""
        before = set(self.log.document_ids())
        ingest_path(FIX / name, source="perplexity", log=self.log, now=ING)
        added = set(self.log.document_ids()) - before
        return added.pop() if added else None

    def enrich(self, doc: str, *topics: str, **kw):
        return put_enrichment(self.db, self.log, doc, topics=topics, **kw)

    def path_of(self, doc: str) -> str:
        """The repo-relative path of the chat file of `doc`."""
        (item,) = self.sink.render_chat(doc, self.log.events_for_document(doc))
        return item.path

    def text(self, path: str) -> str:
        return (self.repo / path).read_text(encoding="utf-8")

    def close(self):
        self.log.close(); self.store.close(); self.cursor.close()


@pytest.fixture
def wiki(tmp_path):
    w = _Wiki(tmp_path)
    yield w
    w.close()


def test_sync_writes_chat_files_index_mapping_review_and_commits(wiki):
    base = wiki.ingest(BASE)
    lora = wiki.ingest(LORA)
    wiki.enrich(base, "ai/perplexity-export", title="Perplexity export")
    wiki.enrich(lora, "ai/lora", "ai/image-generation", title="LoRA")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (2, 0, None)
    assert summary.finish_details == {
        "chats_new": 2, "chats_rewritten": 0, "chats_unchanged": 0, "chats": 2,
        "unreadable": 0, "topics": 0, "candidates": 3, "committed": True}
    paths = sorted([wiki.path_of(base), wiki.path_of(lora)])
    assert paths == [f"chats/2026/{doc.replace(':', '-')[:19]}.md"
                     for doc in sorted([base, lora])]
    for doc in (base, lora):
        front = read_front_matter(wiki.text(wiki.path_of(doc)))
        assert front["chat_id"] == doc
    assert '"ai/lora" = "ai/lora"' in wiki.text("_meta/mapping.toml")
    assert "- `ai/perplexity-export`" in wiki.text("README.md")
    assert wiki.text("_meta/review.md").startswith("# Review\n")
    assert commits(wiki.repo) == ["spine: 2 new, 0 rewritten chats; 0 topics, 3 candidates"]
    assert committed_files(wiki.repo) == sorted([*paths, *DERIVED])
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.today_calls == 1                      # the date of the run, asked once


def test_second_sync_without_changes_writes_and_commits_nothing(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    stamp = (wiki.repo / path).stat().st_mtime_ns
    derived = {name: wiki.text(name) for name in DERIVED}
    head = git(wiki.repo, "rev-parse", "HEAD").stdout

    summary = wiki.runner.sync()                      # nothing new
    assert summary.n_conversations == 0
    assert summary.finish_details["committed"] is False
    assert summary.finish_details["chats_new"] == 0

    summary = wiki.runner.replay()                    # every chat again, all unchanged
    assert summary.n_items == 1
    details = summary.finish_details
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 0, 1, False)
    assert (wiki.repo / path).stat().st_mtime_ns == stamp
    assert {name: wiki.text(name) for name in DERIVED} == derived
    assert git(wiki.repo, "rev-parse", "HEAD").stdout == head
    assert len(commits(wiki.repo)) == 1


def test_reenrichment_keeps_an_edited_chat_file(wiki):
    """Review Focus 2: the user edited a chat file, then the chat is enriched again (enrich --all,
    a higher ENRICH_VERSION): the file stays as the user left it."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="First title")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    edited = wiki.text(path) + "\nMy own note.\n"
    (wiki.repo / path).write_text(edited, encoding="utf-8")

    wiki.enrich(doc, "ai/y", title="Other title")     # same content fingerprint
    assert "Other title" in wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))[0].text
    summary = wiki.runner.replay()
    assert wiki.text(path) == edited
    assert summary.finish_details["chats_unchanged"] == 1
    assert summary.finish_details["chats_rewritten"] == 0
    # The edit is part of the wiki: the run commits it as it is.
    assert git(wiki.repo, "show", f"HEAD:{path}").stdout == edited


def test_grown_chat_rewrites_its_file(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Short")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    before = read_front_matter(wiki.text(path))["content_fingerprint"]

    assert wiki.ingest(GROW) is None                  # the chat goes on
    assert wiki.log.document_ids() == [doc]
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    details = summary.finish_details
    assert (details["chats_new"], details["chats_rewritten"],
            details["chats_unchanged"]) == (0, 1, 0)
    assert wiki.path_of(doc) == path                  # the year of the first event: same path
    front = read_front_matter(wiki.text(path))
    assert front["content_fingerprint"] == grown.content_fp != before
    assert front["title"] == "Grown"
    assert commits(wiki.repo)[0] == "spine: 0 new, 1 rewritten chats; 0 topics, 1 candidates"


def test_chat_waits_while_its_enrichment_is_stale(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", content_fp="an-older-content")
    summary = wiki.runner.sync()
    assert (summary.n_deferred, summary.n_items) == (1, 0)
    assert list(wiki.repo.glob("chats/**/*.md")) == []
    assert summary.finish_details["chats"] == 0

    wiki.enrich(doc, "ai/x")                          # `spine enrich`
    summary = wiki.runner.sync()
    assert (summary.n_deferred, summary.n_items) == (0, 1)
    assert summary.finish_details["chats_new"] == 1
    assert (wiki.repo / wiki.path_of(doc)).exists()


def _collide(wiki):
    """A fresh enriched chat whose 8-character name holds another chat's file; returns the
    chat's id, its chat file item and the other chat's text."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    taken = item.text.replace(f'chat_id: "{doc}"', 'chat_id: "perplexity:other"')
    assert read_front_matter(taken)["chat_id"] == "perplexity:other"
    (wiki.repo / item.path).parent.mkdir(parents=True)
    (wiki.repo / item.path).write_text(taken, encoding="utf-8")
    return doc, item, taken


def test_colliding_chat_gets_the_longer_name(wiki):
    """Review Focus 4 (M2): two chats share the file name (same 8 characters)."""
    doc, item, taken = _collide(wiki)
    longer = item.fallbacks[0]
    assert longer == f"chats/2026/{doc.replace(':', '-')[:23]}.md"      # 12 characters

    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert wiki.text(item.path) == taken              # the other chat's file stays
    assert read_front_matter(wiki.text(longer))["chat_id"] == doc
    details = summary.finish_details
    assert (details["chats_new"], details["chats"], details["unreadable"]) == (1, 2, 0)
    assert committed_files(wiki.repo) == sorted([item.path, longer, *DERIVED])
    assert wiki.cursor.failures_get("wiki", wiki.sink.namespace) == set()

    summary = wiki.runner.replay()                    # the chat again: found under its name
    details = summary.finish_details
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 0, 1, False)
    assert wiki.text(item.path) == taken


def test_chat_is_found_under_its_longer_name_after_the_short_one_is_gone(wiki):
    """The other chat's file is deleted: the chat keeps its longer name, no second copy is
    written under the short one, and a grown chat is rewritten there."""
    doc, item, taken = _collide(wiki)
    longer = item.fallbacks[0]
    wiki.runner.sync()
    (wiki.repo / item.path).unlink()

    summary = wiki.runner.replay()
    details = summary.finish_details
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["chats"]) == (0, 0, 1, 1)
    assert not (wiki.repo / item.path).exists()

    assert wiki.ingest(GROW) is None                  # the chat goes on
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    details = summary.finish_details
    assert (details["chats_new"], details["chats_rewritten"]) == (0, 1)
    assert not (wiki.repo / item.path).exists()
    front = read_front_matter(wiki.text(longer))
    assert (front["chat_id"], front["content_fingerprint"]) == (doc, grown.content_fp)


def test_every_name_taken_by_other_chats_fails_loudly(wiki):
    doc, item, taken = _collide(wiki)
    names = (item.path, *item.fallbacks)
    assert len(names) == 3
    for number, name in enumerate(item.fallbacks):
        (wiki.repo / name).write_text(
            taken.replace('"perplexity:other"', f'"perplexity:other{number}"'), encoding="utf-8")

    summary = wiki.runner.sync()
    assert summary.failed == [
        (doc, f"{item.path}: every name is taken by another chat ({', '.join(names)})")]
    assert wiki.text(item.path) == taken              # nothing overwritten
    assert wiki.cursor.failures_get("wiki", wiki.sink.namespace) == {doc}
    assert summary.finish_details["chats_new"] == 0
    assert wiki.runner.sync().n_failed == 1           # tried again on the next run


def test_unreadable_name_before_the_chats_file_fails_loudly(wiki):
    """The names are tried in order: an unreadable file under the short name stops the chat even
    though its file lies under the longer one (the broken file may be this chat's)."""
    doc, item, taken = _collide(wiki)
    wiki.runner.sync()
    (wiki.repo / item.path).write_text("no front matter here\n", encoding="utf-8")
    with pytest.raises(RuntimeError) as exc:
        wiki.sink.upsert(item)
    assert str(exc.value).startswith(f"{item.path}: cannot read its front matter (")
    assert wiki.text(item.path) == "no front matter here\n"


def test_unreadable_existing_file_is_not_overwritten(wiki):
    """Review Focus 4: the front matter of a chat file was destroyed by hand."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    path = wiki.path_of(doc)
    (wiki.repo / path).parent.mkdir(parents=True)
    (wiki.repo / path).write_text("no front matter here\n", encoding="utf-8")

    summary = wiki.runner.sync()
    ((failed_doc, reason),) = summary.failed
    assert failed_doc == doc
    assert reason == (f"{path}: cannot read its front matter (no front matter (a line --- at "
                      f"the top, closed by another ---)); fix or delete the file")
    assert wiki.text(path) == "no front matter here\n"
    details = summary.finish_details
    assert (details["chats"], details["unreadable"]) == (0, 1)
    review = wiki.text("_meta/review.md")
    assert "## Unreadable chat files (1)" in review and f"- {path}: no front matter" in review
    assert wiki.cursor.failures_get("wiki", wiki.sink.namespace) == {doc}


def test_existing_file_with_a_bad_chat_date_fails_loudly_and_is_not_overwritten(wiki):
    """A chat_date broken by hand makes the file unreadable: the chat fails, the file stays, the
    run's finish still writes the review (the date never reaches the topic model)."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    broken = item.text.replace('chat_date: "2026-06-06T00:00:00+00:00"',
                               'chat_date: "06.06.2026"')
    assert broken != item.text
    (wiki.repo / item.path).parent.mkdir(parents=True)
    (wiki.repo / item.path).write_text(broken, encoding="utf-8")

    summary = wiki.runner.sync()
    assert summary.failed == [(doc, f"{item.path}: cannot read its front matter (chat_date: not "
                                    f"an ISO date); fix or delete the file")]
    assert wiki.text(item.path) == broken
    assert summary.finish_error is None
    details = summary.finish_details
    assert (details["chats"], details["unreadable"]) == (0, 1)
    assert f"- {item.path}: chat_date: not an ISO date" in wiki.text("_meta/review.md")


def test_render_chat_without_events_or_enrichment(wiki):
    doc = wiki.ingest(BASE)
    assert wiki.sink.render_chat(doc, []) == []          # nothing to write, nothing asked
    with pytest.raises(RuntimeError) as exc:              # not enriched yet
        wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    assert str(exc.value) == f"{doc}: no enrichment to write"


def _existing(wiki, content: bytes):
    """The chat file item of a fresh enriched chat, with `content` already lying at its path."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    (wiki.repo / item.path).parent.mkdir(parents=True)
    (wiki.repo / item.path).write_bytes(content)
    return item


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a file the user cannot read")
def test_upsert_over_a_file_that_cannot_be_read_fails_loudly(wiki):
    item = _existing(wiki, b"kept\n")
    file = wiki.repo / item.path
    file.chmod(0o200)                                     # writable, but not readable
    try:
        with pytest.raises(RuntimeError) as exc:
            wiki.sink.upsert(item)
    finally:
        file.chmod(0o600)
    message = str(exc.value)
    assert message.startswith(f"{item.path}: cannot read its front matter ([Errno 13] ")
    assert message.endswith("); fix or delete the file")
    assert file.read_bytes() == b"kept\n"                # not overwritten


def test_upsert_over_a_file_that_is_not_utf8_fails_loudly(wiki):
    content = b"---\nchat_id: \xff\n---\n"
    item = _existing(wiki, content)
    with pytest.raises(RuntimeError) as exc:
        wiki.sink.upsert(item)
    message = str(exc.value)
    assert message.startswith(f"{item.path}: cannot read its front matter ('utf-8' codec ")
    assert message.endswith("); fix or delete the file")
    assert (wiki.repo / item.path).read_bytes() == content


def test_broken_topics_toml_fails_finish_and_writes_nothing_derived(wiki):
    """Review Focus 3: a broken topics.toml stops finish before it writes anything; the chat
    files of the run are committed by the next run."""
    topics = wiki.repo / "_meta" / "topics.toml"
    topics.parent.mkdir()
    topics.write_text('[topics."ai/x"\n', encoding="utf-8")       # invalid TOML
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")

    summary = wiki.runner.sync()
    assert summary.n_items == 1 and summary.n_failed == 0          # the chat file is written
    assert (wiki.repo / wiki.path_of(doc)).exists()
    assert summary.finish_error.startswith(f"{topics}: invalid TOML")
    assert summary.finish_details is None
    for name in DERIVED:
        assert not (wiki.repo / name).exists()
    assert commits(wiki.repo) == []

    topics.write_text('[topics."ai/x"]\naliases = ["ai/old-x"]\n', encoding="utf-8")
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish_details
    assert details["committed"] is True and details["chats_new"] == 0   # this run only
    assert (details["chats"], details["topics"], details["candidates"]) == (1, 0, 1)
    assert commits(wiki.repo) == ["spine: 0 new, 0 rewritten chats; 0 topics, 1 candidates"]
    assert committed_files(wiki.repo) == sorted([wiki.path_of(doc), *DERIVED])
    assert git(wiki.repo, "ls-files", "_meta/topics.toml").stdout == ""   # never committed


def test_load_vocabulary_reads_the_working_copy(wiki, tmp_path):
    base = wiki.ingest(BASE)
    lora = wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x", "ai/y")
    wiki.runner.sync()
    vocabulary = load_vocabulary(wiki.repo, Rules())
    assert "ai/x" in vocabulary.labels                # two chats
    assert "ai/y" not in vocabulary.labels            # one chat: below vocabulary_chats
    assert "ai/y" in load_vocabulary(str(wiki.repo), Rules(vocabulary_chats=1)).labels
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(WikiRepoError):
        load_vocabulary(plain, Rules())
