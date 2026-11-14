"""spine_app.queries.overview: what the overview reads through the core's classes, from an SSOT
the real CLI wrote. None of it needs Flask."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from spine.cli import DEFAULT_DB, main
from spine.log import EventLog
from spine_app.instance import open_instance
from spine_app.queries.overview import Overview, SinkInfo, read_overview

FIX_CLAUDE_CODE = Path(__file__).parent / "fixtures" / "claude_code"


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


def test_overview_counts_chats_and_last_run(tmp_path):
    cfg = _ingested(tmp_path)
    with closing(EventLog(tmp_path / "spine.db")) as log:
        n_chats = len(log.document_overview())
    ov = read_overview(cfg, today=date(2026, 11, 14))
    assert ov.config_error is None and ov.db_error is None and not ov.db_missing
    assert ov.db_path == tmp_path / "spine.db"
    assert ov.chats_total == n_chats > 0
    assert ov.chats_by_source == {"claude-code": n_chats}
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
    ov = read_overview(inst.config_path, today=date(2026, 11, 14))
    assert ov.db_missing is True
    assert ov.db_path == inst.home / "spine.db"
    assert ov.chats_total == 0 and ov.last_run is None and ov.db_error is None
    assert not (inst.home / "spine.db").exists()


def test_without_db_the_cores_default_is_used(tmp_path):
    ov = read_overview(_config(tmp_path, ""), today=date(2026, 11, 14))
    assert ov.db_path == tmp_path / DEFAULT_DB
    assert ov.db_missing is True
    assert not (tmp_path / "knowledge").exists()


def test_corrupt_db_reports_error(tmp_path):
    cfg = _config(tmp_path, f'db = "spine.db"\n'
                            f'[[knowledge]]\npath = "{FIX_CLAUDE_CODE}"\nformat = "claude-code"\n')
    (tmp_path / "spine.db").write_bytes(b"not a database")
    ov = read_overview(cfg, today=date(2026, 11, 14))
    assert ov.db_error and not ov.db_missing
    assert ov.chats_total == 0 and ov.last_run is None
    assert len(ov.sources) == 1
    assert (tmp_path / "spine.db").read_bytes() == b"not a database"


def test_rejected_config_shows_core_message(tmp_path):
    cfg = _config(tmp_path, '[[sink]]\nname = "x"\nprovider = "hindsight"\naproval = "auto"\n')
    ov = read_overview(cfg, today=date(2026, 11, 14))
    assert "unknown key(s): aproval" in ov.config_error
    assert ov == Overview(config_error=ov.config_error)


def test_topics_counts_page_data_of_the_home_wiki(tmp_path):
    cfg = _config(tmp_path, '[[sink]]\nname = "wiki"\nprovider = "wiki"\nrepo = "wiki"\n')
    today = date(2026, 11, 14)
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
    ov = read_overview(cfg, today=date(2026, 11, 14))
    chat, code = ov.sources
    assert (chat.format, chat.path) == ("claude-chat", "knowledge/claude-chat")
    assert chat.resolved == tmp_path / "knowledge" / "claude-chat" and chat.exists is True
    assert (code.path, code.resolved, code.exists) == (str(missing), missing, False)
    assert ov.sinks == (
        SinkInfo(name="h", provider="hindsight", target="http://h:1 · b", approval="auto",
                 content=None),
        SinkInfo(name="r", provider="radar", target="http://r · ?", approval="manual",
                 content=None),
        SinkInfo(name="wiki", provider="wiki", target=str(tmp_path / "wiki"), approval="auto",
                 content=None),
    )
