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
from spine.enrich.tags import stale_tags_warning
from spine.log import EventLog
from spine.messages import Message, coded_text, messages_of, record_messages
from spine.runlog import RunLog
from spine.sink.runner import SyncSummary
from spine.wiki.paths import PATHS_FILE, render_paths
from spine_app.instance import open_instance
from spine_app.queries.overview import (Failure, Overview, SinkInfo, SinkRunInfo, chat_titles,
                                        failed_chats, read_overview, run_outcome)
from tests.helpers import AUTHOR_LINE, table_names
from tests.wiki_helpers import write_wiki_settings

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"
TODAY = date(2026, 11, 14)


def _config(tmp_path: Path, text: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "spine.toml"
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _ingested(tmp_path: Path) -> Path:
    """A spine.toml whose spine.db holds the claude_code fixture, ingested by the CLI."""
    cfg = _config(tmp_path, f'db = "spine.db"\n'
                            f'[[sources]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n')
    assert main(["ingest", "--config", str(cfg)]) == 0
    return cfg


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
    assert ov.last_run.error is None and ov.last_run.warnings == ()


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
                            f'[[sources]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n')
    (tmp_path / "spine.db").write_bytes(b"not a database")
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error and not ov.db_missing
    assert ov.chats_total == 0 and ov.last_run is None
    assert len(ov.sources) == 1
    assert (tmp_path / "spine.db").read_bytes() == b"not a database"


def test_overview_leaves_the_db_unchanged(tmp_path):
    cfg = _ingested(tmp_path)
    db = tmp_path / "spine.db"
    tables = table_names(db)
    before = db.read_bytes()
    assert read_overview(cfg, today=TODAY).chats_total > 0
    assert db.read_bytes() == before
    assert table_names(db) == tables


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
    assert "runs" not in table_names(db)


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


def _last_run_with(tmp_path: Path, details, rc: int = 2) -> Path:
    """A spine.toml whose spine.db (no chats) has one finished `run` with `details` and `rc`."""
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    db = tmp_path / "spine.db"
    EventLog(db).close()
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", rc, details)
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
    # correction pass's chats (n_synced) were sent as well. A failed finish is no failed set-up.
    assert run.sinks == (
        SinkRunInfo(name="own", delivered=4, held=2, unapproved=1, failed=1,
                    failures=(Failure("claude-code:x", "boom"),), error=None),
        SinkRunInfo(name="wiki", delivered=3, held=0, failed=0, error=None,
                    finish_error="cannot push"),
        SinkRunInfo(name="gone", delivered=0, held=0, failed=0, error="no bank"))


def test_a_sink_run_names_why_it_held_chats_back(tmp_path):
    summary = SyncSummary(n_conversations=2, n_deferred=2,
                          n_waiting={"enrichment": 2, "home wiki": 0})
    cfg = _last_run_with(tmp_path, {"sinks": {"own": asdict(summary)}})
    (sink,) = read_overview(cfg, today=TODAY).last_run.sinks
    assert (sink.held, sink.held_by) == (2, (("enrichment", 2),))
    # In the order the run recorded them, each precondition holding back a chat.
    summary.n_waiting = {"home wiki": 1, "enrichment": 2}
    cfg = _last_run_with(tmp_path / "b", {"sinks": {"own": asdict(summary)}})
    (sink,) = read_overview(cfg, today=TODAY).last_run.sinks
    assert sink.held_by == (("home wiki", 1), ("enrichment", 2))


def test_an_older_run_holds_back_without_a_reason(tmp_path):
    # A run from before n_waiting and messages shows how many chats it held back without a
    # reason and its texts as stored.
    older = asdict(SyncSummary(n_conversations=2, n_deferred=2))
    del older["n_waiting"]
    cfg = _last_run_with(tmp_path, {"warnings": ["x"], "sinks": {"own": older}})
    ov = read_overview(cfg, today=TODAY)
    run = ov.last_run
    (sink,) = run.sinks
    assert (sink.held, sink.held_by) == (2, ()) and run.warnings == ("x",)
    assert messages_of(run.warnings[0]) == () and ov.db_error is None


def test_failures_name_the_chat_by_its_title(tmp_path):
    cfg = _ingested(tmp_path)
    with closing(EventLog(tmp_path / "spine.db")) as log:
        chat = log.document_overview()[0]
    doc = chat.document_id
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        run_id = runs.start("run", "2026-11-14T09:00:00+00:00")
        runs.finish(run_id, "2026-11-14T09:01:00+00:00", 2, {
            "enrich": {"n_failed": 2,
                       "failed": [[doc, "timed out"], ["gone:1", "x"], [doc, "HTTP 500"]]},
            "sinks": {"own": {"n_conversations": 2, "n_failed": 2,
                              "failed": [[doc, "boom"], ["gone:1", "y"]]}}})
    run = read_overview(cfg, today=TODAY).last_run
    # Each chat once, with its last reason; a chat no longer in the SSOT by its id.
    assert run.enrich_failures == (Failure(chat.title, "HTTP 500"), Failure("gone:1", "x"))
    assert run.sinks[0].failures == (Failure(chat.title, "boom"), Failure("gone:1", "y"))


def test_failed_chats_keeps_the_last_reason_in_first_order():
    assert failed_chats([["a", "x"], ["b", "y"], ["a", "z"]], None) == (("a", "z"), ("b", "y"))
    assert failed_chats(None, None) == ()             # an older run that recorded none


def test_recorded_codes_come_back_with_the_texts(tmp_path):
    warning = stale_tags_warning("own", ["ai"])
    reason = stale_tags_warning("wiki", ["x"])        # any coded text as a chat's reason
    details = record_messages({"warnings": [warning],
                               "sinks": {"own": {"n_failed": 1, "failed": [("a:1", reason)]}}})
    run = read_overview(_last_run_with(tmp_path, details), today=TODAY).last_run
    assert run.warnings == (str(warning),)
    assert messages_of(run.warnings[0])[0].code == "tags.sink.stale_tags"
    (failure,) = run.sinks[0].failures
    assert failure.reason == str(reason)
    assert messages_of(failure.reason)[0].params == {"name": "wiki", "tags": "x"}


def test_answers_left_in_colliculus_are_a_warning_of_a_run_that_went_well(tmp_path):
    warning = coded_text(Message("wiki.answers_left", {"reason": "no answer"}))
    details = record_messages({"warnings": [warning], "sinks": {"wiki": {
        "n_failed": 0, "finish": {"committed": True, "corrections_error": "no answer"}}}})
    run = read_overview(_last_run_with(tmp_path, details, rc=0), today=TODAY).last_run
    assert run.outcome == "ok" and run.warnings == (str(warning),)
    assert messages_of(run.warnings[0])[0].code == "wiki.answers_left"


def test_a_facts_conflict_alone_is_a_warning_with_its_reason(tmp_path):
    """A run (rc 2) whose only issue is a facts file a merge conflict took this side of: a
    warning, not an error, and the warning names the file, coded for the app's language."""
    pytest.importorskip("flask")
    from spine_app.web.run_panel import job_outcome
    warning = coded_text(Message("wiki.facts_kept", {"path": "_facts/mini.json"}))
    details = record_messages({"warnings": [warning], "sinks": {"wiki": {
        "n_failed": 0, "finish": {"chats_new": 1, "committed": True, "pushed": "main"}}}})
    run = read_overview(_last_run_with(tmp_path, details), today=TODAY).last_run
    assert run.outcome == "warnings"
    assert run.warnings == (str(warning),) and "_facts/mini.json" in run.warnings[0]
    assert messages_of(run.warnings[0])[0].code == "wiki.facts_kept"

    class _Step:
        rc, run = 2, type("Run", (), {"details": details})()

    class _Job:
        rc, steps = 2, [_Step()]
    assert job_outcome(_Job()) == "warnings"


@pytest.mark.parametrize("rc, details, outcome", [
    (0, {"warnings": ["w"]}, "ok"),
    (0, {"error": "x"}, "ok"),
    (2, {"warnings": ["w"]}, "warnings"),
    (2, {"sinks": {"a": {"stale_tags": ["x"]}}}, "warnings"),
    (2, {"enrich": {"n_failed": 1}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"n_failed": 1}}}, "errors"),
    (2, {"sinks": {"a": {"error": "x"}}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"finish_error": "x"}}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"finish": {"publish_error": "x"}}}}, "errors"),
    (2, {"sinks": {"a": {"finish": {"pages_failed": 1}}}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"finish": {"page_failures": ["p: x"]}}}, "warnings": ["w"]}, "errors"),
    (2, {"sinks": {"a": {"finish": {"facts_failed_pages": [["p", "x"]]}}}, "warnings": ["w"]},
     "errors"),                                  # a wiki's facts step: a failed page,
    (2, {"sinks": {"a": {"finish": {"facts_files": [["_facts/o.json", "x"]]}}}}, "errors"),
    (2, {"sinks": {"a": {"finish": {"facts_error": "x"}}}}, "errors"),   # a failed routing
    (2, {"ingest": {"n_rejected": 1}}, "errors"),
    (2, {"ingest": {"unarchived": [["f", "why"]]}, "warnings": ["w"]}, "errors"),
    (2, {"approve": {"failed": ["a"]}, "warnings": ["w"]}, "errors"),
    (2, {"reject": {"failed": ["a"]}}, "errors"),
    (1, {"error": "Boom"}, "errors"),
    (1, {"error": "Boom", "warnings": ["w"]}, "errors"),
    (2, {}, "errors"),
    (2, {"warnings": []}, "errors"),
    (2, {"reject": {"failed": []}, "sinks": {"a": {"n_failed": 0, "stale_tags": []}}}, "errors"),
    (None, {"warnings": ["w"]}, "warnings"),
])
def test_run_outcome(rc, details, outcome):
    # rc 0 is "ok"; else the run's own record says whether it had errors or only
    # warnings, and a run without any sign of either (a check's rc 2) had errors.
    assert run_outcome(rc, details) == outcome


def test_the_state_of_a_run_is_its_outcome(tmp_path):
    run = read_overview(_last_run_with(tmp_path, {"warnings": ["w"]}), today=TODAY).last_run
    assert (run.outcome, run.state) == ("warnings", "warnings")
    run = read_overview(_last_run_with(tmp_path / "b", {}), today=TODAY).last_run
    assert (run.outcome, run.state) == ("errors", "errors")


def _run_at(tmp_path: Path, started_at: str, finished_at: str | None):
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        run_id = runs.start("run", started_at)
        if finished_at is not None:
            runs.finish(run_id, finished_at, 0, {})
    return read_overview(cfg, today=TODAY).last_run


@pytest.mark.parametrize("started_at, finished_at, seconds", [
    ("2026-11-14T08:00:00+00:00", "2026-11-14T08:01:00+00:00", 60),
    ("2026-11-14T08:00:00.900000+00:00", "2026-11-14T08:00:02.100000+00:00", 1),
    ("2026-11-14T08:00:00+00:00", "2026-11-14T09:00:00+01:00", 0),
    ("2026-11-14T08:00:00+00:00", None, None),
    ("2026-11-14T08:00:00+00:00", "x", None),
    ("gestern", "2026-11-14T08:01:00+00:00", None),
    ("2026-11-14T08:00:00", "2026-11-14T08:01:00+00:00", None),    # no zone: not comparable
])
def test_a_finished_run_knows_its_duration(tmp_path, started_at, finished_at, seconds):
    assert _run_at(tmp_path, started_at, finished_at).seconds == seconds


def test_sinks_know_the_home_wiki_and_their_provider(tmp_path):
    cfg = _last_run_with(tmp_path, {"sinks": {
        name: asdict(SyncSummary(n_conversations=1)) for name in ("home", "bank", "gone")}})
    cfg.write_text('db = "spine.db"\n' + AUTHOR_LINE + _HOME_WIKI +
                   '[hindsight.bank]\nurl = "http://h:1"\n[sinks.bank]\n'
                   'provider = "hindsight"\nhindsight = "bank"\nbank = "bank"\n', encoding="utf-8")
    ov = read_overview(cfg, today=TODAY)
    run = ov.last_run
    assert [s.home for s in ov.sinks] == [True, False]
    assert [(s.provider, s.home) for s in run.sinks] == [("wiki", True), ("hindsight", False),
                                                        (None, False)]


def test_last_run_skips_backups_decisions_and_delete_previews(tmp_path):
    """A backup, a successful decision (approve, reject, facts: the pages "Freigaben" and
    "Unbestätigte Fakten" show its outcome) and the preview of a deletion (rc 2: it asks for --yes) are not the run the
    overview is about; the run before them is the last run. A real deletion is shown."""
    cfg = _last_run_with(tmp_path, {})
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        for command, rc, details in [
                ("delete", 0, {"delete": {"chats": []}}),
                ("backup", 0, {"backup": {"out": "x.db", "chats": 0, "events": 0}}),
                ("approve", 0, {"approve": {"sink": "team", "document_ids": ["a"]}}),
                ("reject", 0, {"reject": {"sink": "team", "document_ids": ["a"],
                                          "failed": []}}),
                ("facts", 0, {"facts": {"action": "reject", "sink": "facts_wiki", "ids": [1],
                                        "rejected": [1], "failed": []}}),
                *[("delete", 2, {"delete": {"document_ids": ["a"], "preview": True}})] * 25]:
            run_id = runs.start(command, "2026-11-14T09:00:00+00:00")
            runs.finish(run_id, "2026-11-14T09:00:01+00:00", rc, details)
    run = read_overview(cfg, today=TODAY).last_run
    assert run.command == "delete" and run.state == "ok"
    with closing(RunLog(tmp_path / "spine.db")) as runs:
        runs._con.execute("DELETE FROM runs WHERE command = 'delete' AND rc = 0")
        runs._con.commit()
    assert read_overview(cfg, today=TODAY).last_run.command == "run"


@pytest.mark.parametrize("command", ["approve", "reject", "facts"])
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


def test_an_older_run_without_enrich_shows_no_counts(tmp_path):
    run = read_overview(_last_run_with(tmp_path, {}), today=TODAY).last_run
    assert run.enriched is None and run.left is None and run.sinks == ()


def test_rejected_config_shows_core_message(tmp_path):
    cfg = _config(tmp_path, '[sinks.x]\nprovider = "hindsight"\naproval = "auto"\n')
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


def write_paths(repo: Path, paths: dict[str, str]) -> None:
    """The wiki at `repo` keeps the topic pages `paths` (topic -> page) in _meta/paths.toml."""
    (repo / PATHS_FILE).parent.mkdir(parents=True, exist_ok=True)
    (repo / PATHS_FILE).write_text(render_paths(paths), encoding="utf-8")


def _topics(cfg: Path) -> list[tuple[str, int | None]]:
    return [(wiki.name, wiki.pages) for wiki in read_overview(cfg, today=TODAY).topics]


def test_topics_counts_the_topic_pages_of_a_wiki_that_maintains_pages(tmp_path):
    # A wiki whose pages this instance builds, as its _meta/wiki.toml says (builds_pages).
    cfg = _config(tmp_path, AUTHOR_LINE + '[sinks.wiki]\nprovider = "wiki"\nrepo = "wiki"\n')
    assert _topics(cfg) == []                                    # no settings yet
    write_wiki_settings(tmp_path / "wiki", maintainer="Bo Other")
    assert _topics(cfg) == []                                    # another one builds them
    write_wiki_settings(tmp_path / "wiki")
    assert _topics(cfg) == [("wiki", None)]                      # no _meta/paths.toml yet
    # The topic pages are the entries of _meta/paths.toml (a topic of one segment too), not
    # the page data: a list of links has none.
    pages = tmp_path / "wiki" / "_meta" / "pages"
    pages.mkdir(parents=True)
    (pages / "a.json").write_text("{}", encoding="utf-8")
    write_paths(tmp_path / "wiki", {"kitchen": "kitchen/kitchen-aaaaaa.md",
                                    "ai/x": "ai/x-bbbbbb.md"})
    assert _topics(cfg) == [("wiki", 2)]
    (tmp_path / "wiki" / "_meta" / "paths.toml").write_text("[paths\n", encoding="utf-8")
    assert _topics(cfg) == [("wiki", None)]                      # cannot be read
    assert _topics(_config(tmp_path, AUTHOR_LINE)) == []


def test_topics_name_every_wiki_with_pages_from_chats(tmp_path):
    # In the order of spine.toml; the home wiki keeps no pages, and a wiki that takes facts
    # alone gets none from chats.
    cfg = _config(tmp_path, AUTHOR_LINE + _HOME_WIKI + _forge_wiki("facts") + _forge_wiki("team")
                  + _forge_wiki("other"))
    for name, count in (("home", 5), ("team", 2), ("other", 1)):
        write_paths(tmp_path / name, {f"ai/t{i}": f"ai/t{i}-aaaaaa.md" for i in range(count)})
        write_wiki_settings(tmp_path / name, pages=name != "home")
    write_wiki_settings(tmp_path / "facts", accepts=["facts"])
    assert _topics(cfg) == [("team", 2), ("other", 1)]
    write_wiki_settings(tmp_path / "facts", accepts=["chats", "facts"])
    assert _topics(cfg) == [("facts", None), ("team", 2), ("other", 1)]
    assert _topics(_config(tmp_path, AUTHOR_LINE + _HOME_WIKI)) == []


def test_sources_and_sinks_are_listed(tmp_path):
    missing = tmp_path / "elsewhere"
    cfg = _config(tmp_path, AUTHOR_LINE + '[[sources]]\npath = "knowledge/claude-chat"\n'
                            'format = "claude-chat"\n'
                            f'[[sources]]\npath = "{missing}"\nformat = "claude-code"\n'
                            '[hindsight.h]\nurl = "http://h:1"\n[sinks.h]\n'
                            'provider = "hindsight"\nhindsight = "h"\nbank = "b"\n'
                            '[sinks.r]\nprovider = "radar"\nbase_url = "http://r"\n'
                            'bank = "news"\napproval = "manual"\n'
                            '[sinks.wiki]\nprovider = "wiki"\nrepo = "wiki"\n')
    (tmp_path / "knowledge" / "claude-chat").mkdir(parents=True)
    ov = read_overview(cfg, today=TODAY)
    chat, code = ov.sources
    assert (chat.format, chat.path) == ("claude-chat", "knowledge/claude-chat")
    assert chat.resolved == tmp_path / "knowledge" / "claude-chat" and chat.exists is True
    assert (code.path, code.resolved, code.exists) == (missing.as_posix(), missing, False)
    # The folder of the instance is no place to show, a folder of Claude Code is. (A source's
    # name is the page's, in its language: the filter format_name.)
    assert (chat.in_instance, code.in_instance) == (True, False)
    assert ov.sinks == (
        SinkInfo(name="h", provider="hindsight", target="http://h:1 · b", approval="auto",
                 content=None),
        SinkInfo(name="r", provider="radar", target="http://r · news", approval="manual",
                 content=None),
        # a wiki without a forge publishes nowhere: no branch
        SinkInfo(name="wiki", provider="wiki", target=str(tmp_path / "wiki"), approval="auto",
                 content=None, publish_branch=None),
    )


def test_a_hand_written_path_of_an_upload_format_is_no_instance_folder(tmp_path):
    cfg = _config(tmp_path, '[[sources]]\npath = "chats"\nformat = "chatgpt"\n'
                            '[[sources]]\npath = "knowledge/perplexity"\n'
                            'format = "hermes-legacy"\n')
    hand, other = read_overview(cfg, today=TODAY).sources
    assert hand.in_instance is False
    assert other.in_instance is False       # the folder of another format


def test_a_source_has_its_name_and_the_folder_of_its_name(tmp_path):
    # The name is the entry's `name`, else its format; the folder of the instance is the name's.
    cfg = _config(tmp_path, '[[sources]]\npath = "knowledge/home"\nformat = "openwebui"\n'
                            'name = "home"\n'
                            '[[sources]]\npath = "knowledge/openwebui"\nformat = "openwebui"\n'
                            '[[sources]]\npath = "knowledge/chatgpt"\nformat = "chatgpt"\n'
                            'name = "old"\n')
    home, default, old = read_overview(cfg, today=TODAY).sources
    assert [(s.name, s.format) for s in (home, default, old)] == [
        ("home", "openwebui"), ("openwebui", "openwebui"), ("old", "chatgpt")]
    assert (home.in_instance, default.in_instance) == (True, True)
    assert old.in_instance is False         # the folder of its format, not of its name


def test_a_sink_url_with_credentials_is_the_cores_message_without_them(tmp_path):
    # The core refuses a url with credentials and its message does not repeat the URL.
    cfg = _config(tmp_path, '[hindsight.h]\nurl = "http://user:pass@host:1"\n[sinks.h]\n'
                            'provider = "hindsight"\nhindsight = "h"\nbank = "b"\n')
    ov = read_overview(cfg, today=TODAY)
    assert ov.config_error == ("[hindsight.h]: url must not hold a user or password (an "
                               "address http(s)://host[:port][/path])")
    assert ov.sinks == ()


def test_enrich_says_whether_enrich_is_configured(tmp_path):
    cfg = _config(tmp_path, '[[sources]]\npath = "c"\nformat = "claude-chat"\n')
    assert read_overview(cfg, today=TODAY).enrich is False
    cfg.write_text('[enrich]\nbase_url = "http://x"\nmodel = "m"\ntags = "tags.txt"\n',
                   encoding="utf-8")
    assert read_overview(cfg, today=TODAY).enrich is True


def test_db_of_a_run_that_failed_before_ingest_counts_as_empty(tmp_path):
    # A first run that fails before it reads anything in leaves a spine.db with only the run:
    # no chats yet, and the run (with its error) is shown.
    cfg = _config(tmp_path, 'db = "spine.db"\n')
    db = tmp_path / "spine.db"
    with closing(RunLog(db)) as runs:
        run_id = runs.start("run", "2026-11-14T08:00:00+00:00")
        runs.finish(run_id, "2026-11-14T08:01:00+00:00", 2, {"error": "run: boom"})
    ov = read_overview(cfg, today=TODAY)
    assert ov.db_error is None and not ov.db_missing
    assert ov.chats_total == 0 and ov.chats_this_week == 0
    assert ov.last_run.command == "run" and ov.last_run.error == "run: boom"


_FORGE_WIKI = ('[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
               'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
               'repo = "wiki"\nwiki = "wiki"\n')
_HOME_WIKI = '[sinks.home]\nprovider = "wiki"\nrepo = "home"\nhome = true\n'


def _forge_wiki(name: str) -> str:
    """A further wiki `name` with a forge, its repo the folder `name`."""
    return (f'[wikis.{name}]\nweb_url = "https://forgejo.example/{name}/wiki"\n'
            f'forge = "forgejo"\n[sinks.{name}]\nprovider = "wiki"\n'
            f'repo = "{name}"\nwiki = "{name}"\n')


_ENRICH = '[enrich]\nbase_url = "http://llm:1"\nmodel = "m"\ntags = "tags.txt"\n'


def test_a_wiki_with_a_forge_and_no_working_copy_is_named(tmp_path):
    cfg = _config(tmp_path, AUTHOR_LINE + _FORGE_WIKI)
    assert read_overview(cfg, today=TODAY).wiki_without_copy == "wiki"
    (tmp_path / "wiki").mkdir()
    assert read_overview(cfg, today=TODAY).wiki_without_copy is None
    # A further wiki as well: the first one without its copy, in the order of spine.toml.
    cfg = _config(tmp_path, AUTHOR_LINE
                  + _HOME_WIKI + _FORGE_WIKI + _forge_wiki("team") + _forge_wiki("late"))
    assert read_overview(cfg, today=TODAY).wiki_without_copy == "team"
    # A wiki without a forge gets its copy otherwise (the home wiki: home_missing).
    cfg = _config(tmp_path, AUTHOR_LINE + '[sinks.wiki]\nprovider = "wiki"\nrepo = "gone"\n')
    assert read_overview(cfg, today=TODAY).wiki_without_copy is None
    assert read_overview(_config(tmp_path, AUTHOR_LINE + ""), today=TODAY).wiki_without_copy is None


def test_home_missing_with_enrich_and_no_home_wiki_or_its_copy(tmp_path):
    ov = read_overview(_config(tmp_path, AUTHOR_LINE + _ENRICH), today=TODAY)
    assert (ov.home_missing, ov.home_name) == (True, None)              # none set
    # A wiki that is the only one, but has no home = true: the app adds the home wiki.
    cfg = _config(tmp_path, AUTHOR_LINE + _ENRICH + _FORGE_WIKI)
    (tmp_path / "wiki").mkdir()
    assert read_overview(cfg, today=TODAY).home_missing is True
    cfg = _config(tmp_path, AUTHOR_LINE + _ENRICH + _HOME_WIKI)
    ov = read_overview(cfg, today=TODAY)
    assert (ov.home_missing, ov.home_name) == (True, "home")            # set, no copy
    (tmp_path / "home").mkdir()
    ov = read_overview(cfg, today=TODAY)
    assert (ov.home_missing, ov.home_name) == (False, None)
    # Without [enrich] there are no summaries: nothing is missing.
    assert read_overview(_config(tmp_path, AUTHOR_LINE + ""), today=TODAY).home_missing is False
    (tmp_path / "home").rmdir()
    assert read_overview(_config(tmp_path, AUTHOR_LINE
                                 + _HOME_WIKI), today=TODAY).home_missing is False


def test_sinks_say_what_they_do(tmp_path):
    # Where a wiki publishes (straight to its branch, main when it names none), whether a sink takes
    # every chat or the approved ones, the tags it takes, what a bank gets, and the author (a
    # bank's with_author; a wiki's chat files always name it).
    cfg = _config(tmp_path, 'author = "Ada Example"\n'
                            '[wikis.wiki]\nweb_url = "https://forgejo.example/me/wiki"\n'
                            'forge = "forgejo"\n[sinks.wiki]\nprovider = "wiki"\n'
                            'repo = "wiki"\nhome = true\nwiki = "wiki"\n'
                            '[wikis.team_wiki]\nweb_url = "https://forgejo.example/team/wiki"\n'
                            'forge = "forgejo"\nbranch = "dev"\ntoken_env = "TEAM_TOKEN"\n'
                            '[sinks.team_wiki]\nprovider = "wiki"\nrepo = "team"\n'
                            'wiki = "team_wiki"\napproval = "manual"\n'
                            'tags = ["ai", "homelab"]\ninclude_untagged = true\n'
                            '[hindsight.team]\nurl = "http://h:1"\n[sinks.team]\n'
                            'provider = "hindsight"\nhindsight = "team"\nbank = "team"\n'
                            'content = "summary"\napproval = "manual"\ntags = ["ai"]\n'
                            'with_author = true\n')
    wiki, team_wiki, team = read_overview(cfg, today=TODAY).sinks
    assert (wiki.publish_branch, wiki.approval, wiki.tags, wiki.include_untagged,
            wiki.with_author) == ("main", "auto", (), False, False)
    assert (team_wiki.publish_branch, team_wiki.approval, team_wiki.tags,
            team_wiki.include_untagged, team_wiki.with_author) == (
        "dev", "manual", ("ai", "homelab"), True, False)
    assert (team.publish_branch, team.content, team.approval, team.tags,
            team.include_untagged, team.with_author) == (
        None, "summary", "manual", ("ai",), False, True)


def _wiki_run(tmp_path: Path, finish) -> SinkRunInfo:
    """The run's entry of the wiki sink whose finish recorded `finish`."""
    summary = asdict(SyncSummary(n_conversations=1))
    summary["finish"] = finish
    (run,) = read_overview(_last_run_with(tmp_path, {"sinks": {"wiki": summary}}),
                           today=TODAY).last_run.sinks
    return run


def test_sinks_know_their_forge(tmp_path):
    # The forge's key as written (its name is the page's), None for a wiki without one and any
    # other sink.
    cfg = _last_run_with(tmp_path, {"sinks": {
        name: asdict(SyncSummary(n_conversations=1)) for name in ("wiki", "team", "gone")}})
    cfg.write_text('db = "spine.db"\n' + AUTHOR_LINE
                   + '[wikis.wiki]\nweb_url = "https://gitlab.com/g/s/p"\n'
                   'forge = "gitlab"\n'
                   '[sinks.wiki]\nprovider = "wiki"\nrepo = "wiki"\nhome = true\n'
                   'wiki = "wiki"\n'
                   '[wikis.team]\nweb_url = "https://forgejo.example/team/wiki"\n'
                   'forge = "forgejo"\n[sinks.team]\nprovider = "wiki"\n'
                   'repo = "team"\nwiki = "team"\n'
                   '[sinks.local]\nprovider = "wiki"\nrepo = "local"\n'
                   '[hindsight.own]\nurl = "http://h:1"\n[sinks.own]\n'
                   'provider = "hindsight"\nhindsight = "own"\nbank = "own"\n', encoding="utf-8")
    overview = read_overview(cfg, today=TODAY)
    assert [sink.forge for sink in overview.sinks] == ["gitlab", "forgejo", None, None]


def test_a_wiki_run_says_where_it_published(tmp_path):
    run = _wiki_run(tmp_path, {"chats_new": 1, "pushed": "main", "committed": True,
                               "page_failures": []})
    assert (run.pushed, run.publish_error) == ("main", None)
    assert run.pages_failed == 0 and run.page_failures == ()


def test_a_wiki_run_names_its_publish_error_and_failed_pages(tmp_path):
    run = _wiki_run(tmp_path, {"pages_failed": 1, "committed": True,
                               "page_failures": ["ai/x: timed out", "ai/x: invalid page"],
                               "publish_error": "git push to main failed: denied"})
    assert run.publish_error == "git push to main failed: denied"
    # The pages that failed, each once (pages_failed), and every failure with its reason.
    assert run.pages_failed == 1
    assert run.page_failures == ("ai/x: timed out", "ai/x: invalid page")
    assert run.pushed is None
    # A run that recorded the failures only counts them.
    run = _wiki_run(tmp_path, {"page_failures": ["ai/x: timed out", "ai/y: timed out"]})
    assert run.pages_failed == 2


FACTS_WIKI = ('[wikis.facts]\nweb_url = "https://forge.example/o/facts"\nforge = "forgejo"\n'
              'token_env = "SPINE_TEST_TOKEN"\n[sinks.facts]\nprovider = "wiki"\n'
              'wiki = "facts"\nrepo = "facts"\n[enrich]\nbase_url = "http://x"\nmodel = "m"\n'
              'tags = "tags.txt"\n')


def test_a_facts_wiki_shows_its_wiki_and_its_failed_facts(tmp_path):
    """A facts wiki is a wiki sink: its target is its web_url, not a Hindsight's "url · bank";
    its run's facts_failed_pages ([page, reason]) are failures of its facts step, not of its
    topic pages, and make the run one with errors."""
    summary = asdict(SyncSummary(n_conversations=1))
    summary["finish"] = {"facts_inbox": 1, "facts_proposals": 0,
                         "facts_failed_pages": [["homelab/ports.md", "invalid edits"]]}
    cfg = _last_run_with(tmp_path, {"sinks": {"facts": summary}})
    cfg.write_text('db = "spine.db"\n' + AUTHOR_LINE + FACTS_WIKI, encoding="utf-8")
    (tmp_path / "tags.txt").write_text("ai\n", encoding="utf-8")
    overview = read_overview(cfg, today=TODAY)
    (sink,) = overview.sinks
    assert (sink.provider, sink.target, sink.forge) == (
        "wiki", "https://forge.example/o/facts", "forgejo")
    (run,) = overview.last_run.sinks
    assert (run.pages_failed, run.page_failures) == (0, ())
    assert run.facts_failures == ("homelab/ports.md: invalid edits",)
    assert run.provider == "wiki" and overview.last_run.outcome == "errors"


def test_a_wiki_shows_the_failures_of_its_facts_step(tmp_path):
    """A wiki whose facts step failed names it apart from its topic pages: each failed page,
    each facts file that cannot be read and a failed basket run are its facts_failures."""
    run = _wiki_run(tmp_path, {"pages_failed": 1, "page_failures": ["ai/x: timed out"],
                               "facts_failed_pages": [["homelab/ports.md", "invalid edits"]],
                               "facts_files": [["_facts/otto.json", "not JSON"]],
                               "facts_error": "fact routing: boom"})
    assert (run.pages_failed, run.page_failures) == (1, ("ai/x: timed out",))
    assert run.facts_failures == ("homelab/ports.md: invalid edits",
                                  "_facts/otto.json: not JSON", "fact routing: boom")
    run = _wiki_run(tmp_path, {"facts_error": "the facts basket in s.db: locked"})
    assert (run.pages_failed, run.page_failures) == (0, ())
    assert run.facts_failures == ("the facts basket in s.db: locked",)


def test_provider_names():
    """A known provider by its name; an unknown one as it is."""
    pytest.importorskip("flask")
    from spine_app.web.filters import provider_name
    assert provider_name("wiki") == "Wiki" and provider_name("bogus") == "bogus"


def test_a_run_without_a_finish_shows_nothing_of_it(tmp_path):
    run = _wiki_run(tmp_path, None)
    assert (run.pushed, run.publish_error, run.pages_failed, run.page_failures) == (
        None, None, 0, ())
    assert run.delivered == 1                       # the counts of the run stay


def test_chat_titles_reads_titles_and_gives_up_quietly(tmp_path):
    cfg = _ingested(tmp_path)
    db = tmp_path / "spine.db"
    with closing(EventLog(db)) as log:
        chat = log.document_overview()[0]
    before = db.read_bytes()
    assert chat_titles(cfg, [chat.document_id, "gone:1"]) == {chat.document_id: chat.title}
    assert chat_titles(cfg, []) == {}
    assert db.read_bytes() == before
    broken = _config(tmp_path / "b", '[sinks.x]\nprovider = "hindsight"\naproval = "auto"\n')
    assert chat_titles(broken, [chat.document_id]) == {}
    missing = _config(tmp_path / "m", 'db = "spine.db"\n')
    assert chat_titles(missing, [chat.document_id]) == {}
    assert not (tmp_path / "m" / "spine.db").exists()
    corrupt = _config(tmp_path / "c", 'db = "spine.db"\n')
    (tmp_path / "c" / "spine.db").write_bytes(b"not a database")
    assert chat_titles(corrupt, [chat.document_id]) == {}
