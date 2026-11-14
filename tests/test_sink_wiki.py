"""The wiki sink over a real log: chat files per chat, then the pages, index, year lists, mapping,
review and schema files and one commit per run; regenerate, relabel and delete (spec §5.5)."""
import os
import shutil
from pathlib import Path

import pytest

from spine.enrich.llm import Completion, FakeChatClient
from spine.enrich.schema import ENRICH_VERSION
from spine.enrich.store import EnrichStore
from spine.ingest import ingest_path
from spine.log import EventLog
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent
from spine.sink.runner import SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.chatfile import read_front_matter, rewrite_topics
from spine.wiki.pagefile import (DEFAULT_PAGE_TEMPLATE, SCHEMA_MD, WIKI_SCHEMA, data_path,
                                 load_page_template, page_path, parse_page_data, ref_of,
                                 template_headings, validate_page)
from spine.wiki.repo import WikiRepoError
from spine.wiki.state import load_vocabulary
from spine.wiki.topics import Rules
from tests.enrich_helpers import put_enrichment
from tests.wiki_helpers import commits, committed_files, git, init_repo, page_reply

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
TODAY = "2026-11-12"
# The files every run writes besides the chat files (all fixture chats lie in 2026).
DERIVED = ("README.md", "SCHEMA.md", "_meta/mapping.toml", "_meta/review.md",
           "chats/2026/README.md", "wiki-schema.toml")
# One chat on one day promotes its topic: every topic gets a page.
PROMOTE = Rules(promote_chats=1, promote_days=0)
HEADINGS = template_headings(load_page_template(DEFAULT_PAGE_TEMPLATE))


def user_messages(llm: FakeChatClient) -> list[str]:
    """The user message of every call the fake LLM got."""
    return [messages[1]["content"] for messages, _ in llm.calls]


class _Wiki:
    """A log, an enrichment store, a wiki repo and a SinkRunner wired as the CLI wires a sink
    that requires the enrichment: it waits until the chat's enrichment is current."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "t.db"
        self.log = EventLog(self.db)
        self.store = EnrichStore(self.db)
        self.repo = init_repo(tmp_path / "wiki")
        self.today_calls = 0
        self.cursor = CursorStore(self.db)
        self.use()

    def use(self, client=None, **kw) -> None:
        """Build the sink and its runner anew, as the next CLI command does: with the LLM
        `client` (None: none) and the other WikiSink arguments `kw`."""
        self.sink = WikiSink(self.repo, enrichment_of=self.store.get, today=self._today,
                             client=client, **kw)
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

    def ref(self, doc: str) -> str:
        """The ref of the chat file of `doc`, as a page cites it."""
        return ref_of(self.path_of(doc))

    def text(self, path: str) -> str:
        return (self.repo / path).read_text(encoding="utf-8")

    def labels(self, doc: str) -> list[str]:
        return read_front_matter(self.text(self.path_of(doc)))["topics"]

    def data(self, topic: str):
        return parse_page_data(self.text(data_path(topic)), topic)

    def files(self) -> dict[str, bytes]:
        """Every file of the work tree (not .git), by path."""
        return {path.relative_to(self.repo).as_posix(): path.read_bytes()
                for path in sorted(self.repo.rglob("*"))
                if path.is_file() and ".git" not in path.relative_to(self.repo).parts}

    def head(self) -> str:
        return git(self.repo, "rev-parse", "HEAD").stdout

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
        "unreadable": 0, "topics": 0, "candidates": 3, "pages": 0, "pages_new": 0,
        "pages_folded": 0, "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
        "splits": 0, "page_calls": 0, "page_repairs": 0, "page_input_tokens": 0,
        "page_output_tokens": 0, "committed": True, "page_failures": []}
    paths = sorted([wiki.path_of(base), wiki.path_of(lora)])
    assert paths == [f"chats/2026/{doc.replace(':', '-')[:19]}.md"
                     for doc in sorted([base, lora])]
    for doc in (base, lora):
        front = read_front_matter(wiki.text(wiki.path_of(doc)))
        assert front["chat_id"] == doc
    assert '"ai/lora" = "ai/lora"' in wiki.text("_meta/mapping.toml")
    assert "- `ai/perplexity-export`" in wiki.text("README.md")
    assert wiki.text("_meta/review.md").startswith("# Review\n")
    assert commits(wiki.repo) == [
        "spine: 2 new, 0 rewritten chats; 0 pages written; 0 topics, 3 candidates"]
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
    assert commits(wiki.repo)[0] == (
        "spine: 0 new, 1 rewritten chats; 0 pages written; 0 topics, 1 candidates")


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
    assert commits(wiki.repo) == [
        "spine: 0 new, 0 rewritten chats; 0 pages written; 0 topics, 1 candidates"]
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


# --- pages, regenerate, relabel, delete (M3) ---------------------------------------------------

def test_sync_writes_pages_index_year_lists_schema_files_and_commits(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    ref, path = wiki.ref(doc), wiki.path_of(doc)
    topic, page = "ai/perplexity-export", page_path("ai/perplexity-export")
    llm, seen = FakeChatClient([page_reply(topic, ref)]), []
    wiki.use(llm, rules=PROMOTE, progress=seen.append)
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (1, 0, None)
    assert summary.finish_details == {
        "chats_new": 1, "chats_rewritten": 0, "chats_unchanged": 0, "chats": 1,
        "unreadable": 0, "topics": 1, "candidates": 0, "pages": 1, "pages_new": 1,
        "pages_folded": 0, "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
        "splits": 0, "page_calls": 1, "page_repairs": 0, "page_input_tokens": 100,
        "page_output_tokens": 10, "committed": True, "page_failures": []}
    assert seen == [f"page {topic}: rebuild new (1 chats)"]
    # The chat went to the LLM with the body of its file.
    (user,) = user_messages(llm)
    assert "Prose, 150-400 words, chronological within the chat." in user
    text = wiki.text(page)
    assert validate_page(text, HEADINGS, lambda p: (wiki.repo / p).is_file(), page) == []
    assert f"Fact {ref}" in text
    fingerprint = read_front_matter(wiki.text(path))["content_fingerprint"]
    assert wiki.data(topic).sources == {ref: fingerprint}
    assert f"- [Page {topic}]({page}) — About {topic}. · 1 chats" in wiki.text("README.md")
    name = path.removeprefix("chats/2026/")
    assert wiki.text("chats/2026/README.md") == (
        f"# Chats 2026\n\n- [2026-06-06 Perplexity export]({name})\n")
    assert wiki.text("SCHEMA.md") == SCHEMA_MD.read_text(encoding="utf-8")
    assert wiki.text("wiki-schema.toml") == WIKI_SCHEMA.read_text(encoding="utf-8")
    assert f"- {TODAY} **{topic}** (new)" in wiki.text("_meta/review.md")
    assert commits(wiki.repo) == [
        "spine: 1 new, 0 rewritten chats; 1 pages written; 1 topics, 0 candidates"]
    assert committed_files(wiki.repo) == sorted([path, page, data_path(topic), *DERIVED])
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.today_calls == 1                      # the date of the run, asked once


def test_page_tokens_are_zero_when_the_endpoint_reports_no_usage(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    topic, ref = "ai/perplexity-export", wiki.ref(doc)
    wiki.use(FakeChatClient([Completion(page_reply(topic, ref), "stop", None, None)]),
             rules=PROMOTE)
    details = wiki.runner.sync().finish_details
    assert (details["page_calls"], details["page_input_tokens"],
            details["page_output_tokens"]) == (1, 0, 0)


def test_sync_reports_the_page_repairs(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    topic, ref = "ai/perplexity-export", wiki.ref(doc)
    # The page call's first answer is no JSON; the repair round gets a valid page.
    wiki.use(FakeChatClient(["not json", page_reply(topic, ref)]), rules=PROMOTE)
    details = wiki.runner.sync().finish_details
    assert (details["page_calls"], details["page_repairs"]) == (2, 1)
    assert (details["pages_new"], details["page_failures"]) == (1, [])


def test_second_sync_without_changes_calls_no_llm_and_commits_nothing(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), rules=PROMOTE)
    wiki.runner.sync()
    before, head = wiki.files(), wiki.head()
    stamps = {path: (wiki.repo / path).stat().st_mtime_ns for path in before}

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    for summary in (wiki.runner.sync(), wiki.runner.replay()):
        details = summary.finish_details
        assert (details["committed"], details["pages"], details["page_calls"]) == (False, 1, 0)
        assert (details["pages_new"], details["pages_folded"], details["pages_rebuilt"],
                details["page_failures"]) == (0, 0, 0, [])
    assert llm.calls == []
    assert wiki.files() == before
    assert {path: (wiki.repo / path).stat().st_mtime_ns for path in before} == stamps
    assert wiki.head() == head


def test_edited_summary_flows_in_on_regenerate_and_survives_a_plain_sync(wiki):
    """Review Focus 1 (the gate of M3): the user edits the summary in a chat file (and commits
    it). A sync without chat changes leaves chat file and page as they are: no LLM call, no
    commit. `regenerate` brings the edit onto the page, and the next sync keeps it."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x")
    refs = (wiki.ref(base), wiki.ref(lora))          # by (chat_date, chat_id)
    wiki.use(FakeChatClient([page_reply("ai/x", *refs)]), rules=PROMOTE)
    wiki.runner.sync()
    path = wiki.path_of(base)
    edited = wiki.text(path).replace("Prose, 150-400 words, chronological within the chat.",
                                     "Edited by hand: the export runs over the API.")
    assert edited != wiki.text(path)
    (wiki.repo / path).write_text(edited, encoding="utf-8")
    git(wiki.repo, "commit", "-q", "-am", "my edit")
    before, head = wiki.files(), wiki.head()

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    summary = wiki.runner.sync()
    assert (summary.finish_details["committed"], llm.calls) == (False, [])
    assert (wiki.files(), wiki.head()) == (before, head)

    llm = FakeChatClient([page_reply("ai/x", *refs, overview="Export over the API.")])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(["AI/X"])         # normalised, like a label
    assert (details["pages_rebuilt"], details["page_calls"], details["committed"]) == (1, 1, True)
    (user,) = user_messages(llm)
    assert "Edited by hand: the export runs over the API." in user
    data = wiki.data("ai/x")
    assert (data.regenerated, data.reason, list(data.sources)) == (TODAY, "command", list(refs))
    assert data.content.overview.startswith(f"Export over the API. [{refs[0]}]")
    assert "Export over the API." in wiki.text(page_path("ai/x"))
    assert wiki.text(path) == edited
    assert commits(wiki.repo)[0] == (
        "spine: 0 new, 0 rewritten chats; 1 pages written; 1 topics, 0 candidates")
    after, head = wiki.files(), wiki.head()

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    for summary in (wiki.runner.sync(), wiki.runner.replay()):
        assert summary.finish_details["committed"] is False
    assert llm.calls == []
    assert (wiki.files(), wiki.head()) == (after, head)


def test_page_failures_are_in_the_details(wiki):
    """Review Focus 2: an answer that stays invalid fails its page. The failure is in the
    details, one entry per failure (the CLI prints them); the page is not written, the other one
    is, and the next run tries again."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/a")
    wiki.enrich(lora, "ai/b")
    llm = FakeChatClient(["no json", "still no json", page_reply("ai/b", wiki.ref(lora))])
    wiki.use(llm, rules=PROMOTE)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish_details
    (failure,) = details["page_failures"]
    assert failure.startswith("ai/a: invalid page after 2 attempts: ")
    assert (details["pages_failed"], details["pages_new"], details["pages"],
            details["page_calls"], details["committed"]) == (1, 1, 1, 3, True)
    assert not (wiki.repo / page_path("ai/a")).exists()
    assert not (wiki.repo / data_path("ai/a")).exists()
    assert (wiki.repo / page_path("ai/b")).exists()
    assert "**ai/a**: 1 chats not yet on the page" in wiki.text("_meta/review.md")

    wiki.use(None, rules=PROMOTE)                     # no LLM client: the page fails again
    details = wiki.runner.sync().finish_details
    assert (details["page_failures"], details["pages_failed"]) == (["ai/a: no LLM client"], 1)
    assert details["committed"] is False

    wiki.use(FakeChatClient([page_reply("ai/a", wiki.ref(base))]), rules=PROMOTE)
    details = wiki.runner.sync().finish_details
    assert (details["page_failures"], details["pages_failed"], details["pages_new"],
            details["pages"]) == ([], 0, 1, 2)


def test_regenerate_unknown_topic_is_an_error_before_any_call(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x", "ai/y")
    wiki.enrich(lora, "ai/x")
    two = Rules(promote_chats=2, promote_days=0)      # ai/x gets a page, ai/y stays a candidate
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(base), wiki.ref(lora))]), rules=two)
    wiki.runner.sync()
    before, head = wiki.files(), wiki.head()
    llm = FakeChatClient([])
    wiki.use(llm, rules=two)
    for topic in ("ai/y", "ai/nothing"):
        with pytest.raises(ValueError) as exc:
            wiki.sink.regenerate(["ai/x", topic])
        assert str(exc.value) == f"{topic!r} has no page (only promoted topics have one)"
    with pytest.raises(TypeError):
        wiki.sink.regenerate("ai/x")                  # a str would be read letter by letter
    assert llm.calls == []
    assert (wiki.files(), wiki.head()) == (before, head)


def test_regenerate_refuses_a_topic_with_an_own_page(wiki):
    """A page without `synthesized: true`, or whose front matter cannot be read, is the user's:
    naming its topic is an error before any LLM call or write, also next to a generated page
    (the order of the topics does not matter)."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)]), rules=PROMOTE)
    wiki.runner.sync()
    own = wiki.repo / page_path("ai/y")
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    for text in ('---\ntype: "topic"\ntitle: "Mine"\n---\n\n# Mine\n',
                 '---\ntype: "topic"\nsynthesized: false\n---\n# Mine\n',
                 "no front matter\n"):
        own.write_text(text, encoding="utf-8")
        git(wiki.repo, "commit", "-q", "-am", "my page")
        before, head = wiki.files(), wiki.head()
        for topics in (["ai/y"], ["ai/x", "AI/Y"]):          # named as given
            with pytest.raises(ValueError) as exc:
                wiki.sink.regenerate(topics)
            assert str(exc.value) == (f"{topics[-1]!r} has an own page (no synthesized: true); "
                                      f"spine does not regenerate it")
        assert llm.calls == []
        assert (wiki.files(), wiki.head()) == (before, head)


def test_regenerate_follows_topics_toml_and_all_rebuilds_every_page(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)]), rules=PROMOTE)
    wiki.runner.sync()
    topics = wiki.repo / "_meta" / "topics.toml"
    topics.parent.mkdir(exist_ok=True)
    topics.write_text('[topics."ai/x"]\naliases = ["ai/old-x"]\n', encoding="utf-8")

    llm = FakeChatClient([page_reply("ai/x", b)])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(["ai/old-x", "ai/x"])     # the same page, once
    assert (details["pages_rebuilt"], details["page_calls"]) == (1, 1)
    assert wiki.data("ai/x").reason == "command" and wiki.data("ai/y").reason == "new"

    llm = FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(None)
    assert (details["pages_rebuilt"], details["page_calls"]) == (2, 2)
    assert wiki.data("ai/y").reason == "command"


def test_relabel_rewrites_only_the_topics_line_and_rebuilds_pages(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x", title="Base")
    wiki.enrich(lora, "ai/x", title="Lora")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b, l)]), rules=PROMOTE)
    wiki.runner.sync()
    path = wiki.path_of(base)
    # An editor saved the file with CRLF line ends; relabel keeps every other byte.
    crlf = wiki.text(path).replace("\n", "\r\n")
    (wiki.repo / path).write_bytes(crlf.encode("utf-8"))
    wiki.enrich(base, "ai/y", title="Other title")   # enriched again: same content, new labels

    llm = FakeChatClient([page_reply("ai/x", l), page_reply("ai/y", b)])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.relabel()
    assert (details["relabeled"], details["relabel_unchanged"],
            details["relabel_skipped"]) == (1, 1, 0)
    assert (wiki.repo / path).read_bytes() == rewrite_topics(crlf, ["ai/y"]).encode("utf-8")
    assert read_front_matter(wiki.text(path))["title"] == "Base"
    # ai/x lost a source and is rebuilt from the other one; ai/y is new.
    assert (details["pages_rebuilt"], details["pages_new"], details["committed"]) == (1, 1, True)
    assert (wiki.data("ai/x").reason, list(wiki.data("ai/x").sources)) == ("source removed", [l])
    assert list(wiki.data("ai/y").sources) == [b]
    assert [call.count(f"### {b} · ") for call in user_messages(llm)] == [0, 1]
    assert commits(wiki.repo)[0] == (
        "spine: 0 new, 0 rewritten chats; 2 pages written; 2 topics, 0 candidates")

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.relabel()                     # nothing left to relabel
    assert (details["relabeled"], details["relabel_unchanged"], details["committed"],
            llm.calls) == (0, 2, False, [])


def test_relabel_keeps_split_labels_and_skips_old_versions(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x")
    wiki.runner.sync()                                # no promoted topic: no page
    path = wiki.path_of(base)
    split = rewrite_topics(wiki.text(path), ["ai/x/sub"])       # as a split rewrites it
    (wiki.repo / path).write_text(split, encoding="utf-8")
    wiki.enrich(base, "ai/x", "ai/z")
    wiki.enrich(lora, "ai/q", version=ENRICH_VERSION - 1)
    details = wiki.sink.relabel()
    assert (details["relabeled"], details["relabel_unchanged"],
            details["relabel_skipped"]) == (1, 0, 1)
    assert wiki.labels(base) == ["ai/x/sub", "ai/z"]
    assert read_front_matter(wiki.text(wiki.path_of(lora)))["topics"] == ["ai/x"]

    # An enrichment of other content (the chat grew since) and none at all are skipped too.
    for change in (lambda: wiki.enrich(lora, "ai/q", content_fp="other content"),
                   lambda: wiki.store.forget(lora)):
        change()
        details = wiki.sink.relabel()
        assert (details["relabeled"], details["relabel_unchanged"],
                details["relabel_skipped"]) == (0, 1, 1)
        assert read_front_matter(wiki.text(wiki.path_of(base)))["topics"] == ["ai/x/sub", "ai/z"]


def test_grown_chat_keeps_its_split_label(wiki):
    """A split moved the chat from ai/x to ai/x/sub; then it grows and its file is written anew
    from the enrichment, which still says ai/x: the file keeps ai/x/sub, and a label the
    enrichment adds comes in."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    (wiki.repo / path).write_text(rewrite_topics(wiki.text(path), ["ai/x/sub"]),
                                  encoding="utf-8")
    wiki.runner.sync()

    assert wiki.ingest(GROW) is None
    grown = wiki.enrich(doc, "ai/x", "ai/y", title="Grown")
    summary = wiki.runner.sync()
    assert summary.finish_details["chats_rewritten"] == 1
    front = read_front_matter(wiki.text(path))
    assert (front["content_fingerprint"], front["title"]) == (grown.content_fp, "Grown")
    assert front["topics"] == ["ai/x/sub", "ai/y"]
    assert wiki.text(path) == rewrite_topics(wiki.sink.render_chat(
        doc, wiki.log.events_for_document(doc))[0].text, ["ai/x/sub", "ai/y"])
    assert wiki.today_calls == 3                      # once per run, rewrite or not


def test_delete_removes_the_chat_file_and_the_next_sync_rebuilds_the_page(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b, l)]), rules=PROMOTE)
    wiki.runner.sync()
    path, page = wiki.path_of(base), wiki.text(page_path("ai/x"))

    llm = FakeChatClient([page_reply("ai/x", l)])
    wiki.use(llm, rules=PROMOTE)
    # The branch ids of the chat: the main branch is the chat's own id; a fork has no file.
    assert wiki.sink.delete([base, f"{base}#0123456789abcdef"]) is None
    assert not (wiki.repo / path).exists()
    assert commits(wiki.repo)[0] == "spine: delete 1 chat file(s)"
    assert committed_files(wiki.repo) == [path]
    assert wiki.text(page_path("ai/x")) == page       # the pages wait for the next run
    assert llm.calls == []
    wiki.sink.delete([base])                          # gone already: done, nothing to commit
    assert len(commits(wiki.repo)) == 2

    details = wiki.runner.sync().finish_details
    assert (details["chats"], details["pages_rebuilt"], details["committed"]) == (1, 1, True)
    assert (wiki.data("ai/x").reason, list(wiki.data("ai/x").sources)) == ("source removed", [l])
    assert path.removeprefix("chats/2026/") not in wiki.text("chats/2026/README.md")


def test_year_list_goes_with_the_last_chat_file_of_its_year(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    assert (wiki.repo / "chats" / "2026" / "README.md").is_file()
    wiki.sink.delete([doc])
    details = wiki.runner.sync().finish_details
    assert (details["chats"], details["committed"]) == (0, True)
    assert not (wiki.repo / "chats" / "2026").exists()
    assert committed_files(wiki.repo) == ["README.md", "_meta/mapping.toml", "_meta/review.md",
                                          "chats/2026/README.md"]


def test_year_lists_live_only_in_year_folders(wiki):
    """A README.md below chats/ in a folder that is no year (four digits) is the user's: spine
    never writes or removes it, even with a chat file beside it."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    attic = wiki.repo / "chats" / "attic"
    attic.mkdir(parents=True)
    (attic / "README.md").write_text("# My attic\n", encoding="utf-8")
    wiki.runner.sync()
    assert (attic / "README.md").read_text(encoding="utf-8") == "# My attic\n"
    # A chat file in the attic does not make it a year either.
    (attic / "old.md").write_text('---\nchat_id: "perplexity:old"\nchat_date: "2025-01-01"\n'
                                  'content_fingerprint: "fp"\ntopics: ["ai/y"]\n---\n',
                                  encoding="utf-8")
    wiki.runner.sync()
    assert (attic / "README.md").read_text(encoding="utf-8") == "# My attic\n"
    assert (wiki.repo / "chats" / "2026" / "README.md").is_file()


def test_grown_chat_with_unchanged_labels_reads_no_state(wiki):
    """A chat file rewritten with the labels it has needs no topics of labels: a broken
    topics.toml does not fail the chat (the run's finish reports it)."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    (wiki.repo / "_meta" / "topics.toml").write_text("[topics\n", encoding="utf-8")
    assert wiki.ingest(GROW) is None
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert "topics.toml" in summary.finish_error
    assert read_front_matter(wiki.text(path))["content_fingerprint"] == grown.content_fp


def test_delete_refuses_a_folder_inside_another_repo(tmp_path):
    outer = init_repo(tmp_path / "outer")
    inner = outer / "wiki"
    file = inner / "chats" / "2026" / "perplexity-abcdefgh.md"
    file.parent.mkdir(parents=True)
    text = ('---\nchat_id: "perplexity:abcdefgh"\nchat_date: "2026-06-06"\n'
            'content_fingerprint: "fp"\ntopics: ["ai/x"]\n---\n')
    file.write_text(text, encoding="utf-8")
    sink = WikiSink(inner, enrichment_of=lambda document_id: None)
    with pytest.raises(WikiRepoError):
        sink.delete(["perplexity:abcdefgh"])
    assert file.read_text(encoding="utf-8") == text
    assert commits(outer) == []


def test_delete_with_an_unreadable_file_of_the_chat_fails(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    name = item.path.removeprefix("chats/2026/")
    head = wiki.head()
    # Under one of the chat's names, in any year folder: it may be the chat's file.
    for broken in (f"chats/2025/{name}", item.fallbacks[0]):
        (wiki.repo / broken).parent.mkdir(exist_ok=True)
        (wiki.repo / broken).write_text("no front matter\n", encoding="utf-8")
        with pytest.raises(RuntimeError) as exc:
            wiki.sink.delete([doc])
        assert str(exc.value) == (f"{broken}: cannot read its front matter; fix or delete it "
                                  f"by hand, then re-run")
        assert (wiki.repo / item.path).is_file()      # nothing deleted, nothing committed
        assert wiki.head() == head
        (wiki.repo / broken).unlink()
    # An unreadable file under another name is no file of this chat: it stays.
    other = wiki.repo / "chats" / "2026" / "perplexity-00000000.md"
    other.write_text("no front matter\n", encoding="utf-8")
    wiki.sink.delete([doc])
    assert not (wiki.repo / item.path).exists()
    assert other.read_text(encoding="utf-8") == "no front matter\n"


# --- maintain_pages = false (M3b) --------------------------------------------------------------

_CHATS_ONLY = "this wiki does not maintain pages (maintain_pages = false)"


def test_maintain_pages_false_writes_only_chat_files(wiki):
    """Review Focus 5: with maintain_pages = false finish commits the chat files and nothing
    else: no page, no review.md, no mapping.toml, no index, year list or schema file, and no
    LLM call, although the rules promote both topics. It reads no topics.toml (a broken one
    fails nothing) and asks for no date."""
    topics = wiki.repo / "_meta" / "topics.toml"
    topics.parent.mkdir()
    topics.write_text('[topics."ai/x"\n', encoding="utf-8")       # invalid TOML
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x", "ai/y")
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, maintain_pages=False)
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (2, 0, None)
    assert summary.finish_details == {"chats_new": 2, "chats_rewritten": 0,
                                      "chats_unchanged": 0, "committed": True}
    paths = sorted([wiki.path_of(base), wiki.path_of(lora)])
    assert sorted(wiki.files()) == sorted([*paths, "_meta/topics.toml"])
    assert commits(wiki.repo) == ["spine: 2 new, 0 rewritten chats"]
    assert committed_files(wiki.repo) == paths
    assert (llm.calls, wiki.today_calls) == ([], 0)

    # Delivered again: the files stay, nothing to commit.
    summary = wiki.runner.replay()
    assert summary.finish_details == {"chats_new": 0, "chats_rewritten": 0,
                                      "chats_unchanged": 2, "committed": False}
    assert len(commits(wiki.repo)) == 1 and llm.calls == []


def test_maintain_pages_false_leaves_the_maintained_files_alone(wiki):
    """Review Focus 5, next to a maintaining instance (here the same repo, first built with
    maintain_pages = true): the chat grows and its file is rewritten; the page, now behind its
    chat, review.md, mapping.toml, the index and the year list stay as the maintaining instance
    wrote them, the commit holds the chat file only, and no LLM is called. The maintaining
    instance then folds the grown chat into the page."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    ref, path = wiki.ref(doc), wiki.path_of(doc)
    wiki.use(FakeChatClient([page_reply("ai/x", ref)]), rules=PROMOTE)
    wiki.runner.sync()
    before = wiki.files()
    assert {page_path("ai/x"), *DERIVED} <= set(before)

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, maintain_pages=False)
    assert wiki.ingest(GROW) is None
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    assert summary.finish_details == {"chats_new": 0, "chats_rewritten": 1,
                                      "chats_unchanged": 0, "committed": True}
    after = wiki.files()
    assert read_front_matter(after[path].decode("utf-8"))["content_fingerprint"] == grown.content_fp
    del before[path], after[path]
    assert after == before
    assert commits(wiki.repo)[0] == "spine: 0 new, 1 rewritten chats"
    assert committed_files(wiki.repo) == [path]
    assert llm.calls == []

    wiki.use(FakeChatClient([page_reply("ai/x", ref)]), rules=PROMOTE)
    details = wiki.runner.sync().finish_details
    assert (details["pages_folded"] + details["pages_rebuilt"], details["committed"]) == (1, True)
    assert wiki.data("ai/x").sources == {ref: grown.content_fp}


def test_regenerate_without_maintain_pages_is_an_error(wiki):
    """regenerate and relabel are page work: with maintain_pages = false each is a ValueError
    before anything is read, written or asked of the LLM."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), rules=PROMOTE)
    wiki.runner.sync()
    wiki.enrich(doc, "ai/y")                   # same content, new labels: relabel would act
    before, head = wiki.files(), wiki.head()
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, maintain_pages=False)
    for call in (lambda: wiki.sink.regenerate(None), lambda: wiki.sink.regenerate(["ai/x"]),
                 wiki.sink.relabel):
        with pytest.raises(ValueError) as exc:
            call()
        assert str(exc.value) == _CHATS_ONLY
    assert (llm.calls, wiki.today_calls) == ([], 1)   # the date of the first run only
    assert (wiki.files(), wiki.head()) == (before, head)
