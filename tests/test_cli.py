# tests/test_cli.py
from pathlib import Path
from spine.cli import main

FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = FIX / "Wie kann ich aus Perplexity meine Chats exportiere.md"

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
    assert rc == 0
    assert "bad.md" in errlog.read_text(encoding="utf-8")

def test_cli_strict_returns_nonzero_on_rejection(tmp_path):
    bad = tmp_path / "bad.md"
    bad.write_text("# not perplexity", encoding="utf-8")
    db = tmp_path / "db"
    rc = main(["ingest", str(bad), "--source", "perplexity", "--db", str(db), "--strict"])
    assert rc != 0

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

def test_cli_sync_against_fake(tmp_path, monkeypatch):
    from pathlib import Path
    from spine import cli
    from spine.ingest import ingest_path
    from spine.log import EventLog
    from spine.sink.base import FakeSink

    db = tmp_path / "t.db"
    log = EventLog(db)
    ingest_path(Path("tests/fixtures/perplexity/Wie kann ich aus Perplexity meine Chats exportiere.md"),
                source="perplexity", log=log, now="2026-06-06T00:00:00+00:00")
    log.close()

    fake = FakeSink()
    monkeypatch.setattr(cli, "_build_sink", lambda args: fake)
    rc = cli.main(["sync", "--db", str(db), "--provider", "hindsight", "--bank", "knowledge",
                   "--base-url", "http://x"])
    assert rc == 0 and fake.calls == 1

def test_cli_rejects_unknown_source(capsys):
    import pytest
    with pytest.raises(SystemExit):              # argparse exits on an invalid choice
        main(["ingest", "x.md", "--source", "nope", "--db", "y"])
    assert "invalid choice" in capsys.readouterr().err
