# tests/test_cli_wiki.py
"""The CLI with wiki sinks: one wiki, a forge, several wikis, a summary sink."""

import json

import pytest

from spine.cli import main
from spine.fsio import remove_tree
from tests.cli_helpers import (BASE, FIX, LORA, ONE_SINK, WIKI, assert_said, chat_files,
                               delete_setup, enrich_block, fake_bank, log_state, runs, toml)
from tests.fakes import NoDeleteSink
from tests.helpers import AUTHOR, AUTHOR_LINE, ingest_copy, needs_git, text
from tests.wiki_helpers import page_file, write_wiki_settings
from datetime import UTC


# --- the wiki sink -----------------------------------------------------------------------------

def _wiki_ssot(tmp_path, *, enriched: bool = True):
    """BASE in a fresh SSOT, with a current enrichment whose one topic is ai/topic-layer (none
    with enriched=False); returns (db, doc)."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    db = tmp_path / "w.db"
    log = EventLog(db)
    try:
        ingest_copy(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
        (doc,) = log.document_ids()
        if enriched:
            put_enrichment(db, log, doc, topics=("ai/topic-layer",))
    finally:
        log.close()
    return db, doc


class _LLM:
    """Patches spine.wiring.build_llm_client: every client it builds is a FakeChatClient with the
    replies queued in `replies` (which then starts empty again). `configs` are the [enrich]
    tables it was built from, `clients` the clients."""

    def __init__(self, monkeypatch):
        from spine import wiring
        self.replies: list = []
        self.configs: list = []
        self.clients: list = []
        monkeypatch.setattr(wiring, "build_llm_client", self._build)

    def _build(self, cfg):
        from tests.fakes import FakeChatClient
        client = FakeChatClient(self.replies)
        self.replies = []
        self.configs.append(cfg)
        self.clients.append(client)
        return client


def _ref(doc: str) -> str:
    """The ref of the chat file of `doc` (a chat of 2026), as a page cites it."""
    from spine.wiki.chatfile import chat_paths
    from spine.wiki.pagefile import ref_of
    return ref_of(chat_paths(doc, "2026")[0])


_PROMOTE = "promote_chats = 1\npromote_days = 0\n"     # one chat promotes its topic


def _wiki_setup(tmp_path, wiki_keys: str = _PROMOTE, enrich_keys: str = "", *,
                settings: bool = True):
    """An SSOT with BASE enriched on ai/topic-layer, a fresh wiki repo (with `settings` its
    _meta/wiki.toml, committed: AUTHOR builds its pages) and a spine.toml with the wiki sink
    (plus `wiki_keys`) and [enrich] (plus `enrich_keys`): (db, doc, repo, cfg)."""
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = init_repo(tmp_path / "wiki")
    if settings:
        write_wiki_settings(repo)
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI + wiki_keys + enrich_block(tmp_path)
                         + enrich_keys)
    return db, doc, repo, cfg


_TOPIC = "ai/topic-layer"
_FINISH_NEW = ("  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 "
               "topics=1 candidates=0 pages=1 pages_new=1 pages_folded=0 pages_rebuilt=0 "
               "pages_deleted=0 pages_failed=0 splits=0 page_calls=1 page_repairs=0 "
               "page_input_tokens=100 page_output_tokens=10 committed=True")


@needs_git
def test_cli_sync_writes_pages_and_prints_finish(tmp_path, monkeypatch, capsys):
    """The CLI builds the wiki sink from its [sinks.wiki] (a relative repo lies next to the config
    file, whatever the working directory) and its LLM client from [enrich], with [enrich]
    language: the chat file and the page land in the repo with one commit, the progress line of
    the page call is printed, and the counts finish returns are printed after the summary line
    (without page_failures) and recorded as "finish". The sink's thresholds reach the wiki: one
    chat on one day promotes its topic."""
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path, enrich_keys='language = "en"\n')
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"[1/1] {doc} -> 1 items",
        f"page {_TOPIC}: rebuild new (1 chats)",
        "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0",
        _FINISH_NEW]
    (config,) = llm.configs
    assert (config.base_url, config.model, config.language) == ("http://x", "m", "en")
    system = llm.clients[0].calls[0][0][0]["content"]
    assert "all text is in English" in system
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert f"chat_id: \"{doc}\"" in path.read_text(encoding="utf-8")
    assert f"Fact {_ref(doc)}" in (repo / page_file(repo, _TOPIC)).read_text(encoding="utf-8")
    assert len(commits(repo)) == 2                  # the settings and the run
    counts = runs(db)[0].details["sinks"]["wiki"]
    assert counts["n_items"] == 1 and counts["finish_error"] is None
    assert counts["finish"] == {"chats_new": 1, "chats_rewritten": 0, "chats_unchanged": 0,
                                "chats": 1, "unreadable": 0, "topics": 1, "candidates": 0,
                                "pages": 1, "pages_new": 1, "pages_folded": 0,
                                "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
                                "splits": 0, "page_calls": 1, "page_repairs": 0,
                                "page_input_tokens": 100, "page_output_tokens": 10,
                                "committed": True, "page_failures": [], "foreign": []}

    # A replay delivers the chat again: its file and the page are unchanged, there is no LLM
    # call and no new commit.
    assert main(["sync", "--replay", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "  finish: chats_new=0 chats_rewritten=0 chats_unchanged=1 chats=1 unreadable=0 "
        "topics=1 candidates=0 pages=1 pages_new=0 pages_folded=0 pages_rebuilt=0 "
        "pages_deleted=0 pages_failed=0 splits=0 page_calls=0 page_repairs=0 "
        "page_input_tokens=0 page_output_tokens=0 committed=False")
    assert llm.clients[1].calls == [] and len(commits(repo)) == 2


@needs_git
def test_cli_sync_prints_page_failed_and_returns_2(tmp_path, monkeypatch, capsys):
    """A page whose LLM answer stays invalid: `PAGE FAILED <topic>: <reason>` before the finish
    line, which leaves page_failures out, and rc 2. The chat file is committed all the same, the
    run log keeps the failures, and the next run writes the page."""
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = ["no json", "still no json"]
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[:3] == [f"[1/1] {doc} -> 1 items", f"page {_TOPIC}: rebuild new (1 chats)",
                       "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 "
                       "unapproved=0"]
    (failed,) = [line for line in out if "PAGE FAILED" in line]
    assert failed.startswith(f"  PAGE FAILED {_TOPIC}: ")
    assert out[3:] == [failed,
                       "  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 chats=1 "
                       "unreadable=0 topics=1 candidates=0 pages=0 pages_new=0 pages_folded=0 "
                       "pages_rebuilt=0 pages_deleted=0 pages_failed=1 splits=0 page_calls=2 "
                       "page_repairs=1 page_input_tokens=200 page_output_tokens=20 "
                       "committed=True"]
    assert not (repo / page_file(repo, _TOPIC)).exists() and len(commits(repo)) == 2
    run = runs(db)[0]
    assert run.rc == 2
    assert run.details["sinks"]["wiki"]["finish"]["page_failures"] == [
        failed.removeprefix("  PAGE FAILED ")]

    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    assert (repo / page_file(repo, _TOPIC)).is_file()
    assert "PAGE FAILED" not in capsys.readouterr().out


@needs_git
def test_cli_sync_puts_the_code_of_a_cut_off_page_before_its_line(tmp_path, monkeypatch,
                                                                   capsys):
    """For the app (SPINE_MESSAGES=json) a page cut off at the output limit has the code of the
    cut-off answer just before its `PAGE FAILED` line; the run log keeps the text alone."""
    from spine.enrich.llm import Completion
    from spine.messages import MESSAGES_ENV, parse_line
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    _LLM(monkeypatch).replies = [Completion("{", "length", 100, 10)]
    capsys.readouterr()
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    (failed,) = [line for line in out if "PAGE FAILED" in line]
    assert failed.endswith("or raise [enrich] max_output_tokens")
    assert parse_line(out[out.index(failed) - 1]).code == "enrich.answer_cut"
    assert runs(db)[0].details["sinks"]["wiki"]["finish"]["page_failures"] == [
        failed.removeprefix("  PAGE FAILED ")]


@needs_git
def test_cli_manual_wiki_waits_for_approval_and_shows_the_chat_file(tmp_path, monkeypatch,
                                                                     capsys):
    """approval = "manual" puts the approval gate of every sink in front of the wiki: sync
    holds the chat back, `spine approvals --show` prints exactly the chat file the wiki gets,
    and the sync after `spine approve` writes it. A chat that waits for its enrichment shows
    that instead of a chat file, without one at all and with a stale one (never its old
    summary); approvals and --show write nothing into the wiki and call no LLM."""
    from spine.log import EventLog
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys='approval = "manual"\n')
    llm = _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert ("new_events=4 conversations=1 items=0 deferred=0 excluded=0 failed=0 unapproved=1"
            in out)
    assert "  1 conversation(s) await approval: spine approvals --sink wiki" in out
    assert not (repo / "chats").exists()
    before = commits(repo)

    assert main(["approvals", "--sink", "wiki", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"{doc}  perplexity  ") and out[0].split("  ")[4] == "new"
    assert out[1:] == ["1 open for wiki"]
    assert main(["approvals", "--sink", "wiki", "--show", doc, "--config", str(cfg)]) == 0
    shown = capsys.readouterr().out
    assert shown.startswith(f'---\nauthor: "spine:{AUTHOR}"\nchat_id: "{doc}"\n')
    assert main(["approve", doc, "--sink", "wiki", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "next sync delivers 1 chat(s) to wiki"
    assert commits(repo) == before

    assert main(["sync", "--config", str(cfg)]) == 0
    assert ("new_events=0 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"
            in capsys.readouterr().out.splitlines())
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert path.read_text(encoding="utf-8") == shown

    # Not summarized yet: LORA has none, BASE grew past its enrichment.
    log = EventLog(db)
    try:
        ingest_copy(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
        (lora,) = set(log.document_ids()) - {doc}
        ingest_copy(FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md",
                    source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    finally:
        log.close()
    before = commits(repo)
    from spine import approval_view
    from spine.config import load_config
    from spine.messages import messages_of
    for chat, why, code in ((lora, "no enrichment to write", "chat.no_enrichment"),
                            (doc, "the stored enrichment is not current",
                             "chat.enrichment_stale")):
        assert main(["approvals", "--sink", "wiki", "--show", chat, "--config", str(cfg)]) == 0
        assert capsys.readouterr().out == f"(not summarized yet: {chat}: {why})\n"
        # Coded, the reason too, so the app shows the line in its language.
        (text,) = approval_view.preview(load_config(cfg), "wiki", db, chat)
        assert [m.code for m in messages_of(text)] == ["preview.not_summarized", code]
    assert commits(repo) == before and path.read_text(encoding="utf-8") == shown
    assert [client.calls for client in llm.clients] == [[]] * len(llm.clients)


@needs_git
def test_cli_wiki_regen_all_and_one_topic(tmp_path, monkeypatch, capsys):
    """`spine wiki regen --all` rebuilds every generated page, `spine wiki regen TOPIC` the page
    of one topic (normalised like a label); each prints the progress and the finish line like
    sync and is recorded as the command `wiki`."""
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    page = repo / page_file(repo, _TOPIC)
    finish = ("  finish: chats_new=0 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 "
              "topics=1 candidates=0 pages=1 pages_new=0 pages_folded=0 pages_rebuilt=1 "
              "pages_deleted=0 pages_failed=0 splits=0 page_calls=1 page_repairs=0 "
              "page_input_tokens=100 page_output_tokens=10 committed=True")
    for i, argv in enumerate((["--all"], ["AI/Topic Layer"])):
        llm.replies = [page_reply(_TOPIC, _ref(doc), overview=f"Run {i}.")]
        capsys.readouterr()
        assert main(["wiki", "regen", *argv, "--config", str(cfg)]) == 0
        assert capsys.readouterr().out.splitlines() == [
            f"page {_TOPIC}: rebuild command (1 chats)", finish]
        assert f"Run {i}." in page.read_text(encoding="utf-8")
        run = runs(db)[0]
        assert (run.command, run.rc) == ("wiki", 0)
        assert run.details["wiki"]["action"] == "regen"
        assert run.details["wiki"]["sink"] == "wiki"
        assert run.details["wiki"]["finish"]["pages_rebuilt"] == 1
    assert len(commits(repo)) == 4


@needs_git
def test_cli_wiki_regen_unknown_topic_is_rc2(tmp_path, monkeypatch, capsys):
    """A topic without a page (unknown, or a candidate) is an error before any LLM call or
    write."""
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys="")      # the topic stays a candidate
    llm = _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    before = commits(repo)
    for topic in (_TOPIC, "ai/nope"):
        capsys.readouterr()
        assert main(["wiki", "regen", topic, "--config", str(cfg)]) == 2
        error = f"wiki regen: {topic!r} has no page (only promoted or tagged topics have one)"
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(db)[0].details == {"error": error}
    assert all(client.calls == [] for client in llm.clients)
    assert commits(repo) == before


def test_cli_wiki_regen_needs_topics_or_all(tmp_path, capsys):
    db = tmp_path / "k.db"
    cfg = toml(tmp_path, f'db = "{db}"\n')
    for argv in ([], ["ai/x", "--all"]):
        capsys.readouterr()
        assert main(["wiki", "regen", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == ["wiki regen: name topics or pass --all"]
        assert runs(db)[0].details == {"error": "wiki regen: name topics or pass --all"}


def test_cli_wiki_without_a_wiki_sink_is_rc2(tmp_path, monkeypatch, capsys):
    db = tmp_path / "k.db"
    error = "wiki: no sink with provider 'wiki' in spine.toml"
    for content in (f'db = "{db}"\n', f'db = "{db}"\n' + ONE_SINK):
        cfg = toml(tmp_path, content)
        for argv in (["regen", "--all"], ["relabel"]):
            capsys.readouterr()
            assert main(["wiki", *argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [error]
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no spine.toml at all
    assert main(["wiki", "relabel", "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    # --sink must name the wiki sink.
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + ONE_SINK + WIKI)
    for name in ("main", "nope"):
        assert main(["wiki", "relabel", "--sink", name, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"wiki: --sink {name!r} is no wiki sink; wiki sinks: wiki"]


def test_cli_wiki_without_enrich_is_rc2(tmp_path, capsys):
    db = tmp_path / "k.db"
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI)
    for argv in (["regen", "--all"], ["relabel"], ["relabel", "--sink", "wiki"]):
        capsys.readouterr()
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        error = "wiki: needs [enrich] in spine.toml (the pages are written by the LLM)"
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(db)[0].details == {"error": error}


@needs_git
def test_cli_wiki_relabel_prints_counts(tmp_path, monkeypatch, capsys):
    """relabel gives the chat file the labels of its current enrichment, then runs the wiki: the
    relabel counts come first, then the page lines and the finish line like sync."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    old = repo / page_file(repo, _TOPIC)
    log = EventLog(db)
    put_enrichment(db, log, doc, topics=("ai/other",))
    log.close()
    llm.replies = [page_reply("ai/other", _ref(doc))]
    capsys.readouterr()
    assert main(["wiki", "relabel", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "page ai/other: rebuild new (1 chats)",
        "relabel: relabeled=1 unchanged=0 skipped=0",
        "  finish: chats_new=0 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 "
        "topics=1 candidates=0 pages=1 pages_new=1 pages_folded=0 pages_rebuilt=0 "
        "pages_deleted=1 pages_failed=0 splits=0 page_calls=1 page_repairs=0 "
        "page_input_tokens=100 page_output_tokens=10 committed=True"]
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert 'topics: ["ai/other"]' in path.read_text(encoding="utf-8")
    assert (repo / page_file(repo, "ai/other")).is_file()
    assert not old.exists()
    assert len(commits(repo)) == 3
    run = runs(db)[0]
    assert (run.command, run.rc, run.details["wiki"]["action"]) == ("wiki", 0, "relabel")
    assert run.details["wiki"]["finish"]["relabeled"] == 1

    # A page that fails: rc 2, after the counts.
    llm.replies = ["no json", "still no json"]
    assert main(["wiki", "regen", "--all", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[1].startswith("  PAGE FAILED ai/other: ") and out[2].startswith("  finish: ")


_SINCE = "2026-11-01T00:00:00+00:00"        # before put_enrichment's enriched_at
_LATER = "2026-12-01T00:00:00+00:00"        # after it


def _rewrite_setup(tmp_path, monkeypatch):
    """BASE and LORA in the SSOT, each enriched on ai/topic-layer (a candidate: no page, no LLM
    call) and synced into the wiki, then enriched anew with another title: (db, [doc of the
    first chat file, doc of the second], repo, cfg)."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys="")
    log = EventLog(db)
    try:
        ingest_copy(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
        docs = log.document_ids()
        put_enrichment(db, log, next(d for d in docs if d != doc), topics=(_TOPIC,))
    finally:
        log.close()
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    files = chat_files(repo)
    ordered = sorted(files, key=lambda d: files[d])
    log = EventLog(db)
    try:
        for d in ordered:
            put_enrichment(db, log, d, topics=(_TOPIC,), title=f"Anew {d}")
    finally:
        log.close()
    return db, ordered, repo, cfg


def _title(path) -> str:
    from spine.wiki.chatfile import read_front_matter
    return read_front_matter(text(path))["title"]


@needs_git
def test_cli_wiki_rewrite_prints_counts(tmp_path, monkeypatch, capsys):
    """`spine wiki rewrite --since` writes every chat file enriched since then anew, one line
    per chat under `--- rewrite ---`, then the counts and the finish line; recorded as the
    run's "wiki" with the time given. A later --since skips them all."""
    from tests.wiki_helpers import commits
    db, docs, repo, cfg = _rewrite_setup(tmp_path, monkeypatch)
    before = commits(repo)
    capsys.readouterr()
    assert main(["wiki", "rewrite", "--since", _LATER, "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[:4] == [
        "--- rewrite ---", f"[1/2] {docs[0]} -> skipped", f"[2/2] {docs[1]} -> skipped",
        "rewrite: rewritten=0 unchanged=0 skipped=2 failed=0"]
    assert commits(repo) == before

    assert main(["wiki", "rewrite", "--since", _SINCE, "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "--- rewrite ---", f"[1/2] {docs[0]} -> rewritten", f"[2/2] {docs[1]} -> rewritten",
        "rewrite: rewritten=2 unchanged=0 skipped=0 failed=0",
        "  finish: chats_new=0 chats_rewritten=2 chats_unchanged=0 chats=2 unreadable=0 "
        "topics=0 candidates=1 pages=0 pages_new=0 pages_folded=0 pages_rebuilt=0 "
        "pages_deleted=0 pages_failed=0 splits=0 page_calls=0 page_repairs=0 "
        "page_input_tokens=0 page_output_tokens=0 committed=True"]
    files = chat_files(repo)
    assert [_title(files[d]) for d in docs] == [f"Anew {d}" for d in docs]
    assert len(commits(repo)) == len(before) + 1
    run = runs(db)[0]
    assert (run.command, run.rc) == ("wiki", 0)
    record = run.details["wiki"]
    assert (record["action"], record["sink"], record["since"]) == ("rewrite", "wiki", _SINCE)
    assert (record["finish"]["chats_rewritten"], record["finish"]["rewrite_skipped"],
            record["finish"]["rewrite_failures"]) == (2, 0, [])

    # Without --since every current file; nothing to change now.
    assert main(["wiki", "rewrite", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[3] == (
        "rewrite: rewritten=0 unchanged=2 skipped=0 failed=0")
    assert runs(db)[0].details["wiki"]["since"] is None


@needs_git
def test_cli_wiki_rewrite_skips_a_deleted_chat(tmp_path, monkeypatch, capsys):
    """A chat on the delete list whose events are still there (a deletion that stopped before
    the purge) keeps its file: rewrite sees it as a chat without events."""
    from spine.log import EventLog
    db, docs, repo, cfg = _rewrite_setup(tmp_path, monkeypatch)
    log = EventLog(db)
    try:
        log.mark_deleted(docs[0], [], "2026-11-20T00:00:00+00:00")
    finally:
        log.close()
    capsys.readouterr()
    assert main(["wiki", "rewrite", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[:4] == [
        "--- rewrite ---", f"[1/2] {docs[0]} -> skipped", f"[2/2] {docs[1]} -> rewritten",
        "rewrite: rewritten=1 unchanged=0 skipped=1 failed=0"]
    files = chat_files(repo)
    assert _title(files[docs[0]]) == "T" and _title(files[docs[1]]) == f"Anew {docs[1]}"


@needs_git
def test_cli_wiki_rewrite_refusals(tmp_path, monkeypatch, capsys):
    """rc 2 and nothing written: without [enrich], without a wiki, and with a --since that has
    no time zone or cannot be read (never compared as a naive time)."""
    from tests.wiki_helpers import commits
    db, docs, repo, cfg = _rewrite_setup(tmp_path, monkeypatch)
    files = {d: text(p) for d, p in chat_files(repo).items()}
    before = commits(repo)
    for since in ("2026-11-01T00:00:00", "2026-11-01", "yesterday"):
        capsys.readouterr()
        assert main(["wiki", "rewrite", "--since", since, "--config", str(cfg)]) == 2
        error = (f"wiki rewrite: --since needs a time with a time zone "
                 f"(e.g. 2026-11-24T10:00:00+00:00): {since!r}")
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(db)[0].details == {"error": error}
    no_enrich = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI, name="no-enrich.toml")
    assert main(["wiki", "rewrite", "--config", str(no_enrich)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "wiki rewrite: needs [enrich] in spine.toml (the chat files are written from the "
        "enrichment)"]
    no_wiki = toml(tmp_path, f'db = "{db}"\n' + ONE_SINK + enrich_block(tmp_path),
                   name="no-wiki.toml")
    assert main(["wiki", "rewrite", "--config", str(no_wiki)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "wiki: no sink with provider 'wiki' in spine.toml"]
    assert {d: text(p) for d, p in chat_files(repo).items()} == files
    assert commits(repo) == before


@needs_git
def test_cli_wiki_rewrite_failure_is_rc2(tmp_path, monkeypatch, capsys):
    """A chat whose file cannot be written anew is a FAILED line, counted, recorded in
    rewrite_failures; the other chat is written and the run ends with rc 2."""
    from spine.sink.wiki import WikiSink
    db, docs, repo, cfg = _rewrite_setup(tmp_path, monkeypatch)
    real_upsert = WikiSink.upsert

    def upsert(self, item, **kwargs):
        if item.chat_id == docs[0]:
            raise RuntimeError("cannot keep the hand edit")
        return real_upsert(self, item, **kwargs)

    monkeypatch.setattr(WikiSink, "upsert", upsert)
    capsys.readouterr()
    assert main(["wiki", "rewrite", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[:4] == [
        "--- rewrite ---", f"[1/2] {docs[0]} -> FAILED: cannot keep the hand edit",
        f"[2/2] {docs[1]} -> rewritten", "rewrite: rewritten=1 unchanged=0 skipped=0 failed=1"]
    run = runs(db)[0]
    assert run.rc == 2
    assert run.details["wiki"]["finish"]["rewrite_failures"] == [
        f"{docs[0]}: cannot keep the hand edit"]
    assert _title(chat_files(repo)[docs[1]]) == f"Anew {docs[1]}"


@needs_git
def test_cli_redo_keeps_the_file_of_a_chat_whose_new_summary_failed(tmp_path, monkeypatch,
                                                                    capsys):
    """What "Redo every summary" runs, on the real clock: T is taken before `enrich --all`, one
    chat's new summary fails, and `wiki rewrite --since T` writes only the other chat's file
    anew; the failed chat's file keeps its correction by hand, byte for byte."""
    import json
    from datetime import datetime

    from spine import wiring
    from spine.log import EventLog
    from spine.wiki.chatfile import chat_file_body, replace_body
    from tests.enrich_helpers import valid_result
    from tests.fakes import FakeChatClient
    db, docs, repo, cfg = _rewrite_setup(tmp_path, monkeypatch)
    log = EventLog(db)
    try:
        lora = next(d for d in docs
                    if any("LoRA" in e.content for e in log.events_for_document(d)))
    finally:
        log.close()
    (failing,) = set(docs) - {lora}
    files = chat_files(repo)
    for d in docs:                                 # each summary corrected by hand
        files[d].write_text(replace_body(text(files[d]), f"Corrected by hand: {d}"),
                            encoding="utf-8")
    corrected = text(files[failing])

    class PerChat(FakeChatClient):
        """The LoRA chat gets a new summary, the other one an HTTP error."""

        def complete(self, messages, response_format):
            self._replies = [json.dumps(valid_result(title="Redone"))
                             if "LoRA" in messages[1]["content"] else RuntimeError("HTTP 500")]
            return super().complete(messages, response_format)

    monkeypatch.setattr(wiring, "build_llm_client", lambda cfg: PerChat([]))
    since = datetime.now(UTC).isoformat()
    assert main(["enrich", "--all", "--config", str(cfg)]) == 2
    capsys.readouterr()
    assert main(["wiki", "rewrite", "--since", since, "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[3] == "rewrite: rewritten=1 unchanged=0 skipped=1 failed=0"
    assert f"[{docs.index(failing) + 1}/2] {failing} -> skipped" in out
    files = chat_files(repo)
    assert text(files[failing]) == corrected
    assert _title(files[lora]) == "Redone"
    assert "Corrected by hand" not in chat_file_body(text(files[lora]))


@needs_git
def test_cli_wiki_regen_repo_error_is_finish_failed(tmp_path, monkeypatch, capsys):
    """What regenerate or relabel raises for a broken wiki (an invalid topics.toml, a file that
    cannot be read) is `FINISH FAILED: <reason>` and rc 2, never a traceback; an OSError names no
    machine path."""
    from spine.sink.wiki import WikiSink
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys="")
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    before = commits(repo)
    (repo / "_meta" / "topics.toml").write_text("[topics\n", encoding="utf-8")
    for argv in (["regen", "--all"], ["regen", "ai/x"], ["relabel"]):
        capsys.readouterr()
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        (line,) = capsys.readouterr().out.splitlines()
        assert line.startswith("  FINISH FAILED: ") and "topics.toml: invalid TOML" in line
        run = runs(db)[0]
        assert (run.command, run.rc) == ("wiki", 2)
        assert run.details["wiki"]["finish_error"] == line.removeprefix("  FINISH FAILED: ")
    assert commits(repo) == before

    def raise_(exc):
        def method(self, *args):
            raise exc
        return method

    for exc, reason in ((PermissionError(13, "Permission denied", "/home/me/wiki/x.md"),
                         "Permission denied"),
                        (UnicodeDecodeError("utf-8", b"\xfc", 0, 1, "invalid start byte"),
                         "'utf-8' codec can't decode byte 0xfc in position 0: invalid start "
                         "byte")):
        monkeypatch.setattr(WikiSink, "regenerate", raise_(exc))
        monkeypatch.setattr(WikiSink, "relabel", raise_(exc))
        for argv in (["regen", "--all"], ["relabel"]):
            assert main(["wiki", *argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [f"  FINISH FAILED: {reason}"]


@needs_git
def test_cli_wiki_without_enrich_is_the_non_llm_error(tmp_path, capsys):
    """Spec §5.6: without [enrich] the wiki sink is skipped with the existing non-LLM message
    (rc 2). The repo and its settings are checked first, so this one is a valid repo with
    them; nothing is written to it."""
    from tests.wiki_helpers import commits, init_repo
    db, _ = _wiki_ssot(tmp_path, enriched=False)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    error = "sink 'wiki': needs the enrichment but no [enrich] is configured (non-LLM mode)"
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"sinks": {"wiki": {"error": error}}}
    assert sorted(p.name for p in repo.iterdir()) == [".git", "_meta"] and commits(repo) == ["spine: wiki settings"]


@needs_git
def test_cli_wiki_repo_inside_another_repo_skips_only_the_wiki(tmp_path, capsys):
    """A repo path inside another git repo (the pipeline's checkout, a dotfiles
    repo under $HOME) is an error for the wiki sink alone: rc 2, nothing written or committed
    in the other repo, and the other sink still runs."""
    from tests.wiki_helpers import commits, git, init_repo
    db, doc = _wiki_ssot(tmp_path, enriched=False)
    outer = init_repo(tmp_path / "outer")
    (outer / "wiki").mkdir()
    wiki = WIKI.replace('repo = "wiki"', 'repo = "outer/wiki"')
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + wiki + ONE_SINK + enrich_block(tmp_path))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    error = (f"sink 'wiki': wiki repo {outer / 'wiki'} is not the top of a git work tree "
             f"(it lies inside {outer.as_posix()})")
    out = capsys.readouterr().out.splitlines()
    assert out[:5] == [
        "--- sink: wiki ---", error, "--- sink: main ---", f"[1/1] {doc} -> 0 items",
        "new_events=4 conversations=1 items=0 deferred=1 excluded=0 failed=0 unapproved=0"]
    sinks = runs(db)[0].details["sinks"]
    assert sinks["wiki"] == {"error": error} and sinks["main"]["n_deferred"] == 1
    assert list((outer / "wiki").iterdir()) == [] and commits(outer) == []
    assert git(outer, "status", "--porcelain").stdout == ""


@needs_git
def test_cli_bad_page_or_split_prompt_skips_the_wiki(tmp_path, monkeypatch, capsys):
    """A page prompt or split prompt that cannot be read or is invalid skips the wiki sink (rc 2)
    before anything is written; the other sinks still run. Once the files are fixed, the pages
    use them, and the page thresholds reach the wiki: with split_tokens = 1 the new page is
    checked for a split at once."""
    import json
    from spine import wiring
    from tests.fakes import FakeSink
    from spine.wiki.synth import DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT
    from tests.wiki_helpers import commits, init_repo, page_reply
    db, doc = _wiki_ssot(tmp_path)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + ONE_SINK + WIKI + _PROMOTE
                         + 'page_prompt = "page-prompt.md"\n'
                           'split_prompt = "split-prompt.md"\nsplit_tokens = 1\n'
                         + enrich_block(tmp_path))
    real_build, main_sink = wiring.build_sink, FakeSink()
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        main_sink if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    llm = _LLM(monkeypatch)
    page_prompt, split_prompt = (tmp_path / name for name in (
        "page-prompt.md", "split-prompt.md"))
    shipped = {page_prompt: DEFAULT_PAGE_PROMPT.read_text(encoding="utf-8"),
               split_prompt: DEFAULT_SPLIT_PROMPT.read_text(encoding="utf-8")}
    cases = [
        (page_prompt, None, f"sink 'wiki': the page prompt {str(page_prompt)!r} cannot be read "
                            f"(No such file or directory)"),
        (page_prompt, b"Write the page.\n",
         f"sink 'wiki': the page prompt is invalid: {page_prompt}: $language is missing (the "
         f"model must know the language of the page)"),
        (split_prompt, None, f"sink 'wiki': the split prompt {str(split_prompt)!r} cannot be "
                             f"read (No such file or directory)"),
        (split_prompt, b"Split $page.\n",
         f"sink 'wiki': the split prompt is invalid: {split_prompt}: unknown placeholder(s): "
         f"$page; allowed: $language")]
    for file, content, error in cases:
        for other, valid in shipped.items():     # the others valid
            if other != file:
                other.write_text(valid, encoding="utf-8")
        if content is None:
            file.unlink(missing_ok=True)
        else:
            file.write_bytes(content)
        capsys.readouterr()
        assert main(["sync", "--config", str(cfg)]) == 2
        out = capsys.readouterr().out.splitlines()
        # The home wiki runs first, declared after main; main still runs.
        assert out[:3] == ["--- sink: wiki ---", error, "--- sink: main ---"]
        assert runs(db)[0].details["sinks"]["wiki"] == {"error": error}
    assert main_sink.calls == 1                  # the main sink ran
    assert sorted(p.name for p in repo.iterdir()) == [".git", "_meta"] and commits(repo) == ["spine: wiki settings"]

    # Fixed: the own prompts are used.
    split_prompt.write_text("My split.\n", encoding="utf-8")
    page_prompt.write_text("My prompt, in $language.\n", encoding="utf-8")
    llm.replies = [page_reply(_TOPIC, _ref(doc)), json.dumps({"subtopics": []})]
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.startswith("page ")] == [
        f"page {_TOPIC}: rebuild new (1 chats)", f"page {_TOPIC}: split check (1 chats)"]
    page_call, split_call = llm.clients[-1].calls
    assert page_call[0][0]["content"] == "My prompt, in German.\n"
    assert split_call[0][0]["content"] == "My split.\n"


def test_cli_delete_preview_names_a_sink_that_cannot_delete(tmp_path, monkeypatch, capsys):
    db, doc, cfg = delete_setup(tmp_path, monkeypatch, NoDeleteSink("r"))
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert "sinks: main (cannot delete)" in capsys.readouterr().out.splitlines()


@needs_git
def test_cli_delete_lists_the_wiki_as_deletable(tmp_path, capsys):
    """The preview names the wiki as a sink that deletes; a --yes run removes the chat file and
    commits that."""
    from tests.wiki_helpers import commits, git, init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    chat = repo / "chats" / "2026" / "perplexity-chat.md"
    chat.parent.mkdir(parents=True)
    chat.write_text(f'---\nauthor: "spine:Ada Example"\nchat_id: "{doc}"\n'
                    f'chat_date: "2026-06-06"\ncontent_fingerprint: "fp"\ntopics: ["ai/x"]\n'
                    f'---\n', encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "synced")
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + ONE_SINK + WIKI)
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert "sinks: main, wiki" in capsys.readouterr().out.splitlines()
    assert chat.exists()
    assert main(["delete", doc, "--yes", "--sink", "wiki", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "  wiki: deleted", "not touched: main — re-run without --sink to delete there too",
        f"re-run to finish: {doc}"]
    assert not chat.exists()
    assert commits(repo) == ["spine: delete 1 chat file(s)", "synced", "spine: wiki settings"]
    assert log_state(db, doc) == (4, True)              # main may still hold it


@needs_git
def test_cli_delete_names_a_chat_file_a_human_adopted(tmp_path, capsys):
    """The chat file of the chat is a human's (its author names them): the wiki leaves it, and
    the delete says so; the deletion itself goes through."""
    from tests.wiki_helpers import commits, git, init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    chat = repo / "chats" / "2026" / "perplexity-chat.md"
    chat.parent.mkdir(parents=True)
    text_before = (f'---\nauthor: "tcgoellnitz"\nchat_id: "{doc}"\nchat_date: "2026-06-06"\n'
                   f'content_fingerprint: "fp"\ntopics: ["ai/x"]\n---\n')
    chat.write_text(text_before, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "mine")
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert ("  wiki: deleted (kept, not spine's: chats/2026/perplexity-chat.md)"
            in capsys.readouterr().out.splitlines())
    assert text(chat) == text_before
    assert commits(repo) == ["mine", "spine: wiki settings"]


@needs_git
def test_a_command_leaves_args_as_parsed(tmp_path, monkeypatch):
    """The sink settings never travel on the argparse namespace: a sync over a Hindsight sink
    and a wiki, and a delete, end with args exactly as the parser left it (same keys, same
    values), plus _config and _run_details."""
    from spine import cli
    from spine import wiring
    from tests.fakes import FakeSink
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    write_wiki_settings(init_repo(tmp_path / "wiki"))
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI + ONE_SINK + enrich_block(tmp_path))
    real_build, real_recorded = wiring.build_sink, cli._run_recorded
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        FakeSink() if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    seen = []

    def recorded(args, func):
        before = {key: value for key, value in vars(args).items() if key != "_run_details"}
        try:
            return real_recorded(args, func)
        finally:
            seen.append((before, {key: value for key, value in vars(args).items()
                                  if key != "_run_details"}))

    monkeypatch.setattr(cli, "_run_recorded", recorded)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert main(["delete", doc, "--config", str(cfg)]) == 2      # the preview
    assert len(seen) == 2
    for before, after in seen:
        # sync parses provider, bank, … as None: a resolver that writes them back changes
        # values, not only keys.
        assert after == before


# --- the wiki with a forge ---------------------------------------------------------------------

_TOKEN = "s3cret-T0ken"
_WEB_URL = "https://forge.invalid/o/wiki"
_FORGE_KEYS = f'forge = "forgejo"\nweb_url = "{_WEB_URL}"\ntoken_env = "SPINE_TEST_TOKEN"\n'
# The keys of a wiki connection (_wiki_on_forge).
_CONNECTION_KEYS = ("forge", "web_url", "branch", "token_env", "token_file")


def _wiki_on_forge(keys: str, sink: str = WIKI, name: str = "wiki") -> str:
    """The wiki sink `sink` (its table, `name` its name) with the lines of `keys`: those that
    are connection keys (_CONNECTION_KEYS) go into its connection [wikis.<name>] (none without
    them: a local wiki), the others into the sink, whose table comes last. Where it clones from
    is the test's to say (clone_from)."""
    lines = keys.splitlines(keepends=True)
    conn = "".join(line for line in lines if line.split(" =")[0] in _CONNECTION_KEYS)
    rest = "".join(line for line in lines if line.split(" =")[0] not in _CONNECTION_KEYS)
    if not conn:
        return sink + rest
    return (f'[wikis.{name}]\n{conn}' + sink + f'wiki = "{name}"\n'
            + rest)
# What a push the forge rejected on main ends with.
_RIGHTS_HINT = "(spine pushes straight to main: give the token push rights there)"
# A sync of BASE whose topic stays a candidate (no page, no LLM call): its commit and counts.
_CANDIDATE = "spine: 1 new, 0 rewritten chats; 0 pages written; 0 topics, 1 candidates"
_FINISH_CANDIDATE = (
    "  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 topics=0 "
    "candidates=1 pages=0 pages_new=0 pages_folded=0 pages_rebuilt=0 pages_deleted=0 "
    "pages_failed=0 splits=0 page_calls=0 page_repairs=0 page_input_tokens=0 "
    "page_output_tokens=0 committed=True")
_FINISH_QUIET = _FINISH_CANDIDATE.replace("chats_new=1 chats_rewritten=0 chats_unchanged=0",
                                          "chats_new=0 chats_rewritten=0 chats_unchanged=0"
                                          ).replace("committed=True", "committed=False")


class _ForgeWiki:
    """A wiki sink with a forge, and nothing that reaches the network. The SSOT holds BASE,
    enriched on ai/topic-layer, which stays a candidate (no page, no LLM call); the wiki repo
    (fresh, so its first pull points it at main) has the bare repo `origin` (empty at first,
    its default branch main) as its origin, and `web`, another clone of origin, stands in for
    the forge's web editor. FORGES["forgejo"] is patched to build `forge` (a FakeForge; `built`
    notes the web_url and token of each build), the token is in SPINE_TEST_TOKEN, and every
    other sink is built as `other` (a FakeSink). The config holds `top` (top-level keys; by
    default the author a wiki needs),
    `sinks`, then the wiki sink on its connection of `forge_keys` (cloning origin) with
    `wiki_keys`, then [enrich]. The repo has its _meta/wiki.toml committed on main and pushed,
    as `spine wiki init` leaves it: `maintainer` builds its pages (None: no settings file, and
    the repo is fresh)."""

    def __init__(self, tmp_path, monkeypatch, wiki_keys="", sinks="", forge_keys=_FORGE_KEYS,
                 top=AUTHOR_LINE, maintainer=AUTHOR):
        from spine import wiring
        from tests.fakes import FakeSink
        from spine.wiki.forges import FORGES
        from tests.wiki_helpers import FakeForge, clone_from, forgejo_stand_in, git, init_repo
        self.db, self.doc = _wiki_ssot(tmp_path)
        self.repo = init_repo(tmp_path / "wiki")
        self.origin = tmp_path / "o" / "wiki.git"      # the repository of web_url
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        git(self.repo, "remote", "add", "origin", self.origin.as_uri())
        if maintainer is not None:
            # As `spine wiki init` leaves a wiki: its settings committed on main and pushed.
            git(self.repo, "symbolic-ref", "HEAD", "refs/heads/main")
            write_wiki_settings(self.repo, maintainer=maintainer)
            git(self.repo, "push", "-q", "origin", "main")
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))
        self.forge, self.built = FakeForge(), []

        def build(web_url, token):
            self.built.append((web_url, token))
            return self.forge

        monkeypatch.setitem(FORGES, "forgejo", forgejo_stand_in(build))
        clone_from(monkeypatch, self.origin)
        monkeypatch.setenv("SPINE_TEST_TOKEN", _TOKEN)
        self.other = FakeSink()
        real_build = wiring.build_sink
        monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
            real_build(resolved, prepared) if resolved.config.provider == "wiki" else self.other))
        self.cfg = toml(tmp_path, f'db = "{self.db}"\n' + top + sinks
                                  + _wiki_on_forge(forge_keys) + wiki_keys
                                  + enrich_block(tmp_path))

    def web_commit(self, files: dict, message: str = "edit in the forge") -> str:
        """An edit in the forge's web editor: `files` (path -> text, or a function of the old
        text) committed on origin's main; the new commit."""
        from tests.wiki_helpers import git
        git(self.web, "fetch", "-q", "origin")
        if self.remote() is not None:
            git(self.web, "checkout", "-q", "-B", "main", "origin/main")
        for path, content in files.items():
            file = self.web / path
            if callable(content):
                content = content(file.read_text(encoding="utf-8"))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", message)
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        return self.remote()

    def remote(self, branch: str = "main") -> str | None:
        """The commit of `branch` in origin; None without it."""
        from tests.wiki_helpers import git
        done = git(self.origin, "rev-parse", "-q", "--verify", f"refs/heads/{branch}^{{commit}}",
                   check=False)
        return done.stdout.strip() or None

    def head(self) -> str:
        from tests.wiki_helpers import git
        return git(self.repo, "rev-parse", "HEAD").stdout.strip()

    def remote_files(self, branch: str = "main") -> list[str]:
        from tests.wiki_helpers import git
        return git(self.origin, "ls-tree", "-r", "--name-only", branch).stdout.split()

    def chat_path(self) -> str:
        (path,) = (self.repo / "chats" / "2026").glob("perplexity-*.md")
        return path.relative_to(self.repo).as_posix()

    def protect(self) -> None:
        """A protected main: origin's pre-receive hook refuses every push to it."""
        hook = self.origin / "hooks" / "pre-receive"
        hook.write_text('#!/bin/sh\nwhile read old new ref; do\n  case "$ref" in\n'
                        '    refs/heads/main) echo "$ref is protected" >&2; exit 1;;\n'
                        '  esac\ndone\nexit 0\n', encoding="utf-8")
        hook.chmod(0o755)

    def unreachable(self):
        """Moves origin away (the forge is down); returns the function that brings it back."""
        away = self.origin.with_name("away.git")
        self.origin.rename(away)
        return lambda: away.rename(self.origin)


@needs_git
def test_cli_sync_pulls_then_pushes(tmp_path, monkeypatch, capsys):
    """sync brings the forge's branch in before the runner (the forge's edit is the parent of
    spine's commit) and publishes after it: `pushed=main` on the finish line and in the run
    record. The forge is built from web_url and the token of token_env, which is never printed
    or recorded. A run without news has nothing to push."""
    import json
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch)
    w.web_commit({"notes/remote.md": "remote\n"})
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [
        f"[1/1] {w.doc} -> 1 items",
        "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0",
        _FINISH_CANDIDATE + " pushed=main"]
    assert (w.repo / "notes" / "remote.md").read_text(encoding="utf-8") == "remote\n"
    assert commits(w.repo) == [_CANDIDATE, "edit in the forge", "spine: wiki settings"]
    assert w.remote() == w.head() and w.chat_path() in w.remote_files()
    assert w.built == [(_WEB_URL, _TOKEN)]
    run = runs(w.db)[0]
    assert (run.rc, run.details["sinks"]["wiki"]["finish"]["pushed"]) == (0, "main")
    assert _TOKEN not in out and _TOKEN not in json.dumps(run.details)

    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == _FINISH_QUIET
    assert w.remote() == w.head()

    # `run` syncs the same way: it pulls the forge's next edit.
    (tmp_path / "inbox").mkdir()
    cfg = toml(tmp_path, w.cfg.read_text(encoding="utf-8") + f'[[sources]]\npath = '
                          f'"{tmp_path / "inbox"}"\nformat = "perplexity"\n', name="run.toml")
    w.web_commit({"notes/other.md": "other\n"})
    assert main(["run", "--config", str(cfg)]) == 0
    assert (w.repo / "notes" / "other.md").exists() and w.remote() == w.head()


@needs_git
def test_cli_missing_token_file_skips_the_wiki(tmp_path, monkeypatch, capsys):
    """A token source that is missing, empty or holds no token skips the wiki
    with a message naming the source, never a token: rc 2, nothing written, committed or
    pushed, and the other sink still runs."""
    import json
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=ONE_SINK, forge_keys=_FORGE_KEYS.replace(
        'token_env = "SPINE_TEST_TOKEN"', 'token_file = "wiki-token"'))
    token_file = tmp_path / "wiki-token"
    for content, reason in ((None, "cannot be read (No such file or directory)"),
                            (" \n", "is empty"),
                            (f"{_TOKEN} {_TOKEN}\n", "does not hold a token (one word of "
                                                     "printable ASCII)")):
        if content is not None:
            token_file.write_text(content, encoding="utf-8")
        capsys.readouterr()
        assert main(["sync", "--config", str(w.cfg)]) == 2
        out = capsys.readouterr().out
        error = f"sink 'wiki': the token file {str(token_file)!r} {reason}"
        assert out.splitlines()[:3] == ["--- sink: wiki ---", error, "--- sink: main ---"]
        details = runs(w.db)[0].details
        assert details["sinks"]["wiki"] == {"error": error}
        assert _TOKEN not in out and _TOKEN not in json.dumps(details)
    assert w.other.finish_calls == 3                      # the other sink ran every time
    assert commits(w.repo) == ["spine: wiki settings"] and not (w.repo / "chats").exists()
    assert w.remote() == w.head()                       # nothing pushed but the settings
    assert w.built == []

    # The same for token_env.
    cfg = toml(tmp_path, w.cfg.read_text(encoding="utf-8").replace(
        'token_file = "wiki-token"', 'token_env = "SPINE_NO_TOKEN"'), name="env.toml")
    monkeypatch.delenv("SPINE_NO_TOKEN", raising=False)
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[1] == (
        "sink 'wiki': token_env SPINE_NO_TOKEN is not set")

    # A token: the wiki runs and pushes.
    token_file.write_text(f"  {_TOKEN}\n", encoding="utf-8")
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert w.built == [(_WEB_URL, _TOKEN)] and w.remote() == w.head()


@needs_git
def test_cli_merge_conflict_skips_the_wiki_and_runs_the_others(tmp_path, monkeypatch, capsys):
    """The same line changed here and in the forge. The pull aborts the merge
    and leaves the tree clean; the message names the file, the wiki is skipped (rc 2) and
    nothing is pushed; the other sink still runs."""
    from tests.wiki_helpers import commits, git
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=ONE_SINK)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path = w.chat_path()
    remote = w.web_commit({path: lambda text: text + "Forge.\n"})
    (w.repo / path).write_text((w.repo / path).read_text(encoding="utf-8") + "Local.\n",
                               encoding="utf-8")
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    error = (f"sink 'wiki': merging origin/main failed (conflict in {path}); resolve it in "
             f"{w.repo.resolve()} by hand")
    assert out[:3] == ["--- sink: wiki ---", error, "--- sink: main ---"]
    assert runs(w.db)[0].details["sinks"]["wiki"] == {"error": error}
    assert w.other.finish_calls == 2
    assert git(w.repo, "status", "--porcelain").stdout == ""
    assert commits(w.repo)[0] == "spine: changes from an unfinished run"
    assert w.remote() == remote                           # nothing pushed


@needs_git
def test_cli_forge_commits_name_the_configured_author(tmp_path, monkeypatch, capsys):
    """With a forge: the pull's commit of what an aborted run left, the merge of the forge's
    branch and the run's commit carry spine.toml's author and author_email; the committer stays
    the machine's git identity, the forge's own commit keeps its author."""
    from tests.wiki_helpers import MACHINE, git, idents
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=ONE_SINK, top=_AUTHOR_KEYS,
                   maintainer="Jörg Müller")
    assert main(["sync", "--config", str(w.cfg)]) == 0
    w.web_commit({"notes/forge.md": "from the forge\n"})
    (w.repo / "README.md").write_text("left by an aborted run\n", encoding="utf-8")
    assert main(["sync", "--config", str(w.cfg)]) == 0
    log = git(w.repo, "log", "--format=%H %s").stdout.splitlines()
    # Not the forge's edit, nor the settings the test set up (as `spine wiki init` would).
    ours = [line.split(" ", 1)[0] for line in log
            if not line.endswith(("edit in the forge", "spine: wiki settings"))]
    subjects = [line.split(" ", 1)[1] for line in log]
    assert "spine: changes from an unfinished run" in subjects
    assert any(subject.startswith("Merge") for subject in subjects)
    assert len(ours) == len(log) - 2 >= 4
    for rev in ours:
        assert idents(w.repo, rev) == ("Jörg Müller", "joerg@example.org", *MACHINE), rev
    forge = next(line.split(" ", 1)[0] for line in log if line.endswith("edit in the forge"))
    assert idents(w.repo, forge) == (*MACHINE, *MACHINE)


@needs_git
def test_cli_protected_main_is_publish_failed(tmp_path, monkeypatch, capsys):
    """A protected main the token may not push to: the run's commit stays, `PUBLISH FAILED:
    <error>` with git's report and the hint at push rights follows the finish line (which leaves
    it out), rc 2; no branch spine/<name> on origin, no call of the forge's API. The run record
    keeps the error, and the next run publishes once the push goes through."""
    from tests.wiki_helpers import git
    w = _ForgeWiki(tmp_path, monkeypatch)
    w.protect()
    w.forge.rights = (True, False)
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out
    # git's report spans lines.
    finish, failed = out.rstrip("\n").rsplit("\n  PUBLISH FAILED: ", 1)
    assert finish.endswith(f"\n{_FINISH_CANDIDATE}")
    assert failed.startswith("git push to main failed: ")
    assert failed.endswith(f" {_RIGHTS_HINT}")
    assert w.remote("spine/wiki") is None
    assert w.forge.calls == []
    # main holds only the settings the test set up.
    assert git(w.origin, "log", "--format=%s", "main").stdout == "spine: wiki settings\n"
    run = runs(w.db)[0]
    assert run.rc == 2
    assert run.details["sinks"]["wiki"]["finish"]["publish_error"] == failed
    (w.origin / "hooks" / "pre-receive").unlink()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == _FINISH_QUIET + " pushed=main"
    assert w.remote() == w.head()


@needs_git
def test_cli_delete_pulls_first_and_publishes(tmp_path, monkeypatch, capsys):
    """delete --yes brings the forge's edits in before it removes the chat file, then publishes
    the deletion (pushed to main); the preview neither pulls nor writes."""
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path = w.chat_path()
    w.web_commit({"notes/remote.md": "remote\n"})
    before = commits(w.repo)
    capsys.readouterr()
    assert main(["delete", w.doc, "--config", str(w.cfg)]) == 2          # the preview
    assert "sinks: wiki" in capsys.readouterr().out.splitlines()
    assert commits(w.repo) == before and not (w.repo / "notes").exists()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "  wiki: deleted"
    assert commits(w.repo) == ["spine: delete 1 chat file(s)", "edit in the forge", _CANDIDATE,
                               "spine: wiki settings"]
    assert (w.repo / "notes" / "remote.md").exists() and not (w.repo / path).exists()
    assert w.remote() == w.head()
    assert path not in w.remote_files() and "notes/remote.md" in w.remote_files()
    assert log_state(w.db, w.doc) == (0, True)


FACTS_KEPT = ("WARNING: _facts/mini.json was changed elsewhere and could not be merged: this "
              "instance's facts stay, the other side's are gone")


def _facts_conflict(w) -> None:
    """The forge and the clone each committed another _facts/mini.json, of two authors: the
    sides cannot be merged, so the next merge takes the clone's."""
    from tests.wiki_helpers import git
    w.web_commit({"_facts/mini.json": '{"author": "Otto", "facts": []}\n'})
    (w.repo / "_facts").mkdir()
    (w.repo / "_facts" / "mini.json").write_text('{"author": "Ada", "facts": []}\n',
                                                  encoding="utf-8")
    git(w.repo, "add", "_facts/mini.json")
    git(w.repo, "commit", "-q", "-m", "mine")


@needs_git
def test_a_facts_file_changed_elsewhere_is_a_warning_of_the_run(tmp_path, monkeypatch, capsys):
    """Ruling: a merge conflict in a facts file that cannot be merged (the other side is no
    facts file of this author) takes this side, and the run names it once: a WARNING line
    (coded), a warning of the run record, rc 2. The next run names nothing."""
    from spine.messages import MESSAGES_ENV
    w = _ForgeWiki(tmp_path, monkeypatch)
    _facts_conflict(w)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out
    assert_said(out, "wiki.facts_kept", FACTS_KEPT)
    assert out.count("was changed elsewhere") == 1
    run = runs(w.db)[0]
    assert (run.rc, run.details["warnings"]) == (2, [FACTS_KEPT.removeprefix("WARNING: ")])
    assert (w.repo / "_facts" / "mini.json").read_text(encoding="utf-8").startswith(
        '{"author": "Ada"')
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert "changed elsewhere" not in capsys.readouterr().out


@needs_git
def test_a_facts_conflict_is_named_when_the_run_fails_after_the_pull(tmp_path, monkeypatch,
                                                                     capsys):
    """The pull merged the conflict, then the command fails (a value the settings refuse):
    the warning is named all the same."""
    w = _ForgeWiki(tmp_path, monkeypatch)
    _facts_conflict(w)
    capsys.readouterr()
    assert main(["wiki", "settings", "--sink", "wiki", "--accepts", "mail",
                 "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert any("'mail' is not one of" in line for line in out)
    assert FACTS_KEPT in out


@needs_git
def test_cli_delete_on_a_protected_main_fails_with_the_push_rights_hint(tmp_path, monkeypatch,
                                                                         capsys):
    """A deletion the forge refuses on a protected main: the wiki's status line says the publish
    failed, with the hint at push rights; the chat stays on the delete list (rc 2)."""
    w = _ForgeWiki(tmp_path, monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    w.protect()
    w.forge.rights = (True, False)
    w.forge.calls.clear()
    capsys.readouterr()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out
    # git's report spans lines.
    status = out[out.index("  wiki: "):]
    assert status.startswith("  wiki: failed: publish failed: git push to main failed: ")
    assert f" {_RIGHTS_HINT}\n" in status
    assert w.remote("spine/wiki") is None
    assert w.forge.calls == []


@needs_git
def test_cli_delete_with_a_missing_token_touches_nothing(tmp_path, monkeypatch, capsys):
    """delete stops before anything is deleted, in the SSOT or any sink, when the wiki cannot
    be prepared (the token is missing; the preview names it) or pulled (the forge is down)."""
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=ONE_SINK)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    head = w.head()
    monkeypatch.delenv("SPINE_TEST_TOKEN")
    error = "sink 'wiki': token_env SPINE_TEST_TOKEN is not set"
    capsys.readouterr()
    assert main(["delete", w.doc, "--config", str(w.cfg)]) == 2
    assert ("sinks: main, wiki (cannot be reached: token_env SPINE_TEST_TOKEN is not set)"
            in capsys.readouterr().out.splitlines())
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(w.db)[0].details == {"error": error}
    monkeypatch.setenv("SPINE_TEST_TOKEN", _TOKEN)
    back = w.unreachable()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 2
    assert capsys.readouterr().out.startswith("sink 'wiki': git fetch failed: ")
    back()
    assert log_state(w.db, w.doc) == (4, False) and w.other.deleted == []
    assert (w.repo / w.chat_path()).exists() and w.head() == head
    assert commits(w.repo) == [_CANDIDATE, "spine: wiki settings"]


@needs_git
def test_cli_wiki_regen_and_relabel_pull_first(tmp_path, monkeypatch, capsys):
    """spine wiki regen and relabel bring the forge's branch in before they write and publish
    after; a pull that fails is `sink 'wiki': <reason>`, rc 2, recorded as the run's error."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch)
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    # regen: a fast-forward to the forge's edit (no page, so no index changes), nothing of its
    # own to push.
    remote = w.web_commit({"notes/0.txt": "remote\n"})
    capsys.readouterr()
    assert main(["wiki", "regen", "--all", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [_FINISH_QUIET]
    assert (w.repo / "notes" / "0.txt").exists() and w.head() == remote == w.remote()
    # relabel: the forge's edit first, then the relabelled chat file, pushed.
    w.web_commit({"notes/1.md": "remote\n"})
    log = EventLog(w.db)
    put_enrichment(w.db, log, w.doc, topics=("ai/other",))
    log.close()
    assert main(["wiki", "relabel", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1].endswith(" committed=True pushed=main")
    assert commits(w.repo)[1] == "edit in the forge" and w.remote() == w.head()
    assert 'topics: ["ai/other"]' in (w.repo / w.chat_path()).read_text(encoding="utf-8")
    back = w.unreachable()
    for argv in (["regen", "--all"], ["relabel"]):
        assert main(["wiki", *argv, "--config", str(w.cfg)]) == 2
        out = capsys.readouterr().out
        assert out.startswith("sink 'wiki': git fetch failed: ")
        assert runs(w.db)[0].details == {"error": out.rstrip("\n")}
    back()


@needs_git
def test_cli_wiki_whose_pages_another_instance_builds(tmp_path, monkeypatch, capsys):
    """_meta/wiki.toml names another maintainer: sync writes and publishes the chat files
    without reading the shipped page template or the prompts and without an LLM client; `spine
    wiki regen` and `relabel` are an error (rc 2, no traceback) before anything is pulled or
    written: named by --sink, this wiki's refusal (without --sink there is no wiki whose pages
    this instance builds, test_relabel_no_page_wiki); `spine check` says who builds them."""
    from spine.sink.wiki import NO_PAGES
    from tests.wiki_helpers import committed_files
    w = _ForgeWiki(tmp_path, monkeypatch)
    write_wiki_settings(w.repo, maintainer="Bea")
    llm = _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 committed=True pushed=main")
    assert committed_files(w.repo) == [w.chat_path()] and llm.configs == []
    back = w.unreachable()
    for action, argv in (("regen", ["regen", "--all"]), ("relabel", ["relabel"])):
        assert main(["wiki", *argv, "--sink", "wiki", "--config", str(w.cfg)]) == 2
        error = f"wiki {action}: {NO_PAGES}"
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(w.db)[0].details == {"error": error}
    back()
    capsys.readouterr()
    main(["check", "--sink", "wiki", "--config", str(w.cfg)])
    assert "ok    sink 'wiki': pages built by Bea" in capsys.readouterr().out.splitlines()


@needs_git
@pytest.mark.parametrize("maintainer, pages, builds", [
    (AUTHOR, True, True), (AUTHOR, False, False), ("Bea", True, False)])
def test_the_wiki_builds_its_pages_as_its_settings_say(tmp_path, monkeypatch, close_after,
                                                       maintainer, pages, builds):
    """The CLI chooses a wiki's checks (wiring._prepare_wiki) and `spine wiki`'s refusal by the
    wiki's _meta/wiki.toml: pages = true and spine.toml's author as its maintainer
    (builds_pages); the wiki built from what _prepare_wiki returns has a page setup exactly
    then."""
    from spine import wiring
    from spine.config import EnrichConfig, SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import SINK_BUILDERS, ResolvedSink
    from tests.wiki_helpers import init_repo
    _LLM(monkeypatch)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), maintainer=maintainer, pages=pages)
    resolved = ResolvedSink(SinkConfig(name="wiki", provider="wiki", repo=str(repo)),
                            author=AUTHOR)
    enrich = EnrichConfig(base_url="http://x", model="m", tags=str(tmp_path / "tags.txt"))
    store = close_after(EnrichStore(tmp_path / "t.db"))
    prepared = wiring._prepare_wiki(resolved, enrich, store, None, tmp_path / "t.db")
    built = SINK_BUILDERS["wiki"](resolved, prepared)
    assert (built.pages is not None, built.accepts_chats) == (builds, True)


@needs_git
def test_a_wiki_without_settings_does_not_run(tmp_path, monkeypatch, capsys):
    """A wiki whose working copy has no _meta/wiki.toml (not set up with `spine wiki init`)
    does not run: sync is rc 2 with `sink 'wiki': <repo>: no _meta/wiki.toml; run `spine wiki
    init`` (coded wiki.settings_missing), nothing is written, committed or asked of the LLM,
    and `spine wiki rewrite` and `spine check` say the same. Never are its files skipped as not
    spine's quietly."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, settings=False)
    llm = _LLM(monkeypatch)
    error = f"sink 'wiki': {repo}: no _meta/wiki.toml; run `spine wiki init`"
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "wiki.settings_missing", error)
    monkeypatch.delenv(MESSAGES_ENV)
    assert [p.name for p in repo.iterdir()] == [".git"] and commits(repo) == []
    assert llm.configs == []
    assert main(["wiki", "rewrite", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    main(["check", "--sink", "wiki", "--config", str(cfg)])
    assert (f"fail  sink 'wiki': {repo}: no _meta/wiki.toml; run `spine wiki init`"
            in capsys.readouterr().out.splitlines())


@needs_git
def test_invalid_settings_stop_the_wiki(tmp_path, monkeypatch, capsys):
    """A _meta/wiki.toml the wiki cannot use: `sink 'wiki': _meta/wiki.toml: <why>`, rc 2, in
    sync as in `spine check`."""
    db, doc, repo, cfg = _wiki_setup(tmp_path, settings=False)
    (repo / "_meta").mkdir()
    (repo / "_meta" / "wiki.toml").write_text('accepts = ["chats"]\n', encoding="utf-8")
    error = "sink 'wiki': _meta/wiki.toml: maintainer is missing"
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert error in capsys.readouterr().out.splitlines()
    main(["check", "--sink", "wiki", "--config", str(cfg)])
    assert ("fail  sink 'wiki': _meta/wiki.toml: maintainer is missing"
            in capsys.readouterr().out.splitlines())


@needs_git
def test_answers_from_colliculus_become_corrections_of_the_run(tmp_path, monkeypatch, capsys):
    """With [app] colliculus = true a run that builds the pages asks once and takes over what is
    said about its wiki, in its commit; a file by hand stays the person's to commit. A failure is
    a NOTE and a warning of the run, once for all wikis, rc 0. Without the switch nobody is asked."""
    from spine import colliculus
    from spine.messages import MESSAGES_ENV
    from tests.wiki_helpers import committed_files, git, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    asked = []

    def corrections(*entries):
        def call() -> bytes:
            asked.append(1)
            return json.dumps({"version": 1, "corrections": entries}).encode()
        monkeypatch.setattr(colliculus, "run_corrections", call)

    entry = {"id": "q-7f3k", "wiki": "wiki", "repo": str(repo), "topic": _TOPIC,
             "subject": "Layers", "sources": [_ref(doc)],
             "date": "2026-08-27T22:36:18+01:00", "text": "One layer."}
    corrections(entry, {**entry, "id": "q-2", "wiki": "team"})
    assert main(["sync", "--config", str(cfg)]) == 0 and asked == []

    with cfg.open("a", encoding="utf-8") as file:
        file.write("\n[app]\ncolliculus = true\n")
    ref = "corrections/2026-08-27-colliculus-7f3k"
    (repo / "_corrections").mkdir()
    (repo / "_corrections" / "by-hand.md").write_text("x\n", encoding="utf-8")
    llm.replies = [page_reply(_TOPIC, _ref(doc), ref)]
    assert main(["sync", "--config", str(cfg)]) == 0 and asked == [1]
    assert runs(db)[0].details["sinks"]["wiki"]["finish"]["corrections"] == 1
    assert f"_{ref}.md" in committed_files(repo)
    assert git(repo, "status", "--porcelain").stdout.split() == ["??", "_corrections/by-hand.md"]
    assert "(../_corrections/2026-08-27-colliculus-7f3k.md)" in (
        repo / page_file(repo, _TOPIC)).read_text(encoding="utf-8")

    def fails() -> bytes:
        raise colliculus.ColliculusError("no answer")
    monkeypatch.setattr(colliculus, "run_corrections", fails)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    note = "not all answers from Colliculus were taken over: no answer"
    for command in (["sync"], ["wiki", "relabel"]):
        capsys.readouterr()
        assert main([*command, "--config", str(cfg)]) == 0
        assert_said(capsys.readouterr().out, "wiki.answers_left", f"  NOTE: {note}")
        assert runs(db)[0].details["warnings"] == [note]
    assert runs(db)[1].details["sinks"]["wiki"]["finish"]["corrections_error"] == "no answer"

    write_wiki_settings(repo, maintainer="Somebody Else")
    corrections(entry)
    assert main(["sync", "--config", str(cfg)]) == 0 and asked == [1]


@needs_git
def test_a_wiki_that_accepts_no_chats(tmp_path, monkeypatch, capsys):
    """accepts = [] in _meta/wiki.toml: the sync writes no chat file and says so once
    (`NOTE: …`, coded wiki.chats_not_accepted, naming `spine sync --replay`); the chat counts
    as delivered. A run that left no chat out has no NOTE."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, settings=False)
    write_wiki_settings(repo, accepts=[], pages=False)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out
    note = ("  NOTE: this wiki does not accept chats (accepts in _meta/wiki.toml): 1 chat "
            "file(s) not written; they are written later only by `spine sync --replay` once "
            "accepts has chats again")
    assert_said(out, "wiki.chats_not_accepted", note)
    assert out.count("NOTE: ") == 1
    assert not (repo / "chats").exists() and commits(repo) == ["spine: wiki settings"]
    assert runs(db)[0].details["sinks"]["wiki"]["finish"]["chats_not_accepted"] == 1
    assert main(["sync", "--config", str(cfg)]) == 0
    assert "NOTE: " not in capsys.readouterr().out


def test_the_wiki_builder_fails_without_the_prepared_forge_of_a_forge_wiki(tmp_path):
    """A wiki whose connection names a forge is built from the forge, token and token source that
    its preparation returns (wiring._prepare_wiki_forge); without them the builder fails loud (a
    programming error), never building the wiki without its forge."""
    from spine.config import SinkConfig
    from spine.sink import SINK_BUILDERS, ResolvedSink
    config = SinkConfig(name="wiki", provider="wiki", repo=str(tmp_path), forge="forgejo",
                        web_url="https://forge.example/owner/wiki", token_env="WIKI_TOKEN")
    with pytest.raises(KeyError):
        SINK_BUILDERS["wiki"](ResolvedSink(config), {})


@pytest.mark.parametrize("forge", ["forgejo", "gitlab"])
def test_the_wiki_builder_hands_the_wiki_its_forge(tmp_path, forge):
    """The built wiki knows its connection's forge (its wiki-schema.toml names the forge's
    anchors); a local wiki knows none."""
    from spine.config import SinkConfig
    from spine.sink import SINK_BUILDERS, ResolvedSink
    from spine.wiki.forges import FORGES
    web_url = "https://forge.example/owner/wiki"
    config = SinkConfig(name="wiki", provider="wiki", repo=str(tmp_path), forge=forge,
                        web_url=web_url, clone_url=web_url + ".git", token_env="WIKI_TOKEN")
    prepared = {"forge": FORGES[forge](web_url, "t"), "token": "t",
                "token_source": "token_env WIKI_TOKEN"}
    assert SINK_BUILDERS["wiki"](ResolvedSink(config), prepared).forge == forge
    local = SinkConfig(name="wiki", provider="wiki", repo=str(tmp_path))
    assert SINK_BUILDERS["wiki"](ResolvedSink(local), {}).forge is None


@needs_git
@pytest.mark.parametrize("argv", [["sync"], ["wiki", "relabel"]])
def test_a_forge_wiki_without_its_repo_names_wiki_init(tmp_path, monkeypatch, capsys, argv):
    """A wiki with a forge whose repo does not exist: `spine wiki init` clones it, and the
    message says so (rc 2), in sync as in `spine wiki`."""
    w = _ForgeWiki(tmp_path, monkeypatch)
    remove_tree(w.repo)
    error = f"sink 'wiki': wiki repo {w.repo} does not exist (run spine wiki init)"
    capsys.readouterr()
    assert main([*argv, "--config", str(w.cfg)]) == 2
    assert error in capsys.readouterr().out.splitlines()
    assert not w.repo.exists()


# --- spine wiki init: clone a forge wiki's repository ------------------------------------------

def _init_setup(tmp_path, monkeypatch, wiki_keys: str = _FORGE_KEYS, *sinks: str,
                project: str = "o/wiki", url: str | None = None):
    """A spine.toml without [enrich] with the wiki sink (repo `wiki`, not yet there) plus
    `wiki_keys` (its connection's among them go there, _wiki_on_forge), then `sinks`; the token
    in SPINE_TEST_TOKEN; the forge's repository `project` an empty bare repo, which every
    connection clones unless `url` is given (clone_from). Returns (db, cfg, the bare repo)."""
    from tests.wiki_helpers import clone_from, git
    db = tmp_path / "w.db"
    bare = tmp_path / f"{project}.git"
    git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(bare))
    monkeypatch.setenv("SPINE_TEST_TOKEN", _TOKEN)
    clone_from(monkeypatch, url or bare)
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + _wiki_on_forge(wiki_keys)
               + "".join(sinks))
    return db, cfg, bare


@needs_git
def test_wiki_init_cli_clones_the_home_wiki(tmp_path, monkeypatch, capsys):
    """`spine wiki init` clones the home wiki's forge repository into its repo, without
    [enrich]; the wiki gets its _meta/wiki.toml (spine.toml's author its maintainer, pages
    yes), committed alone as `spine: wiki settings` and pushed. A second call finds both set
    up and leaves the settings as they are. Each is recorded as the run's "wiki"."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, git
    db, cfg, bare = _init_setup(tmp_path, monkeypatch)
    repo = tmp_path / "wiki"
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {_WEB_URL} into {repo}",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages yes)",
        "  pushed to main"]
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/main"
    assert read_settings(repo) == WikiSettings(AUTHOR, ("chats",), True, False)
    assert commits(repo) == ["spine: wiki settings"]
    assert git(bare, "show", "main:_meta/wiki.toml").stdout == (
        repo / "_meta" / "wiki.toml").read_text(encoding="utf-8")
    assert runs(db)[0].details == {"wiki": {"action": "init", "sink": "wiki",
                                            "result": "cloned", "settings": "written"}}
    assert main(["wiki", "init", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: {repo} is already set up",
        f"wiki init: _meta/wiki.toml is there (maintainer {AUTHOR!r}, pages yes)"]
    assert commits(repo) == ["spine: wiki settings"]
    assert runs(db)[0].details == {"wiki": {"action": "init", "sink": "wiki",
                                            "result": "present", "settings": "present"}}


@needs_git
def test_wiki_init_takes_the_settings_the_forge_has(tmp_path, monkeypatch, capsys):
    """A clone that was set up before the forge got its _meta/wiki.toml (another instance
    pushed it): `spine wiki init` pulls first and leaves the forge's settings as they are, even
    with another maintainer; --pages counts only for a file it writes."""
    from spine.wiki.settings import read_settings
    from tests.wiki_helpers import git, init_repo
    db, cfg, bare = _init_setup(tmp_path, monkeypatch)
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    other = init_repo(tmp_path / "other")
    git(other, "remote", "add", "origin", str(bare))
    git(other, "fetch", "-q", "origin")
    git(other, "checkout", "-q", "-B", "main", "origin/main")
    write_wiki_settings(other, commit=True, maintainer="Bea", pages=False)
    git(other, "push", "-q", "origin", "main")
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "wiki init: _meta/wiki.toml is there (maintainer 'Bea', pages no)")
    assert read_settings(tmp_path / "wiki").maintainer == "Bea"


@needs_git
def test_wiki_init_cli_clones_a_gitlab_wiki_in_a_subgroup(tmp_path, monkeypatch, capsys):
    """A GitLab wiki whose project lies in a subgroup (g/s/p): the second call finds the clone
    set up, as origin is its clone URL; a clone of g2/s/p is no clone of it."""
    from tests.wiki_helpers import git
    web_url = "https://gitlab.example/g/s/p"
    keys = f'forge = "gitlab"\nweb_url = "{web_url}"\ntoken_env = "SPINE_TEST_TOKEN"\n'
    db, cfg, bare = _init_setup(tmp_path, monkeypatch, keys, project="g/s/p")
    repo = tmp_path / "wiki"
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"wiki init: cloned {web_url} into {repo}"
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"wiki init: {repo} is already set up"
    git(repo, "remote", "set-url", "origin", "https://gitlab.example/g2/s/p.git")
    error = (f"sink 'wiki': wiki repo {repo} exists but is not a clone of g/s/p (its origin "
             f"must be {bare.as_uri()})")
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"error": error}


@needs_git
def test_wiki_init_cli_clones_the_named_wiki_onto_its_branch(tmp_path, monkeypatch, capsys):
    """--sink names the wiki; its branch is the one the clone is put on."""
    from tests.wiki_helpers import git
    team = _wiki_on_forge(_FORGE_KEYS + 'branch = "wiki"\n',
                          sink='[sinks.team]\nprovider = "wiki"\nrepo = "team"\n', name="team")
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "home = true\n", team)
    capsys.readouterr()
    assert main(["wiki", "init", "--sink", "team", "--config", str(cfg)]) == 0
    repo = tmp_path / "team"
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: cloned {_WEB_URL} into {repo}",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages yes)",
        "  pushed to wiki"]
    assert git(repo, "symbolic-ref", "HEAD").stdout.strip() == "refs/heads/wiki"
    assert not (tmp_path / "wiki").exists()
    assert runs(db)[0].details["wiki"] == {"action": "init", "sink": "team", "result": "cloned",
                                           "settings": "written"}


@needs_git
def test_wiki_init_local(tmp_path, monkeypatch, capsys):
    """The home wiki without a forge: `spine wiki init --pages no` makes its missing repo a git
    repository (git init, core.autocrlf false) with its _meta/wiki.toml (pages = false), the
    first commit, rc 0; a second call finds both set up. Each is recorded as the run's
    "wiki"."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, git
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = tmp_path / "wiki"
    capsys.readouterr()
    assert main(["wiki", "init", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: created a git repository in {repo}",
        f"wiki init: wrote _meta/wiki.toml (maintainer {AUTHOR!r}, pages no)"]
    assert git(repo, "rev-parse", "--show-toplevel").stdout.strip() == repo.resolve().as_posix()
    assert git(repo, "config", "--local", "core.autocrlf").stdout.strip() == "false"
    assert read_settings(repo) == WikiSettings(AUTHOR, ("chats",), False, False)
    assert commits(repo) == ["spine: wiki settings"]
    assert git(repo, "status", "--porcelain").stdout == ""
    assert runs(db)[0].details == {"wiki": {"action": "init", "sink": "wiki",
                                            "result": "created", "settings": "written"}}
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"wiki init: {repo} is already set up",
        f"wiki init: _meta/wiki.toml is there (maintainer {AUTHOR!r}, pages no)"]
    assert runs(db)[0].details == {"wiki": {"action": "init", "sink": "wiki",
                                            "result": "present", "settings": "present"}}


# --- spine wiki settings: the wiki's _meta/wiki.toml -------------------------------------------

_SETTINGS_SHOWN = [f"maintainer = \"{AUTHOR}\"", 'accepts = ["chats"]', "pages = true",
                   "agents = false"]


@needs_git
def test_wiki_settings_shows_and_changes_the_settings(tmp_path, monkeypatch, capsys):
    """Without an option `spine wiki settings` prints the settings; --pages no writes them,
    commits the file alone (`spine: wiki settings`) and prints them; the same again is
    unchanged, without a commit. --accepts takes a comma-separated list (empty: nothing). Each
    is recorded as the run's "wiki"."""
    from spine.wiki.settings import WikiSettings, read_settings
    from tests.wiki_helpers import commits, committed_files, git
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = tmp_path / "wiki"
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    (repo / "notes.md").write_text("mine\n", encoding="utf-8")      # never committed by it
    capsys.readouterr()
    assert main(["wiki", "settings", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == _SETTINGS_SHOWN
    assert runs(db)[0].details == {"wiki": {"action": "settings", "sink": "wiki",
                                            "result": "shown"}}
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "wiki settings: _meta/wiki.toml written",
        *[line.replace("true", "false") if line.startswith("pages") else line
          for line in _SETTINGS_SHOWN]]
    assert read_settings(repo) == WikiSettings(AUTHOR, ("chats",), False, False)
    assert commits(repo) == ["spine: wiki settings", "spine: wiki settings"]
    assert committed_files(repo) == ["_meta/wiki.toml"]
    assert git(repo, "status", "--porcelain").stdout == "?? notes.md\n"
    assert runs(db)[0].details == {"wiki": {"action": "settings", "sink": "wiki",
                                            "result": "written"}}
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "wiki settings: _meta/wiki.toml unchanged"
    assert len(commits(repo)) == 2
    assert main(["wiki", "settings", "--accepts", "chats, facts", "--agents", "yes",
                 "--config", str(cfg)]) == 0
    assert read_settings(repo) == WikiSettings(AUTHOR, ("chats", "facts"), False, True)
    assert main(["wiki", "settings", "--accepts", "", "--config", str(cfg)]) == 0
    assert read_settings(repo).accepts == ()


@needs_git
def test_wiki_settings_are_the_maintainers(tmp_path, monkeypatch, capsys):
    """Only the maintainer changes the settings: anyone else is refused (wiki.not_maintainer),
    rc 2, nothing written or committed; showing them is anyone's. The maintainer hands the wiki
    over with --maintainer, after which they are no longer theirs."""
    from spine.messages import MESSAGES_ENV
    from spine.wiki.settings import read_settings
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import commits
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = tmp_path / "wiki"
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert main(["wiki", "settings", "--maintainer", "Bea", "--config", str(cfg)]) == 0
    assert read_settings(repo).maintainer == "Bea" and len(commits(repo)) == 2
    before = (repo / "_meta" / "wiki.toml").read_bytes()
    error = f"wiki settings: only the maintainer 'Bea' changes the settings of this wiki (you " \
            f"are {AUTHOR!r})"
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 2
    assert_said(capsys.readouterr().out, "wiki.not_maintainer", error)
    assert (repo / "_meta" / "wiki.toml").read_bytes() == before and len(commits(repo)) == 2
    monkeypatch.delenv(MESSAGES_ENV)
    assert main(["wiki", "settings", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == 'maintainer = "Bea"'
    write_wiki_settings(repo)                       # back to AUTHOR, by hand
    for argv, why in (
            (["--accepts", "chats,bogus"], "accepts: 'bogus' is not one of chats, facts"),
            (["--maintainer", "a:b"], "maintainer: ")):
        assert main(["wiki", "settings", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.startswith(f"wiki settings: _meta/wiki.toml: {why}")


def _refuse_commits(repo):
    """A pre-commit hook in `repo` that refuses every commit; returns it (unlink to allow)."""
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commit today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    return hook


@needs_git
def test_settings_that_could_not_be_committed_are_committed_on_the_next_call(tmp_path,
                                                                            monkeypatch, capsys):
    """A settings file written but not committed (git refused the commit: rc 2) is committed by
    the next `spine wiki init` (`is there`) or `spine wiki settings` (`unchanged`), as a sync
    never commits it; once git holds it, a call commits nothing more."""
    from spine.wiki.settings import read_settings
    from tests.wiki_helpers import commits, git, init_repo
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = init_repo(tmp_path / "wiki")
    hook = _refuse_commits(repo)
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-1] == (
        "sink 'wiki': git commit failed: no commit today")
    assert read_settings(repo) is not None and commits(repo) == []
    hook.unlink()
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith("wiki init: _meta/wiki.toml is there")
    assert commits(repo) == ["spine: wiki settings"]
    assert git(repo, "status", "--porcelain").stdout == ""
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    assert commits(repo) == ["spine: wiki settings"]
    # The same for `spine wiki settings`: written, refused; then unchanged, committed.
    hook = _refuse_commits(repo)
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 2
    assert read_settings(repo).pages is False and len(commits(repo)) == 1
    hook.unlink()
    capsys.readouterr()
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "wiki settings: _meta/wiki.toml unchanged"
    assert commits(repo) == ["spine: wiki settings", "spine: wiki settings"]
    assert git(repo, "status", "--porcelain").stdout == ""
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 0
    assert len(commits(repo)) == 2


@needs_git
def test_wiki_settings_without_a_settings_file(tmp_path, monkeypatch, capsys):
    """A wiki without _meta/wiki.toml: `spine wiki settings` is rc 2 with the message of the
    wiki that does not run, shown or changed."""
    from tests.wiki_helpers import init_repo
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = init_repo(tmp_path / "wiki")
    error = f"sink 'wiki': {repo}: no _meta/wiki.toml; run `spine wiki init`"
    capsys.readouterr()
    for argv in ([], ["--pages", "no"]):
        assert main(["wiki", "settings", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
    assert not (repo / "_meta").exists()


@needs_git
def test_wiki_settings_of_a_forge_wiki_pull_first_and_push(tmp_path, monkeypatch, capsys):
    """On a forge: the change is made on the forge's branch as it is (pulled first) and
    pushed."""
    from spine.wiki.settings import read_settings
    from tests.wiki_helpers import git
    db, cfg, bare = _init_setup(tmp_path, monkeypatch)
    repo = tmp_path / "wiki"
    assert main(["wiki", "init", "--config", str(cfg)]) == 0
    web = tmp_path / "web"
    git(tmp_path, "clone", "-q", str(bare), str(web))
    (web / "notes.md").write_text("remote\n", encoding="utf-8")
    git(web, "add", "notes.md")
    git(web, "commit", "-qm", "edit in the forge")
    git(web, "push", "-q", "origin", "main")
    capsys.readouterr()
    assert main(["wiki", "settings", "--pages", "no", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "  pushed to main"
    assert (repo / "notes.md").exists() and read_settings(repo).pages is False
    assert git(bare, "show", "main:_meta/wiki.toml").stdout.count("pages = false") == 1


@needs_git
def test_wiki_init_local_refuses_a_folder_that_is_no_repository(tmp_path, monkeypatch, capsys):
    """A wiki without a forge whose repo is a folder but no git repository: rc 2, untouched,
    recorded as the run's error."""
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, "")
    repo = tmp_path / "wiki"
    repo.mkdir()
    error = f"sink 'wiki': wiki repo {repo} exists but is not a git repository"
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"error": error}
    assert list(repo.iterdir()) == []


@needs_git
def test_wiki_init_names_a_missing_token_file(tmp_path, monkeypatch, capsys):
    """A token file that cannot be read is `sink '<name>': <reason>` (rc 2), before anything is
    cloned."""
    keys = f'forge = "forgejo"\nweb_url = "{_WEB_URL}"\ntoken_file = "missing-token"\n'
    db, cfg, _ = _init_setup(tmp_path, monkeypatch, keys)
    error = (f"sink 'wiki': the token file {str(tmp_path / 'missing-token')!r} cannot be read "
             f"(No such file or directory)")
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"error": error}
    assert not (tmp_path / "wiki").exists()


@needs_git
@pytest.mark.parametrize("source", ["token_env", "token_file"])
def test_wiki_init_names_the_token_source_when_the_forge_refuses(tmp_path, monkeypatch, capsys,
                                                                 source):
    """A clone the forge refuses (403) names the token's source as the connection sets it, never
    the token: `sink '<name>': the forge refused access to …`, rc 2, recorded as the run's
    error; nothing is cloned."""
    from tests.wiki_helpers import Server, answer_with
    keys = _FORGE_KEYS
    if source == "token_file":
        (tmp_path / "token").write_text(_TOKEN + "\n", encoding="utf-8")
        keys = f'forge = "forgejo"\nweb_url = "{_WEB_URL}"\ntoken_file = "token"\n'
    named = {"token_env": "token_env SPINE_TEST_TOKEN",
             "token_file": f"token_file {tmp_path / 'token'}"}[source]
    server = Server(answer_with(403, "Forbidden"))
    try:
        db, cfg, _ = _init_setup(tmp_path, monkeypatch, keys,
                                 url=f"http://127.0.0.1:{server.port}/o/wiki")
        capsys.readouterr()
        assert main(["wiki", "init", "--config", str(cfg)]) == 2
    finally:
        server.close()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(
        f"sink 'wiki': the forge refused access to o/wiki: the token is invalid or lacks read and "
        f"write access to this repository (check the token in {named}); git: fatal: ")
    assert _TOKEN not in lines[0]
    assert runs(db)[0].details == {"error": lines[0]}
    assert not (tmp_path / "wiki").exists()


@needs_git
def test_wiki_init_refuses_a_foreign_folder(tmp_path, monkeypatch, capsys):
    """A repo folder that is no clone of web_url's repository: `sink '<name>': <reason>`, rc 2,
    and the folder stays as it was."""
    db, cfg, bare = _init_setup(tmp_path, monkeypatch)
    repo = tmp_path / "wiki"
    repo.mkdir()
    error = (f"sink 'wiki': wiki repo {repo} exists but is not a clone of o/wiki (its origin "
             f"must be {bare.as_uri()})")
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"error": error}
    assert list(repo.iterdir()) == []


@needs_git
def test_wiki_init_names_the_repo_when_its_folder_cannot_be_made(tmp_path, monkeypatch, capsys):
    """A parent of the repo that is a file: the OS's message with the repo, rc 2, never a
    traceback."""
    db, cfg, _ = _init_setup(tmp_path, monkeypatch)
    cfg.write_text(cfg.read_text(encoding="utf-8").replace('repo = "wiki"',
                                                           'repo = "blocker/wiki"'),
                   encoding="utf-8")
    (tmp_path / "blocker").write_text("a file\n", encoding="utf-8")
    error = f"sink 'wiki': wiki repo {tmp_path / 'blocker' / 'wiki'}: File exists"
    capsys.readouterr()
    assert main(["wiki", "init", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert runs(db)[0].details == {"error": error}


# --- a wiki's language: its pages are written in it, else in [enrich] language -----------------

def _prepared_wiki(tmp_path, monkeypatch, close_after, enrich_language: str, *,
                   languages: str | None = None, pages: bool = True, **wiki_keys):
    """wiring._prepare_wiki for the home wiki on a fresh repo whose _meta/wiki.toml names AUTHOR,
    the resolved author, its maintainer, with `pages` (its SinkConfig fields beside name,
    provider and repo: `wiki_keys`) with [enrich]
    language `enrich_language` and the own language packs in `languages` (None: the shipped
    ones only); the LLM client is a fake with one page answer for the topic ai/x citing
    2026/c-1 (_page_system). Returns (prepared, the _LLM); raises SinkSetupError."""
    from spine import wiring
    from spine.config import EnrichConfig, SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import ResolvedSink
    from tests.wiki_helpers import init_repo, page_reply
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply("ai/x", "2026/c-1")]
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), pages=pages)
    config = SinkConfig(name="wiki", provider="wiki", repo=str(repo), **wiki_keys)
    enrich = EnrichConfig(base_url="http://x", model="m", tags=str(tmp_path / "tags.txt"),
                          language=enrich_language)
    store = close_after(EnrichStore(tmp_path / "t.db"))
    return (wiring._prepare_wiki(ResolvedSink(config, author=AUTHOR), enrich, store, languages,
                                 tmp_path / "t.db"), llm)


def _page_system(prepared, llm) -> str:
    """The system message the prepared page setup's writer sends with a fold of one chat."""
    from spine.enrich.llm import LLMTally
    from spine.wiki.synth import SourceChat
    from tests.wiki_helpers import record
    chat = SourceChat("2026/c-1", record("c:1", "2026-01-01", "ai/x"), "Summary.", ("ai/x",))
    prepared["pages"].writer.fold("ai/x", None, {}, [chat], LLMTally(),
                                  lambda content, folded: None)
    return llm.clients[-1].calls[0][0][0]["content"]


@needs_git
def test_prepare_wiki_writes_pages_in_the_wikis_pack(tmp_path, monkeypatch, close_after):
    # The wiki's pack gives the page template and the language of the page prompt; the home
    # wiki's chat template comes from the pack of [enrich] language.
    from spine.wiki.pagefile import template_headings
    prepared, llm = _prepared_wiki(tmp_path, monkeypatch, close_after, "de", language="en")
    assert prepared["pages"].pack.id == "en"
    assert template_headings(prepared["pages"].template)[0] == "Current state"
    system = _page_system(prepared, llm)
    assert "all text is in English" in system and "German" not in system
    assert "## Zusammenfassung" in prepared["chat_template"]


@needs_git
def test_prepare_wiki_falls_back_to_the_summary_pack(tmp_path, monkeypatch, close_after):
    # Without its own language the wiki takes [enrich] language's pack, an own one found among
    # `languages`: its chat and page template, and its llm_language (never its id) in the prompt.
    from spine.wiki.pagefile import template_headings
    from tests.wiki_helpers import SHIPPED_LANGUAGES, copy_pack
    en = SHIPPED_LANGUAGES / "en"
    copy_pack(tmp_path / "languages" / "fr", **{
        "pack.toml": (en / "pack.toml").read_text(encoding="utf-8").replace(
            'llm_language = "English"', 'llm_language = "French"'),
        "chat.md": "## Résumé\n\n$summary\n",
        "page.md": (en / "page.md").read_text(encoding="utf-8").replace("## History",
                                                                         "## Historique")})
    prepared, llm = _prepared_wiki(tmp_path, monkeypatch, close_after, "fr",
                                   languages=str(tmp_path / "languages"))
    assert prepared["pages"].pack.id == "fr"
    assert prepared["chat_template"] == "## Résumé\n\n$summary\n"
    assert "Historique" in template_headings(prepared["pages"].template)
    assert "all text is in French" in _page_system(prepared, llm)


@needs_git
def test_the_home_wikis_chat_files_follow_the_summary_language(tmp_path, monkeypatch, capsys):
    # The chat files hold the summary: their headings are in [enrich] language, not the wiki's.
    from tests.wiki_helpers import page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys=_PROMOTE + 'language = "de"\n',
                                     enrich_keys='language = "en"\n')
    _LLM(monkeypatch).replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    text = path.read_text(encoding="utf-8")
    assert "## Summary" in text and "## Zusammenfassung" not in text
    page = (repo / page_file(repo, _TOPIC)).read_text(encoding="utf-8")
    assert "## Aktueller Stand" in page


@needs_git
@pytest.mark.parametrize("files, why", [
    (None, "no language pack 'fr'; available: de, en"),
    ({"year.md": None}, "year.md is missing")])
def test_prepare_wiki_refuses_a_pack_it_cannot_use(tmp_path, monkeypatch, close_after, files,
                                                   why):
    """A pack that is none or broken (load_config checks it, but a Config may come from
    elsewhere) stops the wiki like a broken template: `sink '<name>': <why>`."""
    from spine.wiring import SinkSetupError
    from tests.wiki_helpers import copy_pack
    if files is not None:
        copy_pack(tmp_path / "languages" / "fr", **files)
    with pytest.raises(SinkSetupError) as refused:
        _prepared_wiki(tmp_path, monkeypatch, close_after, "de", language="fr",
                       languages=str(tmp_path / "languages"))
    error = refused.value.text
    assert error.startswith("sink 'wiki': ") and error.endswith(why)


@needs_git
def test_prepare_wiki_without_pages_takes_no_llm(tmp_path, monkeypatch, close_after):
    """pages = false in the wiki's _meta/wiki.toml: no page setup, so no LLM and no language
    either (another instance writes the pages, in the language its own config gives). The
    wiki accepts chats."""
    prepared, llm = _prepared_wiki(tmp_path, monkeypatch, close_after, "de",
                                   language="en", pages=False)
    assert "pages" not in prepared and llm.clients == []
    assert prepared["accepts_chats"] is True


@needs_git
def test_prepare_wiki_without_enrich_looks_up_no_chat_pack(tmp_path, close_after):
    """Without [enrich] the home wiki cannot deliver (preconditions_for refuses it), so the pack
    of its chat template is not looked up: a broken own pack of the summaries' default language
    stops nothing here, and the wiki gets no chat template."""
    from spine import wiring
    from spine.config import SinkConfig
    from spine.enrich import EnrichStore
    from spine.sink import ResolvedSink
    from tests.wiki_helpers import copy_pack, init_repo
    copy_pack(tmp_path / "languages" / "de", **{"pack.toml": "broken"})
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), pages=False)
    config = SinkConfig(name="wiki", provider="wiki", repo=str(repo))
    store = close_after(EnrichStore(tmp_path / "t.db"))
    prepared = wiring._prepare_wiki(ResolvedSink(config), None, store,
                                    str(tmp_path / "languages"), tmp_path / "t.db")
    assert "chat_template" not in prepared


@needs_git
def test_a_wiki_built_to_delete_or_check_reads_no_template(tmp_path, monkeypatch):
    """wiring.sink_for (spine delete, spine check, the app's delete page) builds a wiki without
    its chat template, page template and prompts: none is read, and it has no page setup."""
    from spine import wiring
    from spine.config import load_config
    from spine.wiki import chatfile, pagefile, synth
    _, _, _, cfg = _wiki_setup(tmp_path)
    config = load_config(cfg)                         # it reads the language packs

    def unread(path, **kwargs):
        raise AssertionError(f"read {path}")

    for module in (chatfile, pagefile, synth):
        monkeypatch.setattr(module, "load_template", unread)
    _, sink = wiring.sink_for(config, config.sinks["wiki"])
    assert sink.pages is None


@needs_git
def test_prepare_wiki_checks_the_page_template_by_the_forges_anchor_rule(tmp_path, monkeypatch,
                                                                       close_after):
    """A pack's page template linking its punctuated heading by Forgejo's anchor (as the pack's
    own check does) passes for a wiki without a forge and is refused for a GitLab wiki, the
    message naming the pack's page.md; the GitLab wiki's pages take the forge's anchor rule."""
    from spine.wiring import SinkSetupError
    from tests.wiki_helpers import PAGE_TEMPLATE, copy_pack
    gitlab = {"forge": "gitlab", "web_url": "https://gitlab.example/g/p"}
    prepared, _ = _prepared_wiki(tmp_path / "gitlab", monkeypatch, close_after, "de", **gitlab)
    assert prepared["forge"].full_name == "g/p"
    assert prepared["pages"].slug is prepared["forge"].slug
    pack = copy_pack(tmp_path / "languages" / "fr", "de", **{
        "page.md": PAGE_TEMPLATE + "\n## FAQ & Hinweise\n\n[faq](#faq-hinweise)\n"})
    prepared, _ = _prepared_wiki(tmp_path / "local", monkeypatch, close_after, "de",
                                 language="fr", languages=str(tmp_path / "languages"))
    assert prepared["pages"].pack.id == "fr"
    with pytest.raises(SinkSetupError) as refused:
        _prepared_wiki(tmp_path / "pack", monkeypatch, close_after, "de",
                       language="fr", languages=str(tmp_path / "languages"), **gitlab)
    assert refused.value.text == (f"sink 'wiki': the page template is invalid: "
                                  f"{pack / 'page.md'}: anchor #faq-hinweise not found")


@needs_git
def test_the_wikis_language_reaches_the_page_prompt(tmp_path, monkeypatch, close_after):
    """The wiki built by wiring.prepared_sink_for writes its pages in the wiki's language, not in
    [enrich] language: the system prompt of the page call names the one, not the other."""
    from spine import wiring
    from spine.config import load_config
    from spine.enrich import EnrichStore
    from spine.log import EventLog
    from tests.wiki_helpers import page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path, wiki_keys=_PROMOTE + 'language = "en"\n',
                                     enrich_keys='language = "de"\n')
    config = load_config(cfg)
    log, store = close_after(EventLog(db)), close_after(EnrichStore(db))
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    _, sink = wiring.prepared_sink_for(config, config.sinks["wiki"], enrich_store=store)
    (item,) = sink.render_chat(doc, log.events_for_document(doc))
    sink.upsert(item)
    assert sink.finish()["pages_new"] == 1
    system = llm.clients[0].calls[0][0][0]["content"]
    assert "English" in system and "German" not in system


@needs_git
def test_cli_reject_pulls_first(tmp_path, monkeypatch, capsys):
    """reject removes a chat from a manual wiki like delete: the forge's branch first, then the
    removal, published; a pull that fails decides nothing."""
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='approval = "manual"\n')
    assert main(["approve", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path = w.chat_path()
    w.web_commit({"notes/remote.md": "remote\n"})
    back = w.unreachable()
    capsys.readouterr()
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 2
    assert capsys.readouterr().out.startswith("sink 'wiki': git fetch failed: ")
    back()
    assert (w.repo / path).exists()
    assert main(["approvals", "--sink", "wiki", "--all", "--config", str(w.cfg)]) == 0
    assert "  approved  " in capsys.readouterr().out
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {w.doc}: removed from wiki"]
    assert (w.repo / "notes" / "remote.md").exists() and not (w.repo / path).exists()
    assert w.remote() == w.head() and path not in w.remote_files()


@needs_git
def test_cli_reject_names_a_chat_file_a_human_adopted(tmp_path, monkeypatch, capsys):
    """A human adopted the chat file in the forge: reject leaves it and says so."""
    import re
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='approval = "manual"\n')
    assert main(["approve", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path = w.chat_path()
    w.web_commit({path: lambda old: re.sub(r"^author: .*$", 'author: "tcgoellnitz"', old,
                                           count=1, flags=re.MULTILINE)})
    capsys.readouterr()
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"rejected {w.doc}: removed from wiki (kept, not spine's: {path})"]
    assert 'author: "tcgoellnitz"' in text(w.repo / path)


@needs_git
def test_cli_reject_and_delete_keep_a_trimmed_chat_file_a_human_adopted(tmp_path, monkeypatch,
                                                                        capsys):
    """A person adopted the chat file and trimmed its head (no chat_id, content_fingerprint,
    topics): reject and delete keep it and say so instead of failing, and delete purges the
    chat's events all the same (a privacy action)."""
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='approval = "manual"\n')
    assert main(["approve", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path = w.chat_path()
    trimmed = lambda old: ('---\nauthor: "tcgoellnitz"\ntags: ["ai"]\n---\n'
                           + old.split("\n---\n", 1)[1])
    w.web_commit({path: trimmed})
    capsys.readouterr()
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"rejected {w.doc}: removed from wiki (kept, not spine's: {path})"]
    kept = text(w.repo / path)
    assert kept.startswith('---\nauthor: "tcgoellnitz"\ntags: ["ai"]\n---\n')
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 0
    assert (f"  wiki: deleted (kept, not spine's: {path})"
            in capsys.readouterr().out.splitlines())
    assert text(w.repo / path) == kept
    assert log_state(w.db, w.doc) == (0, True)


@needs_git
def test_cli_reject_says_removed_when_only_the_publish_failed(tmp_path, monkeypatch, capsys):
    """The chat file was removed and committed, only publishing it failed: reject says so (rc
    2), and a re-run publishes the removal."""
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='approval = "manual"\n')
    assert main(["approve", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert main(["sync", "--config", str(w.cfg)]) == 0
    path, pushed = w.chat_path(), w.remote()
    w.protect()                                       # refused; the forge says spine may push
    capsys.readouterr()
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"rejected {w.doc}: removed, but publish failed: git push to "
                               f"main failed: ")
    assert lines[-1] == "re-run reject to retry the removal (the chat stays rejected)"
    assert "removal failed" not in "\n".join(lines)
    assert not (w.repo / path).exists() and w.remote() == pushed
    (w.origin / "hooks" / "pre-receive").unlink()
    assert main(["reject", w.doc, "--sink", "wiki", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {w.doc}: removed from wiki"]
    assert w.remote() == w.head() and path not in w.remote_files()


def test_print_finish_shows_what_publish_returned(capsys):
    """What publish returned is on the finish line; a publish_error is its own line and makes
    the result True, like a page that failed."""
    from spine.cli import _print_finish
    cases = [
        ({"committed": True, "pushed": "trunk"}, False,
         ["  finish: committed=True pushed=trunk"]),
        ({"committed": True, "page_failures": ["a/b: x"], "publish_error": "boom"}, True,
         ["  PAGE FAILED a/b: x", "  finish: committed=True", "  PUBLISH FAILED: boom"]),
        ({"committed": True, "publish_error": "boom"}, True,
         ["  finish: committed=True", "  PUBLISH FAILED: boom"]),
        # A wiki's facts step (facts_*): a file that cannot be read, a failed page and a failed
        # routing are failures; a dropped edit is said, no failure.
        ({"facts_shared": 1, "facts_files": [["_facts/otto.json", "not JSON: x"]]}, True,
         ["  FACTS FILE _facts/otto.json: not JSON: x", "  finish: facts_shared=1"]),
        ({"facts_proposals": 1, "facts_failed_pages": [["p.md", "y"]],
          "facts_dropped_edits": [["q.md", "edit 1: x"]]}, True,
         ["  FACTS FAILED p.md: y", "  FACTS DROPPED q.md: edit 1: x",
          "  finish: facts_proposals=1"]),
        ({"facts_proposals": 1, "facts_failed_pages": [],
          "facts_dropped_edits": [["q.md", "edit 1: x"]]}, False,
         ["  FACTS DROPPED q.md: edit 1: x", "  finish: facts_proposals=1"]),
        ({"committed": True, "facts_error": "fact routing: boom"}, True,
         ["  FACTS ERROR fact routing: boom", "  finish: committed=True"]),
        # A wiki's files that are not spine's: said, no failure.
        ({"committed": False, "foreign": ["chats/2026/a.md", "pages/ai/b.md"]}, False,
         ["  NOT WRITTEN chats/2026/a.md: not spine's",
          "  NOT WRITTEN pages/ai/b.md: not spine's", "  finish: committed=False"]),
        ({"committed": False, "foreign": []}, False, ["  finish: committed=False"])]
    for details, failed, lines in cases:
        assert _print_finish(details) is failed
        assert capsys.readouterr().out.splitlines() == lines


# --- several wikis (spec §5.5.5) ---------------------------------------------------------------

_AUTHOR = "Ada Example"
_OWN = '[sinks.own]\nprovider = "wiki"\nrepo = "own"\nhome = true\n'
_TEAM = '[sinks.team]\nprovider = "wiki"\nrepo = "team"\n'
# The author line of the chat files of _AUTHOR.
_AUTHOR_LINE = f'author: "spine:{_AUTHOR}"'
_SUMMARY_1 = "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"
_HOME_WAITS = ("1 conversation(s) wait for the home wiki (no chat file there for their current "
               "state): run `spine sync` with the home wiki first.")
_HOME_WAITING = "  WARNING: " + _HOME_WAITS
# A hand correction of the summary in a chat file: (the text as rendered, the corrected text).
_CORRECTION = ("Prose, 150-400 words, chronological within the chat.",
               "Corrected by hand: the export runs over the API.")


def _synced(finish: str, n: int) -> str:
    """The finish line `finish` of a wiki as another wiki prints it: `chats_synced` after the
    chat counts."""
    return finish.replace(" chats=", f" chats_synced={n} chats=", 1)


def _wikis_toml(tmp_path, db, *sinks: str, name: str = "spine.toml"):
    """A spine.toml with the SSOT `db`, author _AUTHOR, the tables `sinks` in this
    order, and [enrich]."""
    return toml(tmp_path, f'db = "{db}"\nauthor = "{_AUTHOR}"\n' + "".join(sinks)
                + enrich_block(tmp_path), name=name)


def _two_wikis(tmp_path, team_keys: str = "", team_first: bool = False, own_keys: str = "",
               own_pages: bool = True):
    """BASE in a fresh SSOT, enriched on ai/topic-layer (which stays a candidate: no page, no
    LLM call), the fresh git repos `own` (the home wiki; _AUTHOR builds its pages with
    `own_pages`) and `team` (_AUTHOR builds its pages), each with its _meta/wiki.toml, and a
    spine.toml with both wikis (plus `own_keys` and `team_keys` in their tables), the team wiki
    first with `team_first`: (db, doc, own, team, cfg)."""
    db, doc = _wiki_ssot(tmp_path)
    own, team = _wiki_repo(tmp_path / "own", pages=own_pages), _wiki_repo(tmp_path / "team")
    sinks = [_OWN + own_keys, _TEAM + team_keys]
    cfg = _wikis_toml(tmp_path, db, *(sinks[::-1] if team_first else sinks))
    return db, doc, own, team, cfg


def _wiki_repo(path, *, pages: bool = True, maintainer: str = _AUTHOR):
    """A fresh git repo at `path` with its _meta/wiki.toml (committed): `maintainer`
    builds its pages with `pages`."""
    from tests.wiki_helpers import init_repo
    return write_wiki_settings(init_repo(path), maintainer=maintainer, pages=pages)


def _capture_builds(monkeypatch) -> dict:
    """Wraps spine.wiring.build_sink (as it is now): every sink built is kept by its name,
    the last one built per name."""
    from spine import wiring
    built, real_build = {}, wiring.build_sink

    def build(resolved, prepared):
        built[resolved.config.name] = sink = real_build(resolved, prepared)
        return sink

    monkeypatch.setattr(wiring, "build_sink", build)
    return built


@needs_git
def test_sync_runs_the_home_wiki_first(tmp_path, monkeypatch, capsys):
    """The home wiki runs before every other sink, however spine.toml orders them, and the
    others keep their order: one sync brings a chat into the home wiki and, copied from there,
    into the team wiki."""
    from spine import wiring
    from tests.fakes import FakeSink
    from tests.wiki_helpers import commits
    db, doc = _wiki_ssot(tmp_path)
    own, team = _wiki_repo(tmp_path / "own"), _wiki_repo(tmp_path / "team")
    cfg = _wikis_toml(tmp_path, db, _TEAM, ONE_SINK, _OWN)
    real_build, main_sink = wiring.build_sink, FakeSink("knowledge")
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        main_sink if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "--- sink: own ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1, _FINISH_CANDIDATE,
        "--- sink: team ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1,
        _synced(_FINISH_CANDIDATE, 0),
        "--- sink: main ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1]
    assert list(runs(db)[0].details["sinks"]) == ["own", "team", "main"]
    assert commits(own) == [_CANDIDATE, "spine: wiki settings"]
    assert commits(team) == ["spine: 1 new, 0 rewritten, 0 synced chats; 0 pages written; "
                             "0 topics, 1 candidates", "spine: wiki settings"]
    assert list(chat_files(team)) == [doc] and main_sink.calls == 1


@needs_git
def test_sync_copies_into_the_team_wiki_with_author(tmp_path, monkeypatch, capsys):
    """The team wiki's chat file is the home wiki's, a hand edit and its author line
    `spine:<author>` included, and under the same name: a copy, not rendered from the SSOT. The
    CLI hands the home wiki's working copy to the team wiki only, and a Publisher to neither (no
    forge)."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    built = _capture_builds(monkeypatch)
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    home_file = chat_files(own)[doc]
    edited = text(home_file) + "My own note.\n"
    home_file.write_bytes(edited.encode("utf-8"))
    assert edited.startswith(f"---\n{_AUTHOR_LINE}\n")
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    copy = chat_files(team)[doc]
    assert text(copy) == edited
    assert copy.relative_to(team) == home_file.relative_to(own)
    assert built["own"].home is None and built["team"].home.resolve() == own.resolve()
    assert built["own"].publisher is None and built["team"].publisher is None
    assert all(client.calls == [] for client in llm.clients)


@needs_git
def test_sync_names_a_home_file_a_person_adopted_once(tmp_path, monkeypatch, capsys):
    """The home wiki's chat file is a person's: the team wiki never copies it, and the run
    names the chat once (rc 0: no failure) instead of waiting for the home wiki forever."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    _LLM(monkeypatch)
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    home_file = chat_files(own)[doc]
    home_file.write_text(text(home_file).replace(_AUTHOR_LINE, 'author: "Ada Example"', 1),
                         encoding="utf-8")
    path = home_file.relative_to(own).as_posix()
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert (f"  NOT PASSED ON {doc}: the home wiki's chat file {path} is not Spine's (a person "
            f"adopted it, or it has no author line): Spine passes it on to no other wiki or "
            f"summary bank") in out
    assert _HOME_WAITING not in out and chat_files(team) == {}
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert "NOT PASSED ON" not in capsys.readouterr().out


@needs_git
def test_push_attempts_reaches_each_wiki(tmp_path, monkeypatch, capsys):
    """push_attempts of a wiki's sink reaches its Publisher; another wiki built after it in
    the same run, without a forge, gets no Publisher (neither the push_attempts before it nor
    its forge), and the home wiki gets no home."""
    from tests.wiki_helpers import init_repo
    w = _ForgeWiki(tmp_path, monkeypatch, sinks='[sinks.team]\nprovider = "wiki"\n'
                                                'repo = "team"\n',
                   wiki_keys="home = true\npush_attempts = 5\n")
    write_wiki_settings(init_repo(tmp_path / "team"))
    built = _capture_builds(monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert built["wiki"].publisher._push_attempts == 5
    assert built["wiki"].home is None and built["team"].home.resolve() == w.repo.resolve()
    assert built["team"].publisher is None


@needs_git
def test_sync_team_alone_defers_chats_the_home_lacks(tmp_path, monkeypatch, capsys):
    """`spine sync --sink team` before the home wiki has the chat: it waits
    (deferred, on the retry list), nothing is rendered from the SSOT, and the run says what it
    waits for (rc 0: waiting is no failure). Once the home wiki ran, the next `--sink team`
    delivers it from the retry list, from the home wiki as its last run left it."""
    from spine.sink.cursor import CursorStore
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[:2] == [f"[1/1] {doc} -> 0 items",
                       "new_events=4 conversations=1 items=0 deferred=1 excluded=0 failed=0 "
                       "unapproved=0"]
    assert out[2].startswith("  finish: chats_new=0 chats_rewritten=0 chats_unchanged=0 "
                             "chats_synced=0 chats=0 ")
    assert out[3:] == [_HOME_WAITING]
    assert chat_files(team) == {}
    counts = runs(db)[0].details["sinks"]["team"]
    assert counts["n_deferred"] == 1 and counts["warnings"] == [_HOME_WAITS]
    cursor = CursorStore(db)
    assert cursor.pending_get("wiki", str(team.resolve())) == {doc}
    cursor.close()

    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        f"[1/1] {doc} -> 1 items",
        "new_events=0 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"]
    assert text(chat_files(team)[doc]) == text(chat_files(own)[doc])
    assert all(client.calls == [] for client in llm.clients)


@needs_git
def test_a_correction_reaches_the_team_wiki_on_the_next_sync(tmp_path, monkeypatch, capsys):
    """End to end: you correct a shared summary in your home wiki and the chat does
    not change. The next sync takes the correction into the team wiki (its own commit), without
    an LLM call; a second sync changes nothing."""
    from tests.wiki_helpers import commits, git
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file, copy = chat_files(own)[doc], chat_files(team)[doc]
    corrected = text(home_file).replace(*_CORRECTION)
    assert corrected != text(home_file)
    home_file.write_bytes(corrected.encode("utf-8"))
    git(own, "commit", "-q", "-am", "my correction")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    finish = [line for line in out if line.startswith("  finish: ")]
    assert finish == [_FINISH_QUIET, _synced(_FINISH_QUIET, 1).replace("committed=False",
                                                                       "committed=True")]
    assert text(copy) == corrected
    assert commits(team)[0] == ("spine: 0 new, 0 rewritten, 1 synced chats; 0 pages written; "
                                "0 topics, 1 candidates")
    before = commits(team), commits(own)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith("  finish: ")] == [_FINISH_QUIET, _synced(_FINISH_QUIET, 0)]
    assert (commits(team), commits(own)) == before
    assert all(client.calls == [] for client in llm.clients)


@needs_git
def test_regen_defaults_to_page_wiki(tmp_path, monkeypatch, capsys):
    """Without --sink, `spine wiki relabel` and `regen` mean the one wiki whose pages this
    instance builds: with a home wiki without pages, the other wiki, also when spine.toml names
    the home wiki first; the home wiki is left alone."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits
    db, doc, own, team, cfg = _two_wikis(tmp_path, own_pages=False)
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    log = EventLog(db)
    put_enrichment(db, log, doc, topics=("ai/other",))
    log.close()
    own_commits = commits(own)
    capsys.readouterr()
    assert main(["wiki", "relabel", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "relabel: relabeled=1 unchanged=0 skipped=0"
    assert 'topics: ["ai/other"]' in text(chat_files(team)[doc])
    assert 'topics: ["ai/topic-layer"]' in text(chat_files(own)[doc])
    assert runs(db)[0].details["wiki"]["sink"] == "team"
    assert main(["wiki", "regen", "--all", "--config", str(cfg)]) == 0
    assert runs(db)[0].details["wiki"]["sink"] == "team"
    assert commits(own) == own_commits


@needs_git
@pytest.mark.parametrize("team_first, names", [(False, "own, team"), (True, "team, own")])
def test_regen_several_page_wikis_needs_sink(tmp_path, capsys, team_first, names):
    """Several wikis whose pages this instance builds: without --sink, `spine wiki regen` and
    `relabel` name them (in spine.toml's order) and stop, rc 2, recorded as the run's error."""
    db = tmp_path / "k.db"
    _wiki_repo(tmp_path / "own"), _wiki_repo(tmp_path / "team")
    sinks = [_OWN, _TEAM]
    cfg = _wikis_toml(tmp_path, db, *(sinks[::-1] if team_first else sinks))
    error = f"wiki: several wikis build their pages here ({names}); name one with --sink"
    for argv in (["regen", "--all"], ["relabel"]):
        capsys.readouterr()
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(db)[0].details == {"error": error}


@needs_git
def test_cli_wiki_rewrite_is_the_home_wiki(tmp_path, monkeypatch, capsys):
    """`spine wiki rewrite` writes the home wiki's chat files, also when another wiki maintains
    the pages (and the home wiki does not); the other wiki is left alone."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits
    db, doc, own, team, cfg = _two_wikis(tmp_path, own_pages=False)
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    log = EventLog(db)
    put_enrichment(db, log, doc, topics=("ai/topic-layer",), title="Anew")
    log.close()
    team_file, team_commits = text(chat_files(team)[doc]), commits(team)
    capsys.readouterr()
    assert main(["wiki", "rewrite", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[:3] == [
        "--- rewrite ---", f"[1/1] {doc} -> rewritten",
        "rewrite: rewritten=1 unchanged=0 skipped=0 failed=0"]
    assert _title(chat_files(own)[doc]) == "Anew"
    assert text(chat_files(team)[doc]) == team_file and commits(team) == team_commits
    assert runs(db)[0].details["wiki"]["sink"] == "own"


@needs_git
def test_relabel_no_page_wiki(tmp_path, capsys):
    """No wiki whose pages this instance builds (pages = false; another maintainer; a wiki
    without a working copy or without settings yet; settings it cannot use): without --sink,
    `spine wiki relabel` and `regen` stop, rc 2; with --sink the named wiki's own refusal."""
    from spine.sink.wiki import NO_PAGES
    from tests.wiki_helpers import init_repo
    db = tmp_path / "k.db"
    _wiki_repo(tmp_path / "own", pages=False), _wiki_repo(tmp_path / "team", maintainer="Bea")
    init_repo(tmp_path / "bare")
    broken = init_repo(tmp_path / "broken") / "_meta"
    broken.mkdir()
    (broken / "wiki.toml").write_text("pages = [\n", encoding="utf-8")
    more = ''.join(f'[sinks.{name}]\nprovider = "wiki"\nrepo = "{name}"\n'
                   for name in ("missing", "bare", "broken"))
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM, more)
    error = (f"wiki: no wiki builds its pages here (none has pages = true and maintainer = "
             f"{_AUTHOR!r} in its _meta/wiki.toml)")
    for argv in (["relabel"], ["regen", "--all"]):
        capsys.readouterr()
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
        assert runs(db)[0].details == {"error": error}
    assert main(["wiki", "relabel", "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"wiki relabel: {NO_PAGES}"]


@needs_git
def test_relabel_and_regen_of_another_wiki(tmp_path, monkeypatch, capsys):
    """`spine wiki relabel --sink team` gives the team wiki's copy the labels of the chat's
    enrichment, the split of the team wiki kept (labels belong to each wiki), its author too;
    `regen --sink team` runs on the team wiki. The home wiki is not touched."""
    from spine.log import EventLog
    from spine.wiki.chatfile import rewrite_topics
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits, git
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    # The instance that maintains the team wiki split ai/topic-layer: the copy's label moved.
    copy = chat_files(team)[doc]
    copy.write_bytes(rewrite_topics(text(copy), ["ai/topic-layer/export"]).encode("utf-8"))
    git(team, "commit", "-q", "-am", "split ai/topic-layer")
    log = EventLog(db)
    put_enrichment(db, log, doc, topics=("ai/topic-layer", "ai/other"))
    log.close()
    own_commits = commits(own)
    capsys.readouterr()
    assert main(["wiki", "relabel", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "relabel: relabeled=1 unchanged=0 skipped=0"
    assert " chats_synced=0 " in out[1] and out[1].endswith(" committed=True")
    copied = text(copy)
    assert 'topics: ["ai/topic-layer/export", "ai/other"]' in copied
    assert copied.startswith(f"---\n{_AUTHOR_LINE}\n")
    assert runs(db)[0].details["wiki"]["sink"] == "team"
    assert main(["wiki", "regen", "--all", "--sink", "team", "--config", str(cfg)]) == 0
    record = runs(db)[0]
    assert (record.rc, record.details["wiki"]["sink"]) == (0, "team")
    assert commits(own) == own_commits
    assert 'topics: ["ai/topic-layer"]' in text(chat_files(own)[doc])
    assert all(client.calls == [] for client in llm.clients)


@needs_git
def test_shared_cursor_warning_only_for_a_shared_target(tmp_path, monkeypatch, capsys):
    """The cursor is keyed by (provider, namespace): two wikis on their own repos share nothing
    and get no warning; two hindsight sinks on one bank still do."""
    from spine import wiring
    from tests.fakes import FakeSink
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    write_wiki_settings(init_repo(tmp_path / "own"))
    write_wiki_settings(init_repo(tmp_path / "team"))
    bank = '[sinks.{}]\nprovider = "hindsight"\nhindsight = "mini"\nbank = "shared"\n'
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM, '[hindsight.mini]\nurl = "http://x"\n',
                      bank.format("first"), bank.format("second"))
    real_build = wiring.build_sink
    monkeypatch.setattr(wiring, "build_sink", lambda resolved, prepared: (
        real_build(resolved, prepared) if resolved.config.provider == "wiki"
        else FakeSink(namespace=resolved.config.bank)))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line] == [
        "  WARNING: sink 'second' targets the same hindsight/shared as 'first'; they share one "
        "cursor, so this run likely projects nothing for it (give it a distinct bank)"]


@needs_git
def test_a_chat_outside_the_team_tags_is_excluded_not_deferred(tmp_path, monkeypatch, capsys):
    """The team wiki's tags filter comes before the wait for the home wiki: a chat outside its
    tags is excluded (never on its retry list), also while the home wiki lacks it; a chat in
    its tags waits for the home wiki and is copied once the home wiki has it."""
    from spine.log import EventLog
    from spine.sink.cursor import CursorStore
    from tests.enrich_helpers import put_enrichment
    db, doc, own, team, cfg = _two_wikis(tmp_path, team_keys='tags = ["medical"]\n')
    log = EventLog(db)
    ingest_copy(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (lora,) = set(log.document_ids()) - {doc}
    put_enrichment(db, log, lora, tags=("medical",), topics=("medical/lora",))
    log.close()
    _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[2].endswith(" conversations=2 items=0 deferred=1 excluded=1 failed=0 unapproved=0")
    assert out[-1] == _HOME_WAITING
    cursor = CursorStore(db)
    assert cursor.pending_get("wiki", str(team.resolve())) == {lora}
    cursor.close()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(chat_files(own)) == {doc, lora} and set(chat_files(team)) == {lora}


@needs_git
def test_a_home_pull_conflict_defers_the_team_and_gives_rc_2(tmp_path, monkeypatch, capsys):
    """In a full sync: the home wiki's pull hits a conflict and is skipped (rc
    2); the team wiki still runs, and a new chat, which the home wiki has no file of, waits for
    it (deferred, with the warning) instead of being rendered from the SSOT."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import git, init_repo
    w = _ForgeWiki(tmp_path, monkeypatch, sinks='[sinks.team]\nprovider = "wiki"\n'
                                                'repo = "team"\n', wiki_keys="home = true\n")
    team = write_wiki_settings(init_repo(tmp_path / "team"))
    w.web_commit({"notes/plan.md": "plan\n"})
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert set(chat_files(team)) == {w.doc}
    log = EventLog(w.db)
    ingest_copy(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (lora,) = set(log.document_ids()) - {w.doc}
    put_enrichment(w.db, log, lora, topics=("ai/lora",))
    log.close()
    w.web_commit({"notes/plan.md": "forge\n"})
    (w.repo / "notes" / "plan.md").write_text("local\n", encoding="utf-8")
    git(w.repo, "commit", "-q", "-am", "my note")
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    error = (f"sink 'wiki': merging origin/main failed (conflict in notes/plan.md); resolve it "
             f"in {w.repo.resolve()} by hand")
    assert out[:4] == ["--- sink: wiki ---", error, "--- sink: team ---",
                       f"[1/1] {lora} -> 0 items"]
    assert out[4].endswith(" items=0 deferred=1 excluded=0 failed=0 unapproved=0")
    assert out[5:] == [_synced(_FINISH_QUIET, 0), _HOME_WAITING]
    sinks = runs(w.db)[0].details["sinks"]
    assert sinks["wiki"] == {"error": error} and sinks["team"]["n_deferred"] == 1
    assert set(chat_files(team)) == {w.doc} and set(chat_files(w.repo)) == {w.doc}


@needs_git
def test_delete_removes_the_chat_file_from_every_wiki(tmp_path, monkeypatch, capsys):
    """`spine delete` removes the chat file from every wiki, each with its commit. The team
    wiki is declared first, and the home wiki built after it is built as the home wiki (no
    home of its own carried over from the team wiki)."""
    from spine.wiki.chatfile import scan_chats
    from tests.wiki_helpers import commits
    db, doc, own, team, cfg = _two_wikis(tmp_path, team_first=True)
    assert main(["sync", "--config", str(cfg)]) == 0
    built = _capture_builds(monkeypatch)
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert "sinks: team, own" in capsys.readouterr().out.splitlines()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == ["  team: deleted", "  own: deleted"]
    for repo in (own, team):
        assert scan_chats(repo) == ([], [])
        assert commits(repo)[0] == "spine: delete 1 chat file(s)"
    assert built["own"].home is None and built["team"].home.resolve() == own.resolve()
    assert log_state(db, doc) == (0, True)


@needs_git
def test_delete_does_not_need_the_home_repo(tmp_path, monkeypatch, capsys):
    """Deleting never reads the home wiki: `spine delete --sink team` works while the home
    wiki's repo is gone."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    assert main(["sync", "--config", str(cfg)]) == 0
    remove_tree(own)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[-3:] == [
        "  team: deleted", "not touched: own — re-run without --sink to delete there too",
        f"re-run to finish: {doc}"]
    assert chat_files(team) == {} and log_state(db, doc) == (4, True)


@needs_git
def test_delete_with_sink_builds_only_the_sinks_it_targets(tmp_path, monkeypatch, capsys):
    """`spine delete --sink team` builds the team wiki alone. The sinks it names as not touched
    are known by their provider; a build would get the values of the sink built before it (the
    home wiki as `team`, copying from itself)."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    assert main(["sync", "--config", str(cfg)]) == 0
    built = _capture_builds(monkeypatch)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 2
    assert list(built) == ["team"]
    assert capsys.readouterr().out.splitlines()[-2] == (
        "not touched: own — re-run without --sink to delete there too")


@needs_git
def test_delete_publishes_only_from_the_wiki_with_a_forge(tmp_path, monkeypatch, capsys):
    """`spine delete` with the home wiki on a forge and a team wiki without one: only the wiki
    with the forge gets a Publisher and publishes its deletion; the team wiki deletes and commits
    locally."""
    from tests.wiki_helpers import commits, init_repo
    w = _ForgeWiki(tmp_path, monkeypatch, sinks='[sinks.team]\nprovider = "wiki"\n'
                                                'repo = "team"\n', wiki_keys="home = true\n")
    team = write_wiki_settings(init_repo(tmp_path / "team"))
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert list(chat_files(team)) == [w.doc]
    built = _capture_builds(monkeypatch)
    capsys.readouterr()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 0
    assert built["wiki"].publisher is not None and built["team"].publisher is None
    for repo in (w.repo, team):
        assert commits(repo)[0] == "spine: delete 1 chat file(s)"
    assert w.remote() == w.head()
    assert capsys.readouterr().out.splitlines()[-2:] == ["  team: deleted", "  wiki: deleted"]


@needs_git
def test_a_broken_or_missing_home_repo_names_the_home(tmp_path, monkeypatch, capsys):
    """Another wiki needs the home wiki's working copy: a repo check_repo refuses is
    `sink '<wiki>': the home wiki '<home>': <reason>`. rc 2 and never a traceback, before
    anything is written, in sync as in `spine wiki` and the approval commands of the other
    wiki."""
    from tests.wiki_helpers import commits, init_repo
    db, doc = _wiki_ssot(tmp_path)
    team = write_wiki_settings(init_repo(tmp_path / "team"))
    own = tmp_path / "own"
    _LLM(monkeypatch)
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM + 'approval = "manual"\n')
    capsys.readouterr()
    for make, reason in ((False, f"wiki repo {own} does not exist (run spine wiki init)"),
                         (True, f"wiki repo {own} is not a git work tree (git init or clone it "
                                f"first)")):
        if make:
            own.mkdir()
        assert main(["sync", "--config", str(cfg)]) == 2
        # No sink has a tags filter: the home wiki's tags left out are no warning of the sync.
        assert capsys.readouterr().out.splitlines() == [
            "--- sink: own ---", f"sink 'own': {reason}",
            "--- sink: team ---", f"sink 'team': the home wiki 'own': {reason}"]
        for argv in (["wiki", "relabel", "--sink", "team"], ["approvals", "--sink", "team"]):
            assert main([*argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [
                f"sink 'team': the home wiki 'own': {reason}"]
    assert commits(team) == ["spine: wiki settings"]
    assert sorted(team.iterdir()) == [team / ".git", team / "_meta"]


# --- a summary sink: a Hindsight bank that gets the home wiki's chat files (content = "summary") --

_SUMMARY_SINK = ('[hindsight.team]\nurl = "http://h"\n'
                 '[sinks.team]\nprovider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
                 'content = "summary"\n')


def _summary_setup(tmp_path, team_keys: str = "", *sinks: str):
    """BASE in a fresh SSOT, enriched on ai/topic-layer (which stays a candidate: no page, no
    LLM call), the fresh git repo `wiki` (the home wiki) and a spine.toml with the summary sink
    `team` (plus `team_keys` in its table) first, then the wiki, then `sinks`, and [enrich]:
    (db, doc, repo, cfg)."""
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"))
    cfg = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE
               + _SUMMARY_SINK + team_keys + WIKI + "".join(sinks)
               + enrich_block(tmp_path))
    return db, doc, repo, cfg


def _events(db, doc) -> list:
    from spine.log import EventLog
    log = EventLog(db)
    try:
        return log.events_for_document(doc)
    finally:
        log.close()


@needs_git
def test_sync_summary_sink_delivers_the_home_files_after_the_home_wiki(tmp_path, monkeypatch,
                                                                       capsys):
    """One sync with a summary sink listed before the home wiki: the home wiki runs first, and
    the summary sink sends the chat file it wrote in this run, without its front matter, as one
    document per chat (`<chat id>#summary`), with the summary's context, the chat's last turn
    and its tags."""
    from spine.sink.render import summary_context
    from spine.wiki.chatfile import chat_file_body
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "--- sink: wiki ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1, _FINISH_CANDIDATE,
        "--- sink: team ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1 + " synced=0"]
    assert list(runs(db)[0].details["sinks"]) == ["wiki", "team"]
    events = _events(db, doc)
    body = chat_file_body(text(chat_files(repo)[doc]))
    assert bank.posts == {"team": [{
        "content": body, "document_id": f"{doc}#summary",
        "context": summary_context(None, events[0].meta.get("title")),
        "timestamp": max(event.ts for event in events), "tags": ["ai"]}]}
    assert body.startswith("# ") and "content_fingerprint" not in body


@needs_git
def test_sync_summary_sink_waits_for_the_home_wiki(tmp_path, monkeypatch, capsys):
    """`spine sync --sink team` before the home wiki has the chat's file: the chat waits
    (deferred, on the retry list) and the run says what for (rc 0); nothing is sent. Once the
    home wiki ran, the next `--sink team` sends it from the retry list."""
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"[1/1] {doc} -> 0 items",
        "new_events=4 conversations=1 items=0 deferred=1 excluded=0 failed=0 unapproved=0 "
        "synced=0",
        _HOME_WAITING]
    assert bank.posts == {}
    assert main(["sync", "--sink", "wiki", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"[1/1] {doc} -> 1 items",
        "new_events=0 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0 "
        "synced=0"]
    assert [item["document_id"] for item in bank.posts["team"]] == [f"{doc}#summary"]


@needs_git
def test_summary_sink_without_a_home_repo_is_skipped(tmp_path, monkeypatch, capsys):
    """A summary sink needs the home wiki's working copy: a repo check_repo refuses is
    `sink '<sink>': the home wiki '<home>': <reason>`, rc 2 and never a traceback; the other
    sinks run."""
    db, doc, repo, cfg = _summary_setup(tmp_path, "", ONE_SINK)
    remove_tree(repo)
    bank = fake_bank(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    reason = f"wiki repo {repo} does not exist (run spine wiki init)"
    assert capsys.readouterr().out.splitlines() == [        # no filter: no tag warning
        "--- sink: wiki ---", f"sink 'wiki': {reason}",
        "--- sink: team ---", f"sink 'team': the home wiki 'wiki': {reason}",
        "--- sink: main ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1]
    assert list(bank.posts) == ["knowledge"]
    assert runs(db)[0].details["sinks"]["team"] == {
        "error": f"sink 'team': the home wiki 'wiki': {reason}"}


@needs_git
def test_delete_and_reject_remove_the_chats_documents_and_its_summary(tmp_path, monkeypatch,
                                                                      capsys):
    """`spine reject <id> --sink team` and `spine delete <id> --yes` each send one DELETE to the
    team bank per branch document of the chat and then one of its summary document, each id
    encoded: the transcripts a bank switched from content = "chat" still holds go too (here
    for reject; 404 counts as done, as for the delete after it)."""
    from urllib.parse import quote
    from spine.branches import enumerate_branches
    db, doc, repo, cfg = _summary_setup(tmp_path, 'approval = "manual"\n')
    bank = fake_bank(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert main(["approve", doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert list(bank.docs["team"]) == [f"{doc}#summary"]
    ids = [b.fork_doc_id for b in enumerate_branches(_events(db, doc))] + [f"{doc}#summary"]
    bank.docs["team"].update({document_id: "transcript" for document_id in ids[:-1]})
    urls = [f"http://h/v1/default/banks/team/documents/{quote(i, safe='')}" for i in ids]
    assert urls[-1].endswith("%23summary")
    capsys.readouterr()
    assert main(["reject", doc, "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [f"rejected {doc}: removed from team"]
    assert [u for method, u in bank.requests if method == "DELETE"] == urls
    assert bank.docs["team"] == {}
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert [u for method, u in bank.requests if method == "DELETE"] == urls * 2
    assert bank.deletes == {"team": ids * 2}
    assert chat_files(repo) == {} and log_state(db, doc) == (0, True)


# --- a summary sink syncs with the home wiki at the end of every run (synced=) ------------------

_TEAM_QUIET = "new_events=0 conversations=0 items=0 deferred=0 excluded=0 failed=0 unapproved=0"


def _team_lines(out: str) -> list[str]:
    """The lines a sync printed for the sink team (it runs after the home wiki)."""
    lines = out.splitlines()
    return lines[lines.index("--- sink: team ---") + 1:]


def _summary_url(doc: str) -> str:
    from urllib.parse import quote
    return f"http://h/v1/default/banks/team/documents/{quote(doc, safe='')}%23summary"


@needs_git
def test_sync_before_any_approval_is_quiet(tmp_path, monkeypatch, capsys):
    """approval = "manual" and nothing approved yet: the team bank does not exist (Hindsight
    creates it on its first retain), so its listing answers 404, which holds nothing: rc 0,
    ` synced=0`, no FINISH FAILED. The run record has n_synced (None for the wiki)."""
    db, doc, repo, cfg = _summary_setup(tmp_path, 'approval = "manual"\n')
    bank = fake_bank(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [
        f"[1/1] {doc} -> 0 items",
        "new_events=4 conversations=1 items=0 deferred=0 excluded=0 failed=0 unapproved=1 "
        "synced=0",
        "  1 conversation(s) await approval: spine approvals --sink team"]
    assert bank.posts == {}
    assert bank.requests == [("GET", "http://h/v1/default/banks/team/documents?limit=100&offset=0")]
    sinks = runs(db)[0].details["sinks"]
    assert (sinks["team"]["n_synced"], sinks["wiki"]["n_synced"]) == (0, None)


@needs_git
def test_a_correction_in_the_home_wiki_replaces_the_summary_document(tmp_path, monkeypatch,
                                                                     capsys):
    """You correct the summary in your home wiki and the chat does not change: the next sync sends
    the summary document again, with the corrected body, once (` synced=1`); a third sync sends
    nothing (` synced=0`)."""
    from spine.wiki.chatfile import chat_file_body
    from tests.wiki_helpers import git
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file = chat_files(repo)[doc]
    corrected = text(home_file).replace(*_CORRECTION)
    assert corrected != text(home_file)
    home_file.write_bytes(corrected.encode("utf-8"))
    git(repo, "commit", "-q", "-am", "my correction")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [
        f"[1/1] {doc} -> 1 items sent again", _TEAM_QUIET + " synced=1"]
    first, second = bank.posts["team"]
    assert second == first | {"content": chat_file_body(corrected)}
    assert _CORRECTION[1] in second["content"]
    assert runs(db)[0].details["sinks"]["team"]["n_synced"] == 1
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [_TEAM_QUIET + " synced=0"]
    assert len(bank.posts["team"]) == 2


@needs_git
def test_sync_delivered_does_not_resend_a_crlf_home_file(tmp_path, monkeypatch, capsys):
    """The home chat file rewritten with CRLF line ends and blank lines at its end, its lines
    as they were: the body sent is normalised, so its hash is the bank's and the next two syncs
    send nothing and read no document. A correction in that CRLF file is sent: it was compared."""
    from spine.wiki.chatfile import chat_file_body
    from tests.wiki_helpers import git
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file = chat_files(repo)[doc]
    crlf = text(home_file).replace("\n", "\r\n") + "\r\n\r\n"
    home_file.write_bytes(crlf.encode("utf-8"))
    git(repo, "commit", "-q", "-am", "CRLF")
    for _ in range(2):
        assert main(["sync", "--config", str(cfg)]) == 0
    assert len(bank.posts["team"]) == 1
    assert ("GET", _summary_url(doc)) not in bank.requests
    home_file.write_bytes(crlf.replace(*_CORRECTION).encode("utf-8"))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [
        f"[1/1] {doc} -> 1 items sent again", _TEAM_QUIET + " synced=1"]
    assert bank.posts["team"][-1]["content"] == chat_file_body(crlf.replace(*_CORRECTION))


@needs_git
def test_sync_delivered_without_a_hash_compares_the_text(tmp_path, monkeypatch, capsys):
    """A bank that lists no content_hash: the summary sink reads the document's original_text
    and compares it, so an unchanged summary costs one GET per run and no POST; a correction is
    sent."""
    from tests.wiki_helpers import git
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)
    bank.hashes = False
    assert main(["sync", "--config", str(cfg)]) == 0
    seen = len(bank.requests)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [_TEAM_QUIET + " synced=0"]
    assert bank.requests[seen:] == [
        ("GET", "http://h/v1/default/banks/team/documents?limit=100&offset=0"),
        ("GET", _summary_url(doc))]
    home_file = chat_files(repo)[doc]
    home_file.write_bytes(text(home_file).replace(*_CORRECTION).encode("utf-8"))
    git(repo, "commit", "-q", "-am", "my correction")
    assert main(["sync", "--config", str(cfg)]) == 0
    assert _team_lines(capsys.readouterr().out) == [
        f"[1/1] {doc} -> 1 items sent again", _TEAM_QUIET + " synced=1"]
    assert len(bank.posts["team"]) == 2


@needs_git
def test_a_failing_listing_is_finish_failed(tmp_path, monkeypatch, capsys):
    """The bank's listing fails (HTTP 500): this run's delivery stays, and the summary sink ends
    in one FINISH FAILED line and rc 2, never a traceback."""
    import io
    import urllib.error
    from spine.sink import hindsight
    db, doc, repo, cfg = _summary_setup(tmp_path)
    bank = fake_bank(monkeypatch)

    def failing_listing(req, timeout):
        if req.get_method() == "GET" and "/documents?" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 500, "err", {}, io.BytesIO(b"boom"))
        return bank.urlopen(req, timeout)

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", failing_listing)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    error = "cannot sync from the home wiki: cannot list the bank's documents: HTTP 500"
    assert _team_lines(capsys.readouterr().out) == [
        f"[1/1] {doc} -> 1 items", _SUMMARY_1 + " synced=0", f"  FINISH FAILED: {error}"]
    assert [item["document_id"] for item in bank.posts["team"]] == [f"{doc}#summary"]
    assert runs(db)[0].details["sinks"]["team"]["finish_error"] == error


# --- spine wiki edit ---------------------------------------------------------------------------

_GROW = FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md"     # BASE, grown
_BODY = "# Korrigiert\n\nÄnderung über ein Textfeld: Größe und Maß\n"


def _edit_setup(tmp_path, *, synced: bool = True, top: str = AUTHOR_LINE):
    """An SSOT with BASE enriched, a home wiki (the only wiki, without pages, so no LLM call)
    and, with `synced`, BASE's chat file written into it by a sync: (db, doc, repo, cfg). The
    sync needs [enrich]; `spine wiki edit` does not (test_wiki_edit_needs_no_enrich). `top`:
    the top-level keys of the config (by default the author a wiki needs)."""
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = write_wiki_settings(init_repo(tmp_path / "wiki"), pages=False)
    cfg = toml(tmp_path, f'db = "{db}"\n' + top + WIKI + enrich_block(tmp_path))
    if synced:
        assert main(["sync", "--config", str(cfg)]) == 0
    return db, doc, repo, cfg


def _edit(cfg, doc, *flags) -> int:
    return main(["wiki", "edit", doc, *flags, "--config", str(cfg)])


@needs_git
def test_wiki_edit_replaces_body(tmp_path, capsys):
    """The chat file of the home wiki gets the new body (umlauts as written), its front matter
    stays byte for byte, and it is committed at once, alone; the matching --fingerprint lets it
    through. The run is recorded as the run's "wiki"."""
    from spine.wiki.chatfile import read_front_matter
    from tests.wiki_helpers import commits, committed_files, git
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    name = path.relative_to(repo).as_posix()
    before = text(path)
    front = before[:before.index("\n---\n") + len("\n---\n")]
    n_commits = len(commits(repo))
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    capsys.readouterr()
    fingerprint = read_front_matter(before)["content_fingerprint"]
    assert _edit(cfg, doc, "--fingerprint", fingerprint, "--file", str(body)) == 0
    assert capsys.readouterr().out == f"wiki edit: {path} written\n"
    assert text(path) == front + "\n" + _BODY
    assert commits(repo)[0] == f"spine: edit {name}"
    assert len(commits(repo)) == n_commits + 1
    assert committed_files(repo) == [name]
    assert git(repo, "show", f"HEAD:{name}").stdout == front + "\n" + _BODY
    assert git(repo, "status", "--porcelain").stdout == ""
    r = runs(db)[0]
    assert (r.command, r.rc) == ("wiki", 0)
    assert r.details["wiki"] == {"action": "edit", "sink": "wiki", "document_id": doc,
                                 "result": "written"}


_AUTHOR_KEYS = 'author = "Jörg Müller"\nauthor_email = "joerg@example.org"\n'


@needs_git
@pytest.mark.parametrize("top, author", [
    (_AUTHOR_KEYS, ("Jörg Müller", "joerg@example.org")),
    ('author = "Jörg Müller"\n', ("Jörg Müller", "spine-test@example.invalid"))])
def test_the_run_and_the_edit_commit_name_the_configured_author(tmp_path, capsys, top, author):
    """spine.toml's author and author_email are the author of the run's commit and of `spine
    wiki edit`'s (without author_email: git's own email); the committer stays the machine's git
    identity. A wiki always has an author (config.author_missing)."""
    from tests.wiki_helpers import MACHINE, idents
    db, doc, repo, cfg = _edit_setup(tmp_path, top=top)
    assert idents(repo) == (*author, *MACHINE)                     # the run's commit
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    assert _edit(cfg, doc, "--file", str(body)) == 0
    assert idents(repo) == (*author, *MACHINE)


def _stdin(data: bytes):
    """A stdin whose bytes are `data` and whose locale encoding is not UTF-8 (as on Windows):
    reading its text would garble the umlauts; `wiki edit -` reads its bytes as UTF-8."""
    import io
    return io.TextIOWrapper(io.BytesIO(data), encoding="cp1252")


@needs_git
def test_wiki_edit_from_stdin(tmp_path, monkeypatch, capsys):
    import sys
    db, doc, repo, cfg = _edit_setup(tmp_path)
    monkeypatch.setattr(sys, "stdin", _stdin(_BODY.encode("utf-8")))
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", "-") == 0
    path = chat_files(repo)[doc]
    assert capsys.readouterr().out == f"wiki edit: {path} written\n"
    assert text(path).endswith("---\n\n" + _BODY)


@needs_git
def test_wiki_edit_drops_a_byte_order_mark(tmp_path, monkeypatch, capsys):
    """A BOM (Windows Notepad writes one) is no part of the body, from a file or from stdin."""
    import sys
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    body = tmp_path / "body.md"
    body.write_bytes(b"\xef\xbb\xbf" + _BODY.encode("utf-8"))
    assert _edit(cfg, doc, "--file", str(body)) == 0
    assert text(path).endswith("---\n\n" + _BODY)
    other = _BODY.replace("Korrigiert", "Nochmal")
    monkeypatch.setattr(sys, "stdin", _stdin(b"\xef\xbb\xbf" + other.encode("utf-8")))
    assert _edit(cfg, doc, "--file", "-") == 0
    assert text(path).endswith("---\n\n" + other)


@needs_git
def test_wiki_edit_stdin_that_is_no_utf8_is_rc2(tmp_path, monkeypatch, capsys):
    import sys
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before = text(path)
    monkeypatch.setattr(sys, "stdin", _stdin("Größe".encode("latin-1")))
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", "-") == 2
    assert capsys.readouterr().out.startswith("wiki edit: cannot read -: ")
    assert text(path) == before


@needs_git
def test_wiki_edit_unchanged(tmp_path, capsys):
    """The body the file has already (here with CRLF and blank lines around it): rc 0,
    `unchanged`, the file not written again, no commit."""
    from spine.wiki.chatfile import chat_file_body
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before, mtime = text(path), path.stat().st_mtime_ns
    body = tmp_path / "body.md"
    body.write_bytes(("\r\n" + chat_file_body(before).replace("\n", "\r\n") + "\r\n")
                     .encode("utf-8"))
    capsys.readouterr()
    n_commits = len(commits(repo))
    assert _edit(cfg, doc, "--file", str(body)) == 0
    assert capsys.readouterr().out == f"wiki edit: {path} unchanged\n"
    assert text(path) == before and path.stat().st_mtime_ns == mtime
    assert runs(db)[0].details["wiki"]["result"] == "unchanged"
    assert len(commits(repo)) == n_commits                # nothing to commit, no commit


@needs_git
def test_wiki_edit_commits_nothing_else(tmp_path, capsys):
    """What the user staged (topics.toml) or left untracked (notes/) stays as it is and out of
    the edit's commit."""
    from tests.wiki_helpers import committed_files, git
    db, doc, repo, cfg = _edit_setup(tmp_path)
    name = chat_files(repo)[doc].relative_to(repo).as_posix()
    (repo / "_meta").mkdir(exist_ok=True)
    (repo / "_meta" / "topics.toml").write_text("# mine\n", encoding="utf-8")
    git(repo, "add", "_meta/topics.toml")
    (repo / "notes").mkdir()
    (repo / "notes" / "mine.md").write_text("mine\n", encoding="utf-8")
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    assert _edit(cfg, doc, "--file", str(body)) == 0
    assert committed_files(repo) == [name]
    assert git(repo, "status", "--porcelain").stdout.splitlines() == [
        "A  _meta/topics.toml", "?? notes/"]


@needs_git
def test_wiki_edit_that_cannot_be_committed_is_rc2(tmp_path, monkeypatch, capsys):
    """The file is written, but git refuses the commit (here a hook; as well a missing
    committer identity): rc 2 with the coded `wiki.edit.not_committed`; the edit stays in the
    working copy (the next run commits it) and the run's "wiki" says it was written."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'no commit today' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    n_commits = len(commits(repo))
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(body)) == 2
    error = (f"wiki edit: {path} saved, but not committed (the next run commits it): "
             f"git commit failed: no commit today")
    assert_said(capsys.readouterr().out, "wiki.edit.not_committed", error)
    assert text(path).endswith("---\n\n" + _BODY)
    assert len(commits(repo)) == n_commits
    r = runs(db)[0]
    assert r.rc == 2 and r.details["error"] == error
    assert r.details["wiki"] == {"action": "edit", "sink": "wiki", "document_id": doc,
                                 "result": "written"}
    # Saved again with the same text: `unchanged`, and still refused while git refuses.
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert_said(capsys.readouterr().out, "wiki.edit.not_committed", error)
    # Once git takes commits again, the same text unchanged gets the commit it missed.
    hook.unlink()
    assert _edit(cfg, doc, "--file", str(body)) == 0
    assert capsys.readouterr().out.endswith(f"wiki edit: {path} unchanged\n")
    name = path.relative_to(repo).as_posix()
    assert commits(repo)[0] == f"spine: edit {name}"
    assert len(commits(repo)) == n_commits + 1
    assert runs(db)[0].details["wiki"]["result"] == "unchanged"


@needs_git
def test_wiki_edit_checks_the_repo_first(tmp_path, monkeypatch, capsys):
    """A home wiki that is no git work tree of its own (here a plain folder inside another one,
    whose repo the commit would land in) or is missing: rc 2, nothing written or committed; a
    missing one says its code (`wiki.no_working_copy`)."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import commits, init_repo
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before = text(path)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    remove_tree(repo / ".git")
    outer = init_repo(tmp_path)
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(body)) == 2
    out = capsys.readouterr().out
    assert out.startswith(f"wiki edit: wiki repo {repo} is not the top of a git work tree")
    assert text(path) == before
    assert commits(outer) == []
    remove_tree(repo)
    monkeypatch.setenv(MESSAGES_ENV, "json")
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert_said(capsys.readouterr().out, "wiki.no_working_copy",
                f"wiki edit: wiki repo {repo} does not exist (run spine wiki init)")


@needs_git
def test_wiki_edit_refuses_a_chats_folder_in_another_letter_case(tmp_path, monkeypatch,
                                                                 capsys):
    """On a case-insensitive file system a `Chats/` still shows the chat file, but git would
    commit nothing of it: rc 2 with the coded `wiki.case`, the file not written."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]                       # chats/<year>/<file>.md
    (repo / "chats").rename(repo / "chats-renamed")
    (repo / "chats-renamed").rename(repo / "Chats")
    if not path.exists():
        pytest.skip("the file system is case-sensitive")
    before = text(path)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    monkeypatch.setenv(MESSAGES_ENV, "json")
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert_said(capsys.readouterr().out, "wiki.case",
                "wiki edit: 'Chats' differs from 'chats' only in case; rename it")
    assert text(path) == before


@needs_git
def test_wiki_edit_fingerprint_mismatch(tmp_path, capsys):
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before = text(path)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    capsys.readouterr()
    assert _edit(cfg, doc, "--fingerprint", "deadbeef", "--file", str(body)) == 2
    assert capsys.readouterr().out == (
        f"wiki edit: {doc}: the chat changed since; its summary was written anew, reload it\n")
    assert text(path) == before
    assert runs(db)[0].rc == 2


@needs_git
def test_wiki_edit_older_state(tmp_path, capsys):
    """The chat grew after the run: the home wiki's file is of an older state, rc 2, nothing
    written."""
    from spine.log import EventLog
    db, doc, repo, cfg = _edit_setup(tmp_path)
    log = EventLog(db)
    try:
        ingest_copy(_GROW, source="perplexity", log=log, now="2026-06-07T00:00:00+00:00")
    finally:
        log.close()
    path = chat_files(repo)[doc]
    before = text(path)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert capsys.readouterr().out == (
        f"wiki edit: {doc}: the home wiki's chat file is of an older state of the chat\n")
    assert text(path) == before


@needs_git
def test_wiki_edit_no_file_yet(tmp_path, capsys):
    db, doc, repo, cfg = _edit_setup(tmp_path, synced=False)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert capsys.readouterr().out == f"wiki edit: {doc}: no chat file in the home wiki yet\n"
    assert chat_files(repo) == {}


@needs_git
def test_wiki_edit_unknown_chat(tmp_path, capsys):
    db, doc, repo, cfg = _edit_setup(tmp_path, synced=False)
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    assert _edit(cfg, "perplexity:nope", "--file", str(body)) == 2
    assert capsys.readouterr().out == "wiki edit: unknown document: perplexity:nope\n"


@needs_git
def test_wiki_edit_empty_body(tmp_path, capsys):
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before = text(path)
    body = tmp_path / "body.md"
    body.write_text(" \r\n\n ", encoding="utf-8")
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(body)) == 2
    assert capsys.readouterr().out == f"wiki edit: {doc}: empty body\n"
    assert text(path) == before


@needs_git
def test_wiki_edit_unreadable_file_is_rc2(tmp_path, capsys):
    db, doc, repo, cfg = _edit_setup(tmp_path)
    path = chat_files(repo)[doc]
    before = text(path)
    missing = tmp_path / "missing.md"
    capsys.readouterr()
    assert _edit(cfg, doc, "--file", str(missing)) == 2
    assert capsys.readouterr().out.startswith(f"wiki edit: cannot read {missing}: ")
    assert text(path) == before


@needs_git
def test_wiki_edit_needs_no_enrich(tmp_path, capsys):
    """A config without [enrich] (the chat file written by another config): edit works."""
    db, doc, repo, cfg = _edit_setup(tmp_path)
    plain = toml(tmp_path, f'db = "{db}"\n' + AUTHOR_LINE + WIKI, name="plain.toml")
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")
    capsys.readouterr()
    assert _edit(plain, doc, "--file", str(body)) == 0
    assert text(chat_files(repo)[doc]).endswith("---\n\n" + _BODY)


def test_wiki_edit_without_a_home_wiki_is_rc2(tmp_path, capsys):
    cfg = toml(tmp_path, f'db = "{tmp_path / "w.db"}"\n' + ONE_SINK)
    assert _edit(cfg, "perplexity:x", "--file", "-") == 2
    assert capsys.readouterr().out == "wiki: no home wiki in spine.toml\n"


@needs_git
def test_the_refusals_of_wiki_edit_say_their_codes(tmp_path, monkeypatch, capsys):
    """With SPINE_MESSAGES=json (the app) each refusal of `spine wiki edit` follows the JSON line
    of its code: the line as it was (the tests above)."""
    import os
    import sys
    from contextlib import closing
    from spine import cli
    from spine.log import EventLog
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    monkeypatch.setenv(MESSAGES_ENV, "json")
    body = tmp_path / "body.md"
    body.write_text(_BODY, encoding="utf-8")

    def said(cfg, doc, *flags: str) -> str:
        capsys.readouterr()
        assert _edit(cfg, doc, *flags) == 2
        return capsys.readouterr().out

    def line_of(out: str, start: str) -> str:
        [line] = [line for line in out.splitlines() if line.startswith(start)]
        return line

    no_home = toml(tmp_path, f'db = "{tmp_path / "w.db"}"\n' + ONE_SINK, name="bank.toml")
    assert_said(said(no_home, "perplexity:x", "--file", "-"), "wiki.edit.no_home",
                "wiki: no home wiki in spine.toml")
    unsynced = tmp_path / "unsynced"
    unsynced.mkdir()
    _, doc, _, cfg = _edit_setup(unsynced, synced=False)
    assert_said(said(cfg, doc, "--file", str(body)), "chat_file.missing",
                f"wiki edit: {doc}: no chat file in the home wiki yet")
    db, doc, repo, cfg = _edit_setup(tmp_path)
    assert_said(said(cfg, "perplexity:nope", "--file", str(body)), "chat.unknown",
                "wiki edit: unknown document: perplexity:nope")
    assert_said(said(cfg, doc, "--fingerprint", "deadbeef", "--file", str(body)),
                "wiki.edit.changed",
                f"wiki edit: {doc}: the chat changed since; its summary was written anew, "
                f"reload it")
    empty = tmp_path / "empty.md"
    empty.write_text(" \n", encoding="utf-8")
    assert_said(said(cfg, doc, "--file", str(empty)), "wiki.edit.empty_body",
                f"wiki edit: {doc}: empty body")
    missing = tmp_path / "missing.md"
    out = said(cfg, doc, "--file", str(missing))
    assert_said(out, "wiki.edit.unreadable", line_of(out, f"wiki edit: cannot read {missing}: "))

    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cli, "write_file", refuse)
    out = said(cfg, doc, "--file", str(body))
    assert_said(out, "wiki.edit.not_written", line_of(out, "wiki edit: cannot write "))
    monkeypatch.undo()
    monkeypatch.setenv(MESSAGES_ENV, "json")
    path = chat_files(repo)[doc]
    if sys.platform != "win32" and os.geteuid() != 0:       # a file its owner cannot read
        path.chmod(0)
        try:
            out = said(cfg, doc, "--file", str(body))
        finally:
            path.chmod(0o644)
        assert_said(out, "chat_file.unreadable",
                    line_of(out, f"wiki edit: {doc}: the home wiki's chat file cannot be read ("))
    with closing(EventLog(db)) as log:
        ingest_copy(_GROW, source="perplexity", log=log, now="2026-06-07T00:00:00+00:00")
    assert_said(said(cfg, doc, "--file", str(body)), "chat_file.stale",
                f"wiki edit: {doc}: the home wiki's chat file is of an older state of the chat")
    with closing(EventLog(db)) as log:
        log.mark_deleted(doc, [], "2026-06-08T00:00:00+00:00")
    assert_said(said(cfg, doc, "--file", str(body)), "chat.deleted",
                f"wiki edit: {doc} is deleted")


@needs_git
def test_the_home_wiki_s_refusal_says_its_code(tmp_path, monkeypatch, capsys):
    """With SPINE_MESSAGES=json (the app) the refusal of the home wiki another wiki copies from
    has a code of its own (it names the home wiki), in sync and in the approval commands."""
    from spine.messages import MESSAGES_ENV
    from tests.cli_helpers import assert_said
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    write_wiki_settings(init_repo(tmp_path / "team"))
    own = tmp_path / "own"
    _LLM(monkeypatch)
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM + 'approval = "manual"\n')
    monkeypatch.setenv(MESSAGES_ENV, "json")
    for make, code, reason in (
            (False, "sink.home.no_working_copy",
             f"wiki repo {own} does not exist (run spine wiki init)"),
            (True, "sink.home.unusable",
             f"wiki repo {own} is not a git work tree (git init or clone it first)")):
        if make:
            own.mkdir()
        for argv in (["sync"], ["approvals", "--sink", "team"]):
            capsys.readouterr()
            assert main([*argv, "--config", str(cfg)]) == 2
            assert_said(capsys.readouterr().out, code,
                        f"sink 'team': the home wiki 'own': {reason}")


def test_wiki_edit_has_no_sink_flag(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["wiki", "edit", "perplexity:x", "--sink", "team", "--file", "f"])
    assert exc.value.code == 2
    assert "unrecognized arguments: --sink team" in capsys.readouterr().err
