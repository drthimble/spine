"""The wiki sink over a real log: chat files per chat, then the pages, index, year lists, mapping,
review and schema files and one commit per run; regenerate, relabel, rewrite and delete (spec
§5.5)."""
import dataclasses
import json
import os
import re
import tomllib
from datetime import UTC, datetime

import pytest

from spine.enrich.llm import Completion

from spine.enrich.schema import ENRICH_VERSION
from spine.sink.wiki import NO_PAGES, WikiSink
from spine.wiki.chatfile import body_of, fingerprint, read_front_matter, rewrite_topics
from spine.wiki.pagefile import SCHEMA_MD, data_path, render_wiki_schema, validate_page
from spine.wiki.git import WikiRepoError
from spine.wiki.language import find_pack
from spine.wiki.state import load_vocabulary
from spine.wiki.topics import Rules
from tests.fakes import FakeChatClient
from tests.helpers import needs_git
from tests.wiki_helpers import (BASE, GROW, HEADINGS, LORA, PROMOTE, TODAY, UNREACHABLE,
                                UnreachableLLM, Wiki, commits, committed_files, git, init_repo,
                                page_file, page_reply, section, user_messages)

pytestmark = needs_git

# The files every run writes besides the chat files (all fixture chats lie in 2026).
DERIVED = ("INDEX.md", "README.md", "SCHEMA.md", "_meta/candidates.md", "_meta/mapping.toml",
           "_meta/review.md",
           "chats/2026/README.md", "wiki-schema.toml")


@pytest.fixture
def wiki(tmp_path):
    w = Wiki(tmp_path)
    yield w
    w.close()


def test_sync_writes_chat_files_index_mapping_review_and_commits(wiki):
    base = wiki.ingest(BASE)
    lora = wiki.ingest(LORA)
    wiki.enrich(base, "ai/perplexity-export", title="Perplexity export")
    wiki.enrich(lora, "ai/lora", "ai/image-generation", title="LoRA")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (2, 0, None)
    assert summary.finish == {
        "chats_new": 2, "chats_rewritten": 0, "chats_unchanged": 0, "chats": 2,
        "unreadable": 0, "topics": 0, "candidates": 3, "pages": 0, "pages_new": 0,
        "pages_folded": 0, "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
        "splits": 0, "page_calls": 0, "page_repairs": 0, "page_input_tokens": 0,
        "page_output_tokens": 0, "committed": True, "page_failures": [], "foreign": []}
    paths = sorted([wiki.path_of(base), wiki.path_of(lora)])
    assert paths == [f"chats/2026/{doc.replace(':', '-')[:19]}.md"
                     for doc in sorted([base, lora])]
    for doc in (base, lora):
        front = read_front_matter(wiki.text(wiki.path_of(doc)))
        assert front["chat_id"] == doc
    assert '"ai/lora" = "ai/lora"' in wiki.text("_meta/mapping.toml")
    assert "- `ai/perplexity-export`" in wiki.text("_meta/candidates.md")
    assert "- `ai/perplexity-export`" not in wiki.text("INDEX.md")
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
    assert summary.finish["committed"] is False
    assert summary.finish["chats_new"] == 0

    summary = wiki.runner.replay()                    # every chat again, all unchanged
    assert summary.n_items == 1
    details = summary.finish
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 0, 1, False)
    assert (wiki.repo / path).stat().st_mtime_ns == stamp
    assert {name: wiki.text(name) for name in DERIVED} == derived
    assert git(wiki.repo, "rev-parse", "HEAD").stdout == head
    assert len(commits(wiki.repo)) == 1


def test_reenrichment_keeps_an_edited_chat_file(wiki):
    """The user edited a chat file, then the chat is enriched again (enrich --all,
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
    assert summary.finish["chats_unchanged"] == 1
    assert summary.finish["chats_rewritten"] == 0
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
    details = summary.finish
    assert (details["chats_new"], details["chats_rewritten"],
            details["chats_unchanged"]) == (0, 1, 0)
    assert wiki.path_of(doc) == path                  # the year of the first event: same path
    front = read_front_matter(wiki.text(path))
    assert front["content_fingerprint"] == grown.content_fp != before
    assert front["title"] == "Grown"
    assert commits(wiki.repo)[0] == (
        "spine: 0 new, 1 rewritten chats; 0 pages written; 0 topics, 1 candidates")
    assert len(commits(wiki.repo)) == 2               # no hand edit: no commit of its own


def _hand_edit_then_grow(wiki, *, staged: bool = False) -> tuple[str, str, str]:
    """A synced chat whose file is edited by hand and not committed (with `staged`: staged),
    then grown and enriched anew; (its id, its path, the hand-edited text)."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Short")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    edited = wiki.text(path).replace("Short", "Corrected by hand") + "\nMy own note.\n"
    (wiki.repo / path).write_text(edited, encoding="utf-8")
    if staged:
        git(wiki.repo, "add", path)
    assert wiki.ingest(GROW) is None
    wiki.enrich(doc, "ai/x", title="Grown")
    return doc, path, edited


@pytest.mark.parametrize("staged", [False, True])
def test_grown_chat_keeps_an_uncommitted_hand_edit_in_history(wiki, staged):
    """The run would rewrite a chat file that holds a hand edit git does not have (changed or
    staged): it commits that file alone first, so the edit is in the history before it is
    overwritten. What the user staged besides (topics.toml) stays staged and out of both
    commits."""
    doc, path, edited = _hand_edit_then_grow(wiki, staged=staged)
    (wiki.repo / "_meta" / "topics.toml").write_text("# mine\n", encoding="utf-8")
    git(wiki.repo, "add", "_meta/topics.toml")
    summary = wiki.runner.sync()
    assert summary.finish["chats_rewritten"] == 1
    assert read_front_matter(wiki.text(path))["title"] == "Grown"
    assert commits(wiki.repo)[:2] == [
        "spine: 0 new, 1 rewritten chats; 0 pages written; 0 topics, 1 candidates",
        f"spine: keep {path} as it was before rewriting it"]
    assert committed_files(wiki.repo, "HEAD~1") == [path]
    assert git(wiki.repo, "show", f"HEAD~1:{path}").stdout == edited
    assert git(wiki.repo, "diff", "--cached", "--name-only").stdout.split() == [
        "_meta/topics.toml"]


def test_every_commit_of_the_sink_names_the_commit_author(wiki):
    """The keep commit, the run's commit and a delete's commit carry `commit_author` (spine.toml's
    author and author_email) as their author; the committer stays the machine's git identity."""
    from spine.wiki.git import Author
    from tests.wiki_helpers import MACHINE, idents
    wiki.use(pages=False, commit_author=Author("Jörg Müller", "joerg@example.org"))
    doc, path, _ = _hand_edit_then_grow(wiki, staged=False)
    wiki.runner.sync()
    wiki.sink.delete([doc])
    subjects = commits(wiki.repo)
    assert subjects[:3] == ["spine: delete 1 chat file(s)", "spine: 0 new, 1 rewritten chats",
                            f"spine: keep {path} as it was before rewriting it"]
    for rev in ("HEAD", "HEAD~1", "HEAD~2", "HEAD~3"):          # HEAD~3: the first run's
        assert idents(wiki.repo, rev) == ("Jörg Müller", "joerg@example.org", *MACHINE)


def test_without_a_commit_author_the_sinks_commits_are_gits(wiki):
    from tests.wiki_helpers import MACHINE, idents
    wiki.use(pages=False)
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    assert idents(wiki.repo) == (*MACHINE, *MACHINE)


def test_hand_edit_that_cannot_be_committed_is_not_overwritten(wiki):
    """git refuses the commit of the hand edit (here a hook): the chat fails without its file
    being rewritten, and is tried again on the next run."""
    doc, path, edited = _hand_edit_then_grow(wiki)
    hook = wiki.repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commit today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    summary = wiki.runner.sync()
    assert summary.failed == [
        (doc, f"{path}: cannot commit it as it was before rewriting it "
              f"(git commit failed: no commit today)")]
    assert wiki.text(path) == edited
    assert wiki.cursor.pending_get("wiki", wiki.sink.namespace) == {doc}
    assert "no commit today" in summary.finish_error   # the run's own commit is refused too
    hook.unlink()
    summary = wiki.runner.sync()                      # the next run: kept, then rewritten
    assert summary.finish["chats_rewritten"] == 1
    assert commits(wiki.repo)[1] == f"spine: keep {path} as it was before rewriting it"
    assert git(wiki.repo, "show", f"HEAD~1:{path}").stdout == edited


def test_hand_edit_in_a_chats_folder_of_another_letter_case_is_not_overwritten(wiki):
    """A `Chats/` on a case-insensitive file system: git would commit nothing of the hand edit,
    so the chat fails (the folder named) instead of overwriting it."""
    doc, path, edited = _hand_edit_then_grow(wiki)
    (wiki.repo / "chats").rename(wiki.repo / "chats-renamed")
    (wiki.repo / "chats-renamed").rename(wiki.repo / "Chats")
    if not (wiki.repo / path).exists():
        pytest.skip("the file system is case-sensitive")
    summary = wiki.runner.sync()
    assert summary.failed == [
        (doc, f"{path}: cannot commit it as it was before rewriting it "
              f"('Chats' differs from 'chats' only in case; rename it)")]
    assert wiki.text(path) == edited


def test_chat_waits_while_its_enrichment_is_stale(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", content_fp="an-older-content")
    summary = wiki.runner.sync()
    assert (summary.n_deferred, summary.n_items) == (1, 0)
    assert list(wiki.repo.glob("chats/**/*.md")) == []
    assert summary.finish["chats"] == 0

    wiki.enrich(doc, "ai/x")                          # `spine enrich`
    summary = wiki.runner.sync()
    assert (summary.n_deferred, summary.n_items) == (0, 1)
    assert summary.finish["chats_new"] == 1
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
    """Two chats share the file name (same 8 characters)."""
    doc, item, taken = _collide(wiki)
    longer = item.fallbacks[0]
    assert longer == f"chats/2026/{doc.replace(':', '-')[:23]}.md"      # 12 characters

    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert wiki.text(item.path) == taken              # the other chat's file stays
    assert read_front_matter(wiki.text(longer))["chat_id"] == doc
    details = summary.finish
    assert (details["chats_new"], details["chats"], details["unreadable"]) == (1, 2, 0)
    assert committed_files(wiki.repo) == sorted([item.path, longer, *DERIVED])
    assert wiki.cursor.pending_get("wiki", wiki.sink.namespace) == set()

    summary = wiki.runner.replay()                    # the chat again: found under its name
    details = summary.finish
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 0, 1, False)
    assert wiki.text(item.path) == taken


def test_a_persons_file_of_another_chat_under_the_short_name_is_skipped(wiki):
    """A person adopted another chat's file that lies under this chat's 8-character name: it is
    not this chat's (its chat_id says so), so it stays as it is, is named nowhere, and the chat
    gets its longer name."""
    doc, item, taken = _collide(wiki)
    adopted = re.sub(r"^author: .*$", 'author: "tcgoellnitz"', taken, count=1,
                     flags=re.MULTILINE)
    (wiki.repo / item.path).write_text(adopted, encoding="utf-8")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    assert wiki.text(item.path) == adopted
    assert read_front_matter(wiki.text(item.fallbacks[0]))["chat_id"] == doc
    assert (summary.finish["chats_new"], summary.finish["foreign"]) == (1, [])


def test_chat_is_found_under_its_longer_name_after_the_short_one_is_gone(wiki):
    """The other chat's file is deleted: the chat keeps its longer name, no second copy is
    written under the short one, and a grown chat is rewritten there."""
    doc, item, taken = _collide(wiki)
    longer = item.fallbacks[0]
    wiki.runner.sync()
    (wiki.repo / item.path).unlink()

    summary = wiki.runner.replay()
    details = summary.finish
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["chats"]) == (0, 0, 1, 1)
    assert not (wiki.repo / item.path).exists()

    assert wiki.ingest(GROW) is None                  # the chat goes on
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    details = summary.finish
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
    assert wiki.cursor.pending_get("wiki", wiki.sink.namespace) == {doc}
    assert summary.finish["chats_new"] == 0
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
    """The front matter of a chat file was destroyed by hand."""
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
    details = summary.finish
    assert (details["chats"], details["unreadable"]) == (0, 1)
    review = wiki.text("_meta/review.md")
    assert "## Unreadable chat files (1)" in review and f"- {path}: no front matter" in review
    assert wiki.cursor.pending_get("wiki", wiki.sink.namespace) == {doc}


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
    details = summary.finish
    assert (details["chats"], details["unreadable"]) == (0, 1)
    assert f"- {item.path}: chat_date: not an ISO date" in wiki.text("_meta/review.md")


def test_render_chat_without_events_or_enrichment(wiki):
    doc = wiki.ingest(BASE)
    assert wiki.sink.render_chat(doc, []) == []          # nothing to write, nothing asked
    with pytest.raises(RuntimeError) as exc:              # not enriched yet
        wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    assert str(exc.value) == f"{doc}: no enrichment to write"
    from spine.messages import messages_of
    assert [m.code for m in messages_of(exc.value)] == ["chat.no_enrichment"]   # kept for the app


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
    """A broken topics.toml stops finish before it writes anything; the chat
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
    assert summary.finish is None
    for name in DERIVED:
        assert not (wiki.repo / name).exists()
    assert commits(wiki.repo) == []

    topics.write_text('[topics."ai/x"]\naliases = ["ai/old-x"]\n', encoding="utf-8")
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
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

def test_a_gitlab_wiki_writes_gitlab_anchors_into_its_schema(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    wiki.use(forge="gitlab")
    assert wiki.runner.sync().finish_error is None
    assert wiki.text("wiki-schema.toml") == render_wiki_schema("gitlab")
    assert 'anchors = "gitlab"' in wiki.text("wiki-schema.toml")


def test_sync_writes_pages_index_year_lists_schema_files_and_commits(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    ref, path = wiki.ref(doc), wiki.path_of(doc)
    topic = "ai/perplexity-export"
    llm, seen = FakeChatClient([page_reply(topic, ref)]), []
    wiki.use(llm, rules=PROMOTE, progress=seen.append)
    summary = wiki.runner.sync()
    page = page_file(wiki.repo, topic)
    assert page.startswith("ai/perplexity-export-") and page.count("/") == 1
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (1, 0, None)
    assert summary.finish == {
        "chats_new": 1, "chats_rewritten": 0, "chats_unchanged": 0, "chats": 1,
        "unreadable": 0, "topics": 1, "candidates": 0, "pages": 1, "pages_new": 1,
        "pages_folded": 0, "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
        "splits": 0, "page_calls": 1, "page_repairs": 0, "page_input_tokens": 100,
        "page_output_tokens": 10, "committed": True, "page_failures": [], "foreign": []}
    assert seen == [f"page {topic}: rebuild new (1 chats)"]
    # The chat went to the LLM with the body of its file.
    (user,) = user_messages(llm)
    assert "Prose, 150-400 words, chronological within the chat." in user
    text = wiki.text(page)
    assert validate_page(text, HEADINGS, lambda p: (wiki.repo / p).is_file(), page) == []
    assert f"Fact {ref}" in text
    assert wiki.data(topic).sources == {ref: fingerprint(body_of(wiki.text(path)))}
    assert f"- [Page {topic}]({page}) — About {topic}. · 1 Chat" in wiki.text("INDEX.md")
    assert f"## ai\n\n[Page {topic}]({page})\n" in wiki.text("README.md")
    name = path.removeprefix("chats/2026/")
    assert wiki.text("chats/2026/README.md") == (
        f"# Chats 2026\n\n- [06.06.2026 Perplexity export]({name})\n")
    assert wiki.text("SCHEMA.md") == SCHEMA_MD.read_text(encoding="utf-8")
    assert wiki.sink.forge is None
    assert wiki.text("wiki-schema.toml") == render_wiki_schema(None)
    assert f"- {TODAY} **{topic}** (new)" in wiki.text("_meta/review.md")
    assert commits(wiki.repo) == [
        "spine: 1 new, 0 rewritten chats; 1 pages written; 1 topics, 0 candidates"]
    assert committed_files(wiki.repo) == sorted([path, page, data_path(topic),
                                                 "_meta/paths.toml", *DERIVED])
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert wiki.today_calls == 1                      # the date of the run, asked once


def test_page_tokens_are_zero_when_the_endpoint_reports_no_usage(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    topic, ref = "ai/perplexity-export", wiki.ref(doc)
    wiki.use(FakeChatClient([Completion(page_reply(topic, ref), "stop", None, None)]),
             rules=PROMOTE)
    details = wiki.runner.sync().finish
    assert (details["page_calls"], details["page_input_tokens"],
            details["page_output_tokens"]) == (1, 0, 0)


def test_sync_reports_the_page_repairs(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/perplexity-export", title="Perplexity export")
    topic, ref = "ai/perplexity-export", wiki.ref(doc)
    # The page call's first answer is no JSON; the repair round gets a valid page.
    wiki.use(FakeChatClient(["not json", page_reply(topic, ref)]), rules=PROMOTE)
    details = wiki.runner.sync().finish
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
        details = summary.finish
        assert (details["committed"], details["pages"], details["page_calls"]) == (False, 1, 0)
        assert (details["pages_new"], details["pages_folded"], details["pages_rebuilt"],
                details["page_failures"]) == (0, 0, 0, [])
    assert llm.calls == []
    assert wiki.files() == before
    assert {path: (wiki.repo / path).stat().st_mtime_ns for path in before} == stamps
    assert wiki.head() == head


def test_edited_summary_flows_in_on_the_next_sync_and_stays(wiki):
    """The user edits the summary in a chat file (and commits
    it). The next sync, without chat changes, leaves the chat file as it is and rebuilds the
    page from all its chats (its source's body changed): one LLM call, which sees the edit. The
    sync and replay after need no call and change nothing; `regenerate` still rebuilds it."""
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

    llm = FakeChatClient([page_reply("ai/x", *refs, overview="Export over the API.")])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.runner.sync().finish
    assert (details["pages_rebuilt"], details["page_calls"], details["committed"]) == (1, 1, True)
    (user,) = user_messages(llm)
    assert "Edited by hand: the export runs over the API." in user
    data = wiki.data("ai/x")
    assert (data.regenerated, data.reason, list(data.sources)) == (
        TODAY, "changed chat", list(refs))
    assert data.content.overview.startswith(f"Export over the API. [{refs[0]}]")
    assert "Export over the API." in wiki.text(page_file(wiki.repo, "ai/x"))
    assert wiki.text(path) == edited
    assert commits(wiki.repo)[0] == (
        "spine: 0 new, 0 rewritten chats; 1 pages written; 1 topics, 0 candidates")
    after, head = wiki.files(), wiki.head()

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    for summary in (wiki.runner.sync(), wiki.runner.replay()):
        assert summary.finish["committed"] is False
    assert llm.calls == []
    assert (wiki.files(), wiki.head()) == (after, head)

    llm = FakeChatClient([page_reply("ai/x", *refs)])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(["AI/X"])         # normalised, like a label
    assert (details["pages_rebuilt"], wiki.data("ai/x").reason) == (1, "command")
    assert "Edited by hand: the export runs over the API." in user_messages(llm)[0]


def test_page_failures_are_in_the_details(wiki):
    """An answer that stays invalid fails its page. The failure is in the
    details, one entry per failure (the CLI prints them); the page is not written, the other one
    is, and the next run tries again."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/a")
    wiki.enrich(lora, "ai/b")
    llm = FakeChatClient(["no json", "still no json", page_reply("ai/b", wiki.ref(lora))])
    wiki.use(llm, rules=PROMOTE)
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    details = summary.finish
    (failure,) = details["page_failures"]
    assert failure.startswith("ai/a: invalid page after 2 attempts: ")
    assert (details["pages_failed"], details["pages_new"], details["pages"],
            details["page_calls"], details["committed"]) == (1, 1, 1, 3, True)
    assert not (wiki.repo / page_file(wiki.repo, "ai/a")).exists()
    assert not (wiki.repo / data_path("ai/a")).exists()
    assert (wiki.repo / page_file(wiki.repo, "ai/b")).exists()
    assert "**ai/a**: 1 chats not yet on the page" in wiki.text("_meta/review.md")

    wiki.use(UnreachableLLM(), rules=PROMOTE)         # the LLM out of reach: it fails again
    details = wiki.runner.sync().finish
    assert (details["page_failures"], details["pages_failed"]) == ([f"ai/a: {UNREACHABLE}"], 1)
    assert details["committed"] is False

    wiki.use(FakeChatClient([page_reply("ai/a", wiki.ref(base))]), rules=PROMOTE)
    details = wiki.runner.sync().finish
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
        assert str(exc.value) == f"{topic!r} has no page (only promoted or tagged topics have one)"
    assert llm.calls == []
    assert (wiki.files(), wiki.head()) == (before, head)


def test_regenerate_a_tag_topic_is_no_error(wiki):
    """A topic only a tag makes has a page (a list of links): regenerate takes it, and has
    nothing to rebuild."""
    seitan = wiki.repo / "kitchen" / "seitan.md"
    seitan.parent.mkdir()
    seitan.write_text('---\nauthor: "tcgoellnitz"\ntags: ["kitchen"]\n---\n# Seitan\n',
                      encoding="utf-8")
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(["Kitchen"])
    assert (details["page_failures"], details["pages_rebuilt"], llm.calls) == ([], 0, [])
    page = page_file(wiki.repo, "kitchen")
    assert page.startswith("kitchen/kitchen-")
    assert "- [Seitan](seitan.md)" in wiki.text(page)
    assert page in committed_files(wiki.repo) and "kitchen/seitan.md" not in committed_files(
        wiki.repo)


def _page_of_a_person(wiki, path: str, head: str, title: str) -> None:
    file = wiki.repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f'---\nauthor: "tcgoellnitz"\n{head}\n---\n# {title}\n',
                    encoding="utf-8")


def test_a_wiki_without_chats_indexes_its_pages_as_people_tag_them(wiki):
    """Review Focus: tags as people type them (`Homelab`, `homelab/Backup Mac`, `kitchen/`, a
    tag with `?`, a `tags` that is no list) are normalised like labels; the invalid ones are
    in review.md, their pages under "pages without a topic" in INDEX.md, and nothing fails. A
    wiki without chats (a facts wiki) gets a README.md without a link to chats/. The wiki's own
    `ignore` globs stay in wiki-schema.toml, and their files are no pages."""
    _page_of_a_person(wiki, "kitchen/seitan.md", 'tags: ["kitchen"]\nupdated: "2026-11-30"',
                      "Seitan")
    _page_of_a_person(wiki, "kitchen/tofu.md", 'tags: ["kitchen/"]', "Tofu")
    _page_of_a_person(wiki, "homelab/hosts.md", 'tags: ["Homelab"]', "Hosts")
    _page_of_a_person(wiki, "homelab/backup.md", 'tags: ["homelab/Backup Mac"]', "Backup")
    _page_of_a_person(wiki, "loose.md", 'tags: ["a/b?"]', "loose")
    _page_of_a_person(wiki, "odd.md", "tags: homelab", "Odd")
    _page_of_a_person(wiki, "skill/hermes.md", 'tags: ["kitchen"]', "Skill")
    (wiki.repo / "wiki-schema.toml").write_text(
        'ignore = ["_meta/**", "skill/**"]\n', encoding="utf-8")
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.finish()
    assert (details["page_failures"], details["pages"], llm.calls) == ([], 3, [])
    kitchen = page_file(wiki.repo, "kitchen")
    homelab, backup = page_file(wiki.repo, "homelab"), page_file(wiki.repo, "homelab/backup-mac")
    index = wiki.text("INDEX.md")
    assert (f"## kitchen\n\n- [Kitchen]({kitchen}) · 2 geprüfte Seiten\n"
            "  - [Seitan](kitchen/seitan.md)\n  - [Tofu](kitchen/tofu.md)\n") in index
    assert (f"## homelab\n\n- [Homelab]({homelab}) · 1 geprüfte Seite\n"
            "  - [Hosts](homelab/hosts.md)\n"
            f"  - [Backup Mac]({backup}) · 1 geprüfte Seite\n"
            "    - [Backup](homelab/backup.md)\n") in index
    assert "## Seiten ohne Thema\n\n- [loose](loose.md)\n- [Odd](odd.md)\n" in index
    assert "skill/" not in index
    # Dated by its newest page, not "none".
    assert index.split("\n")[2].startswith("Stand 30.11.2026 · 0 Chats · ")
    readme = wiki.text("README.md")
    assert readme.split("\n")[2].startswith("Stand 30.11.2026 · 0 Chats · ")
    assert "chats/" not in readme and f"## kitchen\n\n[Kitchen]({kitchen})\n" in readme
    review = wiki.text("_meta/review.md")
    assert section(review, "Page problems") == [
        "- loose.md: tag 'a/b?' is no topic path", "- odd.md: tags 'homelab' is no list"]
    assert "## Without author (0)" in review and "## Unreadable front matter (0)" in review
    assert tomllib.loads(wiki.text("wiki-schema.toml"))["ignore"][-1] == "skill/**"
    # The next run keeps it all as it is.
    head = wiki.head()
    wiki.use(llm, rules=PROMOTE)
    assert wiki.sink.finish()["committed"] is False
    assert (wiki.head(), tomllib.loads(wiki.text("wiki-schema.toml"))["ignore"][-1]) == (
        head, "skill/**")


def test_regenerate_rebuilds_a_page_of_spines_edited_by_hand(wiki):
    """A page whose author is spine is rebuilt like any other, edited by hand or without
    `synthesized: true`."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)]), rules=PROMOTE)
    wiki.runner.sync()
    own = wiki.repo / page_file(wiki.repo, "ai/y")
    for text in ('---\nauthor: "spine"\ntopic_id: "ai/y"\ntitle: "Mine"\n---\n\n# Mine\n',
                 '---\nauthor: " spine "\ntopic_id: "ai/y"\nsynthesized: false\n---\n'
                 '# Mine\n'):
        own.write_text(text, encoding="utf-8")
        git(wiki.repo, "commit", "-q", "-am", "my page")
        llm = FakeChatClient([page_reply("ai/y", l)])
        wiki.use(llm, rules=PROMOTE)
        wiki.sink.regenerate(["AI/Y"])                       # named as given
        assert len(llm.calls) == 1
        assert "\nsynthesized: true\n" in own.read_text(encoding="utf-8")


def test_pages_not_spines_are_never_written_and_get_a_new_page_beside(wiki):
    """A page a human adopted, or whose front matter cannot be read, is not spine's: even
    regenerate --all does not write it; its topic gets a new page next to it, and the adopted
    one is a source of it. Neither is committed by the run, and neither is `foreign`."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)]), rules=PROMOTE)
    wiki.runner.sync()
    x, y = page_file(wiki.repo, "ai/x"), page_file(wiki.repo, "ai/y")
    adopted = wiki.text(x).replace('author: "spine"', 'author: "tcgoellnitz"')
    assert adopted != wiki.text(x)
    (wiki.repo / x).write_text(adopted, encoding="utf-8")
    broken = wiki.text(y).replace('title: "', "title ", 1)
    (wiki.repo / y).write_text(broken, encoding="utf-8")
    llm = FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)])
    wiki.use(llm, rules=PROMOTE)
    details = wiki.sink.regenerate(None)
    assert (len(llm.calls), details["page_failures"]) == (2, [])
    assert f"### @{x} · human · tcgoellnitz · " in user_messages(llm)[0]
    assert (wiki.text(x), wiki.text(y)) == (adopted, broken)
    new_x, new_y = page_file(wiki.repo, "ai/x"), page_file(wiki.repo, "ai/y")
    assert {new_x, new_y}.isdisjoint({x, y})
    assert new_x.startswith("ai/x-") and new_y.startswith("ai/y-")
    assert details["foreign"] == []
    committed = committed_files(wiki.repo)
    assert {new_x, new_y} <= set(committed) and {x, y}.isdisjoint(committed)
    assert {x, y} <= {line[3:] for line in git(wiki.repo, "status", "--porcelain")
                      .stdout.splitlines()}


def _status_lines(wiki) -> list[str]:
    return git(wiki.repo, "status", "--porcelain", "-uall").stdout.splitlines()


def test_adopting_in_the_same_run_as_a_new_chat_commits_nothing_adopted(wiki):
    """A person adopts the topic page and a chat file in the clone and edits a page of their
    own, none of it committed; a new chat comes in. The run commits the new chat, the new topic
    page next to the adopted one and _meta/paths.toml, never the adopted files nor the person's
    page: they stay byte for byte, uncommitted."""
    base = wiki.ingest(BASE)
    wiki.enrich(base, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(base))]), rules=PROMOTE)
    ports = wiki.repo / "homelab" / "ports.md"
    ports.parent.mkdir()
    ports.write_text('---\nauthor: "tcgoellnitz"\ntags: ["homelab"]\n---\n# Ports\n',
                     encoding="utf-8")
    git(wiki.repo, "add", "homelab/ports.md")
    wiki.runner.sync()
    assert "homelab/ports.md" not in committed_files(wiki.repo)
    git(wiki.repo, "commit", "-qm", "my page")
    page, chat = page_file(wiki.repo, "ai/x"), wiki.path_of(base)
    adopted_page = wiki.text(page).replace('author: "spine"', 'author: "tcgoellnitz"')
    adopted_chat = re.sub(r"^author: .*$", 'author: "tcgoellnitz"', wiki.text(chat), count=1,
                          flags=re.MULTILINE)
    (wiki.repo / page).write_text(adopted_page, encoding="utf-8")
    (wiki.repo / chat).write_text(adopted_chat, encoding="utf-8")
    ports.write_text(ports.read_text(encoding="utf-8") + "\n8080\n", encoding="utf-8")
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(lora))]), rules=PROMOTE)
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (1, 0, None)
    assert summary.finish["page_failures"] == []
    new_page = page_file(wiki.repo, "ai/x")
    assert new_page != page and new_page.startswith("ai/x-")
    committed = committed_files(wiki.repo)
    assert {wiki.path_of(lora), new_page, "_meta/paths.toml"} <= set(committed)
    assert {page, chat, "homelab/ports.md"}.isdisjoint(committed)
    assert (wiki.text(page), wiki.text(chat)) == (adopted_page, adopted_chat)
    assert sorted(_status_lines(wiki)) == sorted(
        [f" M {page}", f" M {chat}", " M homelab/ports.md"])


def test_a_page_deleted_or_moved_away_is_committed_as_gone(wiki):
    """A page spine deletes (its topic lost its chats) is committed as deleted; a page a person
    moved in the clone is committed at its new path and as gone at the old one."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b), page_reply("ai/y", l)]), rules=PROMOTE)
    wiki.runner.sync()
    x, y = page_file(wiki.repo, "ai/x"), page_file(wiki.repo, "ai/y")
    moved = f"elsewhere/{x.rsplit('/', 1)[1]}"
    (wiki.repo / "elsewhere").mkdir()
    (wiki.repo / x).rename(wiki.repo / moved)
    wiki.use(FakeChatClient([]), rules=PROMOTE)
    wiki.sink.delete([lora])
    details = wiki.runner.sync().finish
    assert (details["pages_deleted"], details["page_failures"]) == (1, [])
    assert page_file(wiki.repo, "ai/x") == moved
    tree = git(wiki.repo, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()
    assert moved in tree and x not in tree and y not in tree
    assert _status_lines(wiki) == []


def test_no_commit_while_paths_toml_cannot_be_read(wiki):
    """_meta/paths.toml cannot be read after the page step (here: a folder in its place): the
    run commits nothing and says why."""
    base = wiki.ingest(BASE)
    wiki.enrich(base, "ai/x")
    (wiki.repo / "_meta" / "paths.toml").mkdir(parents=True)
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(base))]), rules=PROMOTE)
    summary = wiki.runner.sync()
    assert "_meta/paths.toml: cannot be read" in summary.finish_error
    assert summary.finish_error.endswith("; nothing committed")
    assert commits(wiki.repo) == []


def test_a_topic_page_moved_into_chats_stops_no_commit(wiki):
    """A person moves a topic page into chats/ (where no topic page may lie): over three runs it
    is no page of its topic (review.md names it, Spine leaves it as it is), the page is written
    again at its kept path, _meta/paths.toml never names chats/ and every run commits."""
    base = wiki.ingest(BASE)
    wiki.enrich(base, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(base))]), rules=PROMOTE)
    wiki.runner.sync()
    x = page_file(wiki.repo, "ai/x")
    moved = "chats/2026/x-page.md"
    (wiki.repo / x).rename(wiki.repo / moved)
    text = wiki.text(moved)
    for _ in range(3):
        before = len(commits(wiki.repo))
        wiki.use(FakeChatClient([]), rules=PROMOTE)
        summary = wiki.runner.sync()
        assert summary.finish_error is None
        assert page_file(wiki.repo, "ai/x") == x
        assert "chats/" not in wiki.text("_meta/paths.toml")
        assert wiki.text(moved) == text
        review = wiki.text("_meta/review.md")
        assert f"- {moved}: a topic page cannot lie here (below chats/, say)" in review
        tree = git(wiki.repo, "ls-tree", "-r", "--name-only", "HEAD").stdout.split()
        assert x in tree and "_meta/paths.toml" in tree
        assert len(commits(wiki.repo)) == before + (1 if before == 1 else 0)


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
    assert summary.finish["chats_rewritten"] == 1
    front = read_front_matter(wiki.text(path))
    assert (front["content_fingerprint"], front["title"]) == (grown.content_fp, "Grown")
    assert front["topics"] == ["ai/x/sub", "ai/y"]
    assert wiki.text(path) == rewrite_topics(wiki.sink.render_chat(
        doc, wiki.log.events_for_document(doc))[0].text, ["ai/x/sub", "ai/y"])
    assert wiki.today_calls == 3                      # once per run, rewrite or not


# The summary of every fixture enrichment (valid_result), and a correction of it by hand.
SUMMARY = "Prose, 150-400 words, chronological within the chat."
CORRECTED = "Corrected by hand: the export runs over the API."
# A time after every fixture enrichment (put_enrichment: enriched at 2026-11-11), and one before.
AFTER = datetime(2026, 11, 12, tzinfo=UTC)
BEFORE = datetime(2026, 11, 10, tzinfo=UTC)


def _statuses(seen: list[tuple]) -> dict[str, str]:
    """The status of each chat from rewrite's progress calls."""
    return {chat_id: status for _, _, chat_id, status in seen}


def test_forced_upsert_rewrites_a_file_of_the_same_content(wiki):
    """The chat is enriched anew from the same content: a forced upsert writes the new text over
    the file of the same content fingerprint, a hand edit of it included."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Old")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    old = wiki.text(path) + "\nA hand edit.\n"
    (wiki.repo / path).write_text(old, encoding="utf-8")
    git(wiki.repo, "commit", "-qam", "old")

    wiki.enrich(doc, "ai/x", title="New")
    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    assert item.content_fp == read_front_matter(old)["content_fingerprint"]
    wiki.sink.upsert(item, force=True)
    assert wiki.text(path) == item.text
    assert read_front_matter(wiki.text(path))["title"] == "New"
    details = wiki.sink.finish()
    assert (details["chats_rewritten"], details["chats_unchanged"]) == (1, 0)
    assert commits(wiki.repo)[:2] == [
        "spine: 0 new, 1 rewritten chats; 0 pages written; 0 topics, 1 candidates", "old"]


def test_forced_upsert_of_the_same_text_touches_nothing(wiki):
    """A forced upsert whose text is the file's writes nothing and commits
    nothing, not even a keep commit."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    stamp = (wiki.repo / path).stat().st_mtime_ns
    head = wiki.head()

    (item,) = wiki.sink.render_chat(doc, wiki.log.events_for_document(doc))
    wiki.sink.upsert(item, force=True)
    details = wiki.sink.finish()
    assert (details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 1, False)
    assert (wiki.repo / path).stat().st_mtime_ns == stamp
    assert wiki.head() == head


def test_rewrite_goes_over_every_chat_file_and_commits(wiki):
    """Every chat file is written anew from its current enrichment and the run ends like a run:
    one commit, by the commit author. A second rewrite finds nothing to change."""
    from spine.wiki.git import Author
    from tests.wiki_helpers import MACHINE, idents
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x", title="Base")
    wiki.enrich(lora, "ai/x", title="Lora")
    wiki.runner.sync()
    wiki.enrich(base, "ai/x", title="Base anew")
    wiki.enrich(lora, "ai/x", title="Lora anew")

    wiki.use(commit_author=Author("Jörg Müller", "joerg@example.org"))
    seen = []
    details = wiki.sink.rewrite(wiki.log.events_for_document,
                                progress=lambda *call: seen.append(call))
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["rewrite_skipped"], details["rewrite_failures"]) == (0, 2, 0, 0, [])
    first, second = sorted([base, lora], key=wiki.path_of)
    assert seen == [(1, 2, first, "rewritten"), (2, 2, second, "rewritten")]
    assert read_front_matter(wiki.text(wiki.path_of(base)))["title"] == "Base anew"
    assert read_front_matter(wiki.text(wiki.path_of(lora)))["title"] == "Lora anew"
    subjects = commits(wiki.repo)
    assert len(subjects) == 2
    assert subjects[0].startswith("spine: 0 new, 2 rewritten chats")
    assert idents(wiki.repo) == ("Jörg Müller", "joerg@example.org", *MACHINE)

    details = wiki.sink.rewrite(wiki.log.events_for_document)
    assert (details["chats_rewritten"], details["chats_unchanged"],
            details["committed"]) == (0, 2, False)


def test_rewrite_skips_a_chat_not_enriched_since(wiki):
    """A chat whose summary was not made anew since `since` (its new summary
    failed) keeps its file, a correction by hand included; a later summary rewrites it."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Old")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    corrected = wiki.text(path).replace(SUMMARY, CORRECTED)
    (wiki.repo / path).write_text(corrected, encoding="utf-8")
    git(wiki.repo, "commit", "-qam", "correct")
    wiki.enrich(doc, "ai/x", title="New")             # enriched at 2026-11-11

    seen = []
    details = wiki.sink.rewrite(wiki.log.events_for_document, since=AFTER,
                                progress=lambda *call: seen.append(call))
    assert (details["chats_rewritten"], details["rewrite_skipped"]) == (0, 1)
    assert seen == [(1, 1, doc, "skipped")]
    assert wiki.text(path) == corrected

    details = wiki.sink.rewrite(wiki.log.events_for_document, since=BEFORE)
    assert (details["chats_rewritten"], details["rewrite_skipped"]) == (1, 0)
    assert read_front_matter(wiki.text(path))["title"] == "New"
    assert CORRECTED not in wiki.text(path)


def test_rewrite_skips_a_grown_chat(wiki):
    """The chat grew since its file was written (its approval may be open): the
    file stays, whether the enrichment is still the old one or already the grown chat's."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Short")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    before = wiki.text(path)
    assert wiki.ingest(GROW) is None
    wiki.enrich(doc, "ai/x", title="Short anew",
                content_fp=read_front_matter(before)["content_fingerprint"])
    for enrich in (lambda: None, lambda: wiki.enrich(doc, "ai/x", title="Grown")):
        enrich()
        seen = []
        details = wiki.sink.rewrite(wiki.log.events_for_document,
                                    progress=lambda *call: seen.append(call))
        assert (details["chats_rewritten"], details["rewrite_skipped"]) == (0, 1)
        assert seen == [(1, 1, doc, "skipped")]
        assert wiki.text(path) == before


def test_rewrite_skips_a_result_from_before_the_users_questions(wiki):
    """A result of ENRICH_VERSION 7 has no `user_questions`: the chat's file stays as it is
    until the chat is summarized anew."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    before = (wiki.repo / path).read_bytes()
    old = wiki.enrich(doc, "ai/x", title="Older", version=ENRICH_VERSION - 1)
    result = {key: value for key, value in old.result.items() if key != "user_questions"}
    wiki.store.put(dataclasses.replace(old, result=result))
    details = wiki.sink.rewrite(wiki.log.events_for_document)
    assert (details["chats_rewritten"], details["rewrite_skipped"]) == (0, 1)
    assert (wiki.repo / path).read_bytes() == before


def test_rewrite_skips_a_moved_file_and_a_chat_without_events(wiki):
    """A chat file moved by hand away from the chat's names, and a chat without events, are
    skipped: no second file of the chat is written."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x")
    wiki.runner.sync()
    path, lora_text = wiki.path_of(base), wiki.text(wiki.path_of(lora))
    moved = "chats/2026/moved-by-hand.md"
    (wiki.repo / path).rename(wiki.repo / moved)
    wiki.enrich(base, "ai/x", title="Anew")
    wiki.enrich(lora, "ai/x", title="Anew")

    details = wiki.sink.rewrite(
        lambda doc: [] if doc == lora else wiki.log.events_for_document(doc))
    assert (details["chats_new"], details["chats_rewritten"],
            details["rewrite_skipped"]) == (0, 0, 2)
    assert not (wiki.repo / path).exists()
    assert read_front_matter(wiki.text(moved))["title"] == "T"
    assert wiki.text(wiki.path_of(lora)) == lora_text


def test_rewrite_failure_of_one_chat_goes_on(wiki):
    """An unreadable name before a chat's file fails that chat (kept in rewrite_failures); the
    other chat is written anew and the run ends with its commit."""
    doc, item, _ = _collide(wiki)
    lora = wiki.ingest(LORA)
    wiki.enrich(lora, "ai/x")
    wiki.runner.sync()
    longer = item.fallbacks[0]
    (wiki.repo / item.path).write_text("no front matter here\n", encoding="utf-8")
    wiki.enrich(doc, "ai/x", title="Anew")
    wiki.enrich(lora, "ai/x", title="Anew")

    seen = []
    details = wiki.sink.rewrite(wiki.log.events_for_document,
                                progress=lambda *call: seen.append(call))
    (failure,) = details["rewrite_failures"]
    reason = failure.removeprefix(f"{doc}: ")
    assert reason.startswith(f"{item.path}: cannot read its front matter (")
    assert _statuses(seen) == {doc: f"failed: {reason}", lora: "rewritten"}
    assert (details["chats_rewritten"], details["rewrite_skipped"],
            details["committed"]) == (1, 0, True)
    assert read_front_matter(wiki.text(wiki.path_of(lora)))["title"] == "Anew"
    assert read_front_matter(wiki.text(longer))["title"] == "T"


def _adopt(wiki, path: str) -> str:
    """A human adopts the chat file `path`: its author line names them, committed. Its text."""
    before = wiki.text(path)
    adopted = re.sub(r"^author: .*$", 'author: "tcgoellnitz"', before, count=1,
                     flags=re.MULTILINE)
    assert adopted != before
    (wiki.repo / path).write_text(adopted, encoding="utf-8")
    git(wiki.repo, "commit", "-qam", "mine now")
    return adopted


def test_a_grown_chat_leaves_a_file_a_human_adopted(wiki):
    """A chat file whose author is a human is not spine's: the grown chat does not rewrite it.
    The run's `foreign` names it; review.md does not (an adopted file is no finding)."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Short")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    adopted = _adopt(wiki, path)
    assert wiki.ingest(GROW) is None
    wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed) == (1, 0)
    details = summary.finish
    assert (details["chats_new"], details["chats_rewritten"], details["chats_unchanged"],
            details["foreign"]) == (0, 0, 0, [path])
    assert wiki.text(path) == adopted
    assert path not in wiki.text("_meta/review.md")


def _adopt_trimmed(wiki, path: str) -> str:
    """A human adopts the chat file `path` and trims its head to what they keep (author,
    updated, tags: no chat_id, chat_date, content_fingerprint or topics), committed. Its
    text."""
    body = wiki.text(path).split("\n---\n", 1)[1]
    adopted = f'---\nauthor: "tcgoellnitz"\nupdated: "2026-12-01"\ntags: ["ai"]\n---\n{body}'
    (wiki.repo / path).write_text(adopted, encoding="utf-8")
    git(wiki.repo, "commit", "-qam", "mine now, trimmed")
    return adopted


def test_a_grown_chat_leaves_a_trimmed_file_a_human_adopted(wiki):
    """A person adopted the chat file and trimmed its head: it is still the chat's file (under
    its name) and not spine's, so the grown chat neither fails nor writes a second file."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x", title="Short")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    adopted = _adopt_trimmed(wiki, path)
    assert wiki.ingest(GROW) is None
    wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.failed) == (1, 0, [])
    assert summary.finish["foreign"] == [path]
    assert wiki.text(path) == adopted
    assert sorted(p.relative_to(wiki.repo).as_posix()
                  for p in (wiki.repo / "chats").glob("*/*-*.md")) == [path]


def test_rewrite_leaves_a_file_a_human_adopted(wiki):
    """`spine wiki rewrite` never sees a chat file a human adopted (a human page, not read as a
    chat file); upsert leaves it ("not spine's") and the run names it."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x", title="Base")
    wiki.enrich(lora, "ai/x", title="Lora")
    wiki.runner.sync()
    path = wiki.path_of(base)
    adopted = _adopt(wiki, path)
    wiki.enrich(base, "ai/x", title="Base anew")
    wiki.enrich(lora, "ai/x", title="Lora anew")
    # Delivered earlier in the run: the file is among the run's files not spine's already.
    (item,) = wiki.sink.render_chat(base, wiki.log.events_for_document(base))
    assert wiki.sink.upsert(item, force=True) == "not spine's"
    seen = []
    details = wiki.sink.rewrite(wiki.log.events_for_document,
                                progress=lambda *call: seen.append(call))
    assert _statuses(seen) == {lora: "rewritten"}
    assert (details["chats_rewritten"], details["rewrite_skipped"], details["rewrite_failures"],
            details["foreign"]) == (1, 0, [], [path])
    assert wiki.text(path) == adopted
    assert read_front_matter(wiki.text(wiki.path_of(lora)))["title"] == "Lora anew"
    assert path not in wiki.text("_meta/review.md")


def test_relabel_leaves_a_file_a_human_adopted(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    adopted = _adopt(wiki, path)
    wiki.enrich(doc, "ai/y")                          # the same content: current for the file
    details = wiki.sink.relabel()
    # A human page: relabel does not read it as a chat file.
    assert (details["relabeled"], details["relabel_skipped"], details["foreign"]) == (
        0, 0, [])
    assert wiki.text(path) == adopted


def test_delete_leaves_a_file_a_human_adopted(wiki):
    """Deleting a chat leaves its file when a human adopted it: nothing is removed or
    committed, and the delete names it. The next run takes it for a human page: not named."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    adopted = _adopt(wiki, path)
    head = wiki.head()
    assert wiki.sink.delete([doc]) is None
    assert (wiki.text(path), wiki.head()) == (adopted, head)
    assert wiki.sink.last_kept == (path,)
    wiki.use()                                        # the next command
    assert wiki.sink.finish()["foreign"] == []
    assert path not in wiki.text("_meta/review.md")


def test_delete_leaves_a_trimmed_file_a_human_adopted(wiki):
    """A head trimmed by hand (no chat_id) under the chat's name: delete keeps it and names it
    instead of failing, so the deletion goes through."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    adopted = _adopt_trimmed(wiki, path)
    head = wiki.head()
    assert wiki.sink.delete([doc]) is None
    assert (wiki.text(path), wiki.head()) == (adopted, head)
    assert wiki.sink.last_kept == (path,)


def test_delete_removes_the_chat_file_and_the_next_sync_rebuilds_the_page(wiki):
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/x")
    b, l = wiki.ref(base), wiki.ref(lora)
    wiki.use(FakeChatClient([page_reply("ai/x", b, l)]), rules=PROMOTE)
    wiki.runner.sync()
    path, page = wiki.path_of(base), wiki.text(page_file(wiki.repo, "ai/x"))

    llm = FakeChatClient([page_reply("ai/x", l)])
    wiki.use(llm, rules=PROMOTE)
    # The branch ids of the chat: the main branch is the chat's own id; a fork has no file.
    assert wiki.sink.delete([base, f"{base}#0123456789abcdef"]) is None
    assert not (wiki.repo / path).exists()
    assert commits(wiki.repo)[0] == "spine: delete 1 chat file(s)"
    assert committed_files(wiki.repo) == [path]
    assert wiki.text(page_file(wiki.repo, "ai/x")) == page       # the pages wait for the next run
    assert llm.calls == []
    wiki.sink.delete([base])                          # gone already: done, nothing to commit
    assert len(commits(wiki.repo)) == 2

    details = wiki.runner.sync().finish
    assert (details["chats"], details["pages_rebuilt"], details["committed"]) == (1, 1, True)
    assert (wiki.data("ai/x").reason, list(wiki.data("ai/x").sources)) == ("source removed", [l])
    assert path.removeprefix("chats/2026/") not in wiki.text("chats/2026/README.md")


def test_year_list_goes_with_the_last_chat_file_of_its_year(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    assert (wiki.repo / "chats" / "2026" / "README.md").is_file()
    wiki.sink.delete([doc])
    details = wiki.runner.sync().finish
    assert (details["chats"], details["committed"]) == (0, True)
    assert not (wiki.repo / "chats" / "2026").exists()
    assert committed_files(wiki.repo) == ["INDEX.md", "README.md", "_meta/candidates.md",
                                          "_meta/mapping.toml", "_meta/review.md",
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
    sink = WikiSink(inner, enrichment_of=lambda document_id: None, pages=None, author="Ada")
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


# --- a wiki whose pages this instance does not build (M3b; _meta/wiki.toml) -------------------

def test_without_pages_writes_only_chat_files(wiki):
    """Without a page setup (pages = false, or another maintainer) finish commits the chat files
    and nothing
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
    wiki.use(llm, rules=PROMOTE, pages=False)
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (2, 0, None)
    assert summary.finish == {"chats_new": 2, "chats_rewritten": 0,
                                      "chats_unchanged": 0, "committed": True, "foreign": []}
    paths = sorted([wiki.path_of(base), wiki.path_of(lora)])
    assert sorted(wiki.files()) == sorted([*paths, "_meta/topics.toml"])
    assert commits(wiki.repo) == ["spine: 2 new, 0 rewritten chats"]
    assert committed_files(wiki.repo) == paths
    assert (llm.calls, wiki.today_calls) == ([], 0)

    # Delivered again: the files stay, nothing to commit.
    summary = wiki.runner.replay()
    assert summary.finish == {"chats_new": 0, "chats_rewritten": 0,
                                      "chats_unchanged": 2, "committed": False, "foreign": []}
    assert len(commits(wiki.repo)) == 1 and llm.calls == []


def test_without_pages_leaves_the_maintained_files_alone(wiki):
    """Next to a maintaining instance (here the same repo, first built with a page setup): the
    chat grows and its file is rewritten; the page, now behind its
    chat, review.md, mapping.toml, the index and the year list stay as the maintaining instance
    wrote them, the commit holds the chat file only, and no LLM is called. The maintaining
    instance then folds the grown chat into the page."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    ref, path = wiki.ref(doc), wiki.path_of(doc)
    wiki.use(FakeChatClient([page_reply("ai/x", ref)]), rules=PROMOTE)
    wiki.runner.sync()
    before = wiki.files()
    assert {page_file(wiki.repo, "ai/x"), *DERIVED} <= set(before)

    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, pages=False)
    assert wiki.ingest(GROW) is None
    grown = wiki.enrich(doc, "ai/x", title="Grown")
    summary = wiki.runner.sync()
    assert summary.finish == {"chats_new": 0, "chats_rewritten": 1,
                                      "chats_unchanged": 0, "committed": True, "foreign": []}
    after = wiki.files()
    assert read_front_matter(after[path].decode("utf-8"))["content_fingerprint"] == grown.content_fp
    del before[path], after[path]
    assert after == before
    assert commits(wiki.repo)[0] == "spine: 0 new, 1 rewritten chats"
    assert committed_files(wiki.repo) == [path]
    assert llm.calls == []

    wiki.use(FakeChatClient([page_reply("ai/x", ref)]), rules=PROMOTE)
    details = wiki.runner.sync().finish
    assert (details["pages_folded"] + details["pages_rebuilt"], details["committed"]) == (1, True)
    assert wiki.data("ai/x").sources == {ref: fingerprint(body_of(wiki.text(path)))}


def test_regenerate_without_pages_is_an_error(wiki):
    """regenerate and relabel are page work: without a page setup each is a ValueError
    before anything is read, written or asked of the LLM."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), rules=PROMOTE)
    wiki.runner.sync()
    wiki.enrich(doc, "ai/y")                   # same content, new labels: relabel would act
    before, head = wiki.files(), wiki.head()
    llm = FakeChatClient([])
    wiki.use(llm, rules=PROMOTE, pages=False)
    for call in (lambda: wiki.sink.regenerate(None), lambda: wiki.sink.regenerate(["ai/x"]),
                 wiki.sink.relabel):
        with pytest.raises(ValueError) as exc:
            call()
        assert str(exc.value) == NO_PAGES
    assert (llm.calls, wiki.today_calls) == ([], 1)   # the date of the first run only
    assert (wiki.files(), wiki.head()) == (before, head)


# --- README.md, INDEX.md and the wiki's language (W12) ---------------------------------------

def test_index_md_belongs_to_spine(wiki):
    """INDEX.md is spine's like README.md: a hand-made one is overwritten and committed."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    (wiki.repo / "INDEX.md").write_text("mine\n", encoding="utf-8")
    git(wiki.repo, "add", "INDEX.md")
    git(wiki.repo, "commit", "-q", "-m", "my index")
    wiki.use(FakeChatClient([page_reply("ai/x", wiki.ref(doc))]), rules=PROMOTE)
    assert wiki.runner.sync().finish["committed"] is True
    assert wiki.text("INDEX.md").startswith("# Alle Seiten\n")
    assert {"INDEX.md", "README.md"} <= set(committed_files(wiki.repo))
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    assert "[Alle Seiten](INDEX.md)" in wiki.text("README.md")


def test_a_wiki_that_accepts_no_chats_writes_none(wiki):
    """Settings whose `accepts` lacks "chats" (accepts_chats=False): the chat is delivered
    without a chat file, finish counts it as not accepted (once per run) and commits nothing."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.use(rules=PROMOTE, pages=False, accepts_chats=False)
    summary = wiki.runner.sync()
    assert (summary.n_items, summary.n_failed, summary.finish_error) == (0, 0, None)
    assert summary.finish == {"chats_new": 0, "chats_rewritten": 0, "chats_unchanged": 0,
                              "chats_not_accepted": 1, "committed": False, "foreign": []}
    assert wiki.files() == {} and commits(wiki.repo) == []
    # A run with nothing to deliver says it all the same, with 0.
    assert wiki.runner.sync().finish["chats_not_accepted"] == 0


def test_rewrite_on_a_wiki_that_accepts_no_chats_writes_none(wiki):
    """A wiki whose chat files are there but that accepts no chats any more: rewrite renders no
    chat file, so every file is skipped and stays as it is."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    path = wiki.path_of(doc)
    before = wiki.text(path)
    wiki.enrich(doc, "ai/x", title="Anew")
    wiki.use(rules=PROMOTE, pages=False, accepts_chats=False)
    details = wiki.sink.rewrite(wiki.log.events_for_document)
    assert (details["rewrite_skipped"], details["chats_rewritten"],
            details["rewrite_failures"]) == (1, 0, [])
    assert wiki.text(path) == before


def test_a_wiki_without_pages_writes_no_index(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.use(rules=PROMOTE, pages=False)
    assert wiki.runner.sync().finish["committed"] is True
    assert not (wiki.repo / "INDEX.md").exists() and not (wiki.repo / "README.md").exists()


def _overview(page: str) -> str:
    """The paragraph after the H1 and the line of checked pages."""
    return page.split("\n# ", 1)[1].split("\n\n")[2]


def test_switching_a_wiki_to_en_rewrites_lists_and_headings(wiki):
    """A wiki switched from de to en rewrites README.md, INDEX.md and the year
    list at once and the headings of every page on the next run, without the LLM; only a page
    with a section named like a heading of the new template fails (it stays as it was, the run
    reports why)."""
    base, lora = wiki.ingest(BASE), wiki.ingest(LORA)
    wiki.enrich(base, "ai/x")
    wiki.enrich(lora, "ai/y")
    b, l = wiki.ref(base), wiki.ref(lora)
    reply = json.loads(page_reply("ai/x", b))
    reply["sections"] = [{"heading": "Decisions", "text": f"Kept [{b}]."}]
    wiki.use(FakeChatClient([json.dumps(reply), page_reply("ai/y", l, overview="Kept.")]),
             rules=PROMOTE)
    wiki.runner.sync()
    x, y = wiki.text(page_file(wiki.repo, "ai/x")), wiki.text(page_file(wiki.repo, "ai/y"))
    assert "## Aktueller Stand" in y and "## Zuletzt dazugekommen" in wiki.text("README.md")

    wiki.use(rules=PROMOTE, pack=find_pack("en", None))           # UnreachableLLM
    details = wiki.runner.sync().finish
    assert (details["page_calls"], details["committed"]) == (0, True)
    assert details["page_failures"] == [
        "ai/x: invalid page: heading '## Decisions' occurs 2 times, want once"]
    readme, index = wiki.text("README.md"), wiki.text("INDEX.md")
    assert "## Recently added" in readme and readme.startswith("# Wiki “wiki”\n")
    assert index.startswith("# All pages\n") and "Zuletzt" not in readme + index
    assert "- [2026-06-06 " in wiki.text("chats/2026/README.md")
    other = wiki.text(page_file(wiki.repo, "ai/y"))
    assert "## Current state" in other and "## Aktueller Stand" not in other
    assert _overview(other) == _overview(y)
    assert wiki.text(page_file(wiki.repo, "ai/x")) == x and "## Decisions\n\nKept" in x


def test_a_compact_chat_date_renders_in_the_packs_format(wiki):
    """Every chat_date a chat file may have (its first ten characters an ISO date to
    date.fromisoformat, `20260515` too) shows in the pack's date format."""
    hand = wiki.repo / "chats" / "2026" / "hand.md"
    hand.parent.mkdir(parents=True)
    hand.write_text('---\nauthor: "spine:Ada"\nchat_id: "perplexity:hand"\n'
                    'chat_date: "20260515"\n'
                    'content_fingerprint: "fp"\ntopics: ["ai/x"]\ntitle: "By hand"\n---\n',
                    encoding="utf-8")
    wiki.use(rules=PROMOTE)                                     # UnreachableLLM
    summary = wiki.runner.sync()
    assert summary.finish_error is None
    assert (summary.finish["unreadable"], summary.finish["committed"]) == (0, True)
    assert "Stand 15.05.2026 · 1 Chat · 0 Themenseiten\n" in wiki.text("README.md")
    assert "- ai/x · 1 Chat · 15.05.2026 – 15.05.2026\n" in wiki.text("INDEX.md")
    assert wiki.text("chats/2026/README.md") == "# Chats 2026\n\n- [15.05.2026 By hand](hand.md)\n"


# --- a wiki that takes no chats: listed by its folders ---

README_OF_SPINE = '---\nauthor: "spine"\n---\n\n'


def _cookbook(wiki) -> None:
    """A wiki people write: a page at the top, kitchen with a page and the folders bread and
    drinks, a README.md a person wrote in kitchen/drinks."""
    _page_of_a_person(wiki, "about.md", 'updated: "2026-01-05"', "About")
    _page_of_a_person(wiki, "kitchen/sauerteig.md",
                      'tags: ["kitchen"]\ndescription: "für Brot"\nupdated: "2026-06-27"',
                      "Sauerteig")
    _page_of_a_person(wiki, "kitchen/bread/feinbrot.md", 'tags: ["kitchen"]', "Feinbrot")
    _page_of_a_person(wiki, "kitchen/drinks/README.md", 'tags: ["kitchen"]', "Getränke")
    _page_of_a_person(wiki, "kitchen/drinks/zombie.md", 'tags: ["kitchen"]', "Zombie")
    git(wiki.repo, "add", "-A")
    git(wiki.repo, "commit", "-q", "-m", "my pages")
    wiki.use(rules=PROMOTE, accepts_chats=False)


def test_a_wiki_that_takes_no_chats_gets_a_readme_in_every_folder(wiki):
    """One walk through the folders: README.md at the top and in every folder list the pages
    there and the folders, INDEX.md every page with its description and date. No list of links
    as a topic's page. A README.md a person wrote stays. The commit takes Spine's lists along,
    and a second run changes nothing."""
    _cookbook(wiki)
    mine = wiki.text("kitchen/drinks/README.md")
    assert wiki.runner.sync().finish["committed"] is True
    assert wiki.text("README.md") == (
        "# wiki\n\n→ [Alle Seiten](INDEX.md) · [SCHEMA.md](SCHEMA.md)\n\n"
        "- [About](about.md)\n- [kitchen/](kitchen/README.md)\n")
    assert wiki.text("kitchen/README.md") == (
        README_OF_SPINE + "# kitchen\n\n- [Sauerteig](sauerteig.md) — für Brot\n"
        "- [bread/](bread/README.md)\n- [drinks/](drinks/README.md)\n")
    assert wiki.text("kitchen/bread/README.md") == (
        README_OF_SPINE + "# kitchen/bread\n\n- [Feinbrot](feinbrot.md)\n")
    assert wiki.text("kitchen/drinks/README.md") == mine
    assert wiki.text("INDEX.md") == (
        "# Alle Seiten\n\nStand 27.06.2026 · 5 Seiten\n\n"
        "- [About](about.md) · 05.01.2026\n\n"
        "## kitchen\n\n"
        "- [Sauerteig](kitchen/sauerteig.md) — für Brot · 27.06.2026\n"
        "- bread/\n  - [Feinbrot](kitchen/bread/feinbrot.md)\n"
        "- drinks/\n  - [Getränke](kitchen/drinks/README.md)\n"
        "  - [Zombie](kitchen/drinks/zombie.md)\n")
    assert not list((wiki.repo / "kitchen").glob("kitchen-*.md"))
    assert {"README.md", "INDEX.md", "kitchen/README.md", "kitchen/bread/README.md"} <= set(
        committed_files(wiki.repo))
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    before, head = wiki.files(), wiki.head()
    assert wiki.runner.sync().finish["committed"] is False
    assert (wiki.files(), wiki.head()) == (before, head)


def test_a_folder_list_follows_its_folder_and_goes_with_it(wiki):
    """A new page shows in the list of its folder on the next run; a folder whose last page
    is gone loses Spine's list (and is gone itself), and the folder above lists it no more."""
    _cookbook(wiki)
    wiki.runner.sync()
    _page_of_a_person(wiki, "kitchen/bread/baguette.md", 'tags: ["kitchen"]', "Baguette")
    wiki.runner.sync()
    assert wiki.text("kitchen/bread/README.md").endswith(
        "- [Baguette](baguette.md)\n- [Feinbrot](feinbrot.md)\n")
    for name in ("baguette.md", "feinbrot.md"):
        (wiki.repo / "kitchen" / "bread" / name).unlink()
    git(wiki.repo, "add", "-A")
    git(wiki.repo, "commit", "-q", "-m", "no bread")
    assert wiki.runner.sync().finish["committed"] is True
    assert not (wiki.repo / "kitchen" / "bread").exists()
    assert "bread" not in wiki.text("kitchen/README.md")
    assert "D\tkitchen/bread/README.md" in git(wiki.repo, "show", "--name-status",
                                               "--format=").stdout
    assert git(wiki.repo, "status", "--porcelain").stdout == ""


def test_spine_writes_over_no_readme_of_a_person(wiki):
    """The README.md at the top with a person in its head stays, and so does one in a folder
    without a head or with a head Spine cannot read; INDEX.md is written all the same."""
    _cookbook(wiki)
    top = '---\nauthor: "tcgoellnitz"\n---\n# Mein Wiki\n'
    (wiki.repo / "README.md").write_text(top, encoding="utf-8")
    (wiki.repo / "kitchen" / "README.md").write_text("# Rezepte\n", encoding="utf-8")
    (wiki.repo / "kitchen" / "bread" / "README.md").write_text("---\n: [\n---\n# Brot\n",
                                                               encoding="utf-8")
    git(wiki.repo, "add", "-A")
    git(wiki.repo, "commit", "-q", "-m", "my readmes")
    wiki.runner.sync()
    assert wiki.text("README.md") == top
    assert wiki.text("kitchen/README.md") == "# Rezepte\n"
    assert wiki.text("kitchen/bread/README.md").endswith("# Brot\n")
    assert "- [Rezepte](kitchen/README.md)\n" in wiki.text("INDEX.md")


def test_the_readme_at_the_top_of_a_person_stays_in_a_wiki_with_chats_too(wiki):
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    top = '---\nauthor: "tcgoellnitz"\n---\n# Mein Wiki\n'
    (wiki.repo / "README.md").write_text(top, encoding="utf-8")
    wiki.runner.sync()
    assert wiki.text("README.md") == top
    assert wiki.text("INDEX.md").startswith("# Alle Seiten\n")


def test_switching_between_chats_and_none_swaps_link_lists_and_folder_lists(wiki):
    """A wiki that takes chats has a list of links as the page of a topic only people write,
    and no folder lists; one that takes none has the folder lists instead. Each run removes
    what the other kind left, in its commit."""
    _cookbook(wiki)
    wiki.use(rules=PROMOTE)
    wiki.runner.sync()
    link_list = page_file(wiki.repo, "kitchen")
    assert (wiki.repo / link_list).is_file() and not (wiki.repo / "kitchen/README.md").exists()
    wiki.use(rules=PROMOTE, accepts_chats=False)
    wiki.runner.sync()
    assert not (wiki.repo / link_list).exists() and (wiki.repo / "kitchen/README.md").is_file()
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
    wiki.use(rules=PROMOTE)
    wiki.runner.sync()
    assert not (wiki.repo / "kitchen/README.md").exists()
    assert not (wiki.repo / "kitchen/bread/README.md").exists()
    assert (wiki.repo / "kitchen/bread/feinbrot.md").is_file()
    assert wiki.text("README.md").startswith("# Wiki „wiki“\n")
    assert git(wiki.repo, "status", "--porcelain").stdout == ""
