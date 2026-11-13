# tests/test_cli.py
import shutil
from pathlib import Path

import pytest

from spine.cli import main
from tests.helpers import (LATIN1_REASON, dir_with_a_latin1_file, needs_an_unlistable_folder,
                           unlistable_folder)

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"
FIX_CHATGPT = Path(__file__).parent / "fixtures" / "chatgpt"

def test_cli_ingest_then_stats(tmp_path, capsys):
    db = tmp_path / "db"
    rc = main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "n_new=4" in out

    rc = main(["stats", "--db", str(db)])
    assert rc == 0
    assert "count=4" in capsys.readouterr().out

def test_cli_ingest_writes_error_log_for_bad_file(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    errlog = tmp_path / "errors.log"
    rc = main(["ingest", str(bad), "--source", "perplexity",
               "--db", str(db), "--error-log", str(errlog)])
    assert rc == 2                                   # a rejection ends the command with rc 2
    assert "bad.md" in errlog.read_text(encoding="utf-8")

def test_cli_strict_returns_rc_2_on_rejection(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    rc = main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"])
    assert rc == 2

def test_cli_export(tmp_path):
    db = tmp_path / "db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    out = tmp_path / "out.jsonl"
    rc = main(["export", str(out), "--db", str(db)])
    assert rc == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 4

def test_cli_export_then_import_roundtrip(tmp_path):
    db1 = tmp_path / "db1"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db1)])
    dump = tmp_path / "dump.jsonl"
    main(["export", str(dump), "--db", str(db1)])
    db2 = tmp_path / "db2"
    rc = main(["import", str(dump), "--db", str(db2)])
    assert rc == 0
    rc = main(["stats", "--db", str(db2)])
    assert rc == 0

def test_cli_export_import_report_events_and_deleted(tmp_path, capsys):
    db1 = tmp_path / "db1"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db1)])
    dump = tmp_path / "dump.jsonl"
    capsys.readouterr()
    assert main(["export", str(dump), "--db", str(db1)]) == 0
    assert capsys.readouterr().out.strip() == f"exported events=4 deleted=0 -> {dump}"
    db2 = tmp_path / "db2"
    assert main(["import", str(dump), "--db", str(db2)]) == 0
    assert capsys.readouterr().out.strip() == f"imported events=4 deleted=0 -> {db2}"

def test_cli_import_of_an_edited_dump_fails_with_rc_2(tmp_path, capsys):
    import json
    from spine.log import EventLog

    db1 = tmp_path / "db1"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db1)])
    dump = tmp_path / "dump.jsonl"
    main(["export", str(dump), "--db", str(db1)])
    lines = dump.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    row = json.loads(lines[3])
    row["content"] = "edited"
    lines[3] = json.dumps(row, ensure_ascii=False)
    dump.write_text("\n".join(lines) + "\n", encoding="utf-8")
    capsys.readouterr()
    db2 = tmp_path / "db2"
    assert main(["import", str(dump), "--db", str(db2)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert out[0].startswith("import failed: line 4: id mismatch on restore: ")
    log = EventLog(db2)
    assert list(log.read(0)) == []
    log.close()

def test_cli_import_of_a_missing_file_fails_with_rc_2(tmp_path, capsys):
    path = tmp_path / "nope.jsonl"
    assert main(["import", str(path), "--db", str(tmp_path / "db")]) == 2
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert out[0].startswith(f"import failed: cannot read {path}: ")

def test_cli_export_into_a_missing_directory_fails_with_rc_2(tmp_path, capsys):
    db = tmp_path / "db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    capsys.readouterr()
    out = tmp_path / "no" / "dump.jsonl"
    assert main(["export", str(out), "--db", str(db)]) == 2
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("export failed: ") and str(out) in lines[0]

def test_a_failed_export_leaves_the_earlier_dump_as_it_was(tmp_path, monkeypatch, capsys):
    from spine import export

    db = tmp_path / "db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    out = tmp_path / "backup" / "dump.jsonl"
    out.parent.mkdir()
    assert main(["export", str(out), "--db", str(db)]) == 0
    before = out.read_bytes()
    events = export._iter_events_with_offset

    def fail_after_the_first_event(log):
        yield next(events(log))
        raise OSError("disk full")

    monkeypatch.setattr(export, "_iter_events_with_offset", fail_after_the_first_event)
    capsys.readouterr()
    assert main(["export", str(out), "--db", str(db)]) == 2
    assert out.read_bytes() == before                 # the earlier dump, byte for byte
    assert list(out.parent.iterdir()) == [out]        # and no temp file left behind
    assert capsys.readouterr().out.splitlines() == [f"export failed: cannot write {out}: disk full"]

def test_cli_export_without_a_database_fails_with_rc_2(tmp_path, capsys):
    db = tmp_path / "none.db"
    dump = tmp_path / "dump.jsonl"
    assert main(["export", str(dump), "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [f"export failed: no database at {db}"]
    assert not db.exists() and not dump.exists()   # no empty database, no empty dump

def test_cli_sync_against_fake(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    rc = cli.main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "knowledge",
                   "--base-url", "http://x"])
    assert rc == 0 and fake.calls == 1

def test_cli_rejects_unknown_source(capsys):
    import pytest
    with pytest.raises(SystemExit):              # argparse exits on an invalid choice
        main(["ingest", "x.md", "--source", "nope", "--db", "y"])
    assert "invalid choice" in capsys.readouterr().err


def _toml(tmp_path, text, name="spine.toml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _enrich_block(tmp_path, areas="ai\nhomelab\nmedical\ngarden\n"):
    """An [enrich] table whose area list (`areas.txt` in tmp_path) holds `areas`."""
    area_file = tmp_path / "areas.txt"
    area_file.write_text(areas, encoding="utf-8")
    return f'[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "{area_file}"\n'


def _enrich_all(db, areas):
    """Store a current enrichment with `areas` for every chat in the SSOT, as `spine enrich`
    would."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    log = EventLog(db)
    try:
        for document_id in log.document_ids():
            put_enrichment(db, log, document_id, areas=areas)
    finally:
        log.close()


def test_cli_explicit_missing_config_is_hard_error(tmp_path, capsys):
    rc = main(["stats", "--config", str(tmp_path / "nope.toml")])
    assert rc == 2
    assert "config" in capsys.readouterr().out.lower()


def test_cli_stats_uses_db_from_config(tmp_path, capsys):
    # ingest into a known db, then point stats at it purely via config.
    db = tmp_path / "fromcfg.db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    cfg = _toml(tmp_path, f'db = "{db}"\n')
    rc = main(["stats", "--config", str(cfg)])
    assert rc == 0
    assert "count=4" in capsys.readouterr().out


def test_cli_db_flag_overrides_config(tmp_path, capsys):
    db = tmp_path / "real.db"
    main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    cfg = _toml(tmp_path, 'db = "/nonexistent/should-not-be-used.db"\n')
    rc = main(["stats", "--config", str(cfg), "--db", str(db)])  # flag wins
    assert rc == 0
    assert "count=4" in capsys.readouterr().out


def test_cli_ingest_all_from_config(tmp_path, capsys):
    # two knowledge entries: a perplexity dir and a chatgpt folder (conversations.json).
    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "all.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "{FIX}"
format = "perplexity"

[[knowledge]]
path = "{gpt_dir}"
format = "chatgpt"
""")
    rc = main(["ingest", "--config", str(cfg)])      # no path, no --source
    assert rc == 0
    out = capsys.readouterr().out
    assert "[perplexity]" in out and "[chatgpt]" in out   # both entries' per-entry lines
    # TOTAL line aggregates across entries: 4 perplexity .md + 1 chatgpt conversations.json
    assert "TOTAL n_files=5" in out
    # both sources landed in the same db:
    main(["stats", "--config", str(cfg)])
    stats_out = capsys.readouterr().out
    assert "perplexity" in stats_out and "chatgpt" in stats_out


def test_cli_ingest_no_path_no_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                        # no ./spine.toml here
    rc = main(["ingest"])
    assert rc == 2
    assert "knowledge" in capsys.readouterr().out.lower()


def test_cli_ingest_single_still_works(tmp_path, capsys):
    db = tmp_path / "one.db"
    rc = main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)])
    assert rc == 0
    assert "n_new=4" in capsys.readouterr().out


def test_cli_sync_args_from_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "s.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    captured = {}

    def fake_build(resolved, prepared):
        captured["provider"] = resolved.config.provider
        captured["base_url"] = resolved.config.base_url
        captured["bank"] = resolved.config.bank
        captured["api_key"] = resolved.config.api_key
        return FakeSink()

    monkeypatch.setattr(cli, "_build_sink", fake_build)
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://cfg-host:8989"
bank = "knowledge"
api_key = "cfgtok"
""")
    rc = main(["sync", "--config", str(cfg)])         # no sink flags
    assert rc == 0
    assert captured == {"provider": "hindsight", "base_url": "http://cfg-host:8989",
                        "bank": "knowledge", "api_key": "cfgtok"}


def test_cli_sync_flag_overrides_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "s.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    captured = {}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        captured.update(base_url=resolved.config.base_url) or FakeSink()))
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://cfg-host:8989"
bank = "knowledge"
""")
    rc = main(["sync", "--config", str(cfg), "--base-url", "http://flag-host:1"])
    assert rc == 0
    assert captured["base_url"] == "http://flag-host:1"   # flag wins over config


def test_cli_sync_missing_sink_config_errors(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)                            # no ./spine.toml, no flags
    rc = main(["sync"])
    assert rc == 2
    err = capsys.readouterr().out.lower()
    assert "base-url" in err or "bank" in err or "provider" in err


def test_cli_sync_unknown_provider_in_config_errors(tmp_path, capsys):
    cfg = _toml(tmp_path, f"""
db = "{tmp_path / 's.db'}"

[[sink]]
name = "main"
provider = "bogus"
base_url = "http://x"
bank = "knowledge"
""")
    rc = main(["sync", "--config", str(cfg)])
    assert rc == 2
    out = capsys.readouterr().out.lower()
    assert "bogus" in out and "hindsight" in out   # names the bad value + the valid option(s)


def test_cli_run_ingests_then_syncs(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "{gpt_dir}"
format = "chatgpt"

[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
""")
    rc = main(["run", "--config", str(cfg)])
    assert rc == 0
    assert fake.calls >= 1          # sync ran after ingest and projected the conversation(s)


def test_cli_ingest_all_continues_past_bad_entry(tmp_path, capsys):
    db = tmp_path / "mix.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"

[[knowledge]]
path = "{tmp_path / 'missing-dir'}"
format = "chatgpt"

[[knowledge]]
path = "{FIX}"
format = "perplexity"
""")
    rc = main(["ingest", "--config", str(cfg)])
    assert rc == 2                                   # non-strict: bad entry rejected, rest run
    out = capsys.readouterr().out
    assert "REJECTED" in out                         # the bad entry was reported
    # the good entry still landed in the db:
    main(["stats", "--config", str(cfg)])
    assert "perplexity" in capsys.readouterr().out


def test_ingest_with_a_rejected_file_ends_with_rc_2(tmp_path, capsys):
    folder, latin1 = dir_with_a_latin1_file(tmp_path, BASE)
    db = tmp_path / "db"
    assert main(["ingest", str(folder), "--source", "perplexity", "--db", str(db)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert f"    REJECTED {latin1}: {LATIN1_REASON}" in out
    assert out[-1] == ("TOTAL n_files=2 n_new=4 n_duplicate=0 n_deleted=0 n_skipped=0 "
                       "n_rejected=1")
    r = _runs(db)[0]
    assert r.rc == 2
    assert r.details["ingest"]["rejected"] == [[str(latin1), LATIN1_REASON]]


def test_strict_abort_in_a_folder_names_the_broken_file(tmp_path, capsys):
    folder, latin1 = dir_with_a_latin1_file(tmp_path, BASE)
    db = tmp_path / "db"
    assert main(["ingest", str(folder), "--source", "perplexity", "--db", str(db),
                 "--strict"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        f"strict abort [perplexity {folder}]: {latin1}: {LATIN1_REASON}"]


@needs_an_unlistable_folder
def test_ingest_of_a_folder_that_cannot_be_listed_ends_with_rc_2(tmp_path, capsys):
    db = tmp_path / "db"
    with unlistable_folder(tmp_path, BASE) as folder:
        assert main(["ingest", str(folder), "--source", "perplexity", "--db", str(db)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[1].startswith(f"    REJECTED {folder}: cannot read {folder}: [Errno 13] ")
    assert out[-1] == ("TOTAL n_files=1 n_new=0 n_duplicate=0 n_deleted=0 n_skipped=0 "
                       "n_rejected=1")


def test_run_goes_on_after_a_rejected_file_and_ends_with_rc_2(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    folder, _ = dir_with_a_latin1_file(tmp_path, BASE)
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    cfg = _toml(tmp_path, f'db = "{db}"\n\n[[knowledge]]\npath = "{folder}"\n'
                          f'format = "perplexity"\n' + _ONE_SINK)
    assert main(["run", "--config", str(cfg)]) == 2
    assert fake.calls >= 1                           # the sync ran
    r = _runs(db)[0]
    assert (r.command, r.rc) == ("run", 2) and r.details["ingest"]["n_rejected"] == 1


def test_ingest_with_an_unwritable_error_log_fails_with_rc_2(tmp_path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    errlog = tmp_path / "no" / "errors.log"          # its folder does not exist
    assert main(["ingest", str(bad), "--source", "perplexity", "--db", str(db),
                 "--error-log", str(errlog)]) == 2
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("ingest: cannot write the error log: ")
    assert _runs(db)[0].details["error"] == last


def test_cli_sync_tags_filter_routes(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
""" + _enrich_block(tmp_path))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    _enrich_all(db, ("medical",))                                # doc now enriched as medical

    med = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: med)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "med", "--tags", "medical"])
    assert rc == 0 and med.calls >= 1                            # matching filter -> pushed

    gard = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: gard)
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "garden", "--tags", "garden"])
    assert rc == 0 and gard.calls == 0                           # non-match -> excluded


_NON_LLM_MSG = ("sink {name!r}: needs areas from the enrichment but no [enrich] is configured "
                "(non-LLM mode)")


def test_cli_tags_filter_without_enrich_is_a_config_error(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://x"
bank = "med"
tags = ["medical"]
[[sink]]
name = "all"
provider = "hindsight"
base_url = "http://x"
bank = "all"
""")
    sinks = {}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    msg = _NON_LLM_MSG.format(name="med")
    assert msg in out.splitlines() and out.count("non-LLM mode") == 1   # printed once
    cur = CursorStore(db)
    assert cur.get("hindsight", "med") == 0                # the filtered sink did not run at all
    assert cur.failures_get("hindsight", "med") == set()   # ...and parked nothing
    cur.close()
    assert sinks["all"].calls == 1                         # the other sink still ran
    r = _runs(db)[0]
    assert r.details["sinks"]["med"] == {"error": msg}
    assert r.details["sinks"]["all"]["n_items"] == 1


def test_cli_tags_flag_without_enrich_is_a_config_error(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml -> no [enrich]
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    capsys.readouterr()
    assert main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
                 "--base-url", "http://x", "--tags", "medical"]) == 2
    assert _NON_LLM_MSG.format(name="(flags)") in capsys.readouterr().out.splitlines()
    assert fake.calls == 0


class _Ok:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _hindsight_posts(monkeypatch) -> list:
    """Let the real HindsightSink (built by the CLI) post into a stubbed urlopen; returns the
    list the posted items land in."""
    import json
    from spine.sink import hindsight
    posted = []

    def fake_urlopen(req, timeout):
        posted.extend(json.loads(req.data)["items"])
        return _Ok()

    monkeypatch.setattr(hindsight.urllib.request, "urlopen", fake_urlopen)
    return posted


def test_cli_hindsight_waits_for_a_current_enrichment_when_enrich_configured(tmp_path,
                                                                            monkeypatch):
    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK + _enrich_block(tmp_path))
    posted = _hindsight_posts(monkeypatch)
    assert main(["ingest", "--config", str(cfg)]) == 0
    assert main(["sync", "--config", str(cfg)]) == 0
    assert posted == []                                    # not enriched yet: Hindsight waits
    assert _runs(db)[0].details["sinks"]["main"]["n_deferred"] == 1

    _enrich_all(db, ("ai",))
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [item["tags"] for item in posted] == [["ai"]]   # pushed once, already with its areas


def test_cli_hindsight_pushes_immediately_without_enrich(tmp_path, monkeypatch):
    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK)
    posted = _hindsight_posts(monkeypatch)
    assert main(["run", "--config", str(cfg)]) == 0
    assert len(posted) == 1 and "tags" not in posted[0]    # non-LLM mode: at once, no tags
    assert _runs(db)[0].details["sinks"]["main"]["n_deferred"] == 0


def test_cli_without_enrich_a_stored_enrichment_adds_no_tags(tmp_path, monkeypatch):
    """Non-LLM mode delivers without tags, even where an enrichment is stored (say, from before
    [enrich] was removed from the config)."""
    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK)
    assert main(["ingest", "--config", str(cfg)]) == 0
    _enrich_all(db, ("ai",))
    posted = _hindsight_posts(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert len(posted) == 1 and "tags" not in posted[0]    # delivered, with tags == ()


def _pre(log, store, sink, tags=(), cfg=None):
    """cli._preconditions_for for `sink` (named 's') as `sync` calls it."""
    from spine import cli
    from spine.config import SinkConfig
    from spine.sink import ResolvedSink
    resolved = ResolvedSink(SinkConfig(name="s", provider="hindsight", tags=tuple(tags)))
    enrich = cfg.enrich if cfg else None
    area_list, area_error = cli._area_list(enrich)
    return cli._preconditions_for(resolved, sink, log, store, enrich, area_list=area_list,
                                  area_error=area_error)


def _enrich_cfg(areas):
    from spine.config import Config, EnrichConfig
    return Config(enrich=EnrichConfig(base_url="http://x", model="m", areas=str(areas)))


def test_cli_preconditions_follow_requires_uses_and_enrich(tmp_path):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from spine.sink.hindsight import HindsightSink
    from spine.sink.preconditions import EnrichmentCurrent
    from spine.sink.radar import RadarSink

    areas = tmp_path / "areas.txt"
    areas.write_text("ai\nhomelab\n", encoding="utf-8")
    db = tmp_path / "t.db"
    log, store = EventLog(db), EnrichStore(db)
    enrich = _enrich_cfg(areas)
    hindsight, radar = HindsightSink("http://x", "k"), RadarSink("http://x", "r")

    class _RequiresAreas:                                  # a sink type that cannot do without
        namespace = ""
        requires = frozenset({"areas"})

    def pre(sink, tags=(), cfg=None):
        return _pre(log, store, sink, tags, cfg)

    assert pre(radar) == ([], None)                        # needs nothing, uses nothing
    assert pre(radar, cfg=enrich) == ([], None)            # the radar uses no enrichment
    assert pre(hindsight) == ([], None)                    # uses areas, but no [enrich]: at once
    (gate,), error = pre(hindsight, cfg=enrich)            # uses areas and [enrich] exists
    assert error is None and isinstance(gate, EnrichmentCurrent) and gate.store is store
    (gate,), error = pre(radar, tags=("ai",), cfg=enrich)  # a tags filter needs areas
    assert error is None and isinstance(gate, EnrichmentCurrent)
    assert pre(radar, tags=("ai",)) == ([], _NON_LLM_MSG.format(name="s"))
    assert pre(_RequiresAreas()) == ([], _NON_LLM_MSG.format(name="s"))
    (gate,), error = pre(_RequiresAreas(), cfg=enrich)
    assert error is None and isinstance(gate, EnrichmentCurrent)

    gone = tmp_path / "gone.txt"                           # configured, but cannot be read
    unreadable = _enrich_cfg(gone)
    gone_msg = (f"sink 's': the [enrich] area list {str(gone)!r} cannot be read "
                f"(No such file or directory)")
    assert pre(radar, cfg=unreadable) == ([], None)        # needs nothing: unaffected
    (gate,), error = pre(hindsight, cfg=unreadable)        # only uses areas: waits, no error
    assert error is None and isinstance(gate, EnrichmentCurrent)
    assert pre(radar, tags=("ai",), cfg=unreadable) == ([], gone_msg)   # the filter needs it

    invalid = tmp_path / "invalid.txt"                     # readable, but not an area list
    invalid.write_text("Medical\n", encoding="utf-8")
    assert pre(radar, tags=("ai",), cfg=_enrich_cfg(invalid)) == ([], (
        f"sink 's': the [enrich] area list is invalid: {invalid}:1: area 'Medical' is not a "
        f"lowercase slug (a-z, 0-9, '-')"))
    (gate,), error = pre(hindsight, cfg=_enrich_cfg(invalid))
    assert error is None and isinstance(gate, EnrichmentCurrent)
    log.close(); store.close()


def test_cli_requires_summary_waits_and_requires_unknown_is_an_error(tmp_path):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from spine.sink.preconditions import EnrichmentCurrent

    areas = tmp_path / "areas.txt"
    areas.write_text("ai\n", encoding="utf-8")
    db = tmp_path / "t.db"
    log, store = EventLog(db), EnrichStore(db)
    enrich = _enrich_cfg(areas)

    def sink(**declared):
        return type("_Sink", (), {"namespace": "", **declared})()

    (gate,), error = _pre(log, store, sink(requires=frozenset({"summary"})), cfg=enrich)
    assert error is None and isinstance(gate, EnrichmentCurrent)
    (gate,), error = _pre(log, store, sink(uses=frozenset({"topics"})), cfg=enrich)
    assert error is None and isinstance(gate, EnrichmentCurrent)
    assert _pre(log, store, sink(requires=frozenset({"bogus", "summary"})), cfg=enrich) == (
        [], "sink 's': needs bogus, which the enrichment does not provide")
    assert _pre(log, store, sink(requires=frozenset({"summary"}))) == (
        [], "sink 's': needs summary from the enrichment but no [enrich] is configured "
            "(non-LLM mode)")
    assert _pre(log, store, sink(requires=frozenset({"summary"})), tags=("ai",)) == (
        [], "sink 's': needs areas, summary from the enrichment but no [enrich] is configured "
            "(non-LLM mode)")
    assert _pre(log, store, sink(uses=frozenset({"summary"}))) == ([], None)   # non-LLM: at once
    log.close(); store.close()


_WAITING_WARNING = ("  WARNING: 1 conversation(s) wait for a current enrichment and none were "
                    "pushed — run `spine enrich` (or `run --enrich`).")


def test_cli_sync_warns_when_nothing_enriched_yet(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["medical"]
""" + _enrich_block(tmp_path))
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0                                  # deferral is NOT a failure
    out = capsys.readouterr().out
    assert _WAITING_WARNING in out.splitlines()
    assert "deferred=1" in out and fake.calls == 0


def test_cli_sync_tags_flag_overrides_config(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
tags = ["garden"]
""" + _enrich_block(tmp_path))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    _enrich_all(db, ("medical",))
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    # config filter is garden (would exclude the medical doc); --tags medical must
    # OVERRIDE config -> the doc matches -> pushed.
    rc = cli.main(["sync", "--config", str(cfg), "--bank", "med", "--tags", "medical"])
    assert rc == 0 and fake.calls >= 1          # flag wins over config tags


# --- multi-sink fan-out -------------------------------------------------------------------

_TWO_SINKS = """
[[sink]]
name = "a"
provider = "hindsight"
base_url = "http://x"
bank = "bank-a"
[[sink]]
name = "b"
provider = "hindsight"
base_url = "http://x"
bank = "bank-b"
"""


def _ingest_one(tmp_path):
    from spine.ingest import ingest_path
    from spine.log import EventLog
    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    return db


def test_cli_sync_fans_out_to_all_sinks(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # no --sink -> every sink, declaration order


def test_cli_sync_sink_flag_narrows_then_allows_override(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    # --sink b picks one; --bank then overrides THAT sink's bank (allowed once narrowed to one)
    rc = cli.main(["sync", "--config", str(cfg), "--sink", "b", "--bank", "override"])
    assert rc == 0
    assert seen == ["override"]


def test_cli_sync_override_flag_without_sink_is_error(tmp_path, capsys):
    cfg = _toml(tmp_path, f'db = "{tmp_path / "t.db"}"\n' + _TWO_SINKS)
    rc = main(["sync", "--config", str(cfg), "--bank", "x"])   # ambiguous across 2 sinks
    assert rc == 2
    out = capsys.readouterr().out
    assert "--sink" in out and "--bank" in out


def test_cli_sync_unknown_sink_name_is_error(tmp_path, capsys):
    cfg = _toml(tmp_path, f'db = "{tmp_path / "t.db"}"\n' + _TWO_SINKS)
    rc = main(["sync", "--config", str(cfg), "--sink", "nope"])
    assert rc == 2
    out = capsys.readouterr().out
    assert "nope" in out and "defined" in out                  # lists the valid names


def test_cli_run_fans_out_to_all_sinks(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{gpt_dir}"\n'
                          f'format = "chatgpt"\n' + _TWO_SINKS)
    seen = []
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        seen.append(resolved.config.bank) or FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["run", "--config", str(cfg)])
    assert rc == 0
    assert seen == ["bank-a", "bank-b"]          # ingest once, then sync fans out to both


def test_cli_sync_fanout_applies_per_sink_routing(tmp_path, monkeypatch):
    # One medical doc, two routed sinks in ONE fan-out run: the medical sink takes it, the
    # garden sink excludes it. This is the multi-bank routing workflow in a single command.
    from spine import cli
    from spine.sink.base import FakeSink

    db = tmp_path / "t.db"
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[knowledge]]
path = "{BASE}"
format = "perplexity"
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://x"
bank = "med-bank"
tags = ["medical"]
[[sink]]
name = "garden"
provider = "hindsight"
base_url = "http://x"
bank = "garden-bank"
tags = ["garden"]
""" + _enrich_block(tmp_path))
    assert cli.main(["ingest", "--config", str(cfg)]) == 0
    _enrich_all(db, ("medical",))                                # doc enriched as medical

    by_bank = {}

    def build(resolved, prepared):
        by_bank[resolved.config.bank] = FakeSink(namespace=resolved.config.bank)
        return by_bank[resolved.config.bank]

    monkeypatch.setattr(cli, "_build_sink", build)
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    assert by_bank["med-bank"].calls >= 1        # medical matched the med filter
    assert by_bank["garden-bank"].calls == 0     # excluded from the garden sink


def test_cli_sync_one_sink_failure_does_not_block_others(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)

    class Boom:                                  # a sink whose every upsert errors
        def __init__(self, namespace):
            self.namespace = namespace

        def upsert(self, doc, *, async_=False):
            raise RuntimeError("boom")

    good = FakeSink(namespace="bank-b")
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        Boom("bank-a") if resolved.config.bank == "bank-a" else good))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 2                               # the failing sink makes the overall rc nonzero
    assert good.calls >= 1                        # ...but the healthy sink still ran (isolation)


def test_each_sink_is_built_from_its_own_values_only(tmp_path, monkeypatch):
    """In fan-out, every sink is built from its own [[sink]] alone: the second sink keeps its
    constructor's defaults (timeout, no api_key), nothing the first one set."""
    from spine import cli
    from spine.sink import SINK_BUILDERS
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\nauthor = "Ada Example"\n' + """
[[sink]]
name = "a"
provider = "hindsight"
base_url = "http://a"
bank = "a"
api_key = "ka"
timeout = 5
with_author = true
[[sink]]
name = "b"
provider = "radar"
base_url = "http://b"
bank = "b"
""")
    built = {}

    def build(resolved, prepared):
        # The real builder; nothing is ever posted to it.
        built[resolved.config.name] = SINK_BUILDERS[resolved.config.provider](resolved, prepared)
        return FakeSink(resolved.config.bank)

    monkeypatch.setattr(cli, "_build_sink", build)
    assert main(["sync", "--config", str(cfg)]) == 0
    a, b = built["a"], built["b"]
    assert (a._timeout, a._api_key, a._author) == (5.0, "ka", "Ada Example")
    assert (b._timeout, b._api_key) == (120.0, None)


def test_cli_sync_fanout_advances_each_cursor_independently(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        FakeSink(namespace=resolved.config.bank)))
    assert cli.main(["sync", "--config", str(cfg)]) == 0
    cur = CursorStore(db)
    a, b = cur.get("hindsight", "bank-a"), cur.get("hindsight", "bank-b")
    cur.close()
    assert a > 0 and b > 0 and a == b            # each bank got its own cursor, both at head


def test_cli_sync_replay_re_pushes_every_sink(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS)
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        FakeSink(namespace=resolved.config.bank)))
    assert cli.main(["sync", "--config", str(cfg)]) == 0        # advances both cursors to head

    counts = {}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        counts.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    assert cli.main(["sync", "--config", str(cfg), "--replay"]) == 0
    assert counts["bank-a"].calls >= 1 and counts["bank-b"].calls >= 1   # replay rebuilt both


def test_cli_sync_warns_on_two_sinks_sharing_a_bank(tmp_path, monkeypatch, capsys):
    # Two distinctly-named sinks pointing at the same (provider, bank) share one cursor — the
    # second would project nothing. Config-level dup-NAME rejection can't catch this, so sync warns.
    from spine import cli
    from spine.sink.base import FakeSink

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f"""
db = "{db}"
[[sink]]
name = "first"
provider = "hindsight"
base_url = "http://x"
bank = "shared"
[[sink]]
name = "second"
provider = "hindsight"
base_url = "http://x"
bank = "shared"
""")
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        FakeSink(namespace=resolved.config.bank)))
    rc = cli.main(["sync", "--config", str(cfg)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "WARNING" in out and "second" in out and "first" in out   # names the collision


def test_cli_sync_falsey_override_flag_still_requires_sink(tmp_path, capsys):
    # --timeout 0 is falsey (0.0 == False) but was still given — it must trip the multi-sink
    # gate, not slip through and apply to every sink.
    cfg = _toml(tmp_path, f'db = "{tmp_path / "t.db"}"\n' + _TWO_SINKS)
    rc = main(["sync", "--config", str(cfg), "--timeout", "0"])
    assert rc == 2
    out = capsys.readouterr().out                # readouterr() drains the buffer — capture once
    assert "--sink" in out and "--timeout" in out


def test_ingest_source_without_path_is_rejected(tmp_path, capsys):
    rc = main(["ingest", "--source", "perplexity", "--db", str(tmp_path / "db")])
    assert rc == 2
    assert "only applies to a single explicit path" in capsys.readouterr().out


def test_ingest_ingested_at_without_path_is_rejected(tmp_path, capsys):
    rc = main(["ingest", "--ingested-at", "2025-01-01", "--db", str(tmp_path / "db")])
    assert rc == 2
    assert "only applies to a single explicit path" in capsys.readouterr().out


def test_cli_sync_reports_finish_failure(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    class _FailingFinishSink(FakeSink):
        def finish(self):
            raise RuntimeError("push rejected")

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()
    sink = _FailingFinishSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: sink)
    rc = cli.main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "knowledge",
                   "--base-url", "http://x"])
    assert rc == 2 and sink.calls == 1
    assert "  FINISH FAILED: push rejected" in capsys.readouterr().out.splitlines()


def test_cli_ingest_report_prints_n_deleted(tmp_path, capsys):
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (doc,) = log.document_ids()
    log.mark_deleted(doc, [doc], "2026-06-06T00:00:00+00:00")
    log.purge_document(doc)
    log.close()
    capsys.readouterr()
    assert main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)]) == 0
    entry, total = capsys.readouterr().out.splitlines()
    assert "n_new=0 n_duplicate=0 n_deleted=4 " in entry
    assert total.startswith("TOTAL ") and "n_new=0 n_duplicate=0 n_deleted=4 " in total


# --- spine delete / spine docs -----------------------------------------------------------------

LORA = FIX / "How Creating a LoRA for Image Generating AI Works.md"

_ONE_SINK = """
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
"""


class _FailingDeleteSink:
    namespace = "knowledge"

    def upsert(self, doc, *, async_=False):
        pass

    def delete(self, document_ids):
        raise RuntimeError("HTTP 500")


def _delete_setup(tmp_path, monkeypatch, sink, sinks_toml=_ONE_SINK):
    """An SSOT holding BASE (one chat, 4 events), a spine.toml pointing at it, and every
    sink built as `sink`."""
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "d.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (doc,) = log.document_ids()
    log.close()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: sink)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + sinks_toml)
    return db, doc, cfg


def _log_state(db, doc):
    from spine.log import EventLog
    log = EventLog(db)
    try:
        return len(log.events_for_document(doc)), log.is_deleted(doc)
    finally:
        log.close()


def test_cli_delete_without_yes_previews_and_aborts(tmp_path, monkeypatch, capsys):
    from spine.sink.base import FakeSink
    fake = FakeSink()
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, fake)
    capsys.readouterr()
    rc = main(["delete", doc, "--config", str(cfg)])
    assert rc == 2
    out = capsys.readouterr().out
    assert doc in out and "Wie kann ich aus Perplexity meine Chats exportieren?" in out
    assert "events: 4" in out and "branches: 1" in out and "main" in out
    assert out.rstrip().endswith("re-run with --yes to delete")
    assert _log_state(db, doc) == (4, False) and fake.deleted == []


def test_cli_delete_with_yes_deletes_everywhere(tmp_path, monkeypatch, capsys):
    from spine.enrich.store import EnrichStore
    from spine.log import EventLog
    from spine.sink.base import FakeSink
    from tests.enrich_helpers import put_enrichment
    fake = FakeSink()
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, fake)
    log = EventLog(db)
    put_enrichment(db, log, doc)
    log.close()
    capsys.readouterr()
    rc = main(["delete", doc, "--yes", "--config", str(cfg)])
    assert rc == 0
    assert "  main: deleted" in capsys.readouterr().out.splitlines()
    assert _log_state(db, doc) == (0, True) and fake.deleted == [doc]
    store = EnrichStore(db)
    try:
        assert store.get(doc) is None                    # its enrichment is dropped too
    finally:
        store.close()


def test_cli_delete_failed_sink_rc2_then_rerun_resumes(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, _FailingDeleteSink())
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    assert "  main: failed: HTTP 500" in capsys.readouterr().out.splitlines()
    assert _log_state(db, doc) == (0, True)

    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    assert main(["delete", doc, "--config", str(cfg)]) == 2          # preview of the retry
    assert "already deleted, will retry sink deletions" in capsys.readouterr().out
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    assert "  main: deleted" in capsys.readouterr().out.splitlines()
    assert fake.deleted == [doc]


def test_cli_delete_unknown_document_errors(tmp_path, monkeypatch, capsys):
    from spine.sink.base import FakeSink
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink())
    capsys.readouterr()
    assert main(["delete", "perplexity:nope", "--yes", "--config", str(cfg)]) == 2
    assert "unknown document: perplexity:nope" in capsys.readouterr().out
    assert _log_state(db, doc) == (4, False)


def test_cli_delete_v1_database_errors(tmp_path, monkeypatch, capsys):
    import sqlite3
    from spine.sink.base import FakeSink
    fake = FakeSink()
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, fake)
    con = sqlite3.connect(str(db))
    con.execute("CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
                "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END;")
    con.commit()
    con.close()
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2           # the preview refuses too
    assert "fresh V2 database" in capsys.readouterr().out
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    assert "fresh V2 database" in capsys.readouterr().out
    assert fake.deleted == []                                        # no sink was called
    assert _log_state(db, doc) == (4, False)                         # all events, not listed


def test_cli_delete_without_sink_config_errors(tmp_path, monkeypatch, capsys):
    from spine.sink.base import FakeSink
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml="")
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.startswith("delete: ") and "[[sink]]" in out
    assert _log_state(db, doc) == (4, False)


def test_cli_delete_unknown_sink_name_errors(tmp_path, monkeypatch, capsys):
    from spine.sink.base import FakeSink
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink())
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "nope", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.startswith("delete: unknown --sink 'nope'")
    assert _log_state(db, doc) == (4, False)


class _NoDeleteSink:
    """A sink without the optional delete hook (like RadarSink)."""
    namespace = "r"

    def upsert(self, doc, *, async_=False):
        pass


def test_cli_delete_with_sink_names_the_deleting_sinks_it_did_not_touch(tmp_path, monkeypatch,
                                                                         capsys):
    from spine import cli
    from spine.sink.base import FakeSink
    three = _ONE_SINK + """
[[sink]]
name = "team"
provider = "hindsight"
base_url = "http://x"
bank = "team"

[[sink]]
name = "radar"
provider = "radar"
base_url = "http://x"
bank = "r"
"""
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=three)
    by_bank = {"knowledge": FakeSink(), "team": FakeSink(), "r": _NoDeleteSink()}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        by_bank[resolved.config.bank]))
    hint = "not touched: team — re-run without --sink to delete there too"
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "main", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == hint                       # the radar cannot delete, so it is not named
    assert by_bank["knowledge"].deleted == [doc] and by_bank["team"].deleted == []

    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0      # every sink: no hint
    assert hint not in capsys.readouterr().out
    assert by_bank["team"].deleted == [doc]
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "not touched: main — re-run without --sink to delete there too")


def test_cli_delete_removes_the_chat_from_every_sink_and_forgets_approvals(tmp_path, monkeypatch,
                                                                            capsys):
    from spine import cli
    from spine.approvals import Approval, ApprovalStore
    from spine.sink.base import FakeSink
    two = _ONE_SINK + """
[[sink]]
name = "team"
provider = "hindsight"
base_url = "http://x"
bank = "team"
approval = "manual"
"""
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=two)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team")}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        by_name[resolved.config.name]))
    store = ApprovalStore(db)
    store.set(Approval("team", doc, "approved", "cfp", "2026-06-06T00:00:00+00:00"))
    store.close()
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert "  main: deleted" in out and "  team: deleted" in out
    assert by_name["main"].deleted == [doc] and by_name["team"].deleted == [doc]
    assert _log_state(db, doc) == (0, True)
    store = ApprovalStore(db)
    try:
        assert store.get("team", doc) is None
    finally:
        store.close()


def test_cli_sync_holds_back_unapproved_chats_for_a_manual_sink_only(tmp_path, monkeypatch,
                                                                       capsys):
    from spine import cli
    from spine.approvals import ApprovalGate, ApprovalStore
    from spine.log import EventLog
    from spine.sink.base import FakeSink
    from spine.sink.cursor import CursorStore
    two = _ONE_SINK + """
[[sink]]
name = "team"
provider = "hindsight"
base_url = "http://x"
bank = "team"
approval = "manual"
"""
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=two)
    by_name = {"main": FakeSink("knowledge"), "team": FakeSink("team")}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        by_name[resolved.config.name]))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert set(by_name["main"].docs) == {doc} and by_name["team"].calls == 0
    assert out == [
        "--- sink: main ---",
        f"[1/1] {doc} -> 1 items",
        "new_events=4 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0",
        "--- sink: team ---",
        f"[1/1] {doc} -> 0 items",
        "new_events=4 conversations=1 items=0 deferred=0 excluded=0 failed=0 unapproved=1",
        "  1 conversation(s) await approval: spine approvals --sink team"]
    (r,) = _runs(db)
    assert r.details["sinks"]["team"]["n_unapproved"] == 1
    assert r.details["sinks"]["main"]["n_unapproved"] == 0

    # An approval is kept per [[sink]] name; the retry list per (provider, bank).
    log, store, cursor = EventLog(db), ApprovalStore(db), CursorStore(db)
    ApprovalGate(log, store, "team").decide(doc, "approved", "2026-06-07T00:00:00+00:00")
    cursor.failures_add("hindsight", "team", doc)
    log.close(); store.close(); cursor.close()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(by_name["team"].docs) == {doc}


def test_cli_with_author_hands_the_instance_author_to_the_builder(tmp_path, monkeypatch):
    """`author` reaches only the with_author sink; the sink after it gets None, not a leftover.
    The real hindsight builder turns it into the author context."""
    from spine import cli
    from spine.log import EventLog
    from spine.sink import SINK_BUILDERS
    from spine.sink.base import FakeSink
    from spine.branches import enumerate_branches
    from spine.sink.render import author_context, render_branch
    team_first = 'author = "Ada Example"\n' + """
[[sink]]
name = "team"
provider = "hindsight"
base_url = "http://x"
bank = "team"
with_author = true
""" + _ONE_SINK
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml=team_first)
    authors, built = {}, {}

    def fake_build(resolved, prepared):
        authors[resolved.config.name] = resolved.author
        # The real builder; nothing is ever posted to it.
        built[resolved.config.name] = SINK_BUILDERS[resolved.config.provider](resolved, prepared)
        return FakeSink(resolved.config.bank)

    monkeypatch.setattr(cli, "_build_sink", fake_build)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert authors == {"team": "Ada Example", "main": None}
    log = EventLog(db)
    (branch,) = enumerate_branches(log.events_for_document(doc))
    log.close()
    plain = render_branch(branch)
    assert built["team"].render(branch).context == author_context("Ada Example", plain.context)
    assert built["main"].render(branch) == plain


def test_cli_docs_lists_matching_chats(tmp_path, capsys):
    from spine.ingest import ingest_path
    from spine.log import EventLog

    db = tmp_path / "docs.db"
    log = EventLog(db)
    ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (base_doc,) = log.document_ids()
    ingest_path(LORA, source="perplexity", log=log, now="2026-06-07T00:00:00+00:00")
    (lora_doc,) = set(log.document_ids()) - {base_doc}
    n_lora = len(log.events_for_document(lora_doc))
    log.close()
    capsys.readouterr()

    assert main(["docs", "--db", str(db), "--match", "lora"]) == 0
    (line,) = capsys.readouterr().out.splitlines()
    assert line == (f"{lora_doc}  perplexity  2026-06-07T00:00:00+00:00  {n_lora}  "
                    f"How Creating a LoRA for Image Generating AI Works")

    assert main(["docs", "--db", str(db)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [ln.split("  ")[0] for ln in lines] == [lora_doc, base_doc]    # newest first

    assert main(["docs", "--db", str(db), "--source", "chatgpt"]) == 0
    assert capsys.readouterr().out == ""


# --- run log ------------------------------------------------------------------------------------

_INGEST_COUNTS = {"n_files", "n_new", "n_duplicate", "n_skipped", "n_rejected", "n_deleted",
                  "rejected"}
_SINK_COUNTS = {"n_new_events", "n_conversations", "n_items", "n_deferred", "n_excluded",
                "n_unapproved", "n_failed", "finish_error"}


def _runs(db, n=10):
    from spine.runlog import RunLog
    rl = RunLog(db)
    try:
        return rl.last(n)
    finally:
        rl.close()


def test_cli_run_records_exactly_one_entry_with_ingest_and_sink_counts(tmp_path, monkeypatch):
    from spine import cli
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    gpt_dir = tmp_path / "gpt"
    gpt_dir.mkdir()
    src = (FIX_CHATGPT / "linear.json").read_text(encoding="utf-8")
    (gpt_dir / "conversations.json").write_text(src, encoding="utf-8")
    db = tmp_path / "run.db"
    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: fake)
    cfg = _toml(tmp_path, f'db = "{db}"\n\n[[knowledge]]\npath = "{gpt_dir}"\n'
                          f'format = "chatgpt"\n' + _ONE_SINK)

    assert main(["run", "--config", str(cfg)]) == 0

    (r,) = _runs(db)                       # run syncs internally, yet there is one entry
    assert (r.command, r.rc) == ("run", 0)
    assert r.started_at <= r.finished_at
    log = EventLog(db)
    n_events = log.stats()["count"]
    log.close()
    assert set(r.details) == {"ingest", "sinks"}
    assert set(r.details["ingest"]) == _INGEST_COUNTS
    assert (r.details["ingest"]["n_files"], r.details["ingest"]["n_new"]) == (1, n_events)
    assert set(r.details["sinks"]) == {"main"}
    counts = r.details["sinks"]["main"]
    assert set(counts) == _SINK_COUNTS
    assert (counts["n_new_events"], counts["n_conversations"]) == (n_events, 1)
    assert counts["n_items"] == fake.calls >= 1
    assert (counts["n_failed"], counts["finish_error"]) == (0, None)


def test_cli_failed_command_is_recorded_with_rc_2(tmp_path, monkeypatch):
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, _FailingDeleteSink())
    assert main(["delete", doc, "--yes", "--config", str(cfg)]) == 2
    (r,) = _runs(db)
    assert (r.command, r.rc) == ("delete", 2) and r.finished_at is not None
    assert r.details == {"delete": {"document_id": doc, "n_events_purged": 4,
                                    "sinks": {"main": "failed: HTTP 500"}}}

    # A sink that cannot be resolved is recorded with the message the CLI prints.
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml, no sink flags
    assert main(["sync", "--db", str(db)]) == 2
    r = _runs(db)[0]
    assert (r.command, r.rc) == ("sync", 2)
    assert r.details == {"sinks": {"(flags)": {"error": (
        "sink '(flags)': missing provider, base_url, bank "
        "(set in [[sink]] or pass --provider, --base-url, --bank)")}}}


def test_cli_command_that_raises_is_recorded_with_rc_1(tmp_path, monkeypatch):
    import pytest
    from spine import cli

    def _boom(resolved, prepared):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "_build_sink", _boom)
    db = tmp_path / "t.db"
    with pytest.raises(RuntimeError):
        main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
              "--base-url", "http://x"])
    (r,) = _runs(db)
    assert (r.command, r.rc) == ("sync", 1) and r.finished_at is not None
    assert r.details == {"error": "RuntimeError: boom"}


def test_cli_stats_prints_last_run(tmp_path, monkeypatch, capsys):
    from spine import cli
    from spine.sink.base import FakeSink

    db = tmp_path / "s.db"
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "last_run: none"

    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: FakeSink())
    assert main(["ingest", str(BASE), "--source", "perplexity", "--db", str(db)]) == 0
    assert main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
                 "--base-url", "http://x"]) == 0
    sync, ingest = _runs(db)
    assert (ingest.command, ingest.rc, ingest.details["ingest"]["n_new"]) == ("ingest", 0, 4)
    assert (sync.command, sync.rc) == ("sync", 0)
    assert sync.details == {"sinks": {"(flags)": {
        "n_new_events": 4, "n_conversations": 1, "n_items": 1, "n_deferred": 0,
        "n_excluded": 0, "n_unapproved": 0, "n_failed": 0, "finish_error": None}}}

    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0           # stats itself is not recorded
    assert capsys.readouterr().out.splitlines()[-1] == f"last_run: sync {sync.started_at} rc=0"
    assert len(_runs(db)) == 2


def test_cli_stats_marks_a_delete_preview(tmp_path, monkeypatch, capsys):
    from spine.sink.base import FakeSink

    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink())
    assert main(["delete", doc, "--config", str(cfg)]) == 2           # a preview ends with rc 2
    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0
    preview = _runs(db)[0]
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"last_run: delete {preview.started_at} rc=2 (preview)")

    # A preview that fails is a failure, not a preview.
    assert main(["delete", "perplexity:nope", "--config", str(cfg)]) == 2
    failed = _runs(db)[0]
    assert failed.details == {"error": "delete: unknown document: perplexity:nope"}
    capsys.readouterr()
    assert main(["stats", "--db", str(db)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"last_run: delete {failed.started_at} rc=2")


def test_cli_fan_out_sync_records_an_unresolvable_sink_and_counts_the_other(tmp_path, monkeypatch):
    from spine.sink.base import FakeSink

    db, doc, _ = _delete_setup(tmp_path, monkeypatch, FakeSink())
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + """
[[sink]]
name = "broken"
provider = "hindsight"
bank = "other"
""", name="fanout.toml")
    assert main(["sync", "--config", str(cfg)]) == 2
    (r,) = _runs(db)
    assert set(r.details) == {"sinks"}                     # no top-level error: per sink only
    assert r.details["sinks"]["broken"] == {
        "error": "sink 'broken': missing base_url (set in [[sink]] or pass --base-url)"}
    assert set(r.details["sinks"]["main"]) == _SINK_COUNTS
    assert r.details["sinks"]["main"]["n_items"] == 1


def test_cli_tags_filter_naming_an_unknown_area_is_a_sink_error(tmp_path, monkeypatch, capsys):
    """Review Focus 4: an old `tags = ["Medical"]` after the switch to areas."""
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.sink.cursor import CursorStore

    db = _ingest_one(tmp_path)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + """
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://x"
bank = "med"
tags = ["Medical"]
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
bank = "knowledge"
""" + _enrich_block(tmp_path, areas="ai\nhomelab\n"))
    sinks = {}
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        sinks.setdefault(resolved.config.bank, FakeSink(namespace=resolved.config.bank))))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    msg = "sink 'med': tags filter names unknown area(s): Medical; areas: ai, homelab"
    assert capsys.readouterr().out.splitlines().count(msg) == 1
    cur = CursorStore(db)
    assert cur.get("hindsight", "med") == 0                # the filtered sink did not run at all
    cur.close()
    assert sinks["knowledge"].calls == 1                   # main still synced
    r = _runs(db)[0]
    assert (r.command, r.rc) == ("sync", 2)
    assert r.details["sinks"]["med"] == {"error": msg}
    assert r.details["sinks"]["main"]["n_items"] == 1


def test_cli_missing_area_list_skips_only_the_filter_sinks(tmp_path, monkeypatch, capsys):
    """Review Focus 5: the area list is missing, then invalid. Only the sink with a tags filter
    needs it: it reports the error and is skipped (rc 2). The real Hindsight sink, which only
    uses areas, still runs and parks the chat; the radar, which needs nothing, delivers."""
    from spine import cli
    from spine.sink import SINK_BUILDERS
    from spine.sink.base import FakeSink

    db, doc, _ = _delete_setup(tmp_path, monkeypatch, FakeSink())
    radar = FakeSink()                 # needs nothing; the real HindsightSink uses areas
    filtered = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        radar if resolved.config.provider == "radar" else filtered if resolved.config.name == "med"
        else SINK_BUILDERS[resolved.config.provider](resolved, prepared)))
    posted = _hindsight_posts(monkeypatch)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + """
[[sink]]
name = "med"
provider = "hindsight"
base_url = "http://x"
bank = "med"
tags = ["medical"]

[[sink]]
name = "radar"
provider = "radar"
base_url = "http://x"
bank = "r"

[enrich]
base_url = "http://x"
model = "m"
areas = "does-not-exist.txt"
""", name="missing-areas.toml")
    missing = cfg.resolve().parent / "does-not-exist.txt"     # anchored at the config's folder
    msg = (f"sink 'med': the [enrich] area list {str(missing)!r} cannot be read "
           f"(No such file or directory)")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out
    assert out.splitlines().count(msg) == 1 and "Traceback" not in out
    assert filtered.calls == 0                             # the filter sink was skipped
    assert posted == []                                    # Hindsight waits for the enrichment
    assert radar.calls == 1                                # the radar still ran
    (r,) = _runs(db)
    assert (r.command, r.rc) == ("sync", 2)
    assert set(r.details) == {"sinks"}
    assert r.details["sinks"]["med"] == {"error": msg}
    assert r.details["sinks"]["main"]["n_deferred"] == 1   # parked, not an error
    assert "error" not in r.details["sinks"]["main"]
    assert set(r.details["sinks"]["radar"]) == _SINK_COUNTS

    missing.write_text("Medical\n", encoding="utf-8")      # now readable, but invalid
    assert main(["sync", "--config", str(cfg)]) == 2
    msg = (f"sink 'med': the [enrich] area list is invalid: {missing}:1: area 'Medical' is not "
           f"a lowercase slug (a-z, 0-9, '-')")
    assert msg in capsys.readouterr().out.splitlines()
    assert _runs(db)[0].details["sinks"]["med"] == {"error": msg}
    assert filtered.calls == 0 and posted == []


class _FailingUpsertSink:
    namespace = "knowledge"

    def upsert(self, doc, *, async_=False):
        raise RuntimeError("HTTP 500")


def test_cli_sync_records_failed_documents_and_warnings(tmp_path, monkeypatch):
    from spine import cli
    from spine.sink.base import FakeSink

    db, doc, _ = _delete_setup(tmp_path, monkeypatch, _FailingUpsertSink())
    flags = ["--db", str(db), "--provider", "hindsight", "--bank", "k", "--base-url", "http://x"]
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # ignore the setup's spine.toml
    assert main(["sync", *flags]) == 2
    counts = _runs(db)[0].details["sinks"]["(flags)"]
    assert (counts["n_failed"], counts["failed"]) == (1, [[doc, "HTTP 500"]])
    assert "warnings" not in counts

    # Behind a tags filter with nothing enriched yet, the chat is deferred and the run warns.
    cfg = _toml(tmp_path, f'db = "{db}"\n[[sink]]\nname = "med"\nprovider = "hindsight"\n'
                          f'base_url = "http://x"\nbank = "k"\ntags = ["medical"]\n'
                          + _enrich_block(tmp_path), name="routed.toml")
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: FakeSink())
    assert main(["sync", "--config", str(cfg)]) == 0     # all deferred + warned, not a failure
    counts = _runs(db)[0].details["sinks"]["med"]
    assert counts["n_deferred"] == 1 and "failed" not in counts
    assert counts["warnings"] == [_WAITING_WARNING.removeprefix("  WARNING: ")]


def test_cli_delete_preview_and_unknown_chat_are_recorded(tmp_path, monkeypatch):
    from spine.sink.base import FakeSink

    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink())
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    r = _runs(db)[0]
    assert (r.command, r.rc) == ("delete", 2)
    assert r.details == {"delete": {"document_id": doc, "preview": True}}

    assert main(["delete", "perplexity:nope", "--yes", "--config", str(cfg)]) == 2
    r = _runs(db)[0]
    assert (r.command, r.rc) == ("delete", 2)
    assert r.details == {"error": "delete: unknown document: perplexity:nope"}


def test_cli_ingest_errors_are_recorded(tmp_path, monkeypatch):
    from spine import cli
    from spine.enrich.llm import FakeChatClient

    db = tmp_path / "e.db"
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    assert main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"]) == 2
    r = _runs(db)[0]
    assert r.details["error"].startswith(f"strict abort [perplexity {bad}]: ")
    assert r.details["ingest"]["n_new"] == 0               # counts of the entries before the abort

    monkeypatch.setattr(cli, "_build_llm_client",
                        lambda cfg: FakeChatClient([RuntimeError("LLM down")]))
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _enrich_block(tmp_path))
    assert main(["ingest", str(BASE), "--source", "perplexity", "--enrich",
                 "--config", str(cfg)]) == 2
    r = _runs(db)[0]
    (doc,) = [d for d, _ in r.details["enrich"]["failed"]]
    assert r.details["enrich"]["failed"] == [[doc, "LLM down"]]
    assert (r.details["enrich"]["n_failed"], r.details["ingest"]["n_new"]) == (1, 4)


# --- every [[sink]] names its provider -----------------------------------------------------------

_ONLY_WITHOUT_A_SINK = ("--provider applies only without a [[sink]] in spine.toml (every [[sink]] "
                        "names its provider)")


def test_cli_provider_flag_only_without_a_sink_table(tmp_path, monkeypatch, capsys):
    """Review Focus 3: next to a [[sink]], --provider is an error (rc 2) before any sink is
    built, even when it repeats the configured provider, and before --sink or the fan-out gate
    has a say; `run` says so before it reads anything in or enriches. Without a [[sink]] it names
    the provider of the sync from flags alone, never a wiki (which needs its repo)."""
    from spine import cli
    from spine.enrich.llm import FakeChatClient
    from spine.log import EventLog
    from spine.sink.base import FakeSink
    db = tmp_path / "k.db"
    built, llms = [], []
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        built.append(resolved.config.name) or FakeSink(resolved.config.bank)))
    monkeypatch.setattr(cli, "_build_llm_client",
                        lambda cfg: llms.append(cfg) or FakeChatClient([]))
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK)
    two = _toml(tmp_path, f'db = "{db}"\n' + _TWO_SINKS, name="two.toml")
    for config, flag, argv in ((cfg, "hindsight", []), (cfg, "radar", []),
                               (two, "hindsight", []), (two, "hindsight", ["--sink", "a"])):
        capsys.readouterr()
        assert main(["sync", "--config", str(config), *argv, "--provider", flag]) == 2
        assert capsys.readouterr().out.splitlines() == [f"sync: {_ONLY_WITHOUT_A_SINK}"]
        assert _runs(db)[0].details == {"error": f"sync: {_ONLY_WITHOUT_A_SINK}"}

    cfg = _toml(tmp_path, f'db = "{db}"\n[[knowledge]]\npath = "{BASE}"\nformat = "perplexity"\n'
                          + _ONE_SINK + _enrich_block(tmp_path), name="run.toml")
    assert main(["run", "--enrich", "--config", str(cfg), "--provider", "hindsight"]) == 2
    assert capsys.readouterr().out.splitlines() == [f"run: {_ONLY_WITHOUT_A_SINK}"]
    r = _runs(db)[0]
    assert (r.command, r.details) == ("run", {"error": f"run: {_ONLY_WITHOUT_A_SINK}"})
    log = EventLog(db)
    assert log.stats()["count"] == 0                       # nothing read in
    log.close()
    assert built == [] and llms == []                      # no sink built, no LLM client

    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml: the flags alone
    assert main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
                 "--base-url", "http://x"]) == 0
    assert built == ["(flags)"]
    capsys.readouterr()
    with pytest.raises(SystemExit) as exc:
        main(["sync", "--db", str(db), "--provider", "wiki"])
    assert exc.value.code == 2
    assert "invalid choice: 'wiki'" in capsys.readouterr().err


def test_cli_a_flag_still_fills_what_the_sink_leaves_open(tmp_path, monkeypatch, capsys):
    """Review Focus 5: base_url and bank may still come from a flag. A [[sink]] without its bank
    names it as missing, and --bank completes it."""
    from spine import cli
    from spine.sink.base import FakeSink
    db = _ingest_one(tmp_path)
    built = []
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        built.append(FakeSink(resolved.config.bank)) or built[-1]))
    cfg = _toml(tmp_path, f'db = "{db}"\n[[sink]]\nname = "main"\nprovider = "hindsight"\n'
                          f'base_url = "http://x"\n')
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sink 'main': missing bank (set in [[sink]] or pass --bank)"]
    assert built == []
    assert main(["sync", "--config", str(cfg), "--bank", "k"]) == 0
    (sink,) = built
    assert sink.namespace == "k" and sink.calls == 1


def test_a_missing_value_names_the_flags_only_where_the_command_has_them(tmp_path, monkeypatch,
                                                                         capsys):
    """Review §3: a sink's error reads `sink '<name>': …` in every command; the hint at the flags
    stands only where the command has them (sync, run), not at delete or approvals."""
    from spine.sink.base import FakeSink
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, FakeSink(), sinks_toml="""
[[sink]]
name = "main"
provider = "hindsight"
base_url = "http://x"
approval = "manual"
""")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sink 'main': missing bank (set in [[sink]] or pass --bank)"]
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == ["sink 'main': missing bank (set in [[sink]])"]
    assert main(["approvals", "--sink", "main", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == ["sink 'main': missing bank (set in [[sink]])"]

    # The routing rule, at the sink of the flags.
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no ./spine.toml: the flags alone
    assert main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "k",
                 "--base-url", "http://x", "--include-untagged"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sink '(flags)': [[sink]] include_untagged = true needs a non-empty `tags` filter"]


@pytest.mark.parametrize("argv", [["stats"], ["docs"], ["sync"]])
def test_cli_a_sink_config_error_stops_every_command(tmp_path, capsys, argv):
    """A [[sink]] without a provider, or with a key its provider does not take, is an error of
    spine.toml: every command stops with it (rc 2), also one that never reaches a sink."""
    db = tmp_path / "k.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n[[sink]]\nname = "main"\nbase_url = "http://x"\n'
                          f'bank = "k"\n')
    capsys.readouterr()
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "config error: [[sink]] 'main' needs a provider; valid: hindsight, radar, wiki"]
    cfg = _toml(tmp_path, f'db = "{db}"\nauthor = "Ada Example"\n[[sink]]\nname = "news"\n'
                          f'provider = "radar"\nbase_url = "http://x"\nbank = "radar"\n'
                          f'with_author = true\n', name="radar.toml")
    assert main([*argv, "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "config error: [[sink]] 'news': not taken by provider 'radar': with_author; valid: "
        "api_key, approval, bank, base_url, include_untagged, name, provider, tags, timeout"]


# --- the wiki sink -----------------------------------------------------------------------------

_needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs the git command")

_WIKI = """
[[sink]]
name = "wiki"
provider = "wiki"
repo = "wiki"
"""


def _wiki_ssot(tmp_path, *, enriched: bool = True):
    """BASE in a fresh SSOT, with a current enrichment whose one topic is ai/topic-layer (none
    with enriched=False); returns (db, doc)."""
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    db = tmp_path / "w.db"
    log = EventLog(db)
    try:
        ingest_path(BASE, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
        (doc,) = log.document_ids()
        if enriched:
            put_enrichment(db, log, doc, topics=("ai/topic-layer",))
    finally:
        log.close()
    return db, doc


class _LLM:
    """Patches spine.cli._build_llm_client: every client it builds is a FakeChatClient with the
    replies queued in `replies` (which then starts empty again). `configs` are the [enrich]
    tables it was built from, `clients` the clients."""

    def __init__(self, monkeypatch):
        from spine import cli
        self.replies: list = []
        self.configs: list = []
        self.clients: list = []
        monkeypatch.setattr(cli, "_build_llm_client", self._build)

    def _build(self, cfg):
        from spine.enrich.llm import FakeChatClient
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


def _wiki_setup(tmp_path, wiki_keys: str = _PROMOTE, enrich_keys: str = ""):
    """An SSOT with BASE enriched on ai/topic-layer, a fresh wiki repo and a spine.toml with the
    wiki [[sink]] (plus `wiki_keys`) and [enrich] (plus `enrich_keys`): (db, doc, repo, cfg)."""
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = init_repo(tmp_path / "wiki")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI + wiki_keys + _enrich_block(tmp_path)
                          + enrich_keys)
    return db, doc, repo, cfg


_TOPIC = "ai/topic-layer"
_FINISH_NEW = ("  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 "
               "topics=1 candidates=0 pages=1 pages_new=1 pages_folded=0 pages_rebuilt=0 "
               "pages_deleted=0 pages_failed=0 splits=0 page_calls=1 page_input_tokens=100 "
               "page_output_tokens=10 committed=True")


@_needs_git
def test_cli_sync_writes_pages_and_prints_finish(tmp_path, monkeypatch, capsys):
    """The CLI builds the wiki sink from its [[sink]] (a relative repo lies next to the config
    file, whatever the working directory) and its LLM client from [enrich], with [enrich]
    language: the chat file and the page land in the repo with one commit, the progress line of
    the page call is printed, and the counts finish returns are printed after the summary line
    (without page_failures) and recorded as "finish". The sink's thresholds reach the wiki: one
    chat on one day promotes its topic."""
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path, enrich_keys='language = "English"\n')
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
    assert (config.base_url, config.model, config.language) == ("http://x", "m", "English")
    system = llm.clients[0].calls[0][0][0]["content"]
    assert "all text is in English" in system
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert f"chat_id: \"{doc}\"" in path.read_text(encoding="utf-8")
    assert f"Fact {_ref(doc)}" in (repo / "pages" / "ai" / "topic-layer.md").read_text(
        encoding="utf-8")
    assert len(commits(repo)) == 1
    counts = _runs(db)[0].details["sinks"]["wiki"]
    assert counts["n_items"] == 1 and counts["finish_error"] is None
    assert counts["finish"] == {"chats_new": 1, "chats_rewritten": 0, "chats_unchanged": 0,
                                "chats": 1, "unreadable": 0, "topics": 1, "candidates": 0,
                                "pages": 1, "pages_new": 1, "pages_folded": 0,
                                "pages_rebuilt": 0, "pages_deleted": 0, "pages_failed": 0,
                                "splits": 0, "page_calls": 1, "page_input_tokens": 100,
                                "page_output_tokens": 10, "committed": True,
                                "page_failures": []}

    # A replay delivers the chat again: its file and the page are unchanged, there is no LLM
    # call and no new commit.
    assert main(["sync", "--replay", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "  finish: chats_new=0 chats_rewritten=0 chats_unchanged=1 chats=1 unreadable=0 "
        "topics=1 candidates=0 pages=1 pages_new=0 pages_folded=0 pages_rebuilt=0 "
        "pages_deleted=0 pages_failed=0 splits=0 page_calls=0 page_input_tokens=0 "
        "page_output_tokens=0 committed=False")
    assert llm.clients[1].calls == [] and len(commits(repo)) == 1


@_needs_git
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
                       "page_input_tokens=200 page_output_tokens=20 committed=True"]
    assert not (repo / "pages").exists() and len(commits(repo)) == 1
    run = _runs(db)[0]
    assert run.rc == 2
    assert run.details["sinks"]["wiki"]["finish"]["page_failures"] == [
        failed.removeprefix("  PAGE FAILED ")]

    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    assert (repo / "pages" / "ai" / "topic-layer.md").is_file()
    assert "PAGE FAILED" not in capsys.readouterr().out


@_needs_git
def test_cli_manual_wiki_waits_for_approval_and_shows_the_chat_file(tmp_path, monkeypatch,
                                                                     capsys):
    """approval = "manual" puts the approval gate of every sink in front of the wiki: sync
    holds the chat back, `spine approvals --show` prints exactly the chat file the wiki gets,
    and the sync after `spine approve` writes it. A chat that waits for its enrichment shows
    that instead of a chat file, without one at all and with a stale one (never its old
    summary); approvals and --show write nothing into the wiki and call no LLM."""
    from spine.ingest import ingest_path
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
    assert shown.startswith(f'---\ntype: "chat"\nchat_id: "{doc}"\n')
    assert main(["approve", doc, "--sink", "wiki", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "next sync delivers 1 chat(s) to wiki"
    assert commits(repo) == before

    assert main(["sync", "--config", str(cfg)]) == 0
    assert ("new_events=0 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"
            in capsys.readouterr().out.splitlines())
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert path.read_text(encoding="utf-8") == shown

    # Waiting for the enrichment: LORA has none, BASE grew past its enrichment.
    log = EventLog(db)
    try:
        ingest_path(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
        (lora,) = set(log.document_ids()) - {doc}
        ingest_path(FIX / "Wie kann ich aus Perplexity meine Chats exportiere-2.md",
                    source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    finally:
        log.close()
    before = commits(repo)
    for chat, why in ((lora, "no enrichment to write"),
                      (doc, "the stored enrichment is not current")):
        assert main(["approvals", "--sink", "wiki", "--show", chat, "--config", str(cfg)]) == 0
        assert capsys.readouterr().out == f"(waiting for the enrichment: {chat}: {why})\n"
    assert commits(repo) == before and path.read_text(encoding="utf-8") == shown
    assert [client.calls for client in llm.clients] == [[]] * len(llm.clients)


@_needs_git
def test_cli_wiki_regen_all_and_one_topic(tmp_path, monkeypatch, capsys):
    """`spine wiki regen --all` rebuilds every generated page, `spine wiki regen TOPIC` the page
    of one topic (normalised like a label); each prints the progress and the finish line like
    sync and is recorded as the command `wiki`."""
    from tests.wiki_helpers import commits, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    page = repo / "pages" / "ai" / "topic-layer.md"
    finish = ("  finish: chats_new=0 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 "
              "topics=1 candidates=0 pages=1 pages_new=0 pages_folded=0 pages_rebuilt=1 "
              "pages_deleted=0 pages_failed=0 splits=0 page_calls=1 page_input_tokens=100 "
              "page_output_tokens=10 committed=True")
    for i, argv in enumerate((["--all"], ["AI/Topic Layer"])):
        llm.replies = [page_reply(_TOPIC, _ref(doc), overview=f"Run {i}.")]
        capsys.readouterr()
        assert main(["wiki", "regen", *argv, "--config", str(cfg)]) == 0
        assert capsys.readouterr().out.splitlines() == [
            f"page {_TOPIC}: rebuild command (1 chats)", finish]
        assert f"Run {i}." in page.read_text(encoding="utf-8")
        run = _runs(db)[0]
        assert (run.command, run.rc) == ("wiki", 0)
        assert run.details["wiki"]["action"] == "regen"
        assert run.details["wiki"]["sink"] == "wiki"
        assert run.details["wiki"]["finish"]["pages_rebuilt"] == 1
    assert len(commits(repo)) == 3


@_needs_git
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
        error = f"wiki regen: {topic!r} has no page (only promoted topics have one)"
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(db)[0].details == {"error": error}
    assert all(client.calls == [] for client in llm.clients)
    assert commits(repo) == before


@_needs_git
def test_cli_wiki_regen_own_page_is_rc2(tmp_path, monkeypatch, capsys):
    """A topic whose page is the user's own (no `synthesized: true`) is never regenerated: an
    error with rc 2, no LLM call, nothing written or committed."""
    from tests.wiki_helpers import commits, git, page_reply
    db, doc, repo, cfg = _wiki_setup(tmp_path)
    llm = _LLM(monkeypatch)
    llm.replies = [page_reply(_TOPIC, _ref(doc))]
    assert main(["sync", "--config", str(cfg)]) == 0
    page = repo / "pages" / "ai" / "topic-layer.md"
    page.write_text('---\ntype: "topic"\ntitle: "Mine"\n---\n\n# Mine\n', encoding="utf-8")
    git(repo, "commit", "-q", "-am", "my page")
    before = commits(repo)
    capsys.readouterr()
    assert main(["wiki", "regen", _TOPIC, "--config", str(cfg)]) == 2
    error = (f"wiki regen: {_TOPIC!r} has an own page (no synthesized: true); spine does not "
             f"regenerate it")
    assert capsys.readouterr().out.splitlines() == [error]
    assert _runs(db)[0].details == {"error": error}
    assert llm.clients[-1].calls == []
    assert page.read_text(encoding="utf-8").endswith("# Mine\n") and commits(repo) == before
    assert git(repo, "status", "--porcelain").stdout == ""


def test_cli_wiki_regen_needs_topics_or_all(tmp_path, capsys):
    db = tmp_path / "k.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n')
    for argv in ([], ["ai/x", "--all"]):
        capsys.readouterr()
        assert main(["wiki", "regen", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == ["wiki regen: name topics or pass --all"]
        assert _runs(db)[0].details == {"error": "wiki regen: name topics or pass --all"}


def test_cli_wiki_without_a_wiki_sink_is_rc2(tmp_path, monkeypatch, capsys):
    db = tmp_path / "k.db"
    error = "wiki: no [[sink]] with provider 'wiki' in spine.toml"
    for text in (f'db = "{db}"\n', f'db = "{db}"\n' + _ONE_SINK):
        cfg = _toml(tmp_path, text)
        for argv in (["regen", "--all"], ["relabel"]):
            capsys.readouterr()
            assert main(["wiki", *argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [error]
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "empty")                  # no spine.toml at all
    assert main(["wiki", "relabel", "--db", str(db)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    # --sink must name the wiki sink.
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + _WIKI)
    for name in ("main", "nope"):
        assert main(["wiki", "relabel", "--sink", name, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            f"wiki: --sink {name!r} is no wiki sink; wiki sinks: wiki"]


def test_cli_wiki_without_enrich_is_rc2(tmp_path, capsys):
    db = tmp_path / "k.db"
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI)
    for argv in (["regen", "--all"], ["relabel"], ["relabel", "--sink", "wiki"]):
        capsys.readouterr()
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        error = "wiki: needs [enrich] in spine.toml (the pages are written by the LLM)"
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(db)[0].details == {"error": error}


@_needs_git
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
        "pages_deleted=1 pages_failed=0 splits=0 page_calls=1 page_input_tokens=100 "
        "page_output_tokens=10 committed=True"]
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert 'topics: ["ai/other"]' in path.read_text(encoding="utf-8")
    assert (repo / "pages" / "ai" / "other.md").is_file()
    assert not (repo / "pages" / "ai" / "topic-layer.md").exists()
    assert len(commits(repo)) == 2
    run = _runs(db)[0]
    assert (run.command, run.rc, run.details["wiki"]["action"]) == ("wiki", 0, "relabel")
    assert run.details["wiki"]["finish"]["relabeled"] == 1

    # A page that fails: rc 2, after the counts.
    llm.replies = ["no json", "still no json"]
    assert main(["wiki", "regen", "--all", "--config", str(cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    assert out[1].startswith("  PAGE FAILED ai/other: ") and out[2].startswith("  finish: ")


@_needs_git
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
        run = _runs(db)[0]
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


@_needs_git
def test_cli_wiki_unknown_llm_provider_is_rc2(tmp_path, capsys):
    """An unknown [enrich] provider skips the wiki in sync and stops the wiki command, with a
    message instead of a KeyError."""
    from tests.wiki_helpers import commits
    db, doc, repo, cfg = _wiki_setup(tmp_path, enrich_keys='provider = "nope"\n')
    error = "sink 'wiki': unknown LLM provider 'nope'; valid: openai"
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines() == [error]
    assert _runs(db)[0].details == {"sinks": {"wiki": {"error": error}}}
    for argv in (["regen", "--all"], ["relabel"]):
        assert main(["wiki", *argv, "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(db)[0].details == {"error": error}
    assert [p.name for p in repo.iterdir()] == [".git"] and commits(repo) == []


@_needs_git
def test_cli_wiki_without_enrich_is_the_non_llm_error(tmp_path, capsys):
    """Spec §5.6: without [enrich] the wiki sink is skipped with the existing non-LLM message
    (rc 2). The repo is checked first, so this one is a valid repo; nothing is written to it."""
    from tests.wiki_helpers import commits, init_repo
    db, _ = _wiki_ssot(tmp_path, enriched=False)
    repo = init_repo(tmp_path / "wiki")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    error = ("sink 'wiki': needs summary, topics from the enrichment but no [enrich] is "
             "configured (non-LLM mode)")
    assert capsys.readouterr().out.splitlines() == [error]
    assert _runs(db)[0].details == {"sinks": {"wiki": {"error": error}}}
    assert [p.name for p in repo.iterdir()] == [".git"] and commits(repo) == []


@_needs_git
def test_cli_wiki_repo_inside_another_repo_skips_only_the_wiki(tmp_path, capsys):
    """Review Focus 1: a repo path inside another git repo (the pipeline's checkout, a dotfiles
    repo under $HOME) is an error for the wiki sink alone: rc 2, nothing written or committed
    in the other repo, and the other sink still runs."""
    from tests.wiki_helpers import commits, git, init_repo
    db, doc = _wiki_ssot(tmp_path, enriched=False)
    outer = init_repo(tmp_path / "outer")
    (outer / "wiki").mkdir()
    wiki = _WIKI.replace('repo = "wiki"', 'repo = "outer/wiki"')
    cfg = _toml(tmp_path, f'db = "{db}"\n' + wiki + _ONE_SINK + _enrich_block(tmp_path))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 2
    error = (f"sink 'wiki': wiki repo {outer / 'wiki'} is not the top of a git work tree "
             f"(it lies inside {outer})")
    out = capsys.readouterr().out.splitlines()
    assert out[:5] == [
        "--- sink: wiki ---", error, "--- sink: main ---", f"[1/1] {doc} -> 0 items",
        "new_events=4 conversations=1 items=0 deferred=1 excluded=0 failed=0 unapproved=0"]
    sinks = _runs(db)[0].details["sinks"]
    assert sinks["wiki"] == {"error": error} and sinks["main"]["n_deferred"] == 1
    assert list((outer / "wiki").iterdir()) == [] and commits(outer) == []
    assert git(outer, "status", "--porcelain").stdout == ""


@_needs_git
def test_cli_override_flag_the_provider_does_not_take_is_an_error(tmp_path, capsys):
    """Review Focus 2: an override flag patches the [[sink]] it targets only with a key its
    provider takes. --base-url, --bank, --api-key or --timeout at a wiki is an error of that
    sink (rc 2), before anything is written; the flags are named in the order of the CLI."""
    from tests.wiki_helpers import commits, init_repo
    db = tmp_path / "k.db"
    repo = init_repo(tmp_path / "wiki")
    before = commits(repo)
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI)
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg), "--bank", "k", "--base-url", "http://x"]) == 2
    error = "sink 'wiki': provider 'wiki' does not take --base-url, --bank"
    assert capsys.readouterr().out.splitlines() == [error]
    assert _runs(db)[0].details == {"sinks": {"wiki": {"error": error}}}
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI + _ONE_SINK, name="two.toml")
    assert main(["sync", "--config", str(cfg), "--sink", "wiki", "--timeout", "60"]) == 2
    assert capsys.readouterr().out.splitlines() == [
        "sink 'wiki': provider 'wiki' does not take --timeout"]
    assert commits(repo) == before and [p.name for p in repo.iterdir()] == [".git"]


@_needs_git
def test_cli_wiki_bad_chat_template_is_a_sink_error(tmp_path, capsys):
    """A chat template that cannot be read or whose placeholders are wrong skips the wiki sink
    (rc 2) before anything is written; once it is fixed, the chat files use it."""
    from tests.wiki_helpers import commits, init_repo
    db, _ = _wiki_ssot(tmp_path)
    repo = init_repo(tmp_path / "wiki")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI + 'chat_template = "chat.md"\n'
                          + _enrich_block(tmp_path))
    template = tmp_path / "chat.md"
    for content, error in [
            (None, f"sink 'wiki': the chat template {str(template)!r} cannot be read "
                   f"(No such file or directory)"),
            ("Grüße $summary".encode("latin-1"),
             f"sink 'wiki': the chat template {str(template)!r} cannot be read ('utf-8' codec "
             f"can't decode byte 0xfc in position 2: invalid start byte)"),
            (b"# $title\n", f"sink 'wiki': the chat template is invalid: {template}: "
                            f"$summary is missing")]:
        if content is not None:
            template.write_bytes(content)
        capsys.readouterr()
        assert main(["sync", "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(db)[0].details == {"sinks": {"wiki": {"error": error}}}
    assert [p.name for p in repo.iterdir()] == [".git"] and commits(repo) == []

    template.write_text("$summary\n\n(my template)\n", encoding="utf-8")
    assert main(["sync", "--config", str(cfg)]) == 0
    (path,) = (repo / "chats" / "2026").glob("perplexity-*.md")
    assert path.read_text(encoding="utf-8").endswith("(my template)\n")


@_needs_git
def test_cli_bad_page_template_or_prompt_skips_the_wiki(tmp_path, monkeypatch, capsys):
    """A page template, page prompt or split prompt that cannot be read or is invalid skips the
    wiki sink (rc 2) before anything is written; the other sinks still run. Once the files are
    fixed, the pages use them, and the page thresholds reach the wiki: with split_tokens = 1 the
    new page is checked for a split at once."""
    import json
    from spine import cli
    from spine.sink.base import FakeSink
    from spine.wiki.pagefile import DEFAULT_PAGE_TEMPLATE
    from spine.wiki.synth import DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT
    from tests.wiki_helpers import commits, init_repo, page_reply
    db, doc = _wiki_ssot(tmp_path)
    repo = init_repo(tmp_path / "wiki")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + _WIKI + _PROMOTE
                          + 'page_template = "page.md"\npage_prompt = "page-prompt.md"\n'
                            'split_prompt = "split-prompt.md"\nsplit_tokens = 1\n'
                          + _enrich_block(tmp_path))
    real_build, main_sink = cli._build_sink, FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        main_sink if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    llm = _LLM(monkeypatch)
    template, page_prompt, split_prompt = (tmp_path / name for name in (
        "page.md", "page-prompt.md", "split-prompt.md"))
    shipped = {file: default.read_text(encoding="utf-8") for file, default in (
        (template, DEFAULT_PAGE_TEMPLATE), (page_prompt, DEFAULT_PAGE_PROMPT),
        (split_prompt, DEFAULT_SPLIT_PROMPT))}
    cases = [
        (template, None, f"sink 'wiki': the page template {str(template)!r} cannot be read "
                         f"(No such file or directory)"),
        (template, "Grüße $overview".encode("latin-1"),
         f"sink 'wiki': the page template {str(template)!r} cannot be read ('utf-8' codec "
         f"can't decode byte 0xfc in position 2: invalid start byte)"),
        (template, b"# $title\n\n$state\n$sections\n$sources\n",
         f"sink 'wiki': the page template is invalid: {template}: $overview is missing"),
        # Its structure is checked on an empty page, before any LLM call.
        (template, shipped[template].replace("# $title\n", "$title\n", 1).encode("utf-8"),
         f"sink 'wiki': the page template is invalid: {template}: expected exactly one H1, "
         f"found 0"),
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
        for other in shipped:                    # the others valid
            if other != file:
                other.write_text(shipped[other], encoding="utf-8")
        if content is None:
            file.unlink(missing_ok=True)
        else:
            file.write_bytes(content)
        capsys.readouterr()
        assert main(["sync", "--config", str(cfg)]) == 2
        out = capsys.readouterr().out.splitlines()
        # The home wiki runs first, declared after main; main still runs.
        assert out[:3] == ["--- sink: wiki ---", error, "--- sink: main ---"]
        assert _runs(db)[0].details["sinks"]["wiki"] == {"error": error}
    assert main_sink.calls == 1                  # the main sink ran
    assert [p.name for p in repo.iterdir()] == [".git"] and commits(repo) == []

    # Fixed: an own template and prompt are used.
    template.write_text(shipped[template].replace("$overview", "$overview\n\n(my template)"),
                        encoding="utf-8")
    split_prompt.write_text("My split.\n", encoding="utf-8")
    page_prompt.write_text("My prompt, in $language.\n", encoding="utf-8")
    llm.replies = [page_reply(_TOPIC, _ref(doc)), json.dumps({"subtopics": []})]
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert [line for line in out if line.startswith("page ")] == [
        f"page {_TOPIC}: rebuild new (1 chats)", f"page {_TOPIC}: split check (1 chats)"]
    assert "(my template)" in (repo / "pages" / "ai" / "topic-layer.md").read_text(
        encoding="utf-8")
    page_call, split_call = llm.clients[-1].calls
    assert page_call[0][0]["content"] == "My prompt, in German.\n"
    assert split_call[0][0]["content"] == "My split.\n"


def test_cli_delete_preview_names_a_sink_that_cannot_delete(tmp_path, monkeypatch, capsys):
    db, doc, cfg = _delete_setup(tmp_path, monkeypatch, _NoDeleteSink())
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert "sinks: main (cannot delete)" in capsys.readouterr().out.splitlines()


@_needs_git
def test_cli_delete_lists_the_wiki_as_deletable(tmp_path, capsys):
    """The preview names the wiki as a sink that deletes; a --yes run removes the chat file and
    commits that."""
    from tests.wiki_helpers import commits, git, init_repo
    db, doc = _wiki_ssot(tmp_path)
    repo = init_repo(tmp_path / "wiki")
    chat = repo / "chats" / "2026" / "perplexity-chat.md"
    chat.parent.mkdir(parents=True)
    chat.write_text(f'---\nchat_id: "{doc}"\nchat_date: "2026-06-06"\n'
                    f'content_fingerprint: "fp"\ntopics: ["ai/x"]\n---\n', encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "synced")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _ONE_SINK + _WIKI)
    capsys.readouterr()
    assert main(["delete", doc, "--config", str(cfg)]) == 2
    assert "sinks: main, wiki" in capsys.readouterr().out.splitlines()
    assert chat.exists()
    assert main(["delete", doc, "--yes", "--sink", "wiki", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "  wiki: deleted", "not touched: main — re-run without --sink to delete there too"]
    assert not chat.exists()
    assert commits(repo) == ["spine: delete 1 chat file(s)", "synced"]
    assert _log_state(db, doc) == (0, True)


@_needs_git
def test_a_command_leaves_args_as_parsed(tmp_path, monkeypatch):
    """The sink settings never travel on the argparse namespace: a sync over a Hindsight sink
    and a wiki, and a delete, end with args exactly as the parser left it (same keys, same
    values), plus _config and _run_details."""
    from spine import cli
    from spine.sink.base import FakeSink
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    init_repo(tmp_path / "wiki")
    cfg = _toml(tmp_path, f'db = "{db}"\n' + _WIKI + _ONE_SINK + _enrich_block(tmp_path))
    real_build, real_recorded = cli._build_sink, cli._run_recorded
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        FakeSink() if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    seen = []

    def recorded(args):
        before = {key: value for key, value in vars(args).items() if key != "_run_details"}
        try:
            return real_recorded(args)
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
_PR = "https://forge.invalid/o/wiki/pulls/1"
# A sync of BASE whose topic stays a candidate (no page, no LLM call): its commit and counts.
_CANDIDATE = "spine: 1 new, 0 rewritten chats; 0 pages written; 0 topics, 1 candidates"
_FINISH_CANDIDATE = (
    "  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 chats=1 unreadable=0 topics=0 "
    "candidates=1 pages=0 pages_new=0 pages_folded=0 pages_rebuilt=0 pages_deleted=0 "
    "pages_failed=0 splits=0 page_calls=0 page_input_tokens=0 page_output_tokens=0 "
    "committed=True")
_FINISH_QUIET = _FINISH_CANDIDATE.replace("chats_new=1 chats_rewritten=0 chats_unchanged=0",
                                          "chats_new=0 chats_rewritten=0 chats_unchanged=0"
                                          ).replace("committed=True", "committed=False")


class _ForgeWiki:
    """A wiki [[sink]] with a forge, and nothing that reaches the network. The SSOT holds BASE,
    enriched on ai/topic-layer, which stays a candidate (no page, no LLM call); the wiki repo
    (fresh, so its first pull points it at main) has the bare repo `origin` (empty at first,
    its default branch main) as its origin, and `web`, another clone of origin, stands in for
    the forge's web editor. FORGES["forgejo"] is patched to build `forge` (a FakeForge; `built`
    notes the web_url and token of each build), the token is in SPINE_TEST_TOKEN, and every
    other sink is built as `other` (a FakeSink). The config holds `sinks`, then the wiki
    [[sink]] with `forge_keys` and `wiki_keys`, then [enrich]."""

    def __init__(self, tmp_path, monkeypatch, wiki_keys="", sinks="", forge_keys=_FORGE_KEYS):
        from spine import cli
        from spine.sink.base import FakeSink
        from spine.wiki.forge import FORGES
        from tests.wiki_helpers import FakeForge, git, init_repo
        self.db, self.doc = _wiki_ssot(tmp_path)
        self.repo = init_repo(tmp_path / "wiki")
        self.origin = tmp_path / "o" / "wiki.git"      # the repository of web_url
        git(tmp_path, "init", "-q", "--bare", "--initial-branch=main", str(self.origin))
        git(self.repo, "remote", "add", "origin", str(self.origin))
        self.web = init_repo(tmp_path / "web")
        git(self.web, "remote", "add", "origin", str(self.origin))
        self.forge, self.built = FakeForge(), []

        def build(web_url, token):
            self.built.append((web_url, token))
            return self.forge

        monkeypatch.setitem(FORGES, "forgejo", build)
        monkeypatch.setenv("SPINE_TEST_TOKEN", _TOKEN)
        self.other = FakeSink()
        real_build = cli._build_sink
        monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
            real_build(resolved, prepared) if resolved.config.provider == "wiki" else self.other))
        self.cfg = _toml(tmp_path, f'db = "{self.db}"\n' + sinks + _WIKI + forge_keys
                                   + wiki_keys + _enrich_block(tmp_path))

    def web_commit(self, files: dict, message: str = "edit in the forge") -> str:
        """An edit in the forge's web editor: `files` (path -> text, or a function of the old
        text) committed on origin's main; the new commit."""
        from tests.wiki_helpers import git
        git(self.web, "fetch", "-q", "origin")
        if self.remote() is not None:
            git(self.web, "checkout", "-q", "-B", "main", "origin/main")
        for path, text in files.items():
            file = self.web / path
            if callable(text):
                text = text(file.read_text(encoding="utf-8"))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
        git(self.web, "add", "-A")
        git(self.web, "commit", "-q", "-m", message)
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        return self.remote()

    def squash_merge(self, head: str) -> None:
        """The forge squash-merges the pull request from `head` into main (and closes it)."""
        from tests.wiki_helpers import git
        git(self.web, "fetch", "-q", "origin")
        git(self.web, "checkout", "-q", "-B", "main", "origin/main")
        git(self.web, "merge", "-q", "--squash", f"origin/{head}")
        git(self.web, "commit", "-q", "-m", "squash-merged pull request")
        git(self.web, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.forge.open.pop((head, "main"), None)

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


@_needs_git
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
    assert commits(w.repo) == [_CANDIDATE, "edit in the forge"]
    assert w.remote() == w.head() and w.chat_path() in w.remote_files()
    assert w.built == [(_WEB_URL, _TOKEN)]
    run = _runs(w.db)[0]
    assert (run.rc, run.details["sinks"]["wiki"]["finish"]["pushed"]) == (0, "main")
    assert _TOKEN not in out and _TOKEN not in json.dumps(run.details)

    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == _FINISH_QUIET
    assert w.remote() == w.head()

    # `run` syncs the same way: it pulls the forge's next edit.
    (tmp_path / "inbox").mkdir()
    cfg = _toml(tmp_path, w.cfg.read_text(encoding="utf-8") + f'[[knowledge]]\npath = '
                          f'"{tmp_path / "inbox"}"\nformat = "perplexity"\n', name="run.toml")
    w.web_commit({"notes/other.md": "other\n"})
    assert main(["run", "--config", str(cfg)]) == 0
    assert (w.repo / "notes" / "other.md").exists() and w.remote() == w.head()


@_needs_git
def test_cli_missing_token_file_skips_the_wiki(tmp_path, monkeypatch, capsys):
    """Review Focus 3: a token source that is missing, empty or holds no token skips the wiki
    with a message naming the source, never a token: rc 2, nothing written, committed or
    pushed, and the other sink still runs."""
    import json
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=_ONE_SINK, forge_keys=_FORGE_KEYS.replace(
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
        details = _runs(w.db)[0].details
        assert details["sinks"]["wiki"] == {"error": error}
        assert _TOKEN not in out and _TOKEN not in json.dumps(details)
    assert w.other.finish_calls == 3                      # the other sink ran every time
    assert commits(w.repo) == [] and not (w.repo / "chats").exists() and w.remote() is None
    assert w.built == []

    # The same for token_env.
    cfg = _toml(tmp_path, w.cfg.read_text(encoding="utf-8").replace(
        'token_file = "wiki-token"', 'token_env = "SPINE_NO_TOKEN"'), name="env.toml")
    monkeypatch.delenv("SPINE_NO_TOKEN", raising=False)
    assert main(["sync", "--config", str(cfg)]) == 2
    assert capsys.readouterr().out.splitlines()[1] == (
        "sink 'wiki': token_env SPINE_NO_TOKEN is not set")

    # A token: the wiki runs and pushes.
    token_file.write_text(f"  {_TOKEN}\n", encoding="utf-8")
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert w.built == [(_WEB_URL, _TOKEN)] and w.remote() == w.head()


@_needs_git
def test_cli_merge_conflict_skips_the_wiki_and_runs_the_others(tmp_path, monkeypatch, capsys):
    """Review Focus 4: the same line changed here and in the forge. The pull aborts the merge
    and leaves the tree clean; the message names the file, the wiki is skipped (rc 2) and
    nothing is pushed; the other sink still runs."""
    from tests.wiki_helpers import commits, git
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=_ONE_SINK)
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
    assert _runs(w.db)[0].details["sinks"]["wiki"] == {"error": error}
    assert w.other.finish_calls == 2
    assert git(w.repo, "status", "--porcelain").stdout == ""
    assert commits(w.repo)[0] == "spine: changes from an unfinished run"
    assert w.remote() == remote                           # nothing pushed


@_needs_git
def test_cli_fallback_prints_the_note(tmp_path, monkeypatch, capsys):
    """direct_write on a protected main: the same state goes out as a pull request, `finish:`
    shows pull_request and fallback=True (not `updated`), and a NOTE says so: `opened` the first
    time, `updated` when the next run finds it open. rc 0; the run record keeps every value."""
    w = _ForgeWiki(tmp_path, monkeypatch)
    w.protect()
    w.forge.rights = (True, False)
    note = "  NOTE: push to main refused (protected branch); {} pull request " + _PR
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        _FINISH_CANDIDATE + f" pull_request={_PR} fallback=True", note.format("opened")]
    assert w.remote("spine/wiki") == w.head() and w.remote() is None
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        _FINISH_QUIET + f" pull_request={_PR} fallback=True", note.format("updated")]
    assert _runs(w.db)[0].details["sinks"]["wiki"]["finish"] == {
        **_runs(w.db)[0].details["sinks"]["wiki"]["finish"],
        "pull_request": _PR, "fallback": True, "updated": True}
    assert len(w.forge.opened) == 1


@_needs_git
def test_cli_pr_only_and_publish_failed(tmp_path, monkeypatch, capsys):
    """pr_only prints the pull request (left out when there is nothing to publish) and no
    NOTE. A publish that fails is `PUBLISH FAILED: <error>` after the finish line, which leaves
    it out, and rc 2; the run record keeps it, and the next run publishes."""
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='mode = "pr_only"\n')
    w.web_commit({"notes/welcome.md": "welcome\n"})
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        _FINISH_CANDIDATE + f" pull_request={_PR}")
    assert w.remote("spine/wiki") == w.head()

    # The forge merged the pull request: nothing to publish, no pull_request on the line.
    w.squash_merge("spine/wiki")
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == _FINISH_QUIET

    # News (a chat file of the user's); the forge's API fails after the push of spine/wiki.
    from spine.wiki.forge import ForgeError
    (w.repo / "chats" / "2026" / "extra.md").write_text("no front matter\n", encoding="utf-8")
    w.forge.fail["find_pull"] = ForgeError("Forgejo API GET /api/v1/repos/o/wiki/pulls: HTTP 500")
    assert main(["sync", "--config", str(w.cfg)]) == 2
    out = capsys.readouterr().out.splitlines()
    error = ("pushed spine/wiki, but the pull request into main failed: Forgejo API GET "
             "/api/v1/repos/o/wiki/pulls: HTTP 500")
    assert out[-2].startswith("  finish: ") and "publish_error" not in out[-2]
    assert "pull_request" not in out[-2] and out[-1] == f"  PUBLISH FAILED: {error}"
    run = _runs(w.db)[0]
    assert run.rc == 2 and run.details["sinks"]["wiki"]["finish"]["publish_error"] == error
    del w.forge.fail["find_pull"]
    assert main(["sync", "--config", str(w.cfg)]) == 0      # #1 was closed by its merge
    assert capsys.readouterr().out.splitlines()[-1].endswith(
        " committed=False pull_request=https://forge.invalid/o/wiki/pulls/2")


@_needs_git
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
    assert commits(w.repo) == ["spine: delete 1 chat file(s)", "edit in the forge", _CANDIDATE]
    assert (w.repo / "notes" / "remote.md").exists() and not (w.repo / path).exists()
    assert w.remote() == w.head()
    assert path not in w.remote_files() and "notes/remote.md" in w.remote_files()
    assert _log_state(w.db, w.doc) == (0, True)


@_needs_git
def test_cli_delete_prints_the_pull_request(tmp_path, monkeypatch, capsys):
    """A deletion published as a pull request (here: the fallback on a protected main) names
    it on the wiki's status line."""
    w = _ForgeWiki(tmp_path, monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    w.protect()
    w.forge.rights = (True, False)
    capsys.readouterr()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"  wiki: deleted (pull request: {_PR})"
    assert w.forge.opened[0][2:] == ("spine: delete chat files", "spine: delete 1 chat file(s)")
    assert _runs(w.db)[0].details["delete"]["sinks"] == {"wiki": "deleted"}


@_needs_git
def test_cli_delete_with_a_missing_token_touches_nothing(tmp_path, monkeypatch, capsys):
    """delete stops before anything is deleted, in the SSOT or any sink, when the wiki cannot
    be prepared (the token is missing; the preview too) or pulled (the forge is down)."""
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch, sinks=_ONE_SINK)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    head = w.head()
    monkeypatch.delenv("SPINE_TEST_TOKEN")
    error = "sink 'wiki': token_env SPINE_TEST_TOKEN is not set"
    for argv in ([], ["--yes"]):
        capsys.readouterr()
        assert main(["delete", w.doc, *argv, "--config", str(w.cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(w.db)[0].details == {"error": error}
    monkeypatch.setenv("SPINE_TEST_TOKEN", _TOKEN)
    back = w.unreachable()
    assert main(["delete", w.doc, "--yes", "--config", str(w.cfg)]) == 2
    assert capsys.readouterr().out.startswith("sink 'wiki': git fetch failed: ")
    back()
    assert _log_state(w.db, w.doc) == (4, False) and w.other.deleted == []
    assert (w.repo / w.chat_path()).exists() and w.head() == head
    assert commits(w.repo) == [_CANDIDATE]


@_needs_git
def test_cli_wiki_regen_and_relabel_pull_first(tmp_path, monkeypatch, capsys):
    """spine wiki regen and relabel bring the forge's branch in before they write and publish
    after; a pull that fails is `sink 'wiki': <reason>`, rc 2, recorded as the run's error."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits
    w = _ForgeWiki(tmp_path, monkeypatch)
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    # regen: a fast-forward to the forge's edit, nothing of its own to push.
    remote = w.web_commit({"notes/0.md": "remote\n"})
    capsys.readouterr()
    assert main(["wiki", "regen", "--all", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [_FINISH_QUIET]
    assert (w.repo / "notes" / "0.md").exists() and w.head() == remote == w.remote()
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
        assert _runs(w.db)[0].details == {"error": out.rstrip("\n")}
    back()


@_needs_git
def test_cli_wiki_without_maintain_pages(tmp_path, monkeypatch, capsys):
    """maintain_pages = false: sync writes and publishes the chat files without reading the page
    template or the prompts and without an LLM client; `spine wiki regen` and `relabel` are an
    error (rc 2, no traceback) before anything is pulled or written."""
    from tests.wiki_helpers import committed_files
    w = _ForgeWiki(tmp_path, monkeypatch, wiki_keys='maintain_pages = false\n'
                                                    'page_template = "missing.md"\n')
    llm = _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == (
        "  finish: chats_new=1 chats_rewritten=0 chats_unchanged=0 committed=True pushed=main")
    assert committed_files(w.repo) == [w.chat_path()] and llm.configs == []
    back = w.unreachable()
    for action, argv in (("regen", ["regen", "--all"]), ("relabel", ["relabel"])):
        assert main(["wiki", *argv, "--config", str(w.cfg)]) == 2
        error = f"wiki {action}: this wiki does not maintain pages (maintain_pages = false)"
        assert capsys.readouterr().out.splitlines() == [error]
        assert _runs(w.db)[0].details == {"error": error}
    back()


@pytest.mark.parametrize("value", [None, True, False])
def test_the_cli_reads_maintain_pages_as_the_wiki_sink_does(tmp_path, value):
    """The CLI chooses a wiki's checks (_prepare_wiki) and `spine wiki`'s refusal by the wiki's
    maintain_pages; where its [[sink]] names none, that is WikiSink's default
    (DEFAULT_MAINTAIN_PAGES), which the CLI reads instead of repeating it."""
    from spine import cli
    from spine.config import SinkConfig
    from spine.sink import SINK_BUILDERS, ResolvedSink
    config = SinkConfig(name="wiki", provider="wiki", repo=str(tmp_path), maintain_pages=value)
    built = SINK_BUILDERS["wiki"](ResolvedSink(config), {})
    assert cli._maintains_pages(config) is built._maintain_pages


@_needs_git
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


@_needs_git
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
    """`updated` is never printed and an empty pull_request is left out; the NOTE needs a pull
    request and a fallback (not pr_only), so a fallback with nothing to publish prints none;
    a publish_error is its own line and makes the result True, like a page that failed."""
    from spine.cli import _print_finish
    cases = [
        ({"committed": False, "pull_request": "", "fallback": True}, False,
         ["  finish: committed=False fallback=True"]),
        ({"committed": True, "pull_request": "u", "fallback": True, "updated": True}, False,
         ["  finish: committed=True pull_request=u fallback=True",
          "  NOTE: push to trunk refused (protected branch); updated pull request u"]),
        ({"committed": True, "pull_request": "u", "updated": True}, False,
         ["  finish: committed=True pull_request=u"]),
        ({"committed": True, "pushed": "trunk"}, False,
         ["  finish: committed=True pushed=trunk"]),
        ({"committed": True, "page_failures": ["a/b: x"], "publish_error": "boom"}, True,
         ["  PAGE FAILED a/b: x", "  finish: committed=True", "  PUBLISH FAILED: boom"]),
        ({"committed": True, "publish_error": "boom"}, True,
         ["  finish: committed=True", "  PUBLISH FAILED: boom"])]
    for details, failed, lines in cases:
        assert _print_finish(details, "trunk") is failed
        assert capsys.readouterr().out.splitlines() == lines
    # A [[sink]] without a branch: the NOTE names the default branch.
    assert _print_finish({"committed": True, "pull_request": "u", "fallback": True}, None) is False
    assert capsys.readouterr().out.splitlines() == [
        "  finish: committed=True pull_request=u fallback=True",
        "  NOTE: push to main refused (protected branch); opened pull request u"]


# --- several wikis (spec §5.5.5) ---------------------------------------------------------------

_AUTHOR = "Ada Example"
_OWN = '[[sink]]\nname = "own"\nprovider = "wiki"\nrepo = "own"\nhome = true\n'
_TEAM = '[[sink]]\nname = "team"\nprovider = "wiki"\nrepo = "team"\nwith_author = true\n'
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
    """A spine.toml with the SSOT `db`, author _AUTHOR, the [[sink]] tables `sinks` in this
    order, and [enrich]."""
    return _toml(tmp_path, f'db = "{db}"\nauthor = "{_AUTHOR}"\n' + "".join(sinks)
                 + _enrich_block(tmp_path), name=name)


def _two_wikis(tmp_path, team_keys: str = "", team_first: bool = False):
    """BASE in a fresh SSOT, enriched on ai/topic-layer (which stays a candidate: no page, no
    LLM call), the fresh git repos `own` (the home wiki) and `team` (with_author), and a
    spine.toml with both wikis (plus `team_keys` in the team wiki's table), the team wiki first
    with `team_first`: (db, doc, own, team, cfg)."""
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    own, team = init_repo(tmp_path / "own"), init_repo(tmp_path / "team")
    sinks = [_OWN, _TEAM + team_keys]
    cfg = _wikis_toml(tmp_path, db, *(sinks[::-1] if team_first else sinks))
    return db, doc, own, team, cfg


def _chat_files(repo) -> dict:
    """The readable chat files of the wiki `repo`: chat id -> path."""
    from spine.wiki.chatfile import scan_chats
    return {chat.chat_id: repo / chat.path for chat in scan_chats(repo)[0]}


def _text(path) -> str:
    return path.read_bytes().decode("utf-8")


def _capture_builds(monkeypatch) -> dict:
    """Wraps spine.cli._build_sink (as it is now): every sink built is kept by its [[sink]] name,
    the last one built per name."""
    from spine import cli
    built, real_build = {}, cli._build_sink

    def build(resolved, prepared):
        built[resolved.config.name] = sink = real_build(resolved, prepared)
        return sink

    monkeypatch.setattr(cli, "_build_sink", build)
    return built


@_needs_git
def test_sync_runs_the_home_wiki_first(tmp_path, monkeypatch, capsys):
    """The home wiki runs before every other sink, however spine.toml orders them, and the
    others keep their order: one sync brings a chat into the home wiki and, copied from there,
    into the team wiki."""
    from spine import cli
    from spine.sink.base import FakeSink
    from tests.wiki_helpers import commits, init_repo
    db, doc = _wiki_ssot(tmp_path)
    own, team = init_repo(tmp_path / "own"), init_repo(tmp_path / "team")
    cfg = _wikis_toml(tmp_path, db, _TEAM, _ONE_SINK, _OWN)
    real_build, main_sink = cli._build_sink, FakeSink("knowledge")
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        main_sink if resolved.config.provider == "hindsight" else real_build(resolved, prepared)))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "--- sink: own ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1, _FINISH_CANDIDATE,
        "--- sink: team ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1,
        _synced(_FINISH_CANDIDATE, 0),
        "--- sink: main ---", f"[1/1] {doc} -> 1 items", _SUMMARY_1]
    assert list(_runs(db)[0].details["sinks"]) == ["own", "team", "main"]
    assert commits(own) == [_CANDIDATE]
    assert commits(team) == ["spine: 1 new, 0 rewritten, 0 synced chats; 0 pages written; "
                             "0 topics, 1 candidates"]
    assert list(_chat_files(team)) == [doc] and main_sink.calls == 1


@_needs_git
def test_sync_copies_into_the_team_wiki_with_author(tmp_path, monkeypatch, capsys):
    """The team wiki's chat file is the home wiki's, a hand edit included, with the instance's
    author (with_author) and under the same name: a copy, not rendered from the SSOT. The home
    wiki, without with_author, has no author line. The CLI hands the home wiki's working copy to
    the team wiki only, and the default push_attempts (3) to both."""
    from spine.wiki.chatfile import set_author
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    built = _capture_builds(monkeypatch)
    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    home_file = _chat_files(own)[doc]
    edited = _text(home_file) + "My own note.\n"
    home_file.write_bytes(edited.encode("utf-8"))
    assert "author:" not in edited
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    copy = _chat_files(team)[doc]
    assert _text(copy) == set_author(edited, _AUTHOR)
    assert copy.relative_to(team) == home_file.relative_to(own)
    assert built["own"].home is None and built["team"].home.resolve() == own.resolve()
    assert built["own"]._push_attempts == built["team"]._push_attempts == 3
    assert all(client.calls == [] for client in llm.clients)


@_needs_git
def test_push_attempts_reaches_each_wiki(tmp_path, monkeypatch, capsys):
    """push_attempts of a wiki's [[sink]] reaches its WikiSink; another wiki built after it in
    the same run gets its own (the default 3), never the one before it, nor its forge, and the
    home wiki gets no home."""
    from tests.wiki_helpers import init_repo
    w = _ForgeWiki(tmp_path, monkeypatch, sinks='[[sink]]\nname = "team"\nprovider = "wiki"\n'
                                                'repo = "team"\n',
                   wiki_keys="home = true\npush_attempts = 5\n")
    init_repo(tmp_path / "team")
    built = _capture_builds(monkeypatch)
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert (built["wiki"]._push_attempts, built["team"]._push_attempts) == (5, 3)
    assert built["wiki"].home is None and built["team"].home.resolve() == w.repo.resolve()
    assert built["wiki"]._forge is not None and built["team"]._forge is None


@_needs_git
def test_sync_team_alone_defers_chats_the_home_lacks(tmp_path, monkeypatch, capsys):
    """Review Focus 5: `spine sync --sink team` before the home wiki has the chat: it waits
    (deferred, on the retry list), nothing is rendered from the SSOT, and the run says what it
    waits for (rc 0: waiting is no failure). Once the home wiki ran, the next `--sink team`
    delivers it from the retry list, from the home wiki as its last run left it."""
    from spine.sink.cursor import CursorStore
    from spine.wiki.chatfile import set_author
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
    assert _chat_files(team) == {}
    counts = _runs(db)[0].details["sinks"]["team"]
    assert counts["n_deferred"] == 1 and counts["warnings"] == [_HOME_WAITS]
    cursor = CursorStore(db)
    assert cursor.failures_get("wiki", str(team.resolve())) == {doc}
    cursor.close()

    assert main(["sync", "--sink", "own", "--config", str(cfg)]) == 0
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        f"[1/1] {doc} -> 1 items",
        "new_events=0 conversations=1 items=1 deferred=0 excluded=0 failed=0 unapproved=0"]
    assert _text(_chat_files(team)[doc]) == set_author(_text(_chat_files(own)[doc]), _AUTHOR)
    assert all(client.calls == [] for client in llm.clients)


@_needs_git
def test_a_correction_reaches_the_team_wiki_on_the_next_sync(tmp_path, monkeypatch, capsys):
    """Review Focus 1 end to end: you correct a shared summary in your own wiki and the chat does
    not change. The next sync takes the correction into the team wiki (its own commit), without
    an LLM call; a second sync changes nothing."""
    from spine.wiki.chatfile import set_author
    from tests.wiki_helpers import commits, git
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    llm = _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    home_file, copy = _chat_files(own)[doc], _chat_files(team)[doc]
    corrected = _text(home_file).replace(*_CORRECTION)
    assert corrected != _text(home_file)
    home_file.write_bytes(corrected.encode("utf-8"))
    git(own, "commit", "-q", "-am", "my correction")
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    finish = [line for line in out if line.startswith("  finish: ")]
    assert finish == [_FINISH_QUIET, _synced(_FINISH_QUIET, 1).replace("committed=False",
                                                                       "committed=True")]
    assert _text(copy) == set_author(corrected, _AUTHOR)
    assert commits(team)[0] == ("spine: 0 new, 0 rewritten, 1 synced chats; 0 pages written; "
                                "0 topics, 1 candidates")
    before = commits(team), commits(own)
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [line for line in capsys.readouterr().out.splitlines()
            if line.startswith("  finish: ")] == [_FINISH_QUIET, _synced(_FINISH_QUIET, 0)]
    assert (commits(team), commits(own)) == before
    assert all(client.calls == [] for client in llm.clients)


@_needs_git
def test_wiki_commands_default_to_the_home_wiki(tmp_path, monkeypatch, capsys):
    """Without --sink, `spine wiki relabel` and `regen` mean the home wiki, also when spine.toml
    names another wiki first; the other wiki is left alone."""
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import commits
    db, doc, own, team, cfg = _two_wikis(tmp_path, team_first=True)
    _LLM(monkeypatch)
    assert main(["sync", "--config", str(cfg)]) == 0
    log = EventLog(db)
    put_enrichment(db, log, doc, topics=("ai/other",))
    log.close()
    team_commits = commits(team)
    capsys.readouterr()
    assert main(["wiki", "relabel", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "relabel: relabeled=1 unchanged=0 skipped=0"
    assert 'topics: ["ai/other"]' in _text(_chat_files(own)[doc])
    assert 'topics: ["ai/topic-layer"]' in _text(_chat_files(team)[doc])
    assert _runs(db)[0].details["wiki"]["sink"] == "own"
    assert main(["wiki", "regen", "--all", "--config", str(cfg)]) == 0
    assert _runs(db)[0].details["wiki"]["sink"] == "own"
    assert commits(team) == team_commits


@_needs_git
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
    copy = _chat_files(team)[doc]
    copy.write_bytes(rewrite_topics(_text(copy), ["ai/topic-layer/export"]).encode("utf-8"))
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
    text = _text(copy)
    assert 'topics: ["ai/topic-layer/export", "ai/other"]' in text
    assert f'author: "{_AUTHOR}"' in text
    assert _runs(db)[0].details["wiki"]["sink"] == "team"
    assert main(["wiki", "regen", "--all", "--sink", "team", "--config", str(cfg)]) == 0
    record = _runs(db)[0]
    assert (record.rc, record.details["wiki"]["sink"]) == (0, "team")
    assert commits(own) == own_commits
    assert 'topics: ["ai/topic-layer"]' in _text(_chat_files(own)[doc])
    assert all(client.calls == [] for client in llm.clients)


@_needs_git
def test_shared_cursor_warning_only_for_a_shared_target(tmp_path, monkeypatch, capsys):
    """The cursor is keyed by (provider, namespace): two wikis on their own repos share nothing
    and get no warning; two hindsight sinks on one bank still do."""
    from spine import cli
    from spine.sink.base import FakeSink
    from tests.wiki_helpers import init_repo
    db, doc = _wiki_ssot(tmp_path)
    init_repo(tmp_path / "own")
    init_repo(tmp_path / "team")
    bank = ('[[sink]]\nname = "{}"\nprovider = "hindsight"\nbase_url = "http://x"\n'
            'bank = "shared"\n')
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM, bank.format("first"), bank.format("second"))
    real_build = cli._build_sink
    monkeypatch.setattr(cli, "_build_sink", lambda resolved, prepared: (
        real_build(resolved, prepared) if resolved.config.provider == "wiki"
        else FakeSink(namespace=resolved.config.bank)))
    capsys.readouterr()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line] == [
        "  WARNING: sink 'second' targets the same hindsight/shared as 'first'; they share one "
        "cursor, so this run likely projects nothing for it (give it a distinct bank)"]


@_needs_git
def test_a_chat_outside_the_team_areas_is_excluded_not_deferred(tmp_path, monkeypatch, capsys):
    """The team wiki's tags filter comes before the wait for the home wiki: a chat outside its
    areas is excluded (never on its retry list), also while the home wiki lacks it; a chat in
    its areas waits for the home wiki and is copied once the home wiki has it."""
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.cursor import CursorStore
    from tests.enrich_helpers import put_enrichment
    db, doc, own, team, cfg = _two_wikis(tmp_path, team_keys='tags = ["medical"]\n')
    log = EventLog(db)
    ingest_path(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    (lora,) = set(log.document_ids()) - {doc}
    put_enrichment(db, log, lora, areas=("medical",), topics=("medical/lora",))
    log.close()
    _LLM(monkeypatch)
    capsys.readouterr()
    assert main(["sync", "--sink", "team", "--config", str(cfg)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[2].endswith(" conversations=2 items=0 deferred=1 excluded=1 failed=0 unapproved=0")
    assert out[-1] == _HOME_WAITING
    cursor = CursorStore(db)
    assert cursor.failures_get("wiki", str(team.resolve())) == {lora}
    cursor.close()
    assert main(["sync", "--config", str(cfg)]) == 0
    assert set(_chat_files(own)) == {doc, lora} and set(_chat_files(team)) == {lora}


@_needs_git
def test_a_home_pull_conflict_defers_the_team_and_gives_rc_2(tmp_path, monkeypatch, capsys):
    """Review Focus 5 in a full sync: the home wiki's pull hits a conflict and is skipped (rc
    2); the team wiki still runs, and a new chat, which the home wiki has no file of, waits for
    it (deferred, with the warning) instead of being rendered from the SSOT."""
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from tests.enrich_helpers import put_enrichment
    from tests.wiki_helpers import git, init_repo
    w = _ForgeWiki(tmp_path, monkeypatch, sinks='[[sink]]\nname = "team"\nprovider = "wiki"\n'
                                                'repo = "team"\n', wiki_keys="home = true\n")
    team = init_repo(tmp_path / "team")
    w.web_commit({"notes/plan.md": "plan\n"})
    assert main(["sync", "--config", str(w.cfg)]) == 0
    assert set(_chat_files(team)) == {w.doc}
    log = EventLog(w.db)
    ingest_path(LORA, source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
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
    sinks = _runs(w.db)[0].details["sinks"]
    assert sinks["wiki"] == {"error": error} and sinks["team"]["n_deferred"] == 1
    assert set(_chat_files(team)) == {w.doc} and set(_chat_files(w.repo)) == {w.doc}


@_needs_git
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
    assert _log_state(db, doc) == (0, True)


@_needs_git
def test_delete_does_not_need_the_home_repo(tmp_path, monkeypatch, capsys):
    """Deleting never reads the home wiki: `spine delete --sink team` works while the home
    wiki's repo is gone."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    assert main(["sync", "--config", str(cfg)]) == 0
    shutil.rmtree(own)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 0
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "  team: deleted", "not touched: own — re-run without --sink to delete there too"]
    assert _chat_files(team) == {} and _log_state(db, doc) == (0, True)


@_needs_git
def test_delete_with_sink_builds_only_the_sinks_it_targets(tmp_path, monkeypatch, capsys):
    """`spine delete --sink team` builds the team wiki alone. The sinks it names as not touched
    are known by their provider; a build would get the values of the sink built before it (the
    home wiki as `team`, copying from itself)."""
    db, doc, own, team, cfg = _two_wikis(tmp_path)
    assert main(["sync", "--config", str(cfg)]) == 0
    built = _capture_builds(monkeypatch)
    capsys.readouterr()
    assert main(["delete", doc, "--yes", "--sink", "team", "--config", str(cfg)]) == 0
    assert list(built) == ["team"]
    assert capsys.readouterr().out.splitlines()[-1] == (
        "not touched: own — re-run without --sink to delete there too")


@_needs_git
def test_a_broken_or_missing_home_repo_names_the_home(tmp_path, monkeypatch, capsys):
    """Another wiki needs the home wiki's working copy: a repo check_repo refuses is
    `sink '<wiki>': the home wiki '<home>': <reason>`. rc 2 and never a traceback, before
    anything is written, in sync as in `spine wiki` and the approval commands of the other
    wiki."""
    from tests.wiki_helpers import commits, init_repo
    db, doc = _wiki_ssot(tmp_path)
    team = init_repo(tmp_path / "team")
    own = tmp_path / "own"
    _LLM(monkeypatch)
    cfg = _wikis_toml(tmp_path, db, _OWN, _TEAM + 'approval = "manual"\n')
    capsys.readouterr()
    for make, reason in ((False, f"wiki repo {own} does not exist (git init or clone it first)"),
                         (True, f"wiki repo {own} is not a git work tree (git init or clone it "
                                f"first)")):
        if make:
            own.mkdir()
        assert main(["sync", "--config", str(cfg)]) == 2
        assert capsys.readouterr().out.splitlines() == [
            "--- sink: own ---", f"sink 'own': {reason}",
            "--- sink: team ---", f"sink 'team': the home wiki 'own': {reason}"]
        for argv in (["wiki", "relabel", "--sink", "team"], ["approvals", "--sink", "team"]):
            assert main([*argv, "--config", str(cfg)]) == 2
            assert capsys.readouterr().out.splitlines() == [
                f"sink 'team': the home wiki 'own': {reason}"]
    assert commits(team) == [] and list(team.iterdir()) == [team / ".git"]
