"""spine_app.queries.overview: what the overview reads through the core's classes, from an SSOT
the real CLI wrote. None of it needs Flask."""
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

import pytest

from spine.cli import DEFAULT_DB, main
from spine.enrich.runner import EnrichSummary
from spine.log import EventLog
from spine.runlog import RunLog
from spine.sink.runner import SyncSummary
from spine_app.instance import open_instance
from spine_app.queries.overview import Overview, SinkInfo, SinkRunInfo, read_overview

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
TODAY = date(2026, 11, 14)


def _config(tmp_path: Path, text: str) -> Path:
    cfg = tmp_path / "spine.toml"
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _ingested(tmp_path: Path) -> Path:
    """A spine.toml whose spine.db holds the claude_code fixture, ingested by the CLI."""
    cfg = _config(tmp_path, f'db = "spine.db"\n'
                            f'[[knowledge]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n')
    assert main(["ingest", "--config", str(cfg)]) == 0
    return cfg


def _tables(db: Path) -> set[str]:
    with closing(sqlite3.connect(db)) as con:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_overview_counts_chats_and_last_run(tmp_path):
    cfg = _ingested(tmp_path)
    with closing(EventLog(tmp_path / "spine.db")) as log:
        n_chats = len(log.document_overview())
    ov = read_overview(cfg, today=TODAY)
    assert ov.config_error is None and ov.db_error is None and not ov.db_missing
    assert ov.db_path == tmp_path / "spine.db"
    assert ov.chats_total == n_chats > 0
    assert ov.last_run.command == "ingest"
    assert ov.last_run.state == "ok"
    assert ov.last_run.error is None and ov.last_run.n_warnings == 0


def test_overview_this_week_window(tmp_path):
    cfg = _ingested(tmp_path)
    with closing(EventLog(tmp_path / "spine.db")) as log:
        newest = date.fromisoformat(log.document_overview()[0].last_ts[:10])
    assert read_overview(cfg, today=newest).chats_this_week >= 1
    assert read_overview(cfg, today=newest + timedelta(days=30)).chats_this_week == 0


def test_fresh_instance_has_no_db_and_creates_none(tmp_path):
    inst = open_instance(None, home=tmp_path / "inst")      # its spine.toml is MINIMAL_CONFIG
    ov = read_overview(inst.config_path, today=TODAY)
    assert ov.db_missing is True
    assert ov.db_path == inst.home / "spine.db"
    assert ov.chats_total == 0 and ov.last_run is None and ov.db_error is None
    assert not (inst.home / "spine.db").exists()


def test_without_db_the_cores_default_is_used(tmp_path):
    ov = read_overview(_config(tmp_path, ""), today=TODAY)
    assert ov.db_path == tmp_path / DEFAULT_DB
    assert ov.db_missing is True
    assert not (tmp_path / "knowledge").exists()


def test_corrupt_db_reports_error(tmp_path):
    cfg = _config(tmp_path, f'db = "spine.db"\n'
                            f'[[knowledge]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n')
    (tmp_path / "spine.db").write_bytes(b"not a database")
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error and not ov.db_missing
    assert ov.chats_total == 0 and ov.last_run is None
    assert len(ov.sources) == 1
    assert (tmp_path / "spine.db").read_bytes() == b"not a database"


def test_overview_leaves_the_db_unchanged(tmp_path):
    cfg = _ingested(tmp_path)
    db = tmp_path / "spine.db"
    tables = _tables(db)
    before = db.read_bytes()
    assert read_overview(cfg, today=TODAY).chats_total > 0
    assert db.read_bytes() == before
    assert _tables(db) == tables


def test_empty_db_file_counts_as_an_empty_database_and_stays_empty(tmp_path):
    # SQLite reads an empty file as a database without tables: no chats, no run, no error.
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    (tmp_path / "spine.db").write_bytes(b"")
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error is None and not ov.db_missing
    assert ov.chats_total == 0 and ov.last_run is None
    assert (tmp_path / "spine.db").stat().st_size == 0


def test_db_from_before_the_run_log_counts_chats_without_a_last_run(tmp_path):
    cfg = _ingested(tmp_path)
    db = tmp_path / "spine.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute("DROP TABLE runs")
        con.commit()
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error is None and ov.chats_total > 0 and ov.last_run is None
    assert "runs" not in _tables(db)


def test_malformed_stored_json_reports_error(tmp_path):
    cfg = _ingested(tmp_path)
    db = tmp_path / "spine.db"
    with closing(sqlite3.connect(db)) as con:
        con.execute("UPDATE runs SET details = '{not json'")
        con.commit()
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error.startswith("malformed data in the database: ")
    assert ov.chats_total == 0 and ov.last_run is None and not ov.db_missing
    assert len(ov.sources) == 1


def _last_run_with(tmp_path: Path, details) -> Path:
    """A spine.toml whose spine.db (no chats) has one finished `run` with `details`."""
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    db = tmp_path / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 2, details)
    return cfg


def test_last_run_carries_enrich_and_sink_counts(tmp_path):
    own = SyncSummary(n_conversations=9, n_failed=1, n_deferred=2, n_excluded=1,
                      n_unapproved=1, failed=[("claude-code:x", "boom")])
    wiki = SyncSummary(n_conversations=1, n_synced=2, finish_error="cannot push")
    cfg = _last_run_with(tmp_path, {
        "enrich": asdict(EnrichSummary(n_total=10, n_enriched=3, n_left=7)),
        "sinks": {"own": asdict(own), "wiki": asdict(wiki), "gone": {"error": "no bank"}}})
    run = read_overview(cfg, today=TODAY).last_run
    assert run.enriched == 3 and run.left == 7
    # delivered: the chats sent, not the deferred, excluded, unapproved or failed ones; the
    # correction pass's chats (n_synced) were sent as well
    # The run's unapproved chats are left out (the sinks show the open approvals instead).
    assert run.sinks == (
        SinkRunInfo(name="own", delivered=4, waiting=2, failed=1, error=None),
        SinkRunInfo(name="wiki", delivered=3, waiting=0, failed=0, error="cannot push"),
        SinkRunInfo(name="gone", delivered=0, waiting=0, failed=0, error="no bank"))


def test_last_run_skips_backups_decisions_and_delete_previews(tmp_path):
    """A backup, a successful approval decision (approve, reject: the page "Freigaben" shows its
    outcome) and the preview of a deletion (rc 2: it asks for --yes) are not the run the
    overview is about; the run before them is the last run. A real deletion is shown."""
    cfg = _last_run_with(tmp_path, {})
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        for command, rc, details in [
                ("delete", 0, {"delete": {"chats": []}}),
                ("backup", 0, {"backup": {"out": "x.db", "chats": 0, "events": 0}}),
                ("approve", 0, {"approve": {"sink": "team", "document_ids": ["a"]}}),
                ("reject", 0, {"reject": {"sink": "team", "document_ids": ["a"],
                                          "failed": []}}),
                *[("delete", 2, {"delete": {"document_ids": ["a"], "preview": True}})] * 25]:
            run_id = runs.start(command, "2026-11-14T09:00:00+00:00")
            runs.finish(run_id, "2026-11-14T09:00:01+00:00", rc, details)
    run = read_overview(cfg, today=TODAY).last_run
    assert run.command == "delete" and run.state == "ok"
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        runs._con.execute("DELETE FROM runs WHERE command = 'delete' AND rc = 0")
        runs._con.commit()
    assert read_overview(cfg, today=TODAY).last_run.command == "run"


@pytest.mark.parametrize("command", ["approve", "reject"])
def test_last_run_shows_a_failed_decision(tmp_path, command):
    """A decision that failed (a reject whose removal from the bank failed: the chat stays in
    it) is the last run, so it does not pass unnoticed."""
    cfg = _last_run_with(tmp_path, {})
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        run_id = runs.start(command, "2026-11-14T09:00:00+00:00")
        runs.finish(run_id, "2026-11-14T09:00:01+00:00", 2,
                    {command: {"sink": "team", "document_ids": ["a"], "failed": ["a"]}})
    run = read_overview(cfg, today=TODAY).last_run
    assert (run.command, run.rc) == (command, 2)


def test_only_skipped_runs_is_no_last_run(tmp_path):
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    db = tmp_path / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        runs.finish(runs.start("backup", "2026-11-14T09:00:00+00:00"),
                    "2026-11-14T09:00:01+00:00", 0, {})
    assert read_overview(cfg, today=TODAY).last_run is None


def test_older_run_without_enrich_and_sinks(tmp_path):
    run = read_overview(_last_run_with(tmp_path, {}), today=TODAY).last_run
    assert run.enriched is None and run.left is None and run.sinks == ()


@pytest.mark.parametrize("details", [
    {"enrich": "x", "sinks": ["own"]},
    {"enrich": {"n_enriched": "3", "n_left": None}, "sinks": {"own": 5, "b": None}},
    ["not", "a", "dict"],
])
def test_malformed_run_details_count_as_absent(tmp_path, details):
    ov = read_overview(_last_run_with(tmp_path, details), today=TODAY)
    assert ov.db_error is None
    run = ov.last_run
    assert run.enriched is None and run.left is None and run.sinks == ()
    assert run.error is None and run.n_warnings == 0


def test_malformed_sink_counts_count_as_zero(tmp_path):
    cfg = _last_run_with(tmp_path, {"sinks": {"own": {"n_conversations": "9", "n_failed": True,
                                                      "n_deferred": 2, "error": 5}}})
    run = read_overview(cfg, today=TODAY).last_run
    assert run.sinks == (SinkRunInfo(name="own", delivered=0, waiting=2, failed=0, error=None),)


def test_rejected_config_shows_core_message(tmp_path):
    cfg = _config(tmp_path, '[[sink]]\nname = "x"\nprovider = "hindsight"\naproval = "auto"\n')
    ov = read_overview(cfg, today=TODAY)
    assert "unknown key(s): aproval" in ov.config_error
    assert ov == Overview(config_error=ov.config_error)


def test_config_that_is_not_utf8_shows_a_message(tmp_path):
    cfg = tmp_path / "spine.toml"
    cfg.write_bytes(b'db = "\xc4.db"\n')
    assert read_overview(cfg, today=TODAY) == Overview(config_error=f"{cfg} is not UTF-8 text")


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs a file its user cannot read")
def test_unreadable_config_shows_a_message(tmp_path):
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    cfg.chmod(0)
    try:
        ov = read_overview(cfg, today=TODAY)
    finally:
        cfg.chmod(0o600)
    assert ov == Overview(config_error=f"cannot read {cfg}: Permission denied")


def test_topics_counts_page_data_of_the_wiki_that_maintains_pages(tmp_path):
    cfg = _config(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n')
    today = TODAY
    assert read_overview(cfg, today=today).topics is None        # no _meta/pages/ yet
    pages = tmp_path / "wiki" / "_meta" / "pages"
    pages.mkdir(parents=True)
    for name in ("a.json", "b.json"):
        (pages / name).write_text("{}", encoding="utf-8")
    assert read_overview(cfg, today=today).topics == 2
    # A topic id is a path (area/topic/...), and so is its page data file, as the core reads it.
    (pages / "ai").mkdir()
    (pages / "ai" / "x.json").write_text("{}", encoding="utf-8")
    assert read_overview(cfg, today=today).topics == 3
    assert read_overview(_config(tmp_path, ""), today=today).topics is None


def test_topics_skip_the_home_wiki_without_pages(tmp_path):
    # The home wiki keeps no pages: the first wiki of spine.toml that maintains them counts.
    cfg = _config(tmp_path, _HOME_WIKI + _forge_wiki("team") + _forge_wiki("other"))
    for name, count in (("home", 5), ("team", 2), ("other", 1)):
        pages = tmp_path / name / "_meta" / "pages"
        pages.mkdir(parents=True)
        for i in range(count):
            (pages / f"{i}.json").write_text("{}", encoding="utf-8")
    assert read_overview(cfg, today=TODAY).topics == 2
    only_home = _config(tmp_path, _HOME_WIKI)
    assert read_overview(only_home, today=TODAY).topics is None


def test_sources_and_sinks_are_listed(tmp_path):
    missing = tmp_path / "elsewhere"
    cfg = _config(tmp_path, '[[knowledge]]\npath = "knowledge/claude-chat"\n'
                            'format = "claude-chat"\n'
                            f'[[knowledge]]\npath = "{missing}"\nformat = "claude-code"\n'
                            '[[sink]]\nname = "h"\nprovider = "hindsight"\n'
                            'base_url = "http://h:1"\nbank = "b"\n'
                            '[[sink]]\nname = "r"\nprovider = "radar"\nbase_url = "http://r"\n'
                            'approval = "manual"\n'
                            '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n')
    (tmp_path / "knowledge" / "claude-chat").mkdir(parents=True)
    ov = read_overview(cfg, today=TODAY)
    chat, code = ov.sources
    assert (chat.format, chat.path) == ("claude-chat", "knowledge/claude-chat")
    assert chat.resolved == tmp_path / "knowledge" / "claude-chat" and chat.exists is True
    assert (code.path, code.resolved, code.exists) == (str(missing), missing, False)
    # By name; the folder of the instance is no place to show, a folder of Claude Code is.
    assert (chat.name, chat.in_instance) == ("claude.ai – Konsole (mit Anhängen)", True)
    assert (code.name, code.in_instance) == ("Claude Code", False)
    assert ov.sinks == (
        SinkInfo(name="h", provider="hindsight", target="http://h:1 · b", approval="auto",
                 content=None),
        SinkInfo(name="r", provider="radar", target="http://r · ?", approval="manual",
                 content=None),
        # a wiki without a forge publishes nowhere: no mode, no branch
        SinkInfo(name="wiki", provider="wiki", target=str(tmp_path / "wiki"), approval="auto",
                 content=None, mode=None, publish_branch=None),
    )


def test_a_hand_written_path_of_an_upload_format_is_no_instance_folder(tmp_path):
    cfg = _config(tmp_path, '[[knowledge]]\npath = "chats"\nformat = "chatgpt"\n'
                            '[[knowledge]]\npath = "knowledge/perplexity"\nformat = "hermes"\n')
    hand, other = read_overview(cfg, today=TODAY).sources
    assert (hand.name, hand.in_instance) == ("ChatGPT", False)
    assert other.in_instance is False       # the folder of another format


def test_a_sink_url_with_credentials_is_the_cores_message_without_them(tmp_path):
    # The core refuses a base_url with credentials and its message does not repeat the URL.
    cfg = _config(tmp_path, '[[sink]]\nname = "h"\nprovider = "hindsight"\n'
                            'base_url = "http://user:pass@host:1"\nbank = "b"\n')
    ov = read_overview(cfg, today=TODAY)
    assert ov.config_error == ("[[sink]] 'h': base_url must not hold a user or password (an "
                               "address http(s)://host[:port][/path])")
    assert ov.sinks == ()


def test_enrich_says_whether_enrich_is_configured(tmp_path):
    cfg = _config(tmp_path, '[[knowledge]]\npath = "c"\nformat = "claude-chat"\n')
    assert read_overview(cfg, today=TODAY).enrich is False
    cfg.write_text('[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n',
                   encoding="utf-8")
    assert read_overview(cfg, today=TODAY).enrich is True


def test_db_of_a_run_that_failed_before_ingest_counts_as_empty(tmp_path):
    # A first run that fails before it reads anything in leaves a spine.db with only the run log:
    # no chats yet, and the run (with its error) is shown, not "no such table: events".
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    db = tmp_path / "spine.db"
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 2, {"error": "run: boom"})
    assert "events" not in _tables(db)
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error is None and not ov.db_missing
    assert ov.chats_total == 0 and ov.chats_this_week == 0
    assert ov.last_run.command == "run" and ov.last_run.error == "run: boom"
    assert "events" not in _tables(db)


_FORGE_WIKI = ('[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\nforge = "forgejo"\n'
               'web_url = "https://forgejo.example/me/wiki"\n')
_HOME_WIKI = ('[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "home"\nhome = true\n'
              'maintain_pages = false\n')


def _forge_wiki(name: str) -> str:
    """A further wiki `name` with a forge, its repo the folder `name`."""
    return (f'[[sink]]\nname = "{name}"\nprovider = "wiki"\nrepo = "{name}"\n'
            f'forge = "forgejo"\nweb_url = "https://forgejo.example/{name}/wiki"\n')


_ENRICH = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\nareas = "areas.txt"\n'


def test_a_wiki_with_a_forge_and_no_working_copy_is_named(tmp_path):
    cfg = _config(tmp_path, _FORGE_WIKI)
    assert read_overview(cfg, today=TODAY).wiki_without_copy == "wiki"
    (tmp_path / "wiki").mkdir()
    assert read_overview(cfg, today=TODAY).wiki_without_copy is None
    # A further wiki as well: the first one without its copy, in the order of spine.toml.
    cfg = _config(tmp_path, _HOME_WIKI + _FORGE_WIKI + _forge_wiki("team") + _forge_wiki("late"))
    assert read_overview(cfg, today=TODAY).wiki_without_copy == "team"
    # A wiki without a forge gets its copy otherwise (the home wiki: home_missing).
    cfg = _config(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "gone"\n')
    assert read_overview(cfg, today=TODAY).wiki_without_copy is None
    assert read_overview(_config(tmp_path, ""), today=TODAY).wiki_without_copy is None


def test_home_missing_with_enrich_and_no_home_wiki_or_its_copy(tmp_path):
    assert read_overview(_config(tmp_path, _ENRICH), today=TODAY).home_missing is True
    # A wiki that is the only one, but has no home = true: the app adds the home wiki.
    cfg = _config(tmp_path, _ENRICH + _FORGE_WIKI)
    (tmp_path / "wiki").mkdir()
    assert read_overview(cfg, today=TODAY).home_missing is True
    cfg = _config(tmp_path, _ENRICH + _HOME_WIKI)
    assert read_overview(cfg, today=TODAY).home_missing is True          # no working copy
    (tmp_path / "home").mkdir()
    assert read_overview(cfg, today=TODAY).home_missing is False
    # Without [enrich] there are no summaries: nothing is missing.
    assert read_overview(_config(tmp_path, ""), today=TODAY).home_missing is False
    (tmp_path / "home").rmdir()
    assert read_overview(_config(tmp_path, _HOME_WIKI), today=TODAY).home_missing is False


def test_sinks_say_what_they_do(tmp_path):
    # How a wiki publishes (its mode, the branch, main when it names none), whether a sink takes
    # every chat or the approved ones, the areas it takes, what a bank gets, and the author.
    cfg = _config(tmp_path, 'author = "Ada Example"\n'
                            '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n'
                            'home = true\nforge = "forgejo"\n'
                            'web_url = "https://forgejo.example/me/wiki"\nwith_author = true\n'
                            '[[sink]]\nname = "team-wiki"\nprovider = "wiki"\nrepo = "team"\n'
                            'forge = "forgejo"\nweb_url = "https://forgejo.example/team/wiki"\n'
                            'branch = "dev"\nmode = "pr_only"\ntoken_env = "TEAM_TOKEN"\n'
                            'approval = "manual"\ntags = ["ai", "homelab"]\n'
                            'include_untagged = true\n'
                            '[[sink]]\nname = "team"\nprovider = "hindsight"\n'
                            'base_url = "http://h:1"\nbank = "team"\ncontent = "summary"\n'
                            'approval = "manual"\ntags = ["ai"]\n')
    wiki, team_wiki, team = read_overview(cfg, today=TODAY).sinks
    assert (wiki.mode, wiki.publish_branch, wiki.approval, wiki.tags, wiki.include_untagged,
            wiki.with_author) == ("direct_write", "main", "auto", (), False, True)
    assert (team_wiki.mode, team_wiki.publish_branch, team_wiki.approval, team_wiki.tags,
            team_wiki.include_untagged, team_wiki.with_author) == (
        "pr_only", "dev", "manual", ("ai", "homelab"), True, False)
    assert (team.mode, team.publish_branch, team.content, team.approval, team.tags,
            team.include_untagged, team.with_author) == (
        None, None, "summary", "manual", ("ai",), False, False)


def _wiki_run(tmp_path: Path, finish) -> SinkRunInfo:
    """The run's entry of the wiki sink whose finish recorded `finish`."""
    summary = asdict(SyncSummary(n_conversations=1))
    summary["finish"] = finish
    (run,) = read_overview(_last_run_with(tmp_path, {"sinks": {"wiki": summary}}),
                           today=TODAY).last_run.sinks
    return run


def test_sinks_and_runs_know_their_forge(tmp_path):
    # The forge's key as written (its name and its "Merge-Request" are the page's), None for a
    # wiki without one and any other sink; a run's sink has the forge of the sink of that name.
    cfg = _last_run_with(tmp_path, {"sinks": {
        name: asdict(SyncSummary(n_conversations=1)) for name in ("wiki", "team", "gone")}})
    cfg.write_text('db = "spine.db"\n'
                   '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\nhome = true\n'
                   'forge = "gitlab"\nweb_url = "https://gitlab.com/g/s/p"\n'
                   '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "team"\n'
                   'forge = "forgejo"\nweb_url = "https://forgejo.example/team/wiki"\n'
                   '[[sink]]\nname = "local"\nprovider = "wiki"\nrepo = "local"\n'
                   '[[sink]]\nname = "own"\nprovider = "hindsight"\nbase_url = "http://h:1"\n'
                   'bank = "own"\n', encoding="utf-8")
    overview = read_overview(cfg, today=TODAY)
    assert [sink.forge for sink in overview.sinks] == ["gitlab", "forgejo", None, None]
    assert {run.name: run.forge for run in overview.last_run.sinks} == {
        "wiki": "gitlab", "team": "forgejo", "gone": None}


def test_a_wiki_run_says_where_it_published(tmp_path):
    run = _wiki_run(tmp_path, {"chats_new": 1, "pushed": "main", "committed": True,
                               "page_failures": []})
    assert (run.pushed, run.pull_request, run.fallback, run.publish_error) == (
        "main", None, False, None)
    assert run.pages_failed == 0 and run.page_failures == ()


def test_a_wiki_run_names_its_pull_request_and_the_fallback(tmp_path):
    url = "https://forgejo.example/me/wiki/pulls/7"
    run = _wiki_run(tmp_path, {"pull_request": url, "updated": True, "fallback": True})
    assert (run.pushed, run.pull_request, run.pull_request_link, run.fallback) == (
        None, url, url, True)
    # Nothing to publish (pr_only): an empty pull request is none.
    run = _wiki_run(tmp_path, {"pull_request": ""})
    assert run.pull_request is None and run.pull_request_link is None and not run.fallback


@pytest.mark.parametrize("url", ["javascript:alert(1)", "ftp://forgejo.example/pulls/7",
                                 "//forgejo.example/pulls/7", "https://", "pulls/7",
                                 "https://[x", "http://[abc]/pulls/7"])
def test_a_pull_request_is_a_link_only_with_an_http_address(tmp_path, url):
    # The address comes from the forge's answer: the page links only http(s) addresses. One
    # urlsplit refuses (a malformed bracketed host) is no address to link either.
    run = _wiki_run(tmp_path, {"pull_request": url})
    assert run.pull_request == url and run.pull_request_link is None


def test_a_wiki_run_names_its_publish_error_and_failed_pages(tmp_path):
    run = _wiki_run(tmp_path, {"pages_failed": 1, "committed": True,
                               "page_failures": ["ai/x: timed out", "ai/x: invalid page"],
                               "publish_error": "git push to main failed: denied"})
    assert run.publish_error == "git push to main failed: denied"
    # The pages that failed, each once (pages_failed), and every failure with its reason.
    assert run.pages_failed == 1
    assert run.page_failures == ("ai/x: timed out", "ai/x: invalid page")
    assert run.pushed is None and run.pull_request is None
    # A run that recorded the failures only counts them.
    run = _wiki_run(tmp_path, {"page_failures": ["ai/x: timed out", "ai/y: timed out"]})
    assert run.pages_failed == 2


@pytest.mark.parametrize("finish", [
    None, "pushed=main", ["main"],
    {"pushed": 5, "pull_request": ["x"], "fallback": "yes", "publish_error": {"a": 1},
     "pages_failed": "2", "page_failures": "ai/x: boom"},
    {"pushed": "", "publish_error": "", "pages_failed": True, "page_failures": [1, None]},
])
def test_a_malformed_or_missing_finish_shows_nothing_of_it(tmp_path, finish):
    run = _wiki_run(tmp_path, finish)
    assert (run.pushed, run.pull_request, run.fallback, run.publish_error, run.pages_failed,
            run.page_failures) == (None, None, False, None, 0, ())
    assert run.delivered == 1                       # the counts of the run stay
