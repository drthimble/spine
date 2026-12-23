"""Symbolic links in a wiki working copy. A team wiki is shared: another member with push rights
can commit `_meta/topics.toml -> ../../secrets/token`, and git checks the link out. spine never
opens such a file (spine.wiki.repo.refuse_linked): the secret behind it reaches no message, no
review.md, no LLM prompt; and no write or removal lands in a link's target. Each secret below is
written so that, if it were read, the message would quote it."""
import pytest

from spine.wiki.chatfile import home_chat_file, scan_chats
from spine.wiki.pagefile import data_path
from spine.wiki.repo import LINKED_FILE, LinkedFileError, write_file
from spine.wiki.state import read_state
from spine.wiki.topics import Rules, TopicsFileError, load_mapping, load_topics
from tests.helpers import needs_git
from tests.test_wiki_pages import PageBot, chat, chats, run
from tests.wiki_helpers import BASE, Wiki

SECRET = "glpat-s3cr3t-0000"
# A chat file whose front matter quotes the secret in the error: `line 2: '…' is not key: value`.
SECRET_CHAT = f"---\n{SECRET}\n---\n"


def _outside(tmp_path, name: str, text: str):
    """The file `name` with `text` in a folder beside the working copy: the secret."""
    folder = tmp_path / "secrets"
    folder.mkdir(exist_ok=True)
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def _files(root) -> dict[str, str]:
    """Every file of the working copy (not .git, links not followed), by path."""
    return {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(root.rglob("*"))
            if path.is_file() and not path.is_symlink()
            and ".git" not in path.relative_to(root).parts}


@pytest.fixture
def wiki(tmp_path):
    w = Wiki(tmp_path)
    yield w
    w.close()


# --- _meta/topics.toml, _meta/mapping.toml (read_state, load_vocabulary) ---

@pytest.mark.parametrize("name, load, text", [
    ("topics.toml", load_topics, f'[topics."{SECRET}"]\n'),
    ("mapping.toml", load_mapping, f'[labels]\n"{SECRET}" = "ai/x"\n')])
def test_linked_topics_or_mapping_file_is_refused_unread(tmp_path, name, load, text):
    target = _outside(tmp_path, name, text)
    repo = tmp_path / "wiki"
    (repo / "_meta").mkdir(parents=True)
    (repo / "_meta" / name).symlink_to(target)
    linked_meta = tmp_path / "linked-meta"
    linked_meta.mkdir()
    (linked_meta / "_meta").symlink_to(target.parent, target_is_directory=True)
    for root in (repo, linked_meta):
        with pytest.raises(TopicsFileError) as exc:
            load(root)
        assert str(exc.value) == f"{root / '_meta' / name}: cannot be read ({LINKED_FILE})"
        assert SECRET not in str(exc.value)
        with pytest.raises(TopicsFileError) as exc:      # topics.toml first, in a linked _meta
            read_state(root, Rules(), "2026-11-16")
        assert str(exc.value).endswith(f"toml: cannot be read ({LINKED_FILE})")
        assert SECRET not in str(exc.value)


# --- chat files (scan_chats: the topic model, review.md, the pages' sources) ---

def test_linked_chat_file_or_folder_is_unreadable_under_the_link(tmp_path):
    target = _outside(tmp_path, "secret-name.md", SECRET_CHAT)
    repo = tmp_path / "wiki"
    (repo / "chats" / "2026").mkdir(parents=True)
    (repo / "chats" / "2026" / "a.md").symlink_to(target)
    assert scan_chats(repo) == ([], [("chats/2026/a.md", LINKED_FILE)])
    # A linked folder is named once, by the link: never by a name in its target.
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "chats").symlink_to(target.parent, target_is_directory=True)
    _outside(tmp_path, "more.md", SECRET_CHAT)
    assert scan_chats(linked) == ([], [("chats", LINKED_FILE)])


@needs_git
def test_linked_chat_file_fails_the_chat_and_never_reaches_a_wiki_file(tmp_path, wiki):
    """WikiSink.upsert: a link under the chat's name is never read nor overwritten; review.md
    (pushed) names it without its content."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    path = wiki.path_of(doc)
    target = _outside(tmp_path, "chat.md", SECRET_CHAT)
    (wiki.repo / path).parent.mkdir(parents=True)
    (wiki.repo / path).symlink_to(target)
    summary = wiki.runner.sync()
    assert summary.failed == [(doc, f"{path}: cannot read its front matter ({LINKED_FILE}); "
                                    f"fix or delete the file")]
    assert summary.finish_error is None
    assert f"- {path}: {LINKED_FILE}" in wiki.text("_meta/review.md")
    assert all(SECRET not in text for text in _files(wiki.repo).values())
    assert target.read_text(encoding="utf-8") == SECRET_CHAT


@needs_git
def test_linked_home_chat_file_is_never_copied(tmp_path, wiki):
    """home_chat_file: what another wiki copies (and pushes) and a summary sink sends."""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    path = wiki.path_of(doc)
    (wiki.repo / path).parent.mkdir(parents=True)
    (wiki.repo / path).symlink_to(_outside(tmp_path, "chat.md", SECRET_CHAT))
    assert home_chat_file(wiki.repo, doc, wiki.log.events_for_document(doc)) == (
        None, f"the home wiki's chat file cannot be read ({LINKED_FILE})")


@needs_git
def test_delete_refuses_a_linked_file_under_the_chats_name(tmp_path, wiki):
    """WikiSink.delete: a link under one of the chat's names is refused unread (it may be the
    chat's file), and its target stays. (A linked year folder is never entered: pathlib's `**`
    does not follow links.)"""
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    wiki.runner.sync()
    name = wiki.path_of(doc).removeprefix("chats/2026/")
    target = _outside(tmp_path, name, f'---\nchat_id: "{doc}"\nchat_date: "2025-01-01"\n'
                                      f'content_fingerprint: "x"\ntopics: []\n---\n{SECRET}\n')
    (wiki.repo / "chats" / "2025").mkdir()
    (wiki.repo / "chats" / "2025" / name).symlink_to(target)
    with pytest.raises(RuntimeError) as exc:
        wiki.sink.delete([doc])
    assert str(exc.value) == (f"chats/2025/{name}: cannot read its front matter; fix or delete "
                              f"it by hand, then re-run")
    assert target.exists() and (wiki.repo / wiki.path_of(doc)).exists()


@needs_git
def test_a_linked_year_folder_never_loses_its_readme(tmp_path, wiki):
    """A year list of a year without chats is removed (WikiSink._write_derived): not in a link's
    target. The run fails, naming the file."""
    readme = _outside(tmp_path, "README.md", "the user's own readme\n")
    doc = wiki.ingest(BASE)
    wiki.enrich(doc, "ai/x")
    (wiki.repo / "chats").mkdir()
    (wiki.repo / "chats" / "2019").symlink_to(readme.parent, target_is_directory=True)
    summary = wiki.runner.sync()
    assert summary.finish_error == f"chats/2019/README.md: {LINKED_FILE}"
    assert readme.read_text(encoding="utf-8") == "the user's own readme\n"


# --- topic pages and _meta/pages/**.json (the page step) ---

def test_orphan_page_in_a_linked_folder_is_never_deleted(tmp_path):
    """The page of a topic that lost its page, in a folder that is a link to a folder outside
    the working copy: it is not spine's (it is never read), so the file there stays; the scan
    names the linked folder."""
    wiki = tmp_path / "wiki"
    w = chats(wiki, "w", "web/old")
    run(wiki, PageBot())
    outside = tmp_path / "elsewhere"
    (wiki / "web").rename(outside)
    (wiki / "web").symlink_to(outside)
    for ref in w:
        (wiki / "chats" / f"{ref}.md").unlink()
    report, _ = run(wiki, PageBot())
    assert (report.failures, report.deleted_paths) == ([], ())
    assert report.unreadable_pages == (("web", LINKED_FILE),)
    assert len(list(outside.glob("old-*.md"))) == 1


def test_linked_page_is_never_written_through(tmp_path):
    """A topic page that is a symbolic link is never read and never written through: it is not
    spine's (it cannot be read), its topic gets a new page next to it, the scan names it, its
    target stays as it was."""
    wiki = tmp_path / "wiki"
    chats(wiki, "x", "ai/x")
    run(wiki, PageBot())
    target = _outside(tmp_path, "page.md", SECRET_CHAT)
    (wiki / "ai" / "x-aaaaaa.md").unlink()
    (wiki / "ai" / "x-aaaaaa.md").symlink_to(target)
    chat(wiki, "x4", "2026-02-01", "ai/x")
    bot = PageBot()
    report, _ = run(wiki, bot)
    assert report.failures == [] and [call.topic for call in bot.calls] == ["ai/x"]
    assert report.unreadable_pages == (("ai/x-aaaaaa.md", LINKED_FILE),)
    assert SECRET not in repr(report) and SECRET not in repr(bot.calls)
    assert target.read_text(encoding="utf-8") == SECRET_CHAT
    assert (wiki / "ai" / "x-bbbbbb.md").is_file()


def test_linked_page_data_is_never_read_nor_removed(tmp_path):
    """_meta/pages a link: the data of a topic without page (web/old) would be removed."""
    wiki = tmp_path / "wiki"
    chats(wiki, "x", "ai/x")
    data = _outside(tmp_path, "pages/web/old.json", f'{{"topic": "{SECRET}"}}')
    (wiki / "_meta").mkdir()
    (wiki / "_meta" / "pages").symlink_to(data.parent.parent, target_is_directory=True)
    bot = PageBot()
    report, _ = run(wiki, bot)
    assert ("web/old", LINKED_FILE) in report.failures
    assert SECRET not in repr(report) and SECRET not in repr(bot.calls)
    assert data.exists()
    assert not (tmp_path / "secrets" / data_path("ai/x").removeprefix("_meta/")).exists()


# --- every write (write_file) ---

def test_write_file_refuses_a_link_or_a_linked_folder(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "review.md").write_text("theirs\n", encoding="utf-8")
    repo = tmp_path / "wiki"
    repo.mkdir()
    (repo / "_meta").symlink_to(outside, target_is_directory=True)
    (repo / "README.md").symlink_to(outside / "review.md")
    for name in ("_meta/review.md", "_meta/new.md", "README.md"):
        with pytest.raises(LinkedFileError) as exc:
            write_file(repo / name, "spine's\n", repo=repo)
        assert str(exc.value) == f"{name}: {LINKED_FILE}"
    assert [p.name for p in outside.iterdir()] == ["review.md"]
    assert (outside / "review.md").read_text(encoding="utf-8") == "theirs\n"
